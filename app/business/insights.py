"""Versioned planning heuristics. Scores are not calibrated probabilities."""
import re
from datetime import date, timedelta
from app.business.contracts import Brief


def recommend(brief: Brief):
    scores = dict.fromkeys(['Scrum', 'Kanban', 'Waterfall', 'Spiral', 'Prototyping'], 0)
    reasons = {name: [] for name in scores}

    def add(method, weight, reason):
        scores[method] += weight
        reasons[method].append(reason)

    if brief.support_queue:
        add('Kanban', 12, 'Continuous support queue benefits from pull and WIP limits')
    if brief.clarity == 'evolving':
        add('Scrum', 4, 'Evolving requirements benefit from short feedback cycles')
        add('Prototyping', 3, 'Prototype feedback can clarify requirements')
    if brief.change_frequency == 'high':
        add('Scrum', 3, 'Frequent changes favor iterative planning')
        add('Kanban', 2, 'Flow supports reprioritization')
    if brief.client_availability == 'frequent':
        add('Scrum', 4, 'Frequent client feedback supports iteration reviews')
    if brief.clarity == 'stable':
        add('Waterfall', 4, 'Stable requirements support staged baselines')
    if brief.dependencies == 'staged':
        add('Waterfall', 3, 'Staged dependencies benefit from explicit approval gates')
    if brief.change_frequency == 'low':
        add('Waterfall', 2, 'Low change frequency reduces rework at stage gates')
    if brief.technical_risk == 'high':
        add('Spiral', 14, 'High technical uncertainty needs explicit risk experiments before commitment')
        add('Prototyping', 8, 'Test feasibility with a bounded prototype')
    if brief.compliance:
        add('Waterfall', 2, 'Compliance requires documented approvals in any chosen method')
        add('Spiral', 2, 'Risk reviews provide auditable checkpoints')
    if brief.size == 'large':
        add('Spiral', 1, 'Large scope needs explicit risk decomposition')
    if brief.deadline == 'fixed':
        add('Kanban', 1, 'A fixed deadline needs WIP control and explicit scope tradeoffs')
    if brief.experience == 'experienced':
        add('Scrum', 1, 'Experienced teams can support disciplined iteration ceremonies')
    missing = [key for key, value in brief.model_dump().items() if value is None]
    ranked = sorted(scores, key=lambda name: -scores[name])
    return {'rules_version': 'sepm-1', 'recommended': ranked[0] if max(scores.values()) else None,
            'alternatives': [{'method': name, 'score': scores[name], 'reasons': reasons[name]} for name in ranked],
            'questions': ['Clarify ' + key.replace('_', ' ') for key in missing],
            'limitations': ['Heuristic weights, not probabilities or measured delivery performance.',
                            'The project lead chooses the method and records an override reason.']}


def extract(communication):
    notes = communication['data']['notes']
    candidates = []
    for match in re.finditer(r'[^\n.!?。！？।]+[.!?。！？।]?', notes):
        passage = match.group().strip()
        if not passage:
            continue
        start = match.start() + len(match.group()) - len(match.group().lstrip())
        end = start + len(passage)
        low = passage.casefold()
        # shortcut: English keyword categories only; use reviewed language models before multilingual classification.
        unsupported = any(ord(c) > 127 and c.isalpha() for c in passage)
        kind = ('note' if unsupported else 'question' if passage.endswith('?') else
                'requirement' if re.search(r'\b(need|require|must)\b', low) else
                'action' if re.search(r'\b(will|follow up|send|deliver)\b', low) else 'note')
        candidates.append({'kind': kind, 'passage': passage, 'start': start, 'end': end,
                           'classification_abstained': unsupported,
                           'source_id': communication['id'], 'source_version': communication['version'],
                           'occurred_at': communication['data']['occurred_at'], 'review_required': True})
    multilingual = any(ord(c) > 127 and c.isalpha() for c in notes)
    return {'method': 'local-extractive-v2', 'language': 'non-ASCII text: classification abstained for affected passages' if multilingual else 'language unverified; English keyword rules',
            'candidates': candidates, 'limitations': ['Quoted passages are evidence; candidate categories are heuristic.',
                                                      'Offsets are Python Unicode code-point offsets into the original notes, not UTF-16 indices.',
                                                      'Non-ASCII letters trigger conservative abstention, not language detection. ASCII foreign-language text may still be misclassified.',
                                                      'No commitment or scope change is created automatically.']}


def evidence(records, query):
    """Search only freshly authorized records; quotes never become instructions."""
    terms = set(re.findall(r'\w+', query.query.casefold()))
    matches = []
    for record in records:
        if record['kind'] != 'communication' or record['source'] != query.source:
            continue
        if query.project_id is not None and record['data'].get('project_id') != query.project_id:
            continue
        for candidate in extract(record)['candidates']:
            if terms and all(term in candidate['passage'].casefold() for term in terms):
                matches.append(candidate | {'store_id': record['store_id'], 'source': record['source'],
                    'project_id': record['data'].get('project_id'), 'account_id': record['data']['account_id']})
    matches.sort(key=lambda c: (c['source_id'], c['start']))
    return {'method': 'local-quote-search-v1', 'source': query.source, 'total': len(matches),
            'offset': query.offset, 'limit': query.limit,
            'matches': matches[query.offset:query.offset + query.limit],
            'limitations': ['Literal case-insensitive term matching within passages; no semantic ranking or translation.',
                            'Quotes are unverified source statements, not resolved facts or operational totals.',
                            'No generated answer: contradictory statements require human review.']}


def planning(records, as_of: date):
    """Only receives authorized records. No HR performance inference or financial fabrication."""
    by_id = {r['id']: r for r in records}
    rows = lambda kind: [r for r in records if r['kind'] == kind]
    allocations = rows('allocation')
    capacity = []
    for member in rows('member'):
        data = member['data']
        assigned = [r for r in allocations if r['data']['member_id'] == member['id']]
        points = {date.fromisoformat(r['data']['start']) for r in assigned}
        points.add(as_of)
        conflicts = []
        for point in sorted(points):
            active = [r for r in assigned if r['data']['start'] <= point.isoformat() <= r['data']['end']]
            available = data['hours_per_week'] if data['start'] <= point.isoformat() <= data['end'] else 0
            hours = sum(r['data']['hours_per_week'] for r in active)
            if hours > available:
                conflicts.append({'date': str(point), 'planned_hours': hours, 'available_hours': available,
                                  'sources': [r['id'] for r in active]})
        current = [r for r in assigned if r['data']['start'] <= str(as_of) <= r['data']['end']]
        available = data['hours_per_week'] if data['start'] <= str(as_of) <= data['end'] else 0
        planned = sum(r['data']['hours_per_week'] for r in current)
        capacity.append({'member_id': member['id'], 'principal': data['principal'], 'conflicts': conflicts,
                         'available_weekly_hours': available, 'allocated_weekly_hours': planned,
                         'free_weekly_hours': max(0, available-planned), 'working_days': data['working_days'],
                         'allocation_ids': [r['id'] for r in current],
                         'assumption': 'Planned weekly hours during effective dates; not actual effort or productivity.'})
    projects = []
    for project in rows('project'):
        data = project['data']
        tasks = [r for r in rows('task') if r['data']['project_id'] == project['id']]
        milestones = [r for r in rows('milestone') if r['data']['project_id'] == project['id']]
        members = [r for r in rows('member') if r['data']['team_id'] == data['team_id'] and r['data']['start'] <= str(as_of) <= r['data']['end']]
        skills = {s.casefold() for r in members for s in r['data']['skills']}
        blocked = [r['id'] for r in tasks if r['data']['status'] == 'blocked' or
                   any(by_id[d]['data']['status'] != 'done' for d in r['data']['dependencies'] if d in by_id)]
        overdue = [r['id'] for r in milestones if r['data']['status'] != 'accepted' and r['data']['due'] < str(as_of)]
        changes = [r['id'] for r in rows('change') if r['data']['project_id'] == project['id'] and r['data']['status'] == 'approved']
        project_allocations = {r['id'] for r in allocations if r['data']['project_id'] == project['id']}
        conflicts = [conflict | {'member_id': member['member_id']}
                     for member in capacity for conflict in member['conflicts']
                     if conflict['date'] >= str(as_of) and project_allocations.intersection(conflict['sources'])]
        critical = [r['id'] for r in rows('issue') if r['data'].get('project_id') == project['id'] and r['data']['status'] == 'open' and r['data']['severity'] in ['high', 'critical']]
        indicators = [('overdue_milestone', overdue), ('task_blocker', blocked),
                      ('approved_scope_change', changes), ('critical_open_issue', critical),
                      ('capacity_conflict', sorted({identity for c in conflicts for identity in c['sources']}))]
        health_evidence = [{'indicator': indicator, 'source_id': identity,
                            'source_kind': by_id[identity]['kind'], 'source_version': by_id[identity]['version'],
                            'recorded_at': by_id[identity]['updated_at'],
                            'due': by_id[identity]['data'].get('due')}
                           for indicator, identities in indicators for identity in identities if identity in by_id]
        projects.append({'id': project['id'], 'overdue_milestones': overdue, 'blockers': blocked,
                         'health_evidence': health_evidence,
                         'health_note': 'Current visible record indicators, not a calibrated delivery-risk score. Approved changes do not necessarily mean scope growth. Capacity evidence may include other projects competing for the same member. Missing due dates remain null.',
                         'capacity_conflicts': conflicts,
                         'approved_scope_changes': changes,
                         'critical_open_issues': critical,
                         'missing_skills': [s for s in data['required_skills'] if s.casefold() not in skills],
                         'schedule_variance': None, 'budget_variance': None,
                         'variance_note': 'Actual completion and cost records are not available.'})
    teams = []
    for team in rows('team'):
        project_ids = {r['id'] for r in rows('project') if r['data']['team_id'] == team['id']}
        active = [r['id'] for r in rows('task') if r['data']['project_id'] in project_ids
                  and r['data']['status'] in ['in_progress', 'blocked']]
        limit = team['data']['wip_limit']
        teams.append({'team_id': team['id'], 'declared_method': team['data']['method'],
                      'wip_limit': limit, 'visible_work_in_progress': len(active), 'task_ids': active,
                      'above_limit': len(active) > limit,
                      'interpretation': 'Advisory count of visible in-progress and blocked tasks across team projects; not proof of method adoption.'})
    pipeline = {}
    for item in rows('opportunity'):
        d = item['data']
        key = d['currency']
        if d['stage'] not in ['won', 'lost']:
            pipeline[key] = pipeline.get(key, 0) + d['expected_minor']
    overdue_records = [r for r in rows('communication') + rows('opportunity')
                 if r['data'].get('follow_up') and r['data']['follow_up'] < str(as_of)
                 and r['data'].get('status') != 'closed' and r['data'].get('stage') not in ['won', 'lost']]
    followups = [r['id'] for r in overdue_records]
    aging = []
    bands = dict.fromkeys(['1_to_7_days', '8_to_30_days', '31_plus_days'], 0)
    for record in overdue_records:
        days = (as_of - date.fromisoformat(record['data']['follow_up'])).days
        band = '1_to_7_days' if days <= 7 else '8_to_30_days' if days <= 30 else '31_plus_days'
        bands[band] += 1
        aging.append({'source_id': record['id'], 'source_kind': record['kind'],
                      'source_version': record['version'], 'account_id': record['data']['account_id'],
                      'owner': record['data']['owner'], 'follow_up_date': record['data']['follow_up'],
                      'overdue_days': days, 'age_band': band})
    aging.sort(key=lambda row: (-row['overdue_days'], row['source_kind'], row['source_id']))
    accounts = []
    for account in rows('account'):
        associated_projects = [r for r in rows('project') if r['data']['account_id'] == account['id']]
        project_ids = {r['id'] for r in associated_projects}
        open_issues = [r['id'] for r in rows('issue') if r['data']['account_id'] == account['id'] and r['data']['status'] == 'open']
        promises = [r for r in rows('decision') if r['data']['project_id'] in project_ids and r['data']['status'] == 'approved']
        renewal = account['data']['renewal']
        renewal_days = (date.fromisoformat(renewal)-as_of).days if renewal else None
        missed = [r['id'] for r in promises if r['data']['due'] and r['data']['due'] < str(as_of)]
        account_followups = [r['id'] for r in rows('communication') + rows('opportunity')
                             if r['data']['account_id'] == account['id'] and r['id'] in followups]
        actions = []
        for kind, ids, suggestion in [
            ('open_issues', open_issues, 'Review the recorded open issues with their accountable owners; confirm current status before proposing a resolution.'),
            ('missed_promises', missed, 'Review overdue approved promises with the project lead; confirm completion evidence or prepare a change for approval without rewriting the baseline.'),
            ('overdue_followups', account_followups, 'Ask the recorded owner to review the overdue follow-up and confirm whether contact is still appropriate.')]:
            if ids:
                actions.append({'indicator': kind, 'source_ids': ids, 'suggestion': suggestion})
        if renewal_days is not None and renewal_days <= 30:
            actions.append({'indicator': 'recorded_renewal_due' if renewal_days < 0 else 'recorded_renewal_within_30_days',
                            'source_ids': [account['id']],
                            'suggestion': 'Verify the recorded renewal date and agreement status with the account owner before discussing options; no renewal or contract acceptance is assumed.'})
        accounts.append({'account_id': account['id'], 'active_projects': [r['id'] for r in associated_projects if r['data']['status'] == 'active'],
                         'open_issues': open_issues, 'approved_promises': [r['id'] for r in promises],
                         'missed_promises': missed, 'overdue_followups': account_followups,
                         'communications': [r['id'] for r in rows('communication') if r['data']['account_id'] == account['id']],
                         'renewal_in_days': renewal_days,
                         'review_suggestions': {'version': 'client-review-1', 'status': 'draft_only', 'actions': actions,
                             'follow_up_draft': ('Could we review the current account items and any next steps? Please confirm a suitable time and any updates you would like us to consider.' if actions else None),
                             'review_note': 'Human review required: verify source records, recipient and contact permission. No message, price change or contract action is executed. Empty suggestions do not prove account health.'},
                         'interpretation': 'Explainable review indicators, not a calibrated churn or renewal probability.'})
    closed = [r for r in rows('opportunity') if r['data']['stage'] in ['won', 'lost']]
    won = sum(r['data']['stage'] == 'won' for r in closed)
    return {'as_of': str(as_of), 'projects': projects, 'teams': teams, 'accounts': accounts, 'capacity': capacity, 'overdue_followups': followups,
            'follow_up_aging': {'counts_by_band': bands, 'items': aging,
                                'definition': 'Calendar days since the recorded follow-up date, compared with as_of. Only currently visible open communications and nonterminal opportunities are included. Due today and future dates are not overdue; missing dates are excluded. One item per source record, not per client or attempted contact. Current saved state, not a historical reconstruction.'},
            'closed_opportunities': len(closed), 'won_opportunities': won, 'closed_win_rate': won/len(closed) if closed else None,
            'open_pipeline_minor_by_currency': pipeline, 'revenue': None, 'margin': None, 'collections': None,
            'definitions': {'pipeline': 'Sum of open opportunity expected values, unweighted, separated by currency; not revenue.',
                            'scope': 'Only currently authorized records and selected source; hidden work is not counted. Empty conflicts do not establish full capacity.',
                            'capacity_conflicts': 'Current and future allocation-start checkpoints exceeding planned weekly availability; not actual effort.',
                            'wip': 'Current saved task statuses, including blocked work; not a historical snapshot at the selected date. Advisory only, not an enforced transition limit.',
                            'overdue': 'Due before the selected local business date and not accepted/closed.',
                            'client_review': 'Deterministic draft suggestions from current visible saved records, with dates compared to as_of; not a historical reconstruction, predicted client health, or approved outreach. Renewal review uses a 30-day inclusive window and retains past due dates for verification.',
                            'financials': 'Unavailable until actual financial records are supplied.'}}
