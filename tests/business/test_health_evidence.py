from datetime import date
from app.business.insights import planning
from tests.business.test_workflows import store, setup_project, put, task


def test_project_health_retains_revision_date_and_indicator_provenance(store):
    setup_project(store)
    put(store, 'milestone', 'late', dict(project_id='p', name='Pending review', due='2026-11-01'))
    put(store, 'milestone', 'accepted', dict(project_id='p', name='Accepted', due='2026-11-01', status='accepted'))
    put(store, 'task', 'blocked', task(status='blocked'))
    put(store, 'change', 'scope', dict(project_id='p', description='Reviewed change', status='approved'))
    issue = put(store, 'issue', 'issue', dict(account_id='a', project_id='p', title='Open blocker', severity='critical', owner='admin', due='2026-12-01'))
    issue = put(store, 'issue', 'issue', issue['data'] | {'title':'Reviewed blocker'}, version=1)
    for identity in ['alloc1', 'alloc2']:
        put(store, 'allocation', identity, dict(project_id='p', member_id='m', start='2026-11-01', end='2026-11-30', hours_per_week=24))
    records = store[0].list(store[1])
    result = planning(records, date(2026,11,22))['projects'][0]
    evidence = result['health_evidence']
    assert {r['source_id'] for r in evidence} == {'late','blocked','scope','issue','alloc1','alloc2'}
    assert next(r for r in evidence if r['source_id']=='issue') == dict(
        indicator='critical_open_issue', source_id='issue', source_kind='issue', source_version=2,
        recorded_at=issue['updated_at'], due='2026-12-01')
    assert next(r for r in evidence if r['source_id']=='scope')['due'] is None
    assert result['schedule_variance'] is None and result['budget_variance'] is None
    assert store[0].list(store[1]) == records
    assert planning([], date(2026,11,22))['projects'] == []
