from datetime import date
from tests.business.test_workflows import store, put, setup_project, task
from app.business.briefing import work_report
from app.live_demo.config import instant


def test_yesterday_revisions_not_current_status_and_scope(store,monkeypatch):
    monkeypatch.setattr('app.business.service.now',lambda:instant(date(2026,11,22),9).isoformat())
    setup_project(store)
    put(store,'task','task1',task())
    monkeypatch.setattr('app.business.service.now',lambda:instant(date(2026,11,23),0).isoformat())
    put(store,'task','task1',task(status='in_progress'),version=1)
    monkeypatch.setattr('app.business.service.now',lambda:instant(date(2026,11,23),23).isoformat())
    put(store,'task','task1',task(status='done'),version=2)
    # An idempotent retry must not create another work item.
    put(store,'task','task1',task(status='done'),version=2)
    monkeypatch.setattr('app.business.service.now',lambda:instant(date(2026,11,24),0).isoformat())
    put(store,'task','task1',task(status='in_progress'),version=3)
    service,ctx=store
    r=work_report(service,ctx,instant(date(2026,11,24),10))
    assert r['total_changes']==2
    assert [x['status'] for x in r['changes']]==['in_progress','done']
    assert r['changes'][-1]['previous_status']=='in_progress'
    assert all(x['source']=='simulated' for x in r['changes'])
    outside=ctx.model_copy(update={'role':__import__('app.api.schemas',fromlist=['Role']).Role.STORE_MANAGER,'store_ids':['other']})
    assert work_report(service,outside,instant(date(2026,11,24),10))['changes']==[]
    from app.api.schemas import Role
    employee=ctx.model_copy(update={'role':Role.EMPLOYEE,'principal_id':'employee','store_ids':['S1']})
    assert work_report(service,employee,instant(date(2026,11,24),10))['status']=='restricted'
    hr=ctx.model_copy(update={'role':Role.HR_ADMIN,'store_ids':['S1']})
    assert work_report(service,hr,instant(date(2026,11,24),10))['total_changes']==0
    assert work_report(None,ctx,instant(date(2026,11,24),10))['status']=='unavailable'
