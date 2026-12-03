from datetime import timedelta
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import pytest
from fastapi import HTTPException
from app.api.schemas import RequestContext
from app.security.policy import Grant,AccessDenied
from app.live_demo import actions
from app.live_demo.store import connect, append, new_run
from tests.live_demo.test_live_demo import demo, client, NOW, event_rows


@pytest.fixture
def decisions(demo,monkeypatch):
    actions.migrate(demo)
    with connect(demo,write=True) as db:
        if not db.execute("SELECT 1 FROM demo_events WHERE store_id='DEMO1' AND sku_id='DEMO-SKU' AND kind='opening'").fetchone():
            run=new_run(db,'fixture','fixture',NOW)
            append(db,run_id=run,source='simulated-fixture',identity='opening',store='DEMO1',sku='DEMO-SKU',kind='opening',quantity=3,stock=3,at=NOW-timedelta(days=1),received=NOW)
    policy={'store_id':'DEMO1','sku_id':'DEMO-SKU','lead_days':1,'review_days':1,'safety_units':0}
    # Declared policy fixture, not measured forecast performance.
    evidence={'status':'success','suggested_units':12,'source':'simulated','policy':policy,'cutoff':'2026-01-03','policy_version':'fixture','forecast':{'version':'fixture'},'stock_units':3}
    monkeypatch.setattr(actions,'plan',lambda *a:evidence)
    ctx=RequestContext(session_id='fixture',principal_id='manager',role='STORE_MANAGER',store_ids=['DEMO1'])
    grants=[Grant(token_sha256='0'*64,principal_id='manager',role='STORE_MANAGER',store_ids=['DEMO1'])]
    def save(command,action=None,at=NOW,**extra):
        body={'command':command,'operation_id':command+'-'+str(action['revision'] if action else 0),'reason':'Declared test review','expected_revision':action['revision'] if action else 0,**extra}
        if action: body['id']=action['id']
        if command=='propose': body['policy']=policy
        return actions.mutate(demo,ctx,body,at,grants)
    return ctx,grants,save


def test_persisted_12_10_8_and_no_inventory_write(demo,decisions):
    ctx,grants,save=decisions
    before=event_rows(demo)
    a=save('propose');assert save('propose')==a
    b=save('approve',a,approved_units=10,owner='manager')
    assert event_rows(demo)==before
    c=save('complete',b)
    with connect(demo,write=True) as db:
        run=new_run(db,'fixture','fixture',NOW+timedelta(days=1))
        delivery,_=append(db,run_id=run,source='simulated-fixture',identity='fixture-delivery',store='DEMO1',sku='DEMO-SKU',kind='delivery',quantity=8,stock=8,at=NOW+timedelta(hours=1),received=NOW+timedelta(hours=1))
    linked=save('link_delivery',c,at=NOW+timedelta(days=1),delivery_id=delivery)
    assert linked['outcome']['status']=='pending' and linked['outcome']['received_units'] is None
    final=save('evaluate',linked,at=NOW+timedelta(days=4))
    assert final['status']=='evaluated'
    assert (final['outcome']['proposed_units'],final['outcome']['approved_units'],final['outcome']['received_units'],final['outcome']['remaining_units'])==(12,10,8,2)
    assert actions.history(demo,ctx,a['id'])[0]['evidence']['suggested_units']==12
    assert actions.listing(demo,ctx)['rows'][0]==final
    day=actions.daily(demo,ctx,NOW+timedelta(days=5))
    assert day['rows'][0]['outcome']['remaining_units']==2
    with connect(demo,write=True) as db:
        append(db,run_id=run,source='simulated-fixture',identity='correction',store='DEMO1',sku='DEMO-SKU',kind='adjustment',quantity=-1,stock=-1,original=delivery,reason='Fixture recount',at=NOW+timedelta(days=4),received=NOW+timedelta(days=4))
    revised=save('evaluate',final,at=NOW+timedelta(days=5))
    assert revised['outcome']['received_units']==7 and revised['outcome']['remaining_units']==3
    assert actions.history(demo,ctx,a['id'])[-2]['outcome']['received_units']==8


def test_conflicts_scope_and_pending(demo,decisions):
    ctx,grants,save=decisions
    a=save('propose')
    with pytest.raises(HTTPException):save('approve',a,approved_units=10,owner='outsider')
    def review(kind):
        try:return save(kind,a,approved_units=10,owner='manager')['status']
        except HTTPException as e:return e.status_code
    with ThreadPoolExecutor(2) as pool: results=list(pool.map(review,['approve','reject']))
    assert results.count(409)==1
    outsider=ctx.model_copy(update={'store_ids':['outside']})
    assert actions.listing(demo,outsider)['rows']==[]
    with pytest.raises(AccessDenied): actions.history(demo,outsider,a['id'])
    # Missing delivery never becomes zero received, even after the window.
    row=actions.listing(demo,ctx)['rows'][0]
    if row['status']=='approved':
        c=save('complete',row)
        r=save('evaluate',c,at=NOW+timedelta(days=5))
        assert r['outcome']['status']=='pending' and r['outcome']['received_units'] is None


def test_action_api_auth_and_explicit_migration(client,demo):
    http,headers=client
    assert http.get('/api/demo/actions',headers=headers('ADMIN')).json()['configured'] is False
    assert http.get('/api/demo/actions',headers=headers('HR_ADMIN')).status_code==403
    actions.migrate(demo)
    assert http.get('/api/demo/actions').status_code==401
    assert http.get('/api/demo/actions',headers=headers('HR_ADMIN')).status_code==403
    assert http.get('/api/demo/owners?store=DEMO1',headers=headers('STORE_MANAGER')).status_code==403
    assert http.get('/api/demo/owners?store=DEMO1',headers=headers('ADMIN')).status_code==200


def test_decision_pages_stay_scoped_and_stable_during_new_proposals(demo,decisions,monkeypatch):
    ctx,grants,save=decisions
    empty=actions.listing(demo,ctx)
    before=event_rows(demo)
    saved=[save('propose',operation_id='page-'+str(i)) for i in range(107)]
    admin=ctx.model_copy(update={'role':'ADMIN'})
    policy=saved[0]['evidence']['policy'] | {'store_id':'outside'}
    monkeypatch.setattr(actions,'plan',lambda *a:saved[0]['evidence'] | {'policy':policy})
    hidden=actions.mutate(demo,admin,dict(command='propose',operation_id='hidden',reason='Outside-store fixture',expected_revision=0,policy=policy),NOW)
    assert actions.listing(demo,ctx,snapshot=empty['snapshot'])['total']==0
    first=actions.listing(demo,ctx)
    assert first['total']==107 and len(first['rows'])==25
    assert [r['id'] for r in first['rows']]==[r['id'] for r in reversed(saved[-25:])]
    monkeypatch.setattr(actions,'plan',lambda *a:saved[0]['evidence'])
    new=save('propose',operation_id='after-pagination-start')
    updated=save('reject',saved[0])
    pages=[first]+[actions.listing(demo,ctx,offset=i,limit=25,snapshot=first['snapshot']) for i in range(25,125,25)]
    ids=[r['id'] for page in pages for r in page['rows']]
    assert ids==[r['id'] for r in reversed(saved)] and len(set(ids))==107
    assert all(p['total']==107 for p in pages)
    assert pages[-1]['rows'][-1]['revision']==updated['revision']
    assert hidden['id'] not in ids and new['id'] not in ids
    assert actions.listing(demo,ctx)['total']==108
    assert actions.listing(demo,admin)['total']==109
    assert actions.listing(demo,ctx,offset=200,snapshot=first['snapshot'])['rows']==[]
    assert actions.detail(demo,ctx,saved[0]['id'])['row']==updated
    with pytest.raises(AccessDenied):actions.detail(demo,ctx,hidden['id'])
    assert actions.listing(demo,ctx.model_copy(update={'store_ids':[]}))['total']==0
    assert event_rows(demo)==before


def test_direct_decision_and_paged_history_http(client,demo,decisions):
    from app.security.policy import TokenAuthenticator
    http,headers=client
    ctx,grants,save=decisions
    http.app.state.runtime.auth=TokenAuthenticator([
        g.model_copy(update={'store_ids':['DEMO1']}) if g.role in {'STORE_MANAGER','ANALYST'} else g
        for g in http.app.state.runtime.auth.grants()])
    row=save('propose')
    row=save('approve',row,approved_units=10,owner='manager')
    for i in range(31):row=save('assign',row,owner='manager')
    url='/api/demo/actions/'+row['id']
    response=http.get(url,headers=headers('STORE_MANAGER'))
    assert response.status_code==200 and response.headers['cache-control']=='no-store'
    assert response.json()=={'row':row,'can_review':True}
    assert http.get(url,headers=headers('ANALYST')).json()['can_review'] is False
    assert http.get(url,headers=headers('HR_ADMIN')).status_code==403
    assert http.get(url).status_code==401
    assert http.get('/api/demo/actions/not-present',headers=headers('ADMIN')).status_code==404
    first=http.get(url+'/history?offset=0&limit=25',headers=headers('STORE_MANAGER')).json()
    last=http.get(url+'/history?offset=25&limit=25',headers=headers('STORE_MANAGER')).json()
    assert first['total']==last['total']==33
    assert [r['revision'] for r in first['rows']+last['rows']]==list(range(1,34))
    assert first['rows'][0]['status']=='proposed' and last['rows'][-1]==row
    for query in ['offset=-1','offset=2147483648','limit=0','limit=101','snapshot=-1','snapshot=9007199254740992']:
        assert http.get('/api/demo/actions?'+query,headers=headers('ADMIN')).status_code==422
    assert http.get(url+'/history?limit=101',headers=headers('ADMIN')).status_code==422
    assert http.get(url+'/history?offset=100',headers=headers('ADMIN')).json()['rows']==[]


def test_rejection_missing_delivery_and_rollback_of_wrong_link(demo,decisions):
    ctx,grants,save=decisions
    a=save('propose')
    rejected=save('reject',a)
    assert rejected['status']=='rejected'
    with pytest.raises(HTTPException):save('complete',rejected)
    b=save('propose',operation_id='second')
    approved=save('approve',b,approved_units=0,owner='manager',operation_id='review-second')
    complete=save('complete',approved,operation_id='complete-second')
    with pytest.raises(HTTPException):save('link_delivery',complete,delivery_id='missing',operation_id='bad-link')
    assert actions.history(demo,ctx,b['id'])[-1]['revision']==complete['revision']
    pending=save('evaluate',complete,at=NOW+timedelta(days=5),operation_id='pending-second')
    assert pending['outcome']['status']=='pending' and pending['outcome']['received_units'] is None
    assert pending['outcome']['approved_units']==0


def test_manager_http_journey_report_and_restore(client,demo,monkeypatch,tmp_path):
    import sqlite3
    import subprocess
    import sys
    from app.security.policy import TokenAuthenticator
    from app.live_demo.config import instant, TZ
    http,headers=client
    actions.migrate(demo)
    http.app.state.runtime.auth=TokenAuthenticator([
        g.model_copy(update={'store_ids':['DEMO1']}) if g.role=='STORE_MANAGER' else g
        for g in http.app.state.runtime.auth.grants()])
    manager=headers('STORE_MANAGER')
    clock=[NOW]
    monkeypatch.setattr('app.live_demo.routes.now_utc',lambda:clock[0])
    monkeypatch.setattr('app.enterprise.briefing.now_utc',lambda:clock[0])
    policy={'store_id':'DEMO1','sku_id':'DEMO-SKU','lead_days':1,'review_days':1,'safety_units':0}
    evidence={'status':'success','suggested_units':12,'source':'simulated','policy':policy,'cutoff':'2026-01-03','policy_version':'fixture','forecast':{'version':'fixture'},'stock_units':3}
    monkeypatch.setattr(actions,'plan',lambda *a:evidence)
    def post(command,row=None,**extra):
        body={'command':command,'operation_id':command+str(row['revision'] if row else 0),'reason':'Declared HTTP fixture','expected_revision':row['revision'] if row else 0,**extra}
        if row:body['id']=row['id']
        else:body['policy']=policy
        r=http.post('/api/demo/actions',json=body,headers=manager)
        assert r.status_code==200,r.text
        return r.json(),body
    before=event_rows(demo)
    a,_=post('propose')
    owners=http.get('/api/demo/owners?store=DEMO1',headers=manager).json()['owners']
    assert 'STORE_MANAGER' in owners
    b,body=post('approve',a,owner='STORE_MANAGER',approved_units=10)
    assert http.post('/api/demo/actions',json=body,headers=manager).json()==b
    assert http.post('/api/demo/actions',json=body|{'reason':'changed'},headers=manager).status_code==409
    assert http.post('/api/demo/actions',json=body,headers=headers('ANALYST')).status_code==403
    assert event_rows(demo)==before
    c,_=post('complete',b)
    assert http.get('/api/demo/actions',headers=manager).json()['rows'][0]==c
    assert http.get('/api/demo/actions/'+a['id']+'/history',headers=headers('HR_ADMIN')).status_code==403
    clock[0]=instant(NOW.astimezone(TZ).date()+timedelta(days=1),0)
    report=http.get('/api/briefing',headers=manager).json()
    assert [r['command'] for r in report['decisions']['rows']]==['propose','approve','complete']
    response=http.post('/api/briefing/ask',headers=manager,json={'report_id':report['report_id'],'question':'Which decisions were completed?'})
    assert response.status_code==200 and response.json()['evidence'][-1]['id']==a['id']
    clock[0]+=timedelta(days=1)
    assert http.post('/api/briefing/ask',headers=manager,json={'report_id':report['report_id'],'question':'What decisions?'}).status_code==409
    # Explicit simulated receipt is a separate ledger operation, never an approval side effect.
    with connect(demo,write=True) as db:
        run=new_run(db,'fixture','fixture',clock[0])
        delivery,_=append(db,run_id=run,source='simulated-http-fixture',identity='receipt',store='DEMO1',sku='DEMO-SKU',kind='delivery',quantity=8,stock=8,at=NOW+timedelta(hours=1),received=clock[0])
    before=event_rows(demo)
    linked,_=post('link_delivery',c,delivery_id=delivery)
    assert linked['outcome']['status']=='pending'
    from datetime import datetime
    clock[0]=datetime.fromisoformat(linked['window_end'])
    c,_=post('evaluate',linked)
    assert (c['outcome']['proposed_units'],c['outcome']['approved_units'],c['outcome']['received_units'],c['outcome']['remaining_units'])==(12,10,8,2)
    clock[0]+=timedelta(days=1)
    next_report=http.get('/api/briefing',headers=manager).json()
    assert next_report['decisions']['rows'][0]['outcome']['remaining_units']==2
    assert next_report['decisions']['rows'][0]['id']==a['id']
    # Reopen a consistent backup in a fresh process, including receipt and immutable history.
    restored=tmp_path/'decisions-restored.db'
    with connect(demo) as db,sqlite3.connect(restored) as target:db.backup(target)
    check='''import json,sys
from app.live_demo import actions
from app.api.schemas import RequestContext
from app.live_demo.store import connect
p=sys.argv[1];actions.migrate(p)
c=RequestContext(session_id="restore",principal_id="manager",role="STORE_MANAGER",store_ids=["DEMO1"])
r=actions.listing(p,c)["rows"][0]
with connect(p) as db:
 assert db.execute("PRAGMA integrity_check").fetchone()[0]=="ok"
 assert not db.execute("PRAGMA foreign_key_check").fetchall()
 assert db.execute("SELECT count(*) FROM replenishment_receipts").fetchone()[0]==5
print(json.dumps(r))'''
    result=subprocess.run([sys.executable,'-c',check,str(restored)],capture_output=True,text=True,timeout=30,check=True)
    assert json.loads(result.stdout)==c
    with connect(restored,write=True) as db:
        with pytest.raises(sqlite3.IntegrityError):db.execute('DELETE FROM replenishment_history')
    assert event_rows(demo)==before


def test_correction_provenance_and_revoked_owner(demo,decisions):
    ctx,grants,save=decisions
    a=save('propose');b=save('approve',a,approved_units=10,owner='manager')
    body={'command':'complete','id':b['id'],'expected_revision':b['revision'],'operation_id':'revoked','reason':'Review'}
    with pytest.raises(HTTPException) as revoked:
        actions.mutate(demo,ctx,body,NOW,[])
    assert revoked.value.status_code==422
    c=save('complete',b)
    with connect(demo,write=True) as db:
        run=new_run(db,'fixture','fixture',NOW)
        delivery,_=append(db,run_id=run,source='simulated-fixture',identity='delivered',store='DEMO1',sku='DEMO-SKU',kind='delivery',quantity=8,stock=8,at=NOW,received=NOW)
        append(db,run_id=run,source='copied-unverified',identity='wrong-source',store='DEMO1',sku='DEMO-SKU',kind='adjustment',quantity=-1,stock=-1,original=delivery,reason='Declared negative fixture',at=NOW,received=NOW,synthetic=0)
    with pytest.raises(HTTPException) as wrong:
        save('link_delivery',c,delivery_id=delivery)
    assert wrong.value.status_code==422
    assert actions.listing(demo,ctx)['rows'][0]==c


def test_missing_recommendation_and_delivery_evidence_boundaries(demo,decisions,monkeypatch):
    from datetime import datetime
    ctx,grants,save=decisions
    a=save('propose');b=save('approve',a,approved_units=10,owner='manager');c=save('complete',b)
    with connect(demo,write=True) as db:
        run=new_run(db,'fixture','fixture',NOW)
        delivery,_=append(db,run_id=run,source='simulated-fixture',identity='zero-fixture-delivery',store='DEMO1',sku='DEMO-SKU',kind='delivery',quantity=8,stock=8,at=NOW,received=NOW)
        correction,_=append(db,run_id=run,source='simulated-fixture',identity='zero-fixture-correction',store='DEMO1',sku='DEMO-SKU',kind='adjustment',quantity=-8,stock=-8,original=delivery,reason='Declared complete recount fixture',at=NOW,received=NOW)
    linked=save('link_delivery',c,delivery_id=delivery)
    assert linked['outcome']['received_units'] is None
    end=datetime.fromisoformat(b['window_end'])
    before=save('evaluate',linked,at=end-timedelta(microseconds=1))
    assert before['outcome']['status']=='pending'
    observed=save('evaluate',before,at=end)
    assert observed['outcome']['received_units']==0 and observed['outcome']['remaining_units']==10
    assert [r['id'] for r in observed['outcome']['records']]==[delivery,correction]
    another=save('propose',operation_id='other-proposal');approved=save('approve',another,approved_units=10,operation_id='other-approval')
    with pytest.raises(HTTPException) as reused:save('link_delivery',approved,delivery_id=delivery,operation_id='reused-delivery')
    assert reused.value.status_code==409
    with connect(demo,write=True) as db:
        append(db,run_id=run,source='simulated-fixture',identity='reverse-recount',store='DEMO1',sku='DEMO-SKU',kind='reversal',quantity=8,stock=8,original=correction,reason='Declared reversal',at=NOW,received=end+timedelta(days=1))
    revised=save('evaluate',observed,at=end+timedelta(days=1))
    assert revised['outcome']['received_units']==8 and revised['outcome']['remaining_units']==2
    assert actions.history(demo,ctx,a['id'])[-2]['outcome']['received_units']==0
    snapshots=actions.listing(demo,ctx)
    monkeypatch.setattr(actions,'plan',lambda *a:{'status':'insufficient_data','reason':'Opening stock is unknown'})
    with pytest.raises(HTTPException) as missing:save('propose',operation_id='no-evidence')
    assert missing.value.status_code==422 and 'unknown' in missing.value.detail
    assert actions.listing(demo,ctx)==snapshots
