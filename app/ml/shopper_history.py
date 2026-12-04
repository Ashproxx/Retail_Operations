"""Local, append-only supplied shopper history and human-reviewed follow-up.

Declared business availability is not server ingestion time. No anonymous identities,
outreach, operational ledger writes, inferred permissions or causal claims.
"""
from datetime import date, timedelta
import json
import uuid

from fastapi import HTTPException
from pydantic import Field, model_validator
from typing import Literal

from app.api.schemas import Contract, Role
from app.live_demo.config import TZ, instant
from app.live_demo.store import connect, state
from app.ml.customer_segments import SegmentInput, segment, changes
from app.ml.registry import fingerprint
from app.security.policy import AccessDenied

ROLES = {Role.ADMIN, Role.MANAGEMENT, Role.STORE_MANAGER}
SAFE = 2**53-1
SCHEMA = """
CREATE TABLE IF NOT EXISTS shopper_schema(version INTEGER PRIMARY KEY CHECK(version=1));
INSERT OR IGNORE INTO shopper_schema VALUES(1);
CREATE TABLE IF NOT EXISTS shopper_scopes(id TEXT PRIMARY KEY,store_id TEXT NOT NULL,currency TEXT NOT NULL,source TEXT NOT NULL,revision INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS shopper_imports(id TEXT PRIMARY KEY,scope_id TEXT NOT NULL REFERENCES shopper_scopes(id),revision INTEGER NOT NULL,payload TEXT NOT NULL CHECK(json_valid(payload)),UNIQUE(scope_id,revision));
CREATE TABLE IF NOT EXISTS shopper_customers(scope_id TEXT NOT NULL REFERENCES shopper_scopes(id),id TEXT NOT NULL,payload TEXT NOT NULL CHECK(json_valid(payload)),import_id TEXT NOT NULL REFERENCES shopper_imports(id),PRIMARY KEY(scope_id,id));
CREATE TABLE IF NOT EXISTS shopper_events(scope_id TEXT NOT NULL REFERENCES shopper_scopes(id),id TEXT NOT NULL,payload TEXT NOT NULL CHECK(json_valid(payload)),import_id TEXT NOT NULL REFERENCES shopper_imports(id),PRIMARY KEY(scope_id,id));
CREATE TABLE IF NOT EXISTS shopper_snapshots(id TEXT PRIMARY KEY,scope_id TEXT NOT NULL REFERENCES shopper_scopes(id),at TEXT NOT NULL,cutoff TEXT NOT NULL,rules_sha256 TEXT NOT NULL,history_start TEXT NOT NULL,payload TEXT NOT NULL CHECK(json_valid(payload)));
CREATE TABLE IF NOT EXISTS shopper_actions(id TEXT PRIMARY KEY,scope_id TEXT NOT NULL REFERENCES shopper_scopes(id),snapshot_id TEXT NOT NULL REFERENCES shopper_snapshots(id),customer_id TEXT NOT NULL,revision INTEGER NOT NULL,payload TEXT NOT NULL CHECK(json_valid(payload)),UNIQUE(snapshot_id,customer_id));
CREATE TABLE IF NOT EXISTS shopper_action_history(action_id TEXT NOT NULL REFERENCES shopper_actions(id),revision INTEGER NOT NULL,payload TEXT NOT NULL CHECK(json_valid(payload)),PRIMARY KEY(action_id,revision));
CREATE TABLE IF NOT EXISTS shopper_receipts(actor TEXT NOT NULL,operation TEXT NOT NULL,digest TEXT NOT NULL,response TEXT NOT NULL,PRIMARY KEY(actor,operation));
CREATE INDEX IF NOT EXISTS shopper_snapshot_scope ON shopper_snapshots(scope_id,cutoff);
CREATE INDEX IF NOT EXISTS shopper_action_scope ON shopper_actions(scope_id);
CREATE INDEX IF NOT EXISTS shopper_history_date ON shopper_action_history(json_extract(payload,'$.at'));
"""


class Operation(Contract):
    operation_id: str = Field(min_length=1, max_length=128)
    reason: str = Field(min_length=1, max_length=1000)

    @model_validator(mode='after')
    def nonblank(self):
        if not self.reason.strip() or not self.operation_id.strip():
            raise ValueError('Reason and operation ID must not be blank')
        return self


class Import(Operation):
    history: SegmentInput
    expected_revision: int = Field(ge=0, strict=True)
    complete_from: date | None = None
    complete_through: date | None = None

    @model_validator(mode='after')
    def coverage(self):
        if (self.complete_from is None) != (self.complete_through is None):
            raise ValueError('Supply both coverage dates or neither')
        if self.complete_from and not self.complete_from <= self.complete_through <= self.history.cutoff:
            raise ValueError('Coverage must end by the supplied cutoff')
        return self


class Snapshot(Operation):
    scope_id: str = Field(min_length=1, max_length=128)
    expected_revision: int = Field(ge=1, strict=True)
    cutoff: date
    history_start: date
    recent_days: int = Field(default=30, ge=1, le=3650, strict=True)
    repeat_orders: int = Field(default=3, ge=2, le=SAFE, strict=True)
    high_value_minor: int = Field(gt=0, le=SAFE, strict=True)


class Review(Operation):
    command: Literal['propose', 'approve', 'reject', 'complete', 'evaluate']
    id: str | None = Field(default=None, max_length=128)
    expected_revision: int = Field(default=0, ge=0, strict=True)
    snapshot_id: str | None = Field(default=None, max_length=128)
    customer_id: str | None = Field(default=None, max_length=128)
    horizon_days: int = Field(default=30, ge=1, le=90, strict=True)
    owner: str | None = Field(default=None, max_length=128)
    identity_verified: bool = Field(default=False, strict=True)
    prediction_batch_id: str | None = Field(default=None, max_length=128)


def encode(value):
    return json.dumps(value, sort_keys=True, allow_nan=False)


def permitted(ctx, store=None):
    if ctx.role not in ROLES:
        raise AccessDenied('Shopper history requires management access')
    if store is not None and ctx.role != Role.ADMIN and store not in ctx.store_ids:
        raise AccessDenied('Store is outside your access scope')


def owners(grants, store, now):
    return sorted({g.principal_id for g in grants if (g.expires_at is None or g.expires_at > now)
                   and g.role in ROLES and (g.role == Role.ADMIN or store in g.store_ids)})


def migrate(path):
    with connect(path) as db:
        state(db, 'config')
        triggers = ''
        for table in ['shopper_imports', 'shopper_customers', 'shopper_events', 'shopper_snapshots', 'shopper_action_history', 'shopper_receipts']:
            for command in ['UPDATE', 'DELETE']:
                triggers += f"CREATE TRIGGER IF NOT EXISTS {table}_no_{command.lower()} BEFORE {command} ON {table} BEGIN SELECT RAISE(ABORT,'Shopper evidence is immutable'); END;"
        db.executescript('BEGIN IMMEDIATE;' + SCHEMA + triggers)
        db.commit()


def ready(db):
    return bool(db.execute("SELECT 1 FROM sqlite_master WHERE name='shopper_schema'").fetchone())


def require(db):
    if not ready(db):
        raise HTTPException(503, 'Initialize shopper storage with init-shoppers before saving history.')


def scope(db, ctx, identity):
    row = db.execute('SELECT * FROM shopper_scopes WHERE id=?', (identity,)).fetchone()
    if row is None:
        raise HTTPException(404, 'Shopper scope not found')
    permitted(ctx, row['store_id'])
    return dict(row)


def receipt(db, ctx, body):
    row = db.execute('SELECT digest,response FROM shopper_receipts WHERE actor=? AND operation=?',
                     (ctx.principal_id, body['operation_id'])).fetchone()
    if row:
        if row['digest'] != fingerprint(body):
            raise HTTPException(409, 'This operation ID already has different content.')
        return json.loads(row['response'])


def save_receipt(db, ctx, body, result):
    db.execute('INSERT INTO shopper_receipts VALUES(?,?,?,?)',
               (ctx.principal_id, body['operation_id'], fingerprint(body), encode(result)))
    return result


def history_input(db, s, parameters, revision=None):
    revision = s['revision'] if revision is None else revision
    def records(table):
        return [json.loads(r[0]) for r in db.execute(f'SELECT t.payload FROM {table} t JOIN shopper_imports i ON i.id=t.import_id WHERE t.scope_id=? AND i.revision<=? ORDER BY t.id', (s['id'], revision))]
    customers, events = records('shopper_customers'), records('shopper_events')
    return SegmentInput.model_validate({k: s[k] for k in ['store_id', 'currency', 'source']} | parameters | {'customers': customers, 'events': events})


def safe_report(body):
    if any(v > SAFE for v in [body.high_value_minor, body.repeat_orders, *(e.amount_minor for e in body.events)]):
        raise ValueError('Unsafe website integer')
    result = segment(body)
    if any(r['net_monetary_minor'] > SAFE for r in result['assignments']):
        raise ValueError('Unsafe website total')
    return result


def closed_cutoff(cutoff, now):
    if cutoff >= now.astimezone(TZ).date():
        raise HTTPException(422, 'Choose a completed business day before today for the snapshot cutoff.')


def snapshot(db, s, ctx, parameters, reason, now):
    body = history_input(db, s, parameters)
    closed_cutoff(body.cutoff, now)
    report = safe_report(body)
    prior = db.execute('SELECT payload FROM shopper_snapshots WHERE scope_id=? AND cutoff<? AND rules_sha256=? AND history_start=? ORDER BY cutoff DESC,rowid DESC LIMIT 1',
                       (s['id'], str(body.cutoff), report['rules_sha256'], str(body.history_start))).fetchone()
    if prior:
        report['changes'] = changes(json.loads(prior[0])['report']['payload'], report)
    imports = [json.loads(r[0]) for r in db.execute('SELECT payload FROM shopper_imports WHERE scope_id=? ORDER BY revision', (s['id'],))]
    saved = {'id': uuid.uuid4().hex, 'scope_id': s['id'], 'revision': s['revision'], 'created_at': now.isoformat(),
             'actor': ctx.principal_id, 'reason': reason, 'report': {'payload': report, 'sha256': fingerprint(report)},
             'import_ids': [r['id'] for r in imports],
             'availability_note': 'Retrospective supplied history. known_on is caller-declared; import timestamps record actual local ingestion. Historical availability and completeness are not independently verified.'}
    if len(encode(saved).encode('utf-8')) > 10_000_000:
        raise HTTPException(413, 'Saved snapshot exceeds 10 MB. Use a smaller supplied scope.')
    db.execute('INSERT INTO shopper_snapshots VALUES(?,?,?,?,?,?,?)', (saved['id'], s['id'], now.isoformat(), str(body.cutoff), report['rules_sha256'], str(body.history_start), encode(saved)))
    return saved


def snapshot_input(db, ctx, identity):
    saved = get_snapshot(db, ctx, identity)
    report = saved['report']['payload']
    s = scope(db, ctx, saved['scope_id'])
    body = history_input(db, s, {k: report[k] for k in ['cutoff','history_start']} | {k: report['rules'][k] for k in ['recent_days','repeat_orders','high_value_minor']}, saved['revision'])
    if segment(body)['observed_sha256'] != report['observed_sha256']:
        raise HTTPException(409, 'Saved feature evidence no longer matches its source history.')
    return saved, body


def ingest(path, ctx, request, now):
    body = request.model_dump(mode='json')
    supplied = request.history
    permitted(ctx, supplied.store_id)
    closed_cutoff(supplied.cutoff, now)
    identity = fingerprint([supplied.store_id, supplied.currency, supplied.source])
    with connect(path, write=True) as db:
        require(db)
        retry = receipt(db, ctx, body | {'command': 'import'})
        if retry: return retry
        db.execute('INSERT OR IGNORE INTO shopper_scopes VALUES(?,?,?,?,0)', (identity, supplied.store_id, supplied.currency, supplied.source))
        s = scope(db, ctx, identity)
        if s['revision'] != request.expected_revision:
            raise HTTPException(409, 'Shopper history changed. Refresh its revision before importing.')
        s['revision'] += 1
        record = {'id': uuid.uuid4().hex, 'revision': s['revision'], 'actor': ctx.principal_id, 'imported_at': now.isoformat(),
                  'input_sha256': fingerprint(body['history']), 'reason': request.reason,
                  'complete_from': body['complete_from'], 'complete_through': body['complete_through'],
                  'coverage_note': 'Importer-declared complete purchase/refund coverage; not independently verified.'}
        db.execute('INSERT INTO shopper_imports VALUES(?,?,?,?)', (record['id'], identity, s['revision'], encode(record)))
        counts = {}
        for table, rows, key in [('shopper_customers', supplied.customers, 'customer_id'), ('shopper_events', supplied.events, 'event_id')]:
            added = 0
            for row in rows:
                data = row.model_dump(mode='json')
                if row.known_on > now.astimezone(TZ).date():
                    raise HTTPException(422, 'Future-dated known_on values cannot be imported.')
                previous = db.execute(f'SELECT payload FROM {table} WHERE scope_id=? AND id=?', (identity, data[key])).fetchone()
                if previous and json.loads(previous[0]) != data:
                    raise HTTPException(409, 'An existing shopper or event ID has conflicting content. Stored evidence was not overwritten.')
                if not previous:
                    db.execute(f'INSERT INTO {table} VALUES(?,?,?,?)', (identity, data[key], encode(data), record['id']))
                    added += 1
            if db.execute(f'SELECT COUNT(*) FROM {table} WHERE scope_id=?', (identity,)).fetchone()[0] > 100000:
                raise HTTPException(413, 'A shopper scope supports at most 100,000 customers and events each.')
            counts[table.removeprefix('shopper_')] = {'added': added, 'duplicates': len(rows)-added}
        parameters = {k: body['history'][k] for k in ['cutoff', 'history_start', 'recent_days', 'repeat_orders', 'high_value_minor']}
        # Validate the entire merged history, including records beyond this snapshot's cutoff.
        safe_report(history_input(db, s, parameters | {'cutoff': str(now.astimezone(TZ).date()), 'history_start': '0001-01-01'}))
        db.execute('UPDATE shopper_scopes SET revision=? WHERE id=?', (s['revision'], identity))
        saved = snapshot(db, s, ctx, parameters, request.reason, now)
        return save_receipt(db, ctx, body | {'command': 'import'}, {'scope_id': identity, 'revision': s['revision'], 'snapshot_id': saved['id'], 'counts': counts})


def capture(path, ctx, request, now):
    permitted(ctx)
    body = request.model_dump(mode='json') | {'command': 'snapshot'}
    with connect(path, write=True) as db:
        require(db)
        s = scope(db, ctx, request.scope_id)
        retry = receipt(db, ctx, body)
        if retry: return retry
        if s['revision'] != request.expected_revision:
            raise HTTPException(409, 'Shopper history changed. Refresh before creating a snapshot.')
        saved = snapshot(db, s, ctx, {k: body[k] for k in ['cutoff', 'history_start', 'recent_days', 'repeat_orders', 'high_value_minor']}, request.reason, now)
        return save_receipt(db, ctx, body, {'snapshot_id': saved['id'], 'scope_id': s['id'], 'revision': s['revision']})


def get_snapshot(db, ctx, identity):
    row = db.execute('SELECT scope_id,payload FROM shopper_snapshots WHERE id=?', (identity,)).fetchone()
    if row is None: raise HTTPException(404, 'Shopper snapshot not found')
    scope(db, ctx, row['scope_id'])
    saved = json.loads(row['payload'])
    if fingerprint(saved['report']['payload']) != saved['report']['sha256']:
        raise HTTPException(409, 'Snapshot integrity check failed. Restore a verified backup.')
    return saved


def listing(path, ctx, kind='scopes', offset=0, limit=25):
    permitted(ctx)
    with connect(path) as db:
        if not ready(db): return {'configured': False, 'rows': [], 'total': 0}
        db.execute('BEGIN')
        where = '1=1' if ctx.role == Role.ADMIN else 's.store_id IN ('+','.join('?' for _ in ctx.store_ids)+')'
        args = [] if ctx.role == Role.ADMIN else list(ctx.store_ids)
        table = {'scopes': 'shopper_scopes', 'snapshots': 'shopper_snapshots', 'actions': 'shopper_actions'}[kind]
        join = '' if kind == 'scopes' else f'JOIN shopper_scopes s ON s.id=t.scope_id'
        from_sql = 'shopper_scopes s' if kind == 'scopes' else f'{table} t {join}'
        alias = 's' if kind == 'scopes' else 't'
        total = db.execute(f'SELECT COUNT(*) FROM {from_sql} WHERE {where}', args).fetchone()[0]
        rows = db.execute(f'SELECT {alias}.* FROM {from_sql} WHERE {where} ORDER BY {alias}.rowid DESC LIMIT ? OFFSET ?', [*args, limit, offset]).fetchall()
        result = []
        for row in rows:
            if kind == 'scopes': result.append(dict(row)); continue
            data = json.loads(row['payload'])
            if kind == 'snapshots':
                report = data['report']['payload']
                data = {k: data[k] for k in ['id', 'scope_id', 'revision', 'created_at', 'actor']} | {k: report[k] for k in ['store_id', 'currency', 'source', 'cutoff', 'history_start', 'rules', 'segment_sizes']} | {'shoppers': len(report['assignments'])}
            result.append(data)
        return {'configured': True, 'rows': result, 'total': total, 'offset': offset, 'limit': limit}


def read_snapshot(path, ctx, identity, offset=0, limit=25, export=False):
    permitted(ctx)
    with connect(path) as db:
        require(db)
        saved = get_snapshot(db, ctx, identity)
        if export: return saved
        report = saved['report']['payload']
        assignments = report.pop('assignments')
        delta = report.pop('changes', None)
        if delta:
            report['changes_summary'] = {k: len(delta[k]) for k in ['entered_customer_ids', 'absent_customer_ids', 'transitions']}
        saved['report'] = report
        return saved | {'rows': assignments[offset:offset+limit], 'total': len(assignments), 'offset': offset, 'limit': limit}


def observe(db, s, action, now):
    start, end = action['window_start'], action['window_end']
    result = {'status': 'pending', 'orders': None, 'net_monetary_minor': None, 'window_start': start, 'window_end': end,
              'observed_at': now.isoformat(), 'source': s['source'], 'scope_revision': s['revision'],
              'interpretation': 'Observed purchases after a manually recorded action. No control group or causal retention effect.', 'reason': 'Observation window is still open.'}
    if str(now.astimezone(TZ).date()) <= end: return result
    imports = [json.loads(r[0]) for r in db.execute('SELECT payload FROM shopper_imports WHERE scope_id=? ORDER BY revision DESC', (s['id'],))]
    # The latest declaration wins: a later incomplete import cannot inherit an old complete assertion.
    coverage = imports[0]
    if not coverage['complete_from'] or not coverage['complete_from'] <= start <= end <= coverage['complete_through']:
        return result | {'reason': 'Latest import does not declare complete purchase/refund coverage for this entire window.', 'coverage_import_id': coverage['id']}
    events = [json.loads(r[0]) for r in db.execute('SELECT payload FROM shopper_events WHERE scope_id=? ORDER BY id', (s['id'],))]
    events = [e for e in events if e['customer_id'] == action['customer_id'] and e['known_on'] <= str(now.astimezone(TZ).date())]
    sales = [e for e in events if e['kind'] == 'sale' and start <= e['occurred_on'] <= end]
    orders = {e['order_id'] for e in sales}
    refunds = [e for e in events if e['kind'] == 'refund' and e['order_id'] in orders and start <= e['occurred_on'] <= end]
    records = sales + refunds
    net = sum(e['amount_minor'] for e in sales)-sum(e['amount_minor'] for e in refunds)
    if net > SAFE: raise HTTPException(422, 'Observed net value exceeds exact website integer limits.')
    return result | {'status': 'observed', 'orders': len(orders), 'net_monetary_minor': net,
                     'coverage_import_id': coverage['id'], 'event_ids': [e['event_id'] for e in records], 'evidence_sha256': fingerprint(records),
                     'reason': 'Bounded observations under importer-declared coverage; refunds after the window are excluded. Completeness is not independently verified.'}


def review(path, ctx, request, now, grants=()):
    permitted(ctx)
    body = request.model_dump(mode='json')
    with connect(path, write=True) as db:
        require(db)
        if request.command == 'propose':
            saved = get_snapshot(db, ctx, request.snapshot_id)
            s = scope(db, ctx, saved['scope_id'])
            assignment = next((a for a in saved['report']['payload']['assignments'] if a['customer_id'] == request.customer_id), None)
            if assignment is None: raise HTTPException(422, 'Choose a shopper from this saved snapshot.')
            if request.expected_revision != 0: raise HTTPException(409, 'A new review starts at revision zero.')
            action = {'id': uuid.uuid4().hex, 'scope_id': s['id'], 'snapshot_id': saved['id'], 'customer_id': request.customer_id,
                      'store_id': s['store_id'], 'currency': s['currency'], 'source': s['source'], 'revision': 0, 'status': 'proposed',
                      'horizon_days': request.horizon_days, 'evidence': assignment, 'snapshot_sha256': saved['report']['sha256'],
                      'action': 'Review purchase history and any documented service issues. Any outreach requires a separate permission check; this application sends none.'}
            if request.prediction_batch_id:
                from app.ml.shopper_models import get_batch
                batch = get_batch(db, ctx, request.prediction_batch_id)
                prediction = next((p for p in batch['predictions'] if p['customer_id']==request.customer_id), None)
                if batch['snapshot_id'] != saved['id'] or not prediction or not prediction['flagged_for_review']:
                    raise HTTPException(422, 'Choose a flagged shopper from this snapshot prediction batch.')
                action['prediction'] = {'batch_id': batch['id'], 'model_id': batch['model_id'], 'method': batch['method'], 'model_sha256': batch['model_sha256'], 'row': prediction}
        else:
            row = db.execute('SELECT payload FROM shopper_actions WHERE id=?', (request.id,)).fetchone()
            if not row: raise HTTPException(404, 'Shopper review not found')
            action = json.loads(row[0]); s = scope(db, ctx, action['scope_id'])
        retry = receipt(db, ctx, body)
        if retry: return retry
        if action['revision'] != request.expected_revision: raise HTTPException(409, 'Review changed. Refresh before submitting again.')
        command = request.command
        if command == 'propose':
            if db.execute('SELECT 1 FROM shopper_actions WHERE snapshot_id=? AND customer_id=?', (request.snapshot_id, request.customer_id)).fetchone():
                raise HTTPException(409, 'This shopper already has a review for this snapshot.')
        elif command in ['approve', 'reject']:
            if action['status'] != 'proposed': raise HTTPException(409, 'Only proposed reviews can be approved or rejected.')
            if command == 'approve':
                if not request.identity_verified: raise HTTPException(422, 'Explicitly verify supplied identity and history before approval.')
                if request.owner not in owners(grants, s['store_id'], now): raise HTTPException(422, 'Select a current authorized management owner.')
                action.update(owner=request.owner, identity_verified=True)
            action['status'] = 'approved' if command == 'approve' else 'rejected'
        elif command == 'complete':
            if action['status'] != 'approved': raise HTTPException(409, 'Only approved reviews can be completed.')
            if action['owner'] not in owners(grants, s['store_id'], now): raise HTTPException(422, 'The assigned owner no longer has access.')
            if ctx.role != Role.ADMIN and ctx.principal_id != action['owner']: raise AccessDenied('Only the assigned owner or admin can record completion')
            start = now.astimezone(TZ).date()+timedelta(days=1)
            action.update(status='completed', completed_at=now.isoformat(), window_start=str(start), window_end=str(start+timedelta(days=action['horizon_days']-1)))
        elif command == 'evaluate':
            if action['status'] not in ['completed', 'evaluated']: raise HTTPException(409, 'Record completion before observing follow-up.')
            action['outcome'] = observe(db, s, action, now)
            action['status'] = 'evaluated' if action['outcome']['status'] == 'observed' else 'completed'
        action.update(revision=action['revision']+1, actor=ctx.principal_id, at=now.isoformat(), reason=request.reason, command=command)
        if command == 'propose':
            db.execute('INSERT INTO shopper_actions VALUES(?,?,?,?,?,?)', (action['id'], s['id'], action['snapshot_id'], action['customer_id'], action['revision'], encode(action)))
        else:
            db.execute('UPDATE shopper_actions SET revision=?,payload=? WHERE id=?', (action['revision'], encode(action), action['id']))
        db.execute('INSERT INTO shopper_action_history VALUES(?,?,?)', (action['id'], action['revision'], encode(action)))
        return save_receipt(db, ctx, body, action)


def action_history(path, ctx, identity, offset=0, limit=25):
    permitted(ctx)
    with connect(path) as db:
        require(db)
        row = db.execute('SELECT scope_id FROM shopper_actions WHERE id=?', (identity,)).fetchone()
        if not row: raise HTTPException(404, 'Shopper review not found')
        scope(db, ctx, row[0])
        rows = [json.loads(r[0]) for r in db.execute('SELECT payload FROM shopper_action_history WHERE action_id=? ORDER BY revision LIMIT ? OFFSET ?', (identity, limit, offset))]
        total = db.execute('SELECT COUNT(*) FROM shopper_action_history WHERE action_id=?', (identity,)).fetchone()[0]
        return {'rows': rows, 'total': total, 'offset': offset, 'limit': limit}


def daily(path, ctx, now):
    if ctx.role not in ROLES: return {'status': 'restricted', 'rows': [], 'total': 0}
    if path is None: return {'status': 'unconfigured', 'rows': [], 'total': 0}
    day = now.astimezone(TZ).date()-timedelta(days=1)
    with connect(path) as db:
        if not ready(db): return {'status': 'unconfigured', 'rows': [], 'total': 0}
        db.execute('BEGIN')
        where = "json_extract(h.payload,'$.at')>=? AND json_extract(h.payload,'$.at')<?"
        args = [instant(day, 0).isoformat(), instant(day+timedelta(days=1), 0).isoformat()]
        if ctx.role != Role.ADMIN:
            where += ' AND s.store_id IN ('+','.join('?' for _ in ctx.store_ids)+')'
            args += list(ctx.store_ids)
        source = 'shopper_action_history h JOIN shopper_actions a ON a.id=h.action_id JOIN shopper_scopes s ON s.id=a.scope_id WHERE '+where
        total = db.execute('SELECT COUNT(*) FROM '+source, args).fetchone()[0]
        rows = []
        for row in db.execute("SELECT h.payload FROM "+source+" ORDER BY json_extract(h.payload,'$.at'),h.revision,h.action_id LIMIT 100", args):
            a = json.loads(row[0])
            rows.append({k: a.get(k) for k in ['id','revision','command','status','store_id','customer_id','source','currency','actor','at','owner','reason','outcome']})
        return {'status': 'available', 'rows': rows, 'total': total}
