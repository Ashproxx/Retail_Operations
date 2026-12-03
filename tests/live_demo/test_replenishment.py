from datetime import date, timedelta
import pytest
from pydantic import ValidationError
from app.live_demo.config import Config, instant
from app.live_demo.store import initialize, connect, state, set_state
from app.live_demo.worker import run_once, correct
from app.live_demo.replenishment import Replenishment, plan
from tests.live_demo.test_live_demo import client, demo  # shared authenticated fixture


def policy(**changes):
    return Replenishment(store_id='DEMO1',sku_id='DEMO-SKU',lead_days=2,review_days=5,safety_units=10,**changes)


@pytest.fixture
def history(tmp_path):
    path=tmp_path/'replenishment.db';start=date(2026,1,1);now=instant(start+timedelta(days=80),12)
    initialize(path,config=Config(start_date=start),now=now)
    run_once(path,now=now,max_slots=1000)
    return path,now


def test_plan_scope_policy_forecast_and_no_mutations(history):
    path,now=history
    with connect(path) as db:
        before=[tuple(r) for r in db.execute('SELECT * FROM demo_orders')]
    result=plan(path,policy(),now)
    assert result['status']=='success' and result['history_days']==80
    assert result['forecast']['cutoff']==str(now.date()-timedelta(days=1))
    assert result['suggested_units']==max(0,result['target_units']-result['stock_units']-result['scheduled_inbound_units'])
    assert result['source']=='simulated' and result['operational_write_performed'] is False
    assert len(result['trajectory'])==7 and result['forecast']['validation']['holdout']
    with connect(path) as db:
        assert before==[tuple(r) for r in db.execute('SELECT * FROM demo_orders')]
    # A declared buffer raises the target without changing forecast or source facts.
    bigger=plan(path,policy().model_copy(update={'safety_units':1000}),now)
    assert bigger['target_units']==result['target_units']+990
    assert bigger['forecast']['series_sha256']==result['forecast']['series_sha256']


def test_missing_checkpoints_imported_gap_and_unknown_stock(history):
    path,now=history
    assert plan(path,policy().model_copy(update={'sku_id':'missing'}),now)['status']=='insufficient_data'
    with connect(path,write=True) as db:
        # A missing completed slot must not be turned into a zero-sales day.
        db.execute('DELETE FROM demo_checkpoints WHERE slot=?',(instant(now.date()-timedelta(days=3),15).isoformat(),))
    assert plan(path,policy(),now)['history_days']==2
    with connect(path,write=True) as db:
        set_state(db,'imported_range',[str(now.date()-timedelta(days=1))]*2)
    assert plan(path,policy(),now)['history_days']==0


def test_late_reversal_and_future_events_do_not_leak(history):
    path,now=history
    before=plan(path,policy(),now)
    with connect(path) as db:
        sale=db.execute("SELECT s.id,s.quantity FROM demo_events s WHERE kind='sale' AND business_date<? AND NOT EXISTS(SELECT 1 FROM demo_events r WHERE r.original_id=s.id) LIMIT 1",(before['cutoff'],)).fetchone()
    correct(path,sale['id'],reason='Test late correction',actor='test',now=now+timedelta(hours=1))
    unchanged=plan(path,policy(),now)
    assert unchanged['ledger_sha256']==before['ledger_sha256']
    after=plan(path,policy(),now+timedelta(hours=2))
    assert after['stock_units']==before['stock_units']+sale['quantity']
    assert sum(r['units'] for r in after['history'])==sum(r['units'] for r in before['history'])-sale['quantity']


def test_inbound_timing_and_shortfall(history):
    path,now=history
    before=plan(path,policy(),now)
    with connect(path,write=True) as db:
        db.execute('DELETE FROM demo_orders')
        for identity,days in [('overdue',-3),('within',2),('beyond',10)]:
            db.execute('INSERT INTO demo_orders VALUES(?,?,?,?,?,?,NULL)',
                       (identity,'DEMO1','DEMO-SKU',instant(now.date()-timedelta(days=5),10).isoformat(),instant(now.date()+timedelta(days=days),10).isoformat(),100))
    result=plan(path,policy(),now)
    assert result['scheduled_inbound_units']==100 and result['overdue_inbound_units']==100
    assert sum(r['scheduled_inbound_units'] for r in result['trajectory'])==100
    assert result['stock_units']==before['stock_units']
    assert result['pre_arrival_shortfall']==any(r['projected_end_units']<0 for r in result['trajectory'][:2])


def test_endpoint_access_bounds_and_no_store(client):
    http,headers=client;body=policy().model_dump()
    response=http.post('/api/demo/replenishment',json=body,headers=headers('ANALYST'))
    assert response.status_code==200 and response.headers['cache-control']=='no-store'
    assert response.json()['status']=='insufficient_data'
    for role in ['STORE_MANAGER','HR_ADMIN']:
        assert http.post('/api/demo/replenishment',json=body,headers=headers(role)).status_code==403
    assert http.post('/api/demo/replenishment',json=body).status_code==401
    for key,value in [('lead_days',0),('review_days',31),('safety_units',-1),('store_id','')]:
        assert http.post('/api/demo/replenishment',json=body|{key:value},headers=headers('ADMIN')).status_code==422
    with pytest.raises(ValidationError): Replenishment(**(body|{'safety_units':float('nan')}))
