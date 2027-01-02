from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from datetime import datetime, timezone, timedelta
import json
import sqlite3
import subprocess
import sys
import uuid
import pytest
from fastapi import HTTPException
from app.ml import shopper_history as h, shopper_models as m
from app.ml.customer_predict import preview
from app.security.policy import AccessDenied
from tests.ml.test_shopper_history import ADMIN, MANAGER
from tests.ml.test_customer_evaluation import example
from tests.live_demo.test_live_demo import demo, client, event_rows

NOW=datetime(2026,11,28,8,tzinfo=timezone.utc)
DEFINITION=dict(feature_days=61,inactivity_days=30,horizon_days=30)
PROTOCOL=DEFINITION | dict(training_cutoff='2026-06-01',validation_cutoff='2026-08-01',test_cutoff='2026-10-01')


def data():
    result=example('2026-11-20').history.model_dump(mode='json');result['events']=[]
    for c in result['customers']:c['known_on']='2026-01-01'
    for day in ['2026-06-01','2026-08-01','2026-10-01','2026-11-20']:
        for e in example(day).history.model_dump(mode='json')['events']:
            if e['occurred_on']>'2026-11-20':continue
            # Keep the November batch's purchases outside the October test label window.
            if e['occurred_on']=='2026-10-31':e.update(occurred_on='2026-11-01', known_on='2026-11-01')
            e['event_id']=day+'-'+e['event_id'];e['order_id']=day+'-'+e['order_id'];result['events'].append(e)
    return result


def ingest(path, body=None, revision=0, at=NOW, complete=True):
    body=body or data()
    return h.ingest(path,ADMIN,h.Import(history=body,expected_revision=revision,operation_id=uuid.uuid4().hex,reason='Declared synthetic ML fixture',
                                      complete_from='2026-01-01' if complete else None,complete_through=body['cutoff'] if complete else None),at)


def change(path, command, row=None, **extra):
    body=dict(command=command,operation_id=uuid.uuid4().hex,reason='Synthetic model acceptance',**extra)
    if row:body.update(id=row['id'],expected_revision=row['revision'])
    return m.release(path,ADMIN,m.Release(**body),NOW+timedelta(days=80))


def evaluate(path, saved, protocol=PROTOCOL):
    captured=change(path,'capture',scope_id=saved['scope_id'],expected_scope_revision=saved['revision'],protocol=protocol)['model']
    evaluated=change(path,'evaluate',captured)['model']
    return change(path,'approve',evaluated)['model']


def batch(path,saved,ctx=ADMIN):
    return m.predict(path,ctx,m.Batch(snapshot_id=saved['snapshot_id'],definition=DEFINITION,operation_id=uuid.uuid4().hex,reason='Synthetic saved inference'),NOW)


@pytest.fixture
def registry(demo):
    h.migrate(demo);m.migrate(demo);return ingest(demo)


def test_complete_release_to_durable_inference_and_review(demo,registry):
    before=event_rows(demo)
    fallback=batch(demo,registry)
    fallback_rows=m.read(demo,ADMIN,'batch',fallback['batch_id'])
    assert fallback_rows['method']=='inactivity_rule_fallback'
    assert all(row['inactivity_probability'] is None for row in fallback_rows['rows'])
    model=evaluate(demo,registry)
    active=change(demo,'activate',model,deployment_revision=0)
    predicted=batch(demo,registry,MANAGER)
    saved=m.read(demo,MANAGER,'batch',predicted['batch_id'])
    assert saved['method']=='approved_local_logistic' and saved['model_id']==model['id']
    assert saved['data_shift']['eligible_rows']==12
    with h.connect(demo) as db:
        snapshot,inputs=h.snapshot_input(db,ADMIN,registry['snapshot_id'])
    expected=preview(model['artifact']['evaluation'],inputs)
    assert [p['inactivity_probability'] for p in saved['rows']]==pytest.approx([p['inactivity_probability'] for p in expected['predictions']])
    assert saved['input_sha256']==snapshot['report']['payload']['observed_sha256']
    flagged=next(p for p in saved['rows'] if p['flagged_for_review'])
    review=h.review(demo,MANAGER,h.Review(command='propose',snapshot_id=registry['snapshot_id'],customer_id=flagged['customer_id'],prediction_batch_id=predicted['batch_id'],operation_id='from-prediction',reason='Review supplied evidence'),NOW)
    assert review['status']=='proposed' and review['prediction']['model_id']==model['id']
    assert 'probability' in str(review['prediction']['row'])
    assert event_rows(demo)==before
    assert m.listing(demo,MANAGER)['rows'][0]['deployment']==active['deployment']


def test_test_label_reuse_is_blocked_and_missing_coverage_cannot_approve(demo,registry):
    first=evaluate(demo,registry)
    repeat=change(demo,'capture',scope_id=registry['scope_id'],expected_scope_revision=1,protocol=PROTOCOL)['model']
    with pytest.raises(HTTPException):change(demo,'evaluate',repeat)
    assert m.read(demo,ADMIN,'model-history',repeat['id'])['total']==1
    other=data();other['store_id']='S2';missing=ingest(demo,other,complete=False)
    candidate=change(demo,'capture',scope_id=missing['scope_id'],expected_scope_revision=1,protocol=PROTOCOL)['model']
    evaluated=change(demo,'evaluate',candidate)['model']
    assert evaluated['artifact']['evaluation']['status']=='insufficient_data' and not evaluated['gate']['passed']
    with pytest.raises(HTTPException):change(demo,'approve',evaluated)
    assert first['artifact']['evaluation']['training']['seed']==42


@pytest.mark.parametrize('single_class',[True,False])
def test_later_holdout_must_beat_training_base_rate(demo,registry,single_class):
    evaluate(demo,registry)
    newer=data() | {'cutoff':'2026-12-21'}
    if not single_class:
        # Reverse the later outcomes only. The old training and threshold windows are fixed.
        for i in range(0,12,2):
            newer['events'].append(dict(event_id='inverse-'+str(i), order_id='inverse-'+str(i),
                customer_id='synthetic-'+str(i), amount_minor=100,kind='sale',
                occurred_on='2026-12-05',known_on='2026-12-05'))
    saved=ingest(demo,newer,1,NOW+timedelta(days=40))
    captured=change(demo,'capture',scope_id=saved['scope_id'],expected_scope_revision=saved['revision'],
                    protocol=PROTOCOL | {'test_cutoff':'2026-11-20'})['model']
    model=change(demo,'evaluate',captured)['model']
    scores=model['artifact']['evaluation']['test']
    assert scores['logistic']['brier'] > scores['base_rate']['brier'] == .25
    assert model['gate']['checks']['finite_brier']
    assert model['gate']['checks']['both_test_classes'] == (not single_class)
    assert not model['gate']['checks']['beats_training_base_rate']
    with pytest.raises(HTTPException) as error:
        change(demo,'approve',model)
    assert error.value.status_code == 422


def test_atomic_switch_rollback_idempotence_and_fallback(demo,registry,monkeypatch):
    first=evaluate(demo,registry)
    activate=m.Release(command='activate',id=first['id'],expected_revision=3,deployment_revision=0,reason='Fixture activation',operation_id='concurrent-activate')
    with ThreadPoolExecutor(2) as pool:
        switched=list(pool.map(lambda _:m.release(demo,ADMIN,activate,NOW),range(2)))
    assert switched[0]==switched[1]
    newer=data() | {'cutoff':'2026-12-21'}
    # Include both outcomes in the later unopened holdout used for the second release.
    for i in range(1,12,2):
        newer['events'].append(dict(event_id='later-'+str(i),order_id='later-'+str(i),customer_id='synthetic-'+str(i),amount_minor=100,kind='sale',occurred_on='2026-12-05',known_on='2026-12-05'))
    imported=ingest(demo,newer,1,NOW+timedelta(days=40))
    second=evaluate(demo,imported,PROTOCOL | {'test_cutoff':'2026-11-20'})
    old_receipt=h.save_receipt
    monkeypatch.setattr(h,'save_receipt',lambda *args:(_ for _ in ()).throw(RuntimeError('Injected before commit')))
    with pytest.raises(RuntimeError):change(demo,'activate',second,deployment_revision=1)
    monkeypatch.setattr(h,'save_receipt',old_receipt)
    assert m.listing(demo,ADMIN)['rows'][0]['deployment']['active_id']==first['id']
    change(demo,'activate',second,deployment_revision=1)
    retired=m.read(demo,ADMIN,'model-history',first['id'])['rows'][-1]
    restored=change(demo,'rollback',retired,deployment_revision=2)
    assert restored['deployment']['active_id']==first['id']
    fallback=change(demo,'fallback',restored['model'],deployment_revision=3)
    assert fallback['deployment']['active_id'] is None
    assert batch(demo,registry)['method']=='inactivity_rule_fallback'


def test_late_evidence_never_rewrites_predictions_and_proxy_observations(demo,registry):
    model=evaluate(demo,registry);change(demo,'activate',model,deployment_revision=0)
    prediction=batch(demo,registry);identity=prediction['batch_id'];original=m.read(demo,ADMIN,'batch',identity)
    def observe(revision,at):return m.observe(demo,ADMIN,m.Observe(batch_id=identity,expected_revision=revision,operation_id=uuid.uuid4().hex,reason='Later synthetic evidence'),at)
    assert observe(0,NOW)['status']=='pending'
    later=NOW+timedelta(days=30)
    assert observe(1,later)['status']=='pending'
    newer=data() | {'cutoff':'2026-12-21'}
    for i in range(1,12,2):
        newer['events'].append(dict(event_id='follow-'+str(i),order_id='follow-'+str(i),customer_id='synthetic-'+str(i),amount_minor=100,kind='sale',occurred_on='2026-12-05',known_on='2026-12-22'))
    # Declared backdated availability is still a later import: the old snapshot must not gain it.
    newer['events'].append(dict(event_id='late-past',order_id='late-past',customer_id='synthetic-0',amount_minor=500,kind='sale',occurred_on='2026-11-19',known_on='2026-11-19'))
    ingest(demo,newer,1,later)
    assert m.read(demo,ADMIN,'batch',identity)==original
    assert m.read(demo,ADMIN,'batch',batch(demo,registry)['batch_id'])['rows']==original['rows']
    assert observe(2,later)['status']=='observed_proxy_labels'
    observation=m.read(demo,ADMIN,'observation',identity)
    assert observation['metrics']['n']==12 and observation['metrics']['pr_auc_average_precision'] is not None
    assert observation['metrics']['base_rate_brier']==.25
    assert observation['metrics']['review_rollback']==(observation['metrics']['brier']>=.25)
    assert sum(r['inactive_at_horizon'] for r in observation['rows'])==6
    earlier=m.read(demo,ADMIN,'observation-history',identity,2,1)
    assert earlier['total']==3 and earlier['rows'][0]['observed_labels']==0
    assert earlier['rows'][0]['inactive_count'] is None
    with h.connect(demo) as db:
        assert json.loads(db.execute('SELECT payload FROM shopper_batch_observations WHERE revision=1').fetchone()[0])['rows'][0]['inactive_at_horizon'] is None
        for table in ['shopper_batches','shopper_model_history','shopper_opened_tests','shopper_batch_observations']:
            with pytest.raises(sqlite3.IntegrityError):db.execute('DELETE FROM '+table)


def test_compatibility_scope_and_paginated_private_batches(demo,registry,monkeypatch):
    model=evaluate(demo,registry);change(demo,'activate',model,deployment_revision=0)
    one=batch(demo,registry);two=batch(demo,registry)
    assert m.listing(demo,ADMIN,'batches',0,1)['rows'][0]['id']==two['batch_id']
    assert m.listing(demo,ADMIN,'batches',1,1)['rows'][0]['id']==one['batch_id']
    assert len(m.read(demo,MANAGER,'batch',one['batch_id'],0,5)['rows'])==5
    outside=MANAGER.model_copy(update={'store_ids':['S2']})
    assert m.listing(demo,outside)['total']==0
    with pytest.raises(AccessDenied):m.read(demo,outside,'batch',one['batch_id'])
    with pytest.raises(AccessDenied):m.release(demo,MANAGER,m.Release(command='fallback',id=model['id'],reason='No permission',operation_id='denied'),NOW)
    monkeypatch.setattr(m,'identity',lambda:'incompatible')
    assert batch(demo,registry)['method']=='inactivity_rule_fallback'
    with pytest.raises(HTTPException):change(demo,'capture',scope_id=registry['scope_id'],expected_scope_revision=1,protocol=PROTOCOL)


def test_http_real_routes_and_restored_model_batch(demo,registry,client,tmp_path,monkeypatch):
    c,headers=client;monkeypatch.setattr('app.enterprise.shopper_routes.now_utc',lambda:NOW)
    base='/api/retail/shoppers/ml'
    assert c.get(base+'/list/models').status_code==401
    assert c.post(base+'/release',headers=headers('ANALYST'),content='not-json').status_code==403
    body=dict(command='capture',scope_id=registry['scope_id'],expected_scope_revision=1,protocol=PROTOCOL,operation_id='http-capture',reason='Synthetic protocol')
    row=c.post(base+'/release',headers=headers('ADMIN'),json=body)
    assert row.status_code==200,row.text
    row=row.json()['model']
    for command in ['evaluate','approve','activate']:
        response=c.post(base+'/release',headers=headers('ADMIN'),json=dict(command=command,id=row['id'],expected_revision=row['revision'],deployment_revision=0,operation_id='http-'+command,reason='Synthetic review'))
        assert response.status_code==200,response.text
        row=response.json()['model']
    response=c.post(base+'/predict',headers=headers('ADMIN'),json=dict(snapshot_id=registry['snapshot_id'],definition=DEFINITION,operation_id='http-predict',reason='Saved synthetic batch'))
    assert response.status_code==200 and response.headers['cache-control']=='no-store'
    identity=response.json()['batch_id']
    assert c.get(base+'/read/batch/'+identity,headers=headers('STORE_MANAGER')).status_code==403
    monkeypatch.setattr('app.enterprise.briefing.now_utc',lambda:NOW+timedelta(days=1))
    report=c.get('/api/briefing',headers=headers('ADMIN')).json()
    assert report['model_activity']['total']==5
    answer=c.post('/api/briefing/ask',headers=headers('ADMIN'),json=dict(report_id=report['report_id'],question='What prediction batches ran?')).json()
    assert len(answer['evidence'])==5 and 'Rule fallback' in answer['answer']
    assert not c.get('/api/briefing',headers=headers('HR_ADMIN')).json()['model_activity']['rows']
    backup=tmp_path/'model-restore.db'
    with h.connect(demo) as db,sqlite3.connect(backup) as target:db.backup(target)
    code='from app.ml.shopper_models import read; from app.api.schemas import RequestContext; import sys; print(read(sys.argv[1],RequestContext(session_id="x",principal_id="x",role="ADMIN"),"batch",sys.argv[2])["method"])'
    result=subprocess.run([sys.executable,'-c',code,str(backup),identity],capture_output=True,text=True,timeout=30)
    assert result.returncode==0 and result.stdout.strip()=='approved_local_logistic'
