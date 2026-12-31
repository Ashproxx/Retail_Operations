from tests.live_demo.test_live_demo import client, demo, NOW
from app.business.service import Service
from app.business.store import migrate


def test_home_report_works_without_retail_access_and_rejects_stale_questions(client,demo,monkeypatch,tmp_path):
    monkeypatch.setattr('app.enterprise.briefing.now_utc',lambda:NOW)
    http,headers=client
    path=tmp_path/'planning.db';migrate(path)
    http.app.state.business=Service(path)
    r=http.get('/api/briefing',headers=headers('ADMIN'))
    assert r.status_code==200 and r.headers['Cache-Control']=='no-store'
    data=r.json();assert data['retail']['coverage']=='complete' and data['work']['status']=='available'
    from app.live_demo.config import TZ
    from datetime import datetime, timedelta
    expiry = datetime.fromisoformat(data['valid_until'])
    assert expiry.date() == NOW.astimezone(TZ).date() + timedelta(days=1)
    assert expiry.hour == expiry.minute == expiry.second == 0
    assert expiry.utcoffset() == timedelta(hours=5, minutes=30)
    assert data['draft_scope'] == http.get('/api/briefing',headers=headers('ADMIN')).json()['draft_scope']
    body={'report_id':data['report_id'],'question':'What work was completed?'}
    a=http.post('/api/briefing/ask',json=body,headers=headers('ADMIN'))
    assert a.status_code==200 and 'does not mean no work' in a.json()['answer']
    assert http.post('/api/briefing/ask',json=body|{'report_id':'0'*64},headers=headers('ADMIN')).status_code==409
    hr=http.get('/api/briefing',headers=headers('HR_ADMIN')).json()
    assert hr['draft_scope'] != data['draft_scope']
    assert hr['retail'] is None and hr['work']['status']=='available'
    assert http.post('/api/briefing/ask',json=body,headers=headers('HR_ADMIN')).status_code==409
    assert http.get('/api/briefing').status_code==401
    bad=http.post('/api/briefing/ask',json=body|{'report_id':'bad'},headers=headers('ADMIN'))
    assert bad.status_code==422
    # With retail missing, the same home entry still supports planning sign-in.
    del http.app.state.retail.live_demo_path
    assert http.get('/api/briefing',headers=headers('HR_ADMIN')).status_code==200


def test_completion_answer_distinguishes_creation_and_reopening():
    from app.enterprise.briefing import answer
    rows=[{'change':'created','status':'done','previous_status':None},
          {'change':'updated','status':'done','previous_status':'done'},
          {'change':'updated','status':'done','previous_status':'in_progress'},
          {'change':'updated','status':'in_progress','previous_status':'done'}]
    d={'date':'2026-11-23','report_id':'x','method':'local','work':{'status':'available','total_changes':4,'changes':rows}}
    result=answer(d,'Which tasks were completed?')
    assert result['evidence']==[rows[2]]
    assert 'cannot establish' in answer(d,'Why were tasks completed?')['answer']


def test_work_revision_invalidates_report_and_day_rollover(client,demo,monkeypatch,tmp_path):
    from datetime import timedelta
    from app.api.schemas import RequestContext
    from tests.business.test_workflows import put,setup_project,task
    from app.live_demo.config import UTC
    http,headers=client
    monkeypatch.setattr('app.enterprise.briefing.now_utc',lambda:NOW)
    monkeypatch.setattr('app.business.service.now',lambda:(NOW-timedelta(days=1)).astimezone(UTC).isoformat())
    path=tmp_path/'work.db';migrate(path);service=Service(path);http.app.state.business=service
    store=(service,RequestContext(session_id='fixture',principal_id='admin',role='ADMIN'))
    setup_project(store);put(store,'task','t1',task())
    before=http.get('/api/briefing',headers=headers('ADMIN')).json()
    put(store,'task','t1',task(status='done'),version=1)
    body={'question':'Which tasks were completed?','report_id':before['report_id']}
    assert http.post('/api/briefing/ask',json=body,headers=headers('ADMIN')).status_code==409
    after=http.get('/api/briefing',headers=headers('ADMIN')).json()
    response=http.post('/api/briefing/ask',json=body|{'report_id':after['report_id']},headers=headers('ADMIN')).json()
    assert response['evidence'][0]['id']=='t1' and response['evidence'][0]['version']==2
    # HR sees only project revisions, not tasks; a different store sees neither.
    hr=http.get('/api/briefing',headers=headers('HR_ADMIN')).json()
    assert all(r['kind']!='task' for r in hr['work']['changes'])
    manager=http.get('/api/briefing',headers=headers('STORE_MANAGER')).json()
    assert manager['work']['changes']==[]
    monkeypatch.setattr('app.enterprise.briefing.now_utc',lambda:NOW+timedelta(days=1))
    assert http.post('/api/briefing/ask',json=body|{'report_id':after['report_id']},headers=headers('ADMIN')).status_code==409
