from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import json
import sqlite3
import subprocess
import sys
import uuid

import pytest
from fastapi import HTTPException
from app.api.schemas import RequestContext
from app.live_demo.store import connect
from app.ml import shopper_history as h
from app.security.policy import Grant, AccessDenied
from tests.ml.test_customer_segments import supplied, event
from tests.live_demo.test_live_demo import demo, client, event_rows

NOW = datetime(2026, 11, 3, 8, tzinfo=timezone.utc)
ADMIN = RequestContext(session_id='fixture', principal_id='reviewer', role='ADMIN')
MANAGER = RequestContext(session_id='fixture', principal_id='owner', role='STORE_MANAGER', store_ids=['S1'])
GRANTS = [Grant(token_sha256='0'*64, principal_id='owner', role='STORE_MANAGER', store_ids=['S1'])]


def load(path, data=None, revision=0, at=NOW, **extra):
    return h.ingest(path, ADMIN, h.Import(history=data or supplied(), expected_revision=revision,
        operation_id=uuid.uuid4().hex, reason='Declared synthetic acceptance fixture', **extra), at)


def step(path, command, row=None, at=NOW, ctx=ADMIN, **extra):
    args = dict(command=command, operation_id=uuid.uuid4().hex, reason='Synthetic human review fixture', **extra)
    if row: args.update(id=row['id'], expected_revision=row['revision'])
    return h.review(path, ctx, h.Review(**args), at, GRANTS)


@pytest.fixture
def saved(demo):
    h.migrate(demo)
    return load(demo)


def test_import_receipts_conflicts_immutability_restore_and_no_ledger_write(demo, tmp_path):
    before = event_rows(demo); h.migrate(demo); h.migrate(demo)
    request = h.Import(history=supplied(), expected_revision=0, operation_id='same-import', reason='Fixture import')
    a = h.ingest(demo, ADMIN, request, NOW)
    assert h.ingest(demo, ADMIN, request, NOW+timedelta(days=1)) == a
    assert a['counts']['events']['added'] == 3
    old = h.read_snapshot(demo, ADMIN, a['snapshot_id'], export=True)
    with pytest.raises(HTTPException) as conflict:
        h.ingest(demo, ADMIN, request.model_copy(update={'reason': 'changed'}), NOW)
    assert conflict.value.status_code == 409
    b = load(demo, revision=1)
    assert b['counts']['events'] == {'added': 0, 'duplicates': 3}
    data = supplied(); data['events'][0]['amount_minor'] = 200
    with pytest.raises(HTTPException): load(demo, data, 2)
    assert h.listing(demo, ADMIN)['rows'][0]['revision'] == 2
    assert h.listing(demo, ADMIN, 'snapshots')['total'] == 2
    assert h.read_snapshot(demo, ADMIN, a['snapshot_id'], export=True) == old
    with connect(demo) as db:
        for table in ['shopper_imports','shopper_customers','shopper_events','shopper_snapshots','shopper_receipts']:
            with pytest.raises(sqlite3.IntegrityError): db.execute('DELETE FROM '+table)
        db.rollback()  # Failed write probes must end before taking a consistent backup.
        backup = tmp_path/'restored.db'
        with sqlite3.connect(backup) as target: db.backup(target)
    code = 'import sys; from app.ml.shopper_history import listing; from app.api.schemas import RequestContext; print(listing(sys.argv[1],RequestContext(session_id="x",principal_id="x",role="ADMIN"),"snapshots")["total"])'
    result = subprocess.run([sys.executable, '-c', code, str(backup)], capture_output=True, text=True, timeout=30)
    assert result.returncode == 0 and result.stdout.strip() == '2'
    assert event_rows(demo) == before


def test_merge_validation_atomic_failure_and_late_evidence(demo, saved, monkeypatch):
    a = h.read_snapshot(demo, ADMIN, saved['snapshot_id'], export=True)
    data = supplied(); data['events'] = [event('dup-order', 'one')]
    with pytest.raises(ValueError): load(demo, data, 1)
    assert h.listing(demo, ADMIN)['rows'][0]['revision'] == 1
    data = supplied(); data['events'].append(event('late-refund', 'one', 50, 'refund', '2026-10-30', '2026-11-02'))
    later = load(demo, data, 1)
    snapshot = h.read_snapshot(demo, ADMIN, later['snapshot_id'], export=True)
    assert snapshot['report'] == a['report']  # supplied known_on protects the earlier feature cutoff
    with pytest.raises(HTTPException): load(demo, supplied() | {'cutoff': '2026-11-03'}, 2)
    with pytest.raises(HTTPException): load(demo, supplied([event('future', 'future', day='2026-12-01')]), 2)
    def fail(*args): raise RuntimeError('Injected receipt failure')
    monkeypatch.setattr(h, 'save_receipt', fail)
    with pytest.raises(RuntimeError): load(demo, revision=2)
    assert h.listing(demo, ADMIN)['rows'][0]['revision'] == 2
    assert h.listing(demo, ADMIN, 'snapshots')['total'] == 2


def test_snapshot_later_changes_pagination_and_scope_isolation(demo, saved):
    request = h.Snapshot(scope_id=saved['scope_id'], expected_revision=1, cutoff='2026-12-15', history_start='2026-10-01', high_value_minor=250, operation_id='later', reason='Later fixture')
    later = h.capture(demo, ADMIN, request, NOW+timedelta(days=50))
    report = h.read_snapshot(demo, MANAGER, later['snapshot_id'])
    assert report['report']['changes_summary']['transitions'] == 1
    assert len(h.read_snapshot(demo, ADMIN, later['snapshot_id'], 0, 1)['rows']) == 1
    assert h.read_snapshot(demo, ADMIN, later['snapshot_id'], 1, 1)['rows'][0]['customer_id'] == 'repeat'
    other = load(demo, supplied() | {'store_id': 'S2'})
    currency = load(demo, supplied() | {'currency': 'USD'})
    assert len({saved['scope_id'],other['scope_id'],currency['scope_id']}) == 3
    assert h.listing(demo, MANAGER)['total'] == 2
    forbidden = RequestContext(session_id='x', principal_id='x', role='HR_ADMIN')
    with pytest.raises(AccessDenied): h.listing(demo, forbidden)
    with pytest.raises(AccessDenied): h.read_snapshot(demo, MANAGER, other['snapshot_id'])
    page1 = h.listing(demo, ADMIN, 'snapshots', 0, 2); page2 = h.listing(demo, ADMIN, 'snapshots', 2, 2)
    assert page1['total'] == 4 and len({r['id'] for r in page1['rows']+page2['rows']}) == 4
    revoked = MANAGER.model_copy(update={'store_ids': []})
    with pytest.raises(AccessDenied): h.capture(demo, revoked, request, NOW+timedelta(days=50))


def test_review_maturity_missingness_observed_zero_and_new_evidence(demo, saved):
    a = step(demo, 'propose', snapshot_id=saved['snapshot_id'], customer_id='repeat', horizon_days=2)
    with pytest.raises(HTTPException): step(demo, 'approve', a, owner='owner')
    with pytest.raises(HTTPException): step(demo, 'approve', a, owner='unknown', identity_verified=True)
    b = step(demo, 'approve', a, owner='owner', identity_verified=True)
    c = step(demo, 'complete', b, ctx=MANAGER)
    assert c['window_start'] == '2026-11-04' and c['window_end'] == '2026-11-05'
    pending = step(demo, 'evaluate', c, at=NOW+timedelta(days=1))
    assert pending['outcome']['orders'] is None and pending['outcome']['status'] == 'pending'
    incomplete = step(demo, 'evaluate', pending, at=NOW+timedelta(days=4))
    assert incomplete['outcome']['orders'] is None
    data = supplied() | {'cutoff': '2026-11-06'}
    load(demo, data, 1, NOW+timedelta(days=4), complete_from='2026-10-01', complete_through='2026-11-06')
    zero = step(demo, 'evaluate', incomplete, at=NOW+timedelta(days=4))
    assert zero['outcome']['orders'] == 0 and zero['outcome']['net_monetary_minor'] == 0
    data['events'] += [event('follow', 'follow-order', 100, day='2026-11-04', known='2026-11-07'), event('follow-refund', 'follow-order', 40, 'refund', '2026-11-05', '2026-11-07')]
    load(demo, data, 2, NOW+timedelta(days=4), complete_from='2026-10-01', complete_through='2026-11-06')
    revised = step(demo, 'evaluate', zero, at=NOW+timedelta(days=4))
    assert revised['outcome']['orders'] == 1 and revised['outcome']['net_monetary_minor'] == 60
    assert 'No control group' in revised['outcome']['interpretation']
    history = h.action_history(demo, MANAGER, a['id'])['rows']
    assert history[-2]['outcome']['orders'] == 0 and history[-1]['outcome']['orders'] == 1
    load(demo, data, 3, NOW+timedelta(days=4))  # incompleteness supersedes the old declaration
    missing = step(demo, 'evaluate', revised, at=NOW+timedelta(days=4))
    assert missing['outcome']['orders'] is None
    with connect(demo) as db:
        with pytest.raises(sqlite3.IntegrityError): db.execute('DELETE FROM shopper_action_history')


def test_concurrent_reviews_retry_revoked_owners_and_failure_rollback(demo, saved, monkeypatch):
    a = step(demo, 'propose', snapshot_id=saved['snapshot_id'], customer_id='repeat')
    request = h.Review(command='approve',id=a['id'],expected_revision=1,operation_id='approve',reason='Fixture approval',owner='owner',identity_verified=True)
    with ThreadPoolExecutor(2) as pool:
        results=list(pool.map(lambda _:h.review(demo,ADMIN,request,NOW,GRANTS),range(2)))
    assert results[0] == results[1] and results[0]['revision'] == 2
    with pytest.raises(HTTPException): step(demo, 'reject', a)
    complete = h.Review(command='complete',id=a['id'],expected_revision=2,operation_id='complete',reason='Fixture completion')
    with pytest.raises(HTTPException): h.review(demo, ADMIN, complete, NOW, [])
    wrong = MANAGER.model_copy(update={'principal_id':'different-manager'})
    with pytest.raises(AccessDenied): h.review(demo, wrong, complete, NOW, GRANTS)
    def fail(*args): raise RuntimeError('Injected after history write')
    monkeypatch.setattr(h, 'save_receipt', fail)
    with pytest.raises(RuntimeError): h.review(demo, ADMIN, complete, NOW, GRANTS)
    assert h.action_history(demo, ADMIN, a['id'])['total'] == 2
    assert h.listing(demo, ADMIN, 'actions')['rows'][0]['status'] == 'approved'
    daily = h.daily(demo, MANAGER, NOW+timedelta(days=1))
    assert daily['total'] == 2 and daily['rows'][0]['customer_id'] == 'repeat'
    assert h.daily(demo, MANAGER.model_copy(update={'store_ids': []}), NOW+timedelta(days=1))['total'] == 0


def test_http_auth_bounded_private_validation_persistence_and_export(demo, monkeypatch, client):
    from app.enterprise import shopper_routes
    monkeypatch.setattr(shopper_routes, 'now_utc', lambda: NOW)
    h.migrate(demo)
    c, authorization = client
    headers = authorization('ADMIN')
    base = '/api/retail/shoppers'
    assert c.get(base+'/scopes').status_code == 401
    body = dict(history=supplied(),expected_revision=0,operation_id='http-import',reason='Supplied fixture')
    response = c.post(base+'/import',headers=headers,json=body)
    assert response.status_code == 200, response.text
    assert response.headers['cache-control'] == 'no-store'
    stored = response.json()
    assert c.post(base+'/import',headers=headers,json=body).json() == stored
    report = c.get(base+'/snapshots/'+stored['snapshot_id']+'?export=true',headers=headers).json()
    assert report['report']['payload']['assignments'][1]['customer_id'] == 'repeat'
    bad = dict(body); bad['history']=supplied();bad['history']['events'][0]['customer_id']='PRIVATE-UNKNOWN'
    response = c.post(base+'/import',headers=headers,json=bad)
    assert response.status_code == 422 and 'PRIVATE-UNKNOWN' not in response.text
    assert c.post(base+'/import',headers=headers,content='x'*10_000_001).status_code == 413
    proposed = c.post(base+'/review', headers=headers, json=dict(command='propose', snapshot_id=stored['snapshot_id'], customer_id='repeat', horizon_days=2, operation_id='http-review', reason='Review synthetic history')).json()
    approved = c.post(base+'/review', headers=headers, json=dict(command='approve', id=proposed['id'], expected_revision=1, owner='ADMIN', identity_verified=True, operation_id='http-approve', reason='Verified synthetic fixture')).json()
    assert approved['status'] == 'approved'
    done = c.post(base+'/review', headers=headers, json=dict(command='complete', id=proposed['id'], expected_revision=2, operation_id='http-complete', reason='Manual fixture review completed')).json()
    assert done['status'] == 'completed'
    monkeypatch.setattr('app.enterprise.briefing.now_utc', lambda: NOW+timedelta(days=1))
    report = c.get('/api/briefing', headers=headers).json()
    assert report['shopper_reviews']['total'] == 3
    reply = c.post('/api/briefing/ask', headers=headers, json=dict(report_id=report['report_id'], question='What shopper reviews were recorded?')).json()
    assert len(reply['evidence']) == 3 and 'not evidence' in reply['answer']
    headers = authorization('STORE_MANAGER')
    assert c.get(base+'/snapshots',headers=headers).json()['total'] == 0
    assert c.get(base+'/snapshots/'+stored['snapshot_id'],headers=headers).status_code == 403
    assert c.post(base+'/import',headers=authorization('HR_ADMIN'),content='x'*10_000_001).status_code == 403
    restricted = c.get('/api/briefing', headers=authorization('HR_ADMIN')).json()
    assert restricted['shopper_reviews']['status'] == 'restricted' and not restricted['shopper_reviews']['rows']


def test_complete_imports_reject_unsafe_totals_and_cross_customer_refunds(demo, saved):
    for data in [supplied([event('bignum','big',2**53)]), supplied([event('bad-refund','one',10,'refund','2026-11-01',customer='no-orders')])]:
        with pytest.raises(ValueError): load(demo, data, 1)
    assert h.listing(demo, ADMIN)['rows'][0]['revision'] == 1
