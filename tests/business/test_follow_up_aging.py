from datetime import date, timedelta

from app.api.schemas import RequestContext
from app.business.insights import planning
from tests.business.test_workflows import store, put


def test_follow_up_aging_boundaries_scope_and_source_evidence(store):
    as_of = date(2026, 11, 22)
    put(store, 'account', 'a', dict(name='Example client', owner='admin'))
    for days in [-1, 0, 1, 7, 8, 30, 31]:
        put(store, 'communication', f'note{days}', dict(
            account_id='a', channel='note', occurred_at='2026-10-01T10:00:00+05:30',
            participants=['admin'], notes='Supplied follow-up', owner='admin',
            follow_up=str(as_of - timedelta(days=days))))
    for identity, status, due in [('closed', 'closed', '2026-01-01'), ('undated', 'open', None)]:
        put(store, 'communication', identity, dict(account_id='a', channel='note',
            occurred_at='2026-10-01T10:00:00+05:30', participants=['admin'],
            notes='Excluded from overdue aging', owner='admin', status=status, follow_up=due))
    put(store, 'opportunity', 'enquiry', dict(account_id='a', title='Review request',
        owner='admin', source='Supplied enquiry', expected_minor=0, currency='INR',
        next_action='Review', follow_up='2026-11-14'))
    put(store, 'account', 'hidden', dict(name='Other store', owner='admin'), store_id='S2')
    put(store, 'communication', 'hidden-note', dict(account_id='hidden', channel='note',
        occurred_at='2026-10-01T10:00:00+05:30', participants=['admin'], notes='Hidden',
        owner='admin', follow_up='2026-01-01'), store_id='S2')
    ctx = RequestContext(session_id='aging', principal_id='manager', role='STORE_MANAGER', store_ids=['S1'])
    before = store[0].list(store[1])
    result = planning(store[0].list(ctx), as_of)['follow_up_aging']
    assert result['counts_by_band'] == {'1_to_7_days': 2, '8_to_30_days': 3, '31_plus_days': 1}
    assert [r['overdue_days'] for r in result['items']] == [31, 30, 8, 8, 7, 1]
    enquiry = next(r for r in result['items'] if r['source_id'] == 'enquiry')
    assert enquiry == dict(source_id='enquiry', source_kind='opportunity', source_version=1,
                          account_id='a', owner='admin', follow_up_date='2026-11-14',
                          overdue_days=8, age_band='8_to_30_days')
    assert store[0].list(store[1]) == before
    empty = planning([], as_of)['follow_up_aging']
    assert empty['items'] == [] and sum(empty['counts_by_band'].values()) == 0


def test_terminal_opportunities_are_excluded_from_aging():
    # Current-state insight accepts only the caller's already-authorized records.
    records = [dict(id=stage, kind='opportunity', version=2, data=dict(
        stage=stage, follow_up='2026-11-01', account_id='a', owner='admin',
        currency='INR', expected_minor=0)) for stage in ['won', 'lost']]
    assert planning(records, date(2026, 11, 22))['follow_up_aging']['items'] == []
