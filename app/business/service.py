"""Scope, references and workflow transitions are checked inside the write transaction."""
import hashlib
import json
from fastapi import HTTPException
from app.business.contracts import SCHEMAS, Mutation, DEFAULT_STAGES
from app.business.store import connect, now, record

MANAGERS = {'ADMIN', 'MANAGEMENT', 'STORE_MANAGER'}
REFERENCES = {'account_id': 'account', 'team_id': 'team', 'project_id': 'project',
              'milestone_id': 'milestone', 'member_id': 'member', 'communication_id': 'communication',
              'opportunity_id': 'opportunity', 'proposal_id': 'proposal', 'pipeline_id': 'pipeline'}


def fail(message, status=422):
    raise HTTPException(status, message)


def scoped(db, ctx):
    if ctx.role.value == 'ADMIN':
        result = db.execute('SELECT * FROM business_records ORDER BY created_at,id')
    elif ctx.store_ids:
        result = db.execute('SELECT * FROM business_records WHERE store_id IN (' + ','.join('?' for _ in ctx.store_ids) + ') ORDER BY created_at,id', ctx.store_ids)
    else:
        return []
    records = [record(r) for r in result]
    role = ctx.role.value
    if role in MANAGERS:
        return records
    if role == 'HR_ADMIN':
        return [r for r in records if r['kind'] in ['team', 'member', 'allocation', 'project']]
    if role not in ['TEAM_LEAD', 'EMPLOYEE']:
        return []
    teams = {r['id'] for r in records if r['kind'] == 'team' and r['data']['lead'] == ctx.principal_id}
    projects = {r['id'] for r in records if r['kind'] == 'project' and
                (r['data']['lead'] == ctx.principal_id or r['data']['team_id'] in teams)} if role == 'TEAM_LEAD' else set()
    owned_tasks = {r['id'] for r in records if r['kind'] == 'task' and r['data']['owner'] == ctx.principal_id}
    task_projects = {r['data']['project_id'] for r in records if r['id'] in owned_tasks}
    if role == 'EMPLOYEE':
        # Only personal tasks and milestones; project scope/budget and client notes stay private.
        return [r for r in records if r['id'] in owned_tasks or
                (r['kind'] == 'milestone' and r['data']['project_id'] in task_projects) or
                (r['kind'] == 'member' and r['data']['principal'] == ctx.principal_id)]
    related_teams = teams | {r['data']['team_id'] for r in records if r['id'] in projects}
    accounts = {r['data']['account_id'] for r in records if r['id'] in projects}
    return [r for r in records if r['id'] in projects | related_teams | accounts or
            r['data'].get('project_id') in projects or
            (r['kind'] == 'member' and r['data']['team_id'] in related_teams)]


def permitted(ctx, kind, data, old=None):
    if ctx.role.value in MANAGERS:
        return
    if ctx.role.value == 'HR_ADMIN' and kind == 'member':
        return
    if ctx.role.value == 'TEAM_LEAD' and kind in ['project', 'task', 'milestone', 'allocation', 'communication', 'decision', 'change', 'deliverable', 'issue', 'requirement', 'artifact']:
        if kind == 'project' and data['lead'] != ctx.principal_id:
            fail('Only the assigned lead may manage this project', 403)
        return
    if ctx.role.value == 'EMPLOYEE' and kind == 'task' and old and old['data']['owner'] == ctx.principal_id:
        if {k: v for k, v in data.items() if k != 'status'} == {k: v for k, v in old['data'].items() if k != 'status'}:
            return
    fail('Your role cannot change this record', 403)


class Service:
    def __init__(self, path):
        self.path = path

    def list(self, ctx):
        with connect(self.path) as db:
            return scoped(db, ctx)

    def history(self, ctx, identity):
        with connect(self.path) as db:
            if identity not in {r['id'] for r in scoped(db, ctx)}:
                fail('Record not available in your scope', 404)
            if ctx.role.value == 'EMPLOYEE':
                fail('Revision history requires a planning lead', 403)
            return [dict(r) | {'snapshot': json.loads(r['snapshot'])} for r in db.execute(
                'SELECT version,actor,reason,at,snapshot FROM business_history WHERE id=? ORDER BY version', (identity,))]

    def save(self, ctx, kind, identity, body: Mutation):
        if kind not in SCHEMAS:
            fail('Unknown record type')
        data = SCHEMAS[kind].model_validate(body.data).model_dump(mode='json')
        digest = hashlib.sha256(json.dumps([kind, identity, body.model_dump(mode='json')], sort_keys=True).encode()).hexdigest()
        with connect(self.path, write=True) as db:
            visible = {r['id']: r for r in scoped(db, ctx)}
            old = record(db.execute('SELECT * FROM business_records WHERE id=?', (identity,)).fetchone())
            if ctx.role.value != 'ADMIN' and body.store_id not in ctx.store_ids:
                fail('Store is outside your scope', 403)
            if old and identity not in visible:
                fail('Record not available in your scope', 404)
            if old and (old['kind'] != kind or old['store_id'] != body.store_id or old['source'] != body.source):
                fail('Type, store and provenance cannot be rewritten')
            if old and any(data.get(k) != old['data'].get(k) for k in REFERENCES if k in data):
                fail('Retain linked parent records to preserve historical scope; create a new record for a different parent')
            permitted(ctx, kind, data, old)
            receipt = db.execute('SELECT * FROM business_receipts WHERE actor=? AND operation=?',
                                 (ctx.principal_id, body.operation_id)).fetchone()
            if receipt:
                if receipt['digest'] != digest:
                    fail('Operation ID already used for different content', 409)
                return json.loads(receipt['response'])
            if (old['version'] if old else 0) != body.expected_version:
                fail('This record changed. Reload before saving.', 409)
            links = []
            reference_scope = visible.copy()
            if ctx.role.value == 'EMPLOYEE' and old:
                # An employee can only change their own task status; retain validated private parent links.
                for field in REFERENCES:
                    parent_id = old['data'].get(field)
                    if parent_id:
                        reference_scope[parent_id] = record(db.execute('SELECT * FROM business_records WHERE id=?', (parent_id,)).fetchone())
            for field, target_kind in REFERENCES.items():
                if not data.get(field):
                    continue
                parent = reference_scope.get(data[field])
                if not parent or parent['kind'] != target_kind or parent['store_id'] != body.store_id or parent['source'] != body.source:
                    fail('Linked record must exist in the same authorized store and source')
                links.append((identity, parent['id'], field))
            project = reference_scope.get(data.get('project_id'))
            if project:
                if data.get('account_id') and data['account_id'] != project['data']['account_id']:
                    fail('Project and account must match')
                for field in ['milestone_id', 'communication_id']:
                    if data.get(field) and reference_scope[data[field]]['data'].get('project_id') != project['id']:
                        fail('Evidence and milestone must belong to this project')
            if kind == 'project':
                if old and data['baseline_scope'] != old['data']['baseline_scope']:
                    fail('Record scope changes separately; retain the original baseline')
                if old and any(data[k] != old['data'][k] for k in ['baseline_due', 'budget_minor', 'currency', 'account_id', 'team_id']):
                    fail('Retain baseline dates, budget, team and account; use a reviewed change record')
                if data['chosen_method'] and not data['method_reason'].strip():
                    fail('A method choice requires a recorded reason')
            if kind == 'task':
                if old and old['data']['status'] == 'done' and data['status'] != 'done':
                    dependents = db.execute('SELECT r.data FROM business_links l JOIN business_records r ON r.id=l.child WHERE l.parent=? AND l.relation=?', (identity, 'dependency'))
                    if any(json.loads(row['data'])['status'] == 'done' for row in dependents):
                        fail('Reopen completed dependent tasks before reopening this prerequisite')
                # All dependencies are same-project tasks; traversal rejects cycles before insertion.
                for dep in data['dependencies']:
                    parent = visible.get(dep)
                    if ctx.role.value == 'EMPLOYEE' and old and dep in old['data']['dependencies']:
                        parent = record(db.execute('SELECT * FROM business_records WHERE id=?', (dep,)).fetchone())
                    if not parent or parent['kind'] != 'task' or parent['data']['project_id'] != data['project_id']:
                        fail('Dependency must be an authorized task in this project')
                    todo, seen = [dep], set()
                    while todo:
                        current = todo.pop()
                        if current == identity:
                            fail('Task dependency cycle')
                        if current not in seen:
                            seen.add(current)
                            todo.extend(visible.get(current, {}).get('data', {}).get('dependencies', []))
                    links.append((identity, dep, 'dependency'))
                    if data['status'] == 'done' and parent['data']['status'] != 'done':
                        fail('Complete dependencies before this task')
                members = [r for r in visible.values() if r['kind'] == 'member' and
                           r['data']['team_id'] == project['data']['team_id'] and r['data']['principal'] == data['owner'] and
                           r['data']['start'] <= data['due'] <= r['data']['end']]
                if not members and ctx.role.value != 'EMPLOYEE':
                    fail('Task owner needs team membership effective on the due date')
            if kind == 'allocation':
                member = visible[data['member_id']]['data']
                if member['team_id'] != project['data']['team_id'] or not member['start'] <= data['start'] <= data['end'] <= member['end']:
                    fail('Allocation must fit the project team and member availability dates')
            if kind == 'member' and old and any(data[k] != old['data'][k] for k in ['team_id', 'principal', 'start', 'end', 'employee_id']):
                fail('Retain membership identity and effective dates; add a new dated membership')
            if kind == 'member' and not old:
                overlaps = [r for r in visible.values() if r['kind'] == 'member' and r['data']['principal'] == data['principal']
                            and r['data']['start'] <= data['end'] and data['start'] <= r['data']['end']]
                if overlaps:
                    fail('Overlapping availability would double-count capacity; use the existing membership')
            if kind == 'pipeline' and old and data['stages'] != old['data']['stages']:
                if db.execute("SELECT 1 FROM business_links WHERE parent=? AND relation='pipeline_id'", (identity,)).fetchone():
                    fail('Used pipeline stages are retained for history; create a new pipeline for a different process')
            if kind == 'opportunity':
                stages = visible[data['pipeline_id']]['data']['stages'] if data['pipeline_id'] else DEFAULT_STAGES
                if data['stage'] not in stages + ['lost']:
                    fail('Choose a stage from this opportunity pipeline')
                previous = old['data']['stage'] if old else 'enquiry'
                if not old and data['stage'] != 'enquiry':
                    fail('New opportunities start at enquiry')
                if previous in ['won', 'lost'] and data['stage'] != previous:
                    fail('Closed opportunities retain their closure; create a new enquiry')
                if data['stage'] != 'lost' and previous != 'lost' and stages.index(data['stage']) > stages.index(previous) + 1:
                    fail('Review each pipeline stage in order')
                if data['stage'] in ['won', 'lost'] and not data['closure_reason'].strip():
                    fail('Closure requires a reason')
            if kind == 'issue' and data['status'] == 'resolved' and not data['resolution'].strip():
                fail('Resolved issues need a resolution')
            if kind == 'proposal' and data['currency'] != visible[data['opportunity_id']]['data']['currency']:
                fail('Proposal and opportunity currencies must match')
            if kind == 'agreement':
                proposal = visible[data['proposal_id']]
                opportunity = visible.get(proposal['data']['opportunity_id'])
                if not opportunity or opportunity['data']['account_id'] != data['account_id']:
                    fail('Agreement account must match the proposal opportunity')
                if data['status'] == 'externally_executed' and proposal['data']['status'] != 'approved':
                    fail('Record reviewed proposal approval before an externally executed agreement')
            at = now()
            result = {'id': identity, 'kind': kind, 'store_id': body.store_id, 'source': body.source,
                      'version': body.expected_version + 1, 'data': data,
                      'created_at': old['created_at'] if old else at, 'updated_at': at}
            db.execute('INSERT INTO business_records VALUES(?,?,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET version=excluded.version,data=excluded.data,updated_at=excluded.updated_at',
                       (identity, kind, body.store_id, body.source, result['version'], json.dumps(data), result['created_at'], at))
            db.execute('DELETE FROM business_links WHERE child=?', (identity,))
            db.executemany('INSERT INTO business_links VALUES(?,?,?)', links)
            db.execute('INSERT INTO business_history(id,version,actor,reason,at,snapshot) VALUES(?,?,?,?,?,?)',
                       (identity, result['version'], ctx.principal_id, body.reason, at, json.dumps(result)))
            db.execute('INSERT INTO business_receipts VALUES(?,?,?,?)', (ctx.principal_id, body.operation_id, digest, json.dumps(result)))
            return result
