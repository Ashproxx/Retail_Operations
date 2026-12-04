import pytest
from app.business.cases import Experiment, Olist, experiment, olist, sample_plan


def ab(text, **kwargs):
    return experiment(Experiment(csv=text, as_of='2026-11-05', outcome_days=7, primary_metric='Seven-day retention', licence_confirmation='Synthetic test fixture', **kwargs))


def test_ab_maturity_all_zero_intervals_and_association():
    text = 'user_id,variant,exposed_on,outcome\na,control,2026-10-01,0\nb,control,2026-10-01,0\nc,treatment,2026-10-01,0\nd,treatment,2026-10-01,0\ne,treatment,2026-11-04,1\n'
    result = ab(text)
    assert result['immature_excluded'] == 1
    assert result['relative_lift'] is None and result['absolute_lift'] == 0
    lower, upper = result['confidence_interval']['bounds']
    assert lower < 0 < upper
    assert result['status'] == 'association only' and result['winner'] is None


def test_ab_duplicate_assignment_and_invalid_outcomes_rejected():
    for text in ['a,control,2026-10-01,1\na,treatment,2026-10-01,0', 'a,control,2026-10-01,3\nb,treatment,2026-10-01,0']:
        with pytest.raises(ValueError):
            ab('user_id,variant,exposed_on,outcome\n'+text)


def test_ab_srm_uses_all_assigned_users():
    text='user_id,variant,exposed_on,outcome\n'+'\n'.join(f'{i},{"control" if i<2 else "treatment"},2026-10-01,1' for i in range(100))
    result=ab(text, randomized_assignment_verified=True, fixed_horizon_reached=True)
    assert result['sample_ratio_warning'] and 'allocation mismatch' in result['status']


def test_guardrail_uses_mature_users_and_adjusts_both_intervals():
    text = 'user_id,variant,exposed_on,outcome,guardrail_outcome\n' + '\n'.join(
        f'{i},{"control" if i < 50 else "treatment"},2026-10-01,{i % 2},{int(i >= 50)}' for i in range(100))
    plain = ab(text)
    guarded = ab(text + '\nlate,treatment,2026-11-05,1,0', guardrail_metric='Crashes')
    assert guarded['immature_excluded'] == 1
    assert guarded['guardrail']['absolute_increase'] == 1
    assert guarded['guardrail']['interpretation'] == 'higher adverse-event rate'
    assert guarded['confidence_interval']['level'] == .975
    assert guarded['confidence_interval']['bounds'][0] < plain['confidence_interval']['bounds'][0]
    assert guarded['confidence_interval']['bounds'][1] > plain['confidence_interval']['bounds'][1]
    assert guarded['status'] == 'association only' and guarded['winner'] is None
    for broken in [text.replace(',guardrail_outcome', ''), text.replace('2026-10-01,0,0', '2026-10-01,0,2')]:
        with pytest.raises(ValueError):
            ab(broken, guardrail_metric='Crashes')


def test_prospective_power_uses_declared_assumptions_not_observed_outcomes():
    text = 'user_id,variant,exposed_on,outcome\na,control,2026-10-01,0\nb,treatment,2026-10-01,0'
    assumptions = dict(planned_control_rate=.5, planned_treatment_rate=.6)
    plan = ab(text, **assumptions)['prospective_sample_plan']
    assert plan['control_mature_users'] == plan['treatment_mature_users']
    assert 380 < plan['control_mature_users'] < 390
    assert ab(text.replace(',0', ',1'), **assumptions)['prospective_sample_plan'] == plan
    assert ab(text)['prospective_sample_plan'] is None
    body = Experiment(csv=text, as_of='2026-11-05', outcome_days=7, primary_metric='Retention', licence_confirmation='Synthetic', **assumptions)
    assert sample_plan(body.model_copy(update={'planned_power':.9}))['total_mature_users'] > plan['total_mature_users']
    assert sample_plan(body.model_copy(update={'guardrail_metric':'Crashes'}))['total_mature_users'] > plan['total_mature_users']
    unequal = sample_plan(body.model_copy(update={'expected_treatment_fraction':.75}))
    assert unequal['treatment_mature_users'] == 3*unequal['control_mature_users']
    for invalid in [dict(planned_control_rate=.5), dict(planned_control_rate=.5,planned_treatment_rate=.5),
                    dict(planned_control_rate=0,planned_treatment_rate=.5),dict(planned_power=1),
                    dict(**assumptions,expected_treatment_fraction=1e-300)]:
        with pytest.raises(ValueError):
            ab(text, **invalid)


def fixture():
    return Olist(licence_confirmation='Synthetic fixture, no external download',
        orders_csv='order_id,customer_id,order_status,order_purchase_timestamp,order_estimated_delivery_date,order_delivered_customer_date\no1,c1,delivered,2026-10-01 12:00:00,2026-10-03 00:00:00,2026-10-04 12:00:00\no2,c1,canceled,2026-10-01 12:00:00,2026-10-03 00:00:00,\n',
        items_csv='order_id,order_item_id,price,freight_value\no1,1,10.00,1.00\no1,2,20.00,2.00\n',
        customers_csv='customer_id,customer_state\nc1,SP\n',
        reviews_csv='review_id,order_id,review_score\nr1,o1,2\nr2,o1,4\n')


def test_olist_many_to_many_does_not_multiply_amounts():
    result=olist(fixture())
    assert result['total_item_and_freight_centavos'] == 3300
    assert result['eligible_delivered_orders'] == 1
    assert result['rating_groups']['late'] == {'orders':1,'mean_rating':3}
    assert result['exclusions']['cancelled_or_unavailable'] == 1
    assert result['details'][0]['state'] == 'SP' and result['currency'] == 'BRL'


def test_olist_rejects_duplicate_keys_and_unmatched_foreign_keys():
    for update in [dict(items_csv=fixture().items_csv+'o1,1,10.00,1.00\n'),dict(customers_csv='customer_id,customer_state\nwrong,SP\n')]:
        with pytest.raises(ValueError):
            olist(fixture().model_copy(update=update))


def test_csv_ambiguity_and_whitespace_cannot_bypass_identity_checks():
    with pytest.raises(ValueError):
        ab('user_id,variant,exposed_on,outcome,outcome\na,control,2026-10-01,1,0\nb,treatment,2026-10-01,0,1')
    with pytest.raises(ValueError):
        ab('user_id,variant,exposed_on,outcome\na,control,2026-10-01,1\n a ,treatment,2026-10-01,0')
    for item in ['o1,,10.00,1.00', 'o1,2,10.00', 'o1,2,10.00,1.00,unexpected']:
        with pytest.raises(ValueError):
            olist(fixture().model_copy(update={'items_csv':'order_id,order_item_id,price,freight_value\n'+item}))
