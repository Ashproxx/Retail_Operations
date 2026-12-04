from datetime import date, timedelta
import pytest
from app.api.schemas import RequestContext
from app.business.insights import planning
from tests.business.test_workflows import store, setup_project, put


def test_client_review_uses_visible_open_evidence_without_writes(store):
    setup_project(store)
    put(store, 'issue', 'issue', dict(account_id='a', title='Recorded issue', severity='high', owner='admin', due='2026-11-01'))
    for identity, status, due in [('late','approved','2026-11-01'), ('today','approved','2026-11-22'), ('candidate','candidate','2026-11-01'), ('fulfilled','fulfilled','2026-11-01')]:
        put(store, 'decision', identity, dict(project_id='p', statement='Supplied commitment', owner='admin', status=status, due=due))
    for identity, status in [('followup','open'), ('closed','closed')]:
        put(store, 'communication', identity, dict(account_id='a', channel='note', occurred_at='2026-11-01T10:00:00+05:30',
            participants=['admin'], notes='Recorded note', owner='admin', follow_up='2026-11-01', status=status))
    put(store, 'account', 'other', dict(name='Other store client', owner='admin'), store_id='S2')
    put(store, 'issue', 'hidden', dict(account_id='other', title='Hidden issue', severity='critical', owner='admin', due='2026-11-01'), store_id='S2')
    ctx=RequestContext(session_id='review',principal_id='manager',role='STORE_MANAGER',store_ids=['S1'])
    before=store[0].list(store[1])
    result=planning(store[0].list(ctx),date(2026,11,22))
    assert len(result['accounts'])==1
    review=result['accounts'][0]['review_suggestions']
    assert review['status']=='draft_only' and review['version']=='client-review-1'
    assert {r['indicator']:r['source_ids'] for r in review['actions']}=={
        'open_issues':['issue'], 'missed_promises':['late'], 'overdue_followups':['followup']}
    assert review['follow_up_draft'] and 'No message' in review['review_note']
    assert store[0].list(store[1])==before
    assert planning([],date(2026,11,22))['accounts']==[]


@pytest.mark.parametrize('days', [None,-1,0,30,31])
def test_renewal_review_boundaries_and_missingness(store, days):
    as_of=date(2026,11,22)
    put(store,'account','a',dict(name='Example',owner='admin',renewal=str(as_of+timedelta(days=days)) if days is not None else None))
    account=planning(store[0].list(store[1]),as_of)['accounts'][0]
    assert account['renewal_in_days']==days
    review=account['review_suggestions']
    if days is not None and days<=30:
        assert len(review['actions'])==1
        assert review['actions'][0]['source_ids']==['a']
        assert review['actions'][0]['indicator']==('recorded_renewal_due' if days<0 else 'recorded_renewal_within_30_days')
        assert review['follow_up_draft']
    else:
        assert review['actions']==[] and review['follow_up_draft'] is None
