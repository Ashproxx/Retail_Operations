from datetime import date
import pytest
from fastapi import HTTPException
from pydantic import ValidationError
from app.business.contracts import Scenario
from app.business.scenarios import scenario


def records():
    def row(kind, identity, data):
        return dict(kind=kind, id=identity, store_id='S1', source='simulated', data=data)
    return [row('opportunity', 'o', dict(currency='INR')),
            row('team', 't', {}),
            row('member', 'm', dict(team_id='t', principal='person', start='2026-11-01', end='2026-11-30', hours_per_week=40, working_days=[0,1,2,3,4], skills=['Python'])),
            row('allocation', 'a', dict(member_id='m', start='2026-11-02', end='2026-11-04', hours_per_week=20))]


def inputs(**changes):
    return Scenario(**(dict(opportunity_id='o', team_id='t', start=date(2026,11,2), end=date(2026,11,8),
                           required_hours=30, required_skills=['Python','Design'], price_minor=10000) | changes))


def test_effective_calendar_and_explicit_cost_assumptions():
    result=scenario(records(), inputs(hourly_cost_minor=100, other_cost_minor=500))
    assert result['existing_free_hours']==28  # 40h week minus 3 days of 4h commitments
    assert result['uncovered_hours']==2
    assert result['missing_skills']==['Design']
    assert result['workload'][0]['allocation_ids']==['a']
    assert result['scenario_cost_minor']==3500
    assert result['scenario_margin_minor']==6500
    changed=scenario(records(), inputs(additional_staff_hours=2))
    assert changed['uncovered_hours']==0 and changed['missing_skills']==['Design']
    assert changed['scenario_cost_minor'] is None


def test_scope_provenance_and_bounded_window():
    with pytest.raises(HTTPException) as missing:
        scenario(records()[1:], inputs())
    assert missing.value.status_code==404
    other=records();other[1]['source']='operational'
    with pytest.raises(HTTPException):
        scenario(other, inputs())
    with pytest.raises(ValidationError):
        inputs(end=date(2028,1,1))


def test_overallocation_does_not_cancel_free_capacity_on_other_days():
    data=records();data[-1]['data']['hours_per_week']=80
    result=scenario(data, inputs(required_skills=['Python']))
    assert result['existing_free_hours']==16
    assert result['workload'][0]['overallocated_dates']==['2026-11-02','2026-11-03','2026-11-04']
    assert scenario(data, inputs(start=date(2026,12,1),end=date(2026,12,7)))['existing_free_hours']==0


def test_fractional_cost_rounds_up_in_minor_units_and_zero_cost_is_known():
    result=scenario(records(), inputs(required_hours=.333, hourly_cost_minor=10))
    assert result['scenario_cost_minor']==4
    assert scenario(records(), inputs(hourly_cost_minor=0))['scenario_cost_minor']==0
