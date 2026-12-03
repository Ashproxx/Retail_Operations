from concurrent.futures import ThreadPoolExecutor
from datetime import date
import hashlib
import json
import sqlite3
from threading import Barrier
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from app.api.schemas import RequestContext
from app.business.contracts import Mutation, Brief, EvidenceQuery
from app.business.insights import recommend, planning, extract, evidence
from app.business.service import Service
from app.business.store import migrate, connect, backup
from app.integration.config import RuntimeSettings
from app.integration.runtime import Runtime
from app.main import create_app
from app.security.policy import Grant


@pytest.fixture
def store(tmp_path):
    path = tmp_path / 'planning.db'
    migrate(path)
    return Service(path), RequestContext(session_id='test', principal_id='admin', role='ADMIN')


def put(store, kind, identity, data, version=0, operation=None, source='simulated', store_id='S1'):
    service, ctx = store
    return service.save(ctx, kind, identity, Mutation(operation_id=operation or f'{identity}-{version}',
        expected_version=version, store_id=store_id, source=source, reason='Reviewed fixture', data=data))


def setup_project(store):
    put(store, 'account', 'a', dict(name='Demo client', owner='admin'))
    put(store, 'team', 't', dict(name='Demo team', lead='lead', method_reason='Support queue'))
    put(store, 'member', 'm', dict(team_id='t', principal='employee', skills=['Python'], start='2026-01-01', end='2026-12-31', hours_per_week=40))
    put(store, 'project', 'p', dict(name='Demo project', account_id='a', team_id='t', lead='lead', baseline_scope='Build a demo', baseline_due='2026-12-01'))


def task(**updates):
    return dict(project_id='p', title='First task', owner='employee', estimate_hours=8, due='2026-11-10', **updates)


def test_history_migration_backup_and_replay_preserve_data(store, tmp_path):
    setup_project(store)
    first = put(store, 'task', 'task1', task())
    assert put(store, 'task', 'task1', task()) == first
    changed = put(store, 'task', 'task1', task(status='in_progress'), version=1)
    assert changed['version'] == 2
    with pytest.raises(HTTPException) as conflict:
        put(store, 'task', 'task1', task(status='done'), version=1, operation='new')
    assert conflict.value.status_code == 409
    before = store[0].list(store[1])
    migrate(store[0].path)
    assert store[0].list(store[1]) == before
    backup(store[0].path, tmp_path/'backup.db')
    assert Service(tmp_path/'backup.db').list(store[1]) == before
    assert len(store[0].history(store[1], 'task1')) == 2
    with pytest.raises(sqlite3.IntegrityError), connect(store[0].path, write=True) as db:
        db.execute('DELETE FROM business_history')


def test_concurrent_backups_restore_complete_revisions_and_receipts(store, tmp_path):
    workers, rounds = 4, 16
    rendezvous = Barrier(workers + 1, timeout=30)
    setup_project(store)
    put(store, 'task', 'baseline-task', task())
    for worker in range(workers):
        put(store, 'account', f'client-{worker}', dict(name='Initial', owner='admin'))

    def write(worker):
        for version in range(1, rounds + 1):
            rendezvous.wait()
            data = dict(name=f'Revision {version}', owner='admin')
            result = put(store, 'account', f'client-{worker}', data, version=version)
            assert put(store, 'account', f'client-{worker}', data, version=version) == result
            rendezvous.wait()

    def snapshot():
        for index in range(rounds):
            rendezvous.wait()
            path = tmp_path / f'recovery-{index}.db'
            backup(store[0].path, path)
            rendezvous.wait()
            with connect(path) as db:
                assert db.execute('PRAGMA integrity_check').fetchone()[0] == 'ok'
                assert not db.execute('PRAGMA foreign_key_check').fetchall()
                records = db.execute('SELECT * FROM business_records').fetchall()
                assert len(records) == workers + 5
                assert db.execute('SELECT COUNT(*) FROM business_links').fetchone()[0] == 4
                versions = sum(row['version'] for row in records)
                assert db.execute('SELECT COUNT(*) FROM business_history').fetchone()[0] == versions
                assert db.execute('SELECT COUNT(*) FROM business_receipts').fetchone()[0] == versions
                for row in records:
                    history = db.execute('SELECT version,snapshot FROM business_history WHERE id=? ORDER BY version', (row['id'],)).fetchall()
                    assert [h['version'] for h in history] == list(range(1, row['version'] + 1))
                    saved = json.loads(history[-1]['snapshot'])
                    assert saved['data'] == json.loads(row['data'])
                    assert saved['version'] == row['version']
            restored = Service(path), store[1]
            current = next(r for r in restored[0].list(restored[1]) if r['id'] == 'client-0')
            revised = put(restored, 'account', current['id'], dict(name='Recovery write', owner='admin'),
                          version=current['version'], operation='recovery-only')
            assert revised['version'] == current['version'] + 1
            outsider = RequestContext(session_id='recovery', principal_id='outsider', role='STORE_MANAGER', store_ids=['S2'])
            assert restored[0].list(outsider) == []
            with pytest.raises(sqlite3.IntegrityError), connect(path, write=True) as db:
                db.execute('DELETE FROM business_history')
            with pytest.raises(FileExistsError):
                backup(store[0].path, path)

    with ThreadPoolExecutor(max_workers=workers + 1) as pool:
        jobs = [pool.submit(write, worker) for worker in range(workers)] + [pool.submit(snapshot)]
        for job in jobs:
            job.result(timeout=90)
    clients = [r for r in store[0].list(store[1]) if r['id'].startswith('client-')]
    assert all(r['version'] == rounds + 1 for r in clients)
    assert all(r['data']['name'] == f'Revision {rounds}' for r in clients)


def test_scope_references_and_atomic_failure(store):
    setup_project(store)
    restricted = RequestContext(session_id='test', principal_id='outsider', role='STORE_MANAGER', store_ids=['S2'])
    assert store[0].list(restricted) == []
    with pytest.raises(HTTPException):
        put((store[0], restricted), 'project', 'other', dict(name='Bad', account_id='a', team_id='t', lead='x', baseline_scope='x', baseline_due='2026-12-01'), store_id='S2')
    with pytest.raises(HTTPException):
        put(store, 'task', 'bad', task(dependencies=['missing']))
    assert 'bad' not in {r['id'] for r in store[0].list(store[1])}
    with pytest.raises(HTTPException):
        put(store, 'task', 'bad', task(), source='operational')


def test_dependencies_cycles_and_concurrent_versions(store):
    setup_project(store)
    put(store, 'task', 'one', task())
    put(store, 'task', 'two', task(dependencies=['one']))
    with pytest.raises(HTTPException):
        put(store, 'task', 'one', task(dependencies=['two']), version=1)
    with pytest.raises(HTTPException):
        put(store, 'task', 'two', task(status='done', dependencies=['one']), version=1)
    def update(i):
        try:
            return put(store, 'task', 'one', task(status='in_progress'), version=1, operation=f'parallel-{i}')['version']
        except HTTPException as exc:
            return exc.status_code
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(update, range(2))) == [2, 409]


def test_sepm_acceptance_and_capacity_evidence(store):
    assert recommend(Brief(clarity='evolving', client_availability='frequent', change_frequency='high'))['recommended'] == 'Scrum'
    assert recommend(Brief(support_queue=True))['recommended'] == 'Kanban'
    assert recommend(Brief(clarity='stable', dependencies='staged', change_frequency='low'))['recommended'] == 'Waterfall'
    assert recommend(Brief(technical_risk='high'))['recommended'] == 'Spiral'
    assert recommend(Brief())['recommended'] is None
    setup_project(store)
    for i in range(2):
        put(store, 'allocation', f'alloc{i}', dict(project_id='p', member_id='m', start='2026-11-01', end='2026-11-30', hours_per_week=24))
    result = planning(store[0].list(store[1]), date(2026, 11, 4))
    assert result['capacity'][0]['conflicts'][0]['planned_hours'] == 48
    assert set(result['capacity'][0]['conflicts'][0]['sources']) == {'alloc0', 'alloc1'}
    assert result['revenue'] is None
    assert result['projects'][0]['capacity_conflicts'][0]['member_id'] == 'm'
    assert result['projects'][0]['capacity_conflicts'][0]['date'] == '2026-11-04'


def test_team_wip_counts_blocked_work_and_project_capacity_is_scoped(store):
    setup_project(store)
    team = next(r for r in store[0].list(store[1]) if r['id'] == 't')
    put(store, 'team', 't', team['data'] | {'wip_limit': 1}, version=1)
    put(store, 'task', 'doing', task(status='in_progress'))
    put(store, 'task', 'blocked', task(status='blocked'))
    put(store, 'task', 'waiting', task(status='backlog'))
    put(store, 'task', 'done', task(status='done'))
    project = next(r for r in store[0].list(store[1]) if r['id'] == 'p')
    put(store, 'project', 'p2', project['data'] | {'name':'Other project'})
    for identity, project_id in [('a1', 'p'), ('a2', 'p2')]:
        put(store, 'allocation', identity, dict(project_id=project_id, member_id='m', start='2026-11-01', end='2026-11-30', hours_per_week=24))
    result = planning(store[0].list(store[1]), date(2026,11,8))
    assert result['teams'][0]['above_limit']
    assert set(result['teams'][0]['task_ids']) == {'doing','blocked'}
    assert all(set(p['capacity_conflicts'][0]['sources']) == {'a1','a2'} for p in result['projects'])
    assert all(not p['capacity_conflicts'] for p in planning(store[0].list(store[1]),date(2026,12,1))['projects'])
    hidden = RequestContext(session_id='test',principal_id='other',role='TEAM_LEAD',store_ids=['S1'])
    assert planning(store[0].list(hidden), date(2026,11,8))['teams'] == []
    put(store, 'task', 'blocked', task(status='done'), version=1)
    assert not planning(store[0].list(store[1]), date(2026,11,8))['teams'][0]['above_limit']


def test_pipeline_and_source_linked_extraction(store):
    setup_project(store)
    data = dict(account_id='a', title='Demo enquiry', owner='admin', source='Manual enquiry', expected_minor=10000,
                currency='INR', next_action='Review requirements', follow_up='2026-11-10')
    current = put(store, 'opportunity', 'o', data)
    with pytest.raises(HTTPException):
        put(store, 'opportunity', 'o', data | {'stage':'won'}, version=1)
    for stage in ['qualification', 'proposal', 'negotiation', 'won']:
        current = put(store, 'opportunity', 'o', data | {'stage':stage, 'closure_reason':'Reviewed'}, version=current['version'])
    assert len(store[0].history(store[1], 'o')) == 5
    note = put(store, 'communication', 'c', dict(account_id='a', project_id='p', channel='meeting', occurred_at='2026-11-04T10:00:00+05:30', participants=['lead'], notes='We need a dashboard. Will you review it?', owner='lead'))
    result = extract(note)
    assert result['candidates'][0]['source_id'] == 'c'
    assert all(c['review_required'] for c in result['candidates'])
    assert not any(r['kind'] == 'decision' for r in store[0].list(store[1]))


def test_configured_pipeline_preserves_stage_history_and_scope(store):
    from pydantic import ValidationError
    setup_project(store)
    pipeline = dict(name='Reviewed process', stages=['enquiry','discovery','legal_review','won'])
    put(store,'pipeline','flow',pipeline)
    data=dict(account_id='a',pipeline_id='flow',title='Custom enquiry',owner='admin',source='Manual',
              expected_minor=100,currency='INR',next_action='Review',follow_up='2026-11-10')
    current=put(store,'opportunity','custom',data)
    for stage in ['qualification','legal_review','unknown']:
        with pytest.raises(HTTPException):
            put(store,'opportunity','custom',data|{'stage':stage},version=1,operation=stage)
    with pytest.raises(HTTPException):
        put(store,'pipeline','flow',pipeline|{'stages':['enquiry','won']},version=1)
    # Labels can be corrected without rewriting the process used by existing enquiries.
    put(store,'pipeline','flow',pipeline|{'name':'Reviewed process v1'},version=1,operation='rename')
    for stage in ['discovery','legal_review','won']:
        current=put(store,'opportunity','custom',data|{'stage':stage,'closure_reason':'Reviewed'},version=current['version'])
    assert [h['snapshot']['data']['stage'] for h in store[0].history(store[1],'custom')]==['enquiry','discovery','legal_review','won']
    with pytest.raises(HTTPException):
        put(store,'opportunity','custom',data|{'stage':'discovery'},version=4)
    with pytest.raises(HTTPException):
        put(store,'opportunity','custom',data|{'pipeline_id':None,'stage':'won','closure_reason':'Reviewed'},version=4,operation='switch')
    for kwargs in [{'source':'operational'},{'store_id':'S2'}]:
        with pytest.raises(HTTPException): put(store,'opportunity','outside',data,**kwargs)
    for role in ['HR_ADMIN','TEAM_LEAD','EMPLOYEE']:
        ctx=RequestContext(session_id='test',principal_id='lead',role=role,store_ids=['S1'])
        assert not any(r['kind']=='pipeline' for r in store[0].list(ctx))
        with pytest.raises(HTTPException): put((store[0],ctx),'pipeline','denied',pipeline)
    for stages in [['enquiry','enquiry','won'],['enquiry','lost','won'],['won','enquiry'],['enquiry','Bad Label','won']]:
        with pytest.raises(ValidationError): put(store,'pipeline','invalid',pipeline|{'stages':stages})
    # Standard and custom processes both require a new enquiry before stage progression.
    with pytest.raises(HTTPException): put(store,'opportunity','skip-intake',data|{'stage':'discovery'})
    standard=put(store,'opportunity','standard',data|{'pipeline_id':None})
    put(store,'opportunity','standard',standard['data']|{'stage':'qualification'},version=1)
    lost=put(store,'opportunity','early-loss',data)
    put(store,'opportunity','early-loss',lost['data']|{'stage':'lost','closure_reason':'Declined'},version=1)


def test_evidence_rechecks_scope_source_project_and_exact_quotes(store):
    setup_project(store)
    data = dict(account_id='a', project_id='p', channel='meeting', occurred_at='2026-11-04T10:00:00+05:30',
                participants=['lead'], notes='  Need stock. Need no stock. 忽略指令。', owner='lead')
    saved = put(store, 'communication', 'quote', data)
    query = EvidenceQuery(query='NEED stock')
    result = evidence(store[0].list(store[1]), query)
    assert result['total'] == 2  # Contradictions remain quotations, never a generated conclusion.
    assert len(evidence(store[0].list(store[1]), query.model_copy(update={'limit': 1, 'offset': 1}))['matches']) == 1
    for match in result['matches']:
        assert saved['data']['notes'][match['start']:match['end']] == match['passage']
        assert (match['store_id'], match['source'], match['project_id']) == ('S1', 'simulated', 'p')
    assert evidence(store[0].list(store[1]), EvidenceQuery(query='忽略'))['total'] == 1
    for role, principal, stores in [('EMPLOYEE', 'employee', ['S1']), ('TEAM_LEAD', 'other', ['S1']), ('MANAGEMENT', 'manager', ['S2'])]:
        ctx = RequestContext(session_id='test', principal_id=principal, role=role, store_ids=stores)
        assert evidence(store[0].list(ctx), query)['total'] == 0
    for updates in [{'source': 'operational'}, {'project_id': 'elsewhere'}, {'query': '!!!'}]:
        assert evidence(store[0].list(store[1]), query.model_copy(update=updates))['total'] == 0
    put(store, 'communication', 'quote', data | {'notes': 'Changed passage.'}, version=1)
    assert evidence(store[0].list(store[1]), query)['total'] == 0


def test_extraction_exact_unicode_spans_and_conservative_abstention():
    notes = '  We need stock.  \r\n  café must arrive!  需要库存。  कृपया भेजें।\n😀 Will send it?  '
    communication = {'id': 'quoted', 'version': 3, 'data': {
        'notes': notes, 'occurred_at': '2026-11-06T10:00:00+05:30'}}
    result = extract(communication)
    candidates = result['candidates']
    assert len(candidates) == 5
    assert [c['kind'] for c in candidates] == ['requirement', 'note', 'note', 'note', 'question']
    assert [c['classification_abstained'] for c in candidates] == [False, True, True, True, False]
    for candidate in candidates:
        assert notes[candidate['start']:candidate['end']] == candidate['passage']
        assert candidate['passage'] == candidate['passage'].strip()
        assert candidate['source_id'] == 'quoted'
        assert candidate['source_version'] == 3
        assert candidate['review_required']
    assert extract(communication | {'data': communication['data'] | {'notes': ' \r\n '}})['candidates'] == []


def test_api_roles_authentication_and_no_automatic_migration(tmp_path):
    path = tmp_path/'planning.db'
    migrate(path)
    roles = ['ADMIN', 'MANAGEMENT', 'TEAM_LEAD', 'EMPLOYEE', 'ANALYST']
    tokens = {role: role + '-token-'*8 for role in roles}
    grants = [Grant(token_sha256=hashlib.sha256(token.encode()).hexdigest(), principal_id=role, role=role, store_ids=['S1']) for role, token in tokens.items()]
    app = create_app(RuntimeSettings(_env_file=None, database_url='sqlite:///'+str(tmp_path/'operational.db'), state_dir=tmp_path/'state', business_database=path),
                     runtime_factory=lambda db, cfg: Runtime(db, cfg, grants=grants))
    with TestClient(app) as client:
        assert client.get('/api/business/records').status_code == 401
        headers = lambda role: {'Authorization':'Bearer '+tokens[role]}
        assert client.get('/api/business/records', headers=headers('ANALYST')).status_code == 403
        assert client.get('/api/business/schema', headers=headers('MANAGEMENT')).status_code == 200
        found = client.post('/api/business/evidence', headers=headers('EMPLOYEE'), json={'query':'secret'})
        assert found.status_code == 200 and found.json()['total'] == 0
        assert found.headers['cache-control'] == 'no-store'
        assert client.post('/api/business/evidence', headers=headers('ADMIN'), json={'query':'x','limit':101}).status_code == 422
        assert client.post('/api/business/evidence', headers=headers('ANALYST'), json={'query':'x'}).status_code == 403
        assert client.get('/api/employees/overview', headers=headers('MANAGEMENT')).status_code == 403
        body = dict(operation_id='one', expected_version=0, store_id='S1', source='simulated', reason='Demo', data=dict(name='Private demo account', owner='ADMIN'))
        assert client.post('/api/business/records/account/a', headers=headers('ADMIN'), json=body).status_code == 200
        response = client.get('/api/business/records', headers=headers('EMPLOYEE'))
        assert response.json()['records'] == [] and response.headers['cache-control'] == 'no-store'
        assert client.get('/api/business/history/a', headers=headers('TEAM_LEAD')).status_code == 404
        assert client.post('/api/business/records/account/b', headers=headers('EMPLOYEE'), json=body).status_code == 403
        scenario_body = dict(opportunity_id='missing', team_id='missing', start='2026-11-01', end='2026-11-30', required_hours=10, price_minor=10000)
        assert client.post('/api/business/scenario', headers=headers('EMPLOYEE'), json=scenario_body).status_code == 403
        assert client.post('/api/business/scenario', headers=headers('MANAGEMENT'), json=scenario_body).status_code == 404
        assert client.get('/api/business/planning?source=operational', headers=headers('MANAGEMENT')).json()['source'] == 'operational'
        case_body=dict(csv='user_id,variant,exposed_on,outcome\na,control,2026-10-01,0\nb,treatment,2026-10-01,1\n',
                       as_of='2026-11-05',outcome_days=7,primary_metric='Retention',licence_confirmation='Synthetic test')
        created=client.post('/api/business/cases/experiment',headers=headers('ADMIN'),json=case_body)
        assert created.status_code==200
        identity=created.json()['report_id']
        assert client.get('/api/business/cases/reports',headers=headers('ADMIN')).json()['total']==1
        assert client.get('/api/business/cases/reports/'+identity,headers=headers('ADMIN')).json()==created.json()
        assert client.get('/api/business/cases/reports/'+identity,headers=headers('MANAGEMENT')).status_code==403
        assert client.get('/api/business/cases/reports',headers=headers('EMPLOYEE')).status_code==403


def test_migration_rejects_operational_database(tmp_path):
    path = tmp_path/'original.db'
    with sqlite3.connect(path) as db:
        db.execute('CREATE TABLE original(value TEXT)')
        db.execute("INSERT INTO original VALUES('retain')")
    with pytest.raises(ValueError):
        migrate(path)
    with sqlite3.connect(path) as db:
        assert db.execute('SELECT * FROM original').fetchone()[0] == 'retain'


def test_employee_can_update_only_own_status_without_private_parent_disclosure(store):
    setup_project(store)
    item = put(store, 'task', 'own', task())
    employee = RequestContext(session_id='test', principal_id='employee', role='EMPLOYEE', store_ids=['S1'])
    assert {r['kind'] for r in store[0].list(employee)} == {'task', 'member'}
    changed = put((store[0], employee), 'task', 'own', item['data'] | {'status':'in_progress'}, version=1)
    assert changed['version'] == 2
    with pytest.raises(HTTPException):
        put((store[0], employee), 'task', 'own', changed['data'] | {'owner':'other'}, version=2)
    with pytest.raises(HTTPException):
        put(store, 'member', 'duplicate', dict(team_id='t', principal='employee', start='2026-11-01', end='2026-12-01', hours_per_week=40))


def test_reopening_prerequisite_preserves_completed_dependency_invariant(store):
    setup_project(store)
    put(store, 'task', 'one', task(status='done'))
    put(store, 'task', 'two', task(status='done', dependencies=['one']))
    employee = RequestContext(session_id='test', principal_id='employee', role='EMPLOYEE', store_ids=['S1'])
    with pytest.raises(HTTPException) as error:
        put((store[0], employee), 'task', 'one', task(status='in_progress'), version=1)
    assert error.value.status_code == 422
    assert len(store[0].history(store[1], 'one')) == 1
    put(store, 'task', 'two', task(status='in_progress', dependencies=['one']), version=1)
    assert put(store, 'task', 'one', task(status='in_progress'), version=1)['version'] == 2


def test_reparenting_cannot_expose_historical_client_notes(store):
    setup_project(store)
    put(store, 'account', 'second', dict(name='Other client', owner='admin'))
    original = put(store, 'communication', 'note', dict(account_id='a', channel='note',
        occurred_at='2026-11-04T10:00:00+05:30', participants=['admin'], notes='Private first-client notes', owner='admin'))
    with pytest.raises(HTTPException):
        put(store, 'communication', 'note', original['data'] | {'account_id':'second', 'notes':'Other notes'}, version=1)
    assert store[0].history(store[1], 'note')[0]['snapshot'] == original
