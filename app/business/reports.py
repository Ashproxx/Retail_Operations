"""Immutable, owner-scoped case reports; raw CSV text is never persisted."""
import hashlib
import json
from fastapi import HTTPException
from app.business.store import connect, now

VERSION = 'case-analysis-4'


def ready(db, ctx):
    if ctx.role.value != 'ADMIN':
        raise HTTPException(403, 'Case reports require an administrator')
    if db.execute('SELECT MAX(version) FROM business_schema').fetchone()[0] < 2:
        raise HTTPException(503, 'Back up the planning database and explicitly run the version 2 migration to save case reports')


def save(path, ctx, kind, body, result):
    inputs = body.model_dump(mode='json')
    digest = hashlib.sha256(json.dumps([VERSION, ctx.principal_id, kind, inputs], sort_keys=True).encode()).hexdigest()
    declarations = {k:v for k,v in inputs.items() if k != 'csv' and not k.endswith('_csv')}
    with connect(path, write=True) as db:
        ready(db, ctx)
        previous = db.execute('SELECT result FROM case_reports WHERE id=? AND actor=?', (digest, ctx.principal_id)).fetchone()
        if previous:
            return json.loads(previous['result'])
        snapshot = result | {'report_id':digest, 'saved_at':now(), 'analysis_version':VERSION,
                             'declarations':declarations}
        db.execute('INSERT INTO case_reports VALUES(?,?,?,?,?,?)',
                   (digest, ctx.principal_id, kind, snapshot['saved_at'], json.dumps(snapshot, allow_nan=False), json.dumps(declarations)))
        return snapshot


def list_reports(path, ctx, offset=0, limit=25):
    with connect(path) as db:
        ready(db, ctx)
        total = db.execute('SELECT COUNT(*) FROM case_reports WHERE actor=?', (ctx.principal_id,)).fetchone()[0]
        items = [dict(r) for r in db.execute('SELECT id,kind,created_at FROM case_reports WHERE actor=? ORDER BY created_at DESC,id DESC LIMIT ? OFFSET ?', (ctx.principal_id,limit,offset))]
        return {'reports':items, 'total':total, 'offset':offset, 'limit':limit}


def read(path, ctx, identity):
    with connect(path) as db:
        ready(db, ctx)
        row = db.execute('SELECT result FROM case_reports WHERE id=? AND actor=?', (identity,ctx.principal_id)).fetchone()
        if not row:
            raise HTTPException(404, 'Case report not available in your scope')
        return json.loads(row['result'])
