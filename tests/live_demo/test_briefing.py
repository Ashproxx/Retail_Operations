from datetime import timedelta
from tests.live_demo.test_live_demo import client, demo, NOW
from app.live_demo.worker import run_once
from app.live_demo.store import connect


def test_report_and_questions_are_scoped_and_versioned(client,demo,monkeypatch):
    import app.live_demo.routes as routes
    monkeypatch.setattr(routes,'now_utc',lambda:NOW)
    run_once(demo,now=NOW)
    http,headers=client
    r=http.get('/api/demo/briefing',headers=headers('ADMIN'))
    assert r.status_code==200 and r.headers['cache-control']=='no-store'
    data=r.json()
    assert data['date']=='2026-01-03' and data['coverage']=='complete'
    assert data['hours_recorded'] == data['hours_expected'] == 10
    assert data['reorder_at'] == 2
    assert all(row['units'] <= data['reorder_at'] for row in data['low_stock'])
    with connect(demo) as db:
        total=db.execute("SELECT sum(net_paise) FROM demo_events WHERE business_date='2026-01-03' AND kind IN ('sale','return','damaged_return','reversal')").fetchone()[0] or 0
    assert data['net_paise']==total
    body={'question':'How were sales?','report_id':data['report_id']}
    a=http.post('/api/demo/briefing/ask',json=body,headers=headers('ADMIN'))
    assert a.status_code==200 and a.json()['report_id']==data['report_id']
    assert 'cannot establish' in http.post('/api/demo/briefing/ask',json=body|{'question':'Why did sales fall?'},headers=headers('ADMIN')).json()['answer']
    assert http.post('/api/demo/briefing/ask',json=body|{'report_id':'0'*64},headers=headers('ADMIN')).status_code==409
    assert http.get('/api/demo/briefing').status_code==401
    assert http.get('/api/demo/briefing',headers=headers('HR_ADMIN')).status_code==403
    scoped=http.get('/api/demo/briefing',headers=headers('STORE_MANAGER')).json()
    assert scoped['stores']==[] and scoped['net_paise'] is None and scoped['low_stock']==[]
    assert http.post('/api/demo/briefing/ask',json=body,headers=headers('STORE_MANAGER')).status_code==409


def test_missing_slot_not_zero_and_legacy_entries(client,demo,monkeypatch):
    import app.live_demo.routes as routes
    monkeypatch.setattr(routes,'now_utc',lambda:NOW)
    http,headers=client
    with connect(demo,write=True) as db: db.execute("DELETE FROM demo_checkpoints WHERE slot LIKE '2026-01-03%'")
    r=http.get('/api/demo/briefing',headers=headers('ADMIN')).json()
    assert r['coverage']=='incomplete_or_unavailable' and r['net_paise'] is None
    assert r['hours_recorded'] == 0 and r['hours_expected'] == 10 and not r['low_stock']
    for url in ['/assistant','/dashboard']:
        response=http.get(url,follow_redirects=False)
        assert response.status_code==307 and response.headers['location']=='/models'
