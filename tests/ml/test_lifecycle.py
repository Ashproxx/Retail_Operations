from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
import json
import sqlite3
import subprocess
import sys
import uuid
import pytest
from fastapi import HTTPException
from app.api.schemas import RequestContext
from app.ml import lifecycle as releases
from app.ml.operational_forecast import forecast
from app.live_demo.replenishment import plan
from app.live_demo.store import connect
from app.security.policy import AccessDenied
from tests.live_demo.test_replenishment import history, policy
from tests.live_demo.test_live_demo import demo, client, event_rows

ADMIN=RequestContext(session_id='fixture',principal_id='reviewer',role='ADMIN')


@pytest.fixture
def registry(history):
    path,now=history
    releases.migrate(path)
    def change(command,row=None,**extra):
        args={'command':command,'operation_id':uuid.uuid4().hex,'reason':'Declared synthetic release acceptance',**extra}
        if row: args.update(candidate_id=row['id'],expected_revision=row['revision'])
        else: args['policy']=policy().model_dump()
        return releases.mutate(path,ADMIN,releases.Mutation(**args),now)
    return path,now,change


def approved(change):
    a=change('capture')['candidate'];b=change('evaluate',a)['candidate']
    assert b['evaluation']['passed']
    return change('approve',b)['candidate']


def test_activation_rollback_fixed_family_and_ledger_preservation(registry):
    path,now,change=registry;before=event_rows(path)
    a=approved(change)
    assert plan(path,policy(),now)['forecast']['release']['status']=='fallback'
    activated=change('activate',a,deployment_revision=0)
    current=plan(path,policy(),now)['forecast']
    assert current['release']['candidate_id']==a['id']
    assert current['selection_policy']=='approved_fixed_family'
    assert current['model']==a['artifact']['forecast']['model']
    assert 'Not measured' in current['data_drift']['performance_degradation']
    # Another SKU/horizon never inherits this scope's release.
    other=plan(path,policy().model_copy(update={'review_days':6}),now)
    assert other['forecast']['release']['status']=='fallback'
    b=approved(change);change('activate',b,deployment_revision=1)
    retired=releases.history(path,ADMIN,a['id'])[-1]
    assert retired['status']=='retired' and retired['command']=='superseded'
    restored=change('rollback',retired,deployment_revision=2)
    assert restored['deployment']['active_id']==a['id'] and restored['deployment']['revision']==3
    assert releases.history(path,ADMIN,a['id'])[0]['artifact']==a['artifact']
    assert releases.history(path,ADMIN,b['id'])[-1]['status']=='retired'
    change('fallback',restored['candidate'],deployment_revision=3)
    assert plan(path,policy(),now)['forecast']['release']['candidate_id'] is None
    assert event_rows(path)==before


def test_review_conflicts_atomic_receipts_and_one_active_release(registry):
    path,now,change=registry;a=approved(change);b=approved(change)
    bodies=[releases.Mutation(command='activate',candidate_id=r['id'],expected_revision=r['revision'],deployment_revision=0,operation_id='activate-'+r['id'],reason='Concurrent fixture') for r in [a,b]]
    def attempt(body):
        try:return releases.mutate(path,ADMIN,body,now)
        except HTTPException as err:return err.status_code
    with ThreadPoolExecutor(2) as pool:results=list(pool.map(attempt,bodies))
    assert results.count(409)==1
    winner=next(i for i,r in enumerate(results) if isinstance(r,dict))
    assert attempt(bodies[winner])==results[winner]
    assert attempt(bodies[winner].model_copy(update={'reason':'Different input'}))==409
    with connect(path) as db:
        assert db.execute("SELECT COUNT(*) FROM ml_candidates WHERE status='active'").fetchone()[0]==1
        assert db.execute('SELECT COUNT(*) FROM ml_release_receipts').fetchone()[0]==7
        assert not db.execute('PRAGMA foreign_key_check').fetchall()


def test_missing_evidence_code_change_corruption_and_read_scope(registry,monkeypatch):
    path,now,change=registry
    body=releases.Mutation(command='capture',operation_id='short',reason='Short history fixture',policy=policy().model_copy(update={'review_days':30,'lead_days':30}).model_dump())
    a=releases.mutate(path,ADMIN,body,now)['candidate'];e=change('evaluate',a)['candidate']
    assert not e['evaluation']['passed']
    with pytest.raises(HTTPException) as missing:change('approve',e)
    assert missing.value.status_code==422
    active=change('activate',approved(change),deployment_revision=0)['candidate']
    outsider=ADMIN.model_copy(update={'role':'STORE_MANAGER','store_ids':['outside']})
    assert releases.listing(path,outsider)['rows']==[]
    with pytest.raises(AccessDenied):releases.history(path,outsider,active['id'])
    with pytest.raises(AccessDenied):releases.mutate(path,outsider,body,now)
    analyst=ADMIN.model_copy(update={'role':'ANALYST','store_ids':['DEMO1']})
    assert releases.listing(path,analyst)['total']==2
    with pytest.raises(AccessDenied):releases.mutate(path,analyst,body,now)
    with monkeypatch.context() as m:
        m.setattr(releases,'code_identity',lambda:'0'*64)
        assert plan(path,policy(),now)['forecast']['release']['status']=='fallback'
    with connect(path,write=True) as db:
        corrupted=json.loads(db.execute('SELECT payload FROM ml_candidates WHERE id=?',(active['id'],)).fetchone()[0])
        corrupted['artifact']['forecast']['model']='untrusted-code'
        db.execute('UPDATE ml_candidates SET payload=? WHERE id=?',(json.dumps(corrupted),active['id']))
    fallback=plan(path,policy(),now)['forecast']['release']
    assert fallback['status']=='fallback' and fallback['rejected_candidate_id']==active['id']
    assert releases.history(path,ADMIN,active['id'])[-1]['artifact']==active['artifact']


def test_pagination_backup_fresh_process_and_immutable_history(registry,tmp_path):
    path,now,change=registry
    a=change('activate',approved(change),deployment_revision=0)['candidate']
    b=change('capture')['candidate']
    assert releases.listing(path,ADMIN,limit=1)['rows'][0]['id']==b['id']
    assert releases.listing(path,ADMIN,offset=1,limit=1)['rows'][0]['id']==a['id']
    recovered=tmp_path/'release-recovery.db'
    with connect(path) as db,sqlite3.connect(recovered) as target:db.backup(target)
    script='''import json,sys
from app.ml.lifecycle import migrate,resolve
from app.live_demo.store import connect
p=sys.argv[1];migrate(p)
with connect(p) as db:
 assert db.execute("PRAGMA integrity_check").fetchone()[0]=="ok"
 assert not db.execute("PRAGMA foreign_key_check").fetchall()
 print(json.dumps(resolve(db,"DEMO1","DEMO-SKU",7)))'''
    result=subprocess.run([sys.executable,'-c',script,str(recovered)],check=True,capture_output=True,text=True,timeout=30)
    assert json.loads(result.stdout)['candidate_id']==a['id']
    with connect(recovered,write=True) as db:
        with pytest.raises(sqlite3.IntegrityError):db.execute('DELETE FROM ml_release_history')
    releases.migrate(path)
    assert releases.listing(path,ADMIN)['total']==2


def test_api_permissions_validation_and_no_implicit_migration(client,demo):
    http,headers=client
    assert http.get('/api/demo/models',headers=headers('ADMIN')).json()['configured'] is False
    assert http.get('/api/demo/models').status_code==401
    assert http.get('/api/demo/models',headers=headers('HR_ADMIN')).status_code==403
    body={'command':'capture','operation_id':'x','reason':'Fixture','policy':policy().model_dump()}
    assert http.post('/api/demo/models',json=body,headers=headers('ADMIN')).status_code==503
    releases.migrate(demo)
    assert http.post('/api/demo/models',json=body,headers=headers('STORE_MANAGER')).status_code==403
    assert http.post('/api/demo/models',json=body|{'policy':{'bad':True}},headers=headers('ADMIN')).status_code==422
    assert http.post('/api/demo/models',json=body|{'reason':' '},headers=headers('ADMIN')).status_code==422
    assert http.get('/api/demo/models?offset=-1',headers=headers('ADMIN')).status_code==422
    assert http.get('/api/demo/models?limit=101',headers=headers('ADMIN')).status_code==422


def test_fixed_family_ignores_later_selection_and_short_fallback():
    days=[date(2026,1,1)+timedelta(days=i) for i in range(80)];values=[i%7 for i in range(80)]
    first=forecast(days,values,7,model_name='naive')
    second=forecast(days,values[:-7]+[900]*7,7,model_name='naive')
    assert first['model']==second['model']=='naive'
    assert first['validation']['holdout']['predictions']==second['validation']['holdout']['predictions']
    assert first['validation']['calibration']==second['validation']['calibration']
    short=forecast(days[:14],values[:14],7,model_name='sba')
    assert short['model']=='sba' and short['validation']['holdout'] is None
    with pytest.raises(ValueError):forecast(days,values,7,model_name='unknown')


def test_http_release_to_replenishment_and_rejection(history,tmp_path,monkeypatch):
    import hashlib
    from fastapi.testclient import TestClient
    from app.main import create_app
    from app.integration.config import RuntimeSettings
    from app.integration.runtime import Runtime
    from app.security.policy import Grant
    from app.live_demo.routes import install
    path,now=history;releases.migrate(path)
    token='local-fixture-token-'+'a'*32
    grant=Grant(token_sha256=hashlib.sha256(token.encode()).hexdigest(),principal_id='fixture-admin',role='ADMIN')
    api=create_app(RuntimeSettings(_env_file=None,email_login=False,database_url='sqlite:///'+str(path),state_dir=tmp_path/'http'),runtime_factory=lambda db,c:Runtime(db,c,grants=[grant]))
    install(api,path);monkeypatch.setattr('app.live_demo.routes.now_utc',lambda:now)
    headers={'Authorization':'Bearer '+token}
    with TestClient(api) as http:
        def post(command,previous=None,**extra):
            body={'command':command,'operation_id':uuid.uuid4().hex,'reason':'Declared HTTP release fixture',**extra}
            if previous:body.update(candidate_id=previous['candidate']['id'],expected_revision=previous['candidate']['revision'],deployment_revision=previous['deployment']['revision'])
            else:body['policy']=policy().model_dump()
            r=http.post('/api/demo/models',json=body,headers=headers);assert r.status_code==200,r.text
            return r.json()
        a=post('capture');e=post('evaluate',a);approved=post('approve',e)
        before=http.post('/api/demo/replenishment',json=policy().model_dump(),headers=headers).json()
        assert before['forecast']['release']['status']=='fallback'
        active=post('activate',approved)
        current=http.post('/api/demo/replenishment',json=policy().model_dump(),headers=headers).json()
        assert current['forecast']['release']['candidate_id']==active['candidate']['id']
        second=post('evaluate',post('capture'));rejected=post('reject',second)
        assert rejected['candidate']['status']=='rejected'
        assert http.post('/api/demo/models',json={'command':'activate','candidate_id':rejected['candidate']['id'],'expected_revision':3,'deployment_revision':1,'reason':'Invalid fixture','operation_id':'bad'},headers=headers).status_code==409
        assert http.get('/api/demo/models/'+active['candidate']['id']+'/history',headers=headers).json()['rows'][-1]['status']=='active'
        assert current['forecast']['release']['status']=='active'


def test_failed_switch_rolls_back_retirement_pointer_history_and_receipt(registry,monkeypatch):
    path,now,change=registry
    a=change('activate',approved(change),deployment_revision=0)['candidate']
    b=approved(change)
    before=releases.listing(path,ADMIN)
    original=releases.save_row
    def fail_on_new(db,row,*args):
        if row['id']==b['id']:raise RuntimeError('Injected save failure after prior retirement')
        return original(db,row,*args)
    with monkeypatch.context() as m:
        m.setattr(releases,'save_row',fail_on_new)
        with pytest.raises(RuntimeError):change('activate',b,deployment_revision=1)
    assert releases.listing(path,ADMIN)==before
    assert releases.history(path,ADMIN,a['id'])[-1]['status']=='active'
    assert change('activate',b,deployment_revision=1)['deployment']['active_id']==b['id']
