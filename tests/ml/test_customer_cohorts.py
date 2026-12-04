import pytest
from datetime import date
from app.ml.customer_cohorts import CohortInput, cohort
from tests.ml.test_customer_segments import supplied, event


def request(events=None, **updates):
    history=supplied(events)
    return CohortInput(history=history, inactivity_days=30, horizon_days=30,
                       observed_through='2026-12-15', followup_complete=True, **updates)


def test_repeat_eligibility_and_explicit_missing_followup():
    result=cohort(request())
    assert len(result['rows'])==1 and result['rows'][0]['inactive_at_horizon']==1
    assert result['rows'][0]['baseline_at_risk']
    assert result['exclusions']==[{'customer_id':'no-orders','reason':'fewer_than_two_observed_purchases'}]
    for update in [{'followup_complete':False},{'observed_through':date(2026,11,20)}]:
        missing=cohort(request().model_copy(update=update))
        assert missing['rows'][0]['inactive_at_horizon'] is None
        assert missing['label_status']=='insufficient_followup'


def test_late_followup_changes_label_but_never_features():
    before=cohort(request())
    data=supplied()['events']+[event('late','four',day='2026-11-15',known='2026-12-10')]
    after=cohort(request(data))
    assert after['features_sha256']==before['features_sha256']
    assert after['rows'][0]['features']==before['rows'][0]['features']
    assert after['rows'][0]['inactive_at_horizon']==0
    data[-1]['known_on']='2026-12-16'
    assert cohort(request(data))['rows'][0]['inactive_at_horizon']==1


def test_label_boundaries_and_post_horizon_purchases():
    base=supplied()['events']
    # Horizon is December 1; its inactivity window excludes November 1.
    for day, expected in [('2026-11-01',1),('2026-11-02',0),('2026-12-01',0),('2026-12-02',1)]:
        result=cohort(request(base+[event('extra','four',day=day)]))
        assert result['rows'][0]['inactive_at_horizon']==expected


def test_already_inactive_shoppers_excluded_and_invalid_observation_rejected():
    result=cohort(request([event('one','one'),event('two','two')]))
    assert not result['rows']
    assert any(r['reason']=='already_inactive_at_cutoff' for r in result['exclusions'])
    with pytest.raises(ValueError):
        CohortInput(history=supplied(),observed_through='2026-10-31')
