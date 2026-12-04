"""Read-only opportunity scenarios; money and staffing are explicit assumptions."""
from datetime import timedelta
from decimal import Decimal, ROUND_CEILING
from fastapi import HTTPException
from app.business.contracts import Scenario


def scenario(records, inputs: Scenario):
    by_id = {r['id']: r for r in records}
    opportunity = by_id.get(inputs.opportunity_id)
    team = by_id.get(inputs.team_id)
    if not opportunity or opportunity['kind'] != 'opportunity' or not team or team['kind'] != 'team':
        raise HTTPException(404, 'Choose an authorized opportunity and team')
    if (opportunity['store_id'], opportunity['source']) != (team['store_id'], team['source']):
        raise HTTPException(422, 'Opportunity and team must share store and source')
    members = [r for r in records if r['kind'] == 'member' and r['data']['team_id'] == team['id']]
    workload, skills = [], set()
    for member in members:
        data = member['data']
        allocations = [r for r in records if r['kind'] == 'allocation' and r['data']['member_id'] == member['id']]
        available = allocated = free = Decimal(0)
        conflicts, evidence = [], set()
        point = inputs.start
        while point <= inputs.end:
            if data['start'] <= str(point) <= data['end'] and point.weekday() in data['working_days']:
                daily = Decimal(str(data['hours_per_week'])) / len(data['working_days'])
                active = [r for r in allocations if r['data']['start'] <= str(point) <= r['data']['end']]
                planned = sum((Decimal(str(r['data']['hours_per_week'])) / len(data['working_days']) for r in active), Decimal(0))
                available += daily
                allocated += planned
                free += max(Decimal(0), daily - planned)
                evidence.update(r['id'] for r in active)
                if planned > daily:
                    conflicts.append(str(point))
                if daily > planned:
                    skills.update(s.casefold() for s in data['skills'])
            point += timedelta(days=1)
        workload.append({'member_id': member['id'], 'principal': data['principal'],
                         'available_hours': float(available), 'allocated_hours': float(allocated),
                         'free_hours': float(free), 'overallocated_dates': conflicts,
                         'allocation_ids': sorted(evidence)})
    free_hours = sum(r['free_hours'] for r in workload)
    deficit = max(0, inputs.required_hours - free_hours - inputs.additional_staff_hours)
    missing = [s for s in inputs.required_skills if s.casefold() not in skills]
    cost = None if inputs.hourly_cost_minor is None else int(
        (Decimal(str(inputs.required_hours)) * inputs.hourly_cost_minor + inputs.other_cost_minor).to_integral_value(rounding=ROUND_CEILING))
    return {'opportunity_id': opportunity['id'], 'team_id': team['id'], 'source': opportunity['source'],
            'store_id': opportunity['store_id'], 'rules_version': 'capacity-scenario-1',
            'inputs': inputs.model_dump(mode='json'), 'workload': workload,
            'existing_free_hours': free_hours, 'uncovered_hours': deficit, 'missing_skills': missing,
            'review_required': True, 'capacity_status': 'review_gaps' if deficit or missing else 'hours_fit_under_assumptions',
            'currency': opportunity['data']['currency'], 'scenario_cost_minor': cost,
            'scenario_margin_minor': None if cost is None else inputs.price_minor - cost,
            'limitations': ['Scenario only: no assignment, proposal, price or contract is changed.',
                           'Weekly hours are spread equally over each member’s declared working days; holidays and leave are not supplied.',
                           'Free hours exclude dated allocations. Task estimates are not added again to allocations.',
                           'Skill presence does not prove sufficient skill-specific hours or delivery feasibility.',
                           'Additional staff hours are hypothetical and do not fill missing skills automatically.',
                           'Cost and margin are user-assumption estimates, not actual financial results.']}
