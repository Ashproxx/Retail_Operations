"""Persistent human decisions. Never writes sales, stock, orders or employee records."""
from datetime import timedelta
import json
import hashlib
import uuid
from fastapi import HTTPException
from app.api.schemas import Role
from app.live_demo.store import connect, state
from app.live_demo.config import TZ, instant
from app.live_demo.replenishment import plan, Replenishment
from app.security.policy import AccessDenied, authorize

SCHEMA = """
CREATE TABLE IF NOT EXISTS replenishment_actions(id TEXT PRIMARY KEY, store_id TEXT NOT NULL, sku_id TEXT NOT NULL, revision INTEGER NOT NULL, payload TEXT NOT NULL CHECK(json_valid(payload)));
CREATE TABLE IF NOT EXISTS replenishment_history(action_id TEXT NOT NULL REFERENCES replenishment_actions(id), revision INTEGER NOT NULL, at TEXT NOT NULL, actor TEXT NOT NULL, payload TEXT NOT NULL CHECK(json_valid(payload)), PRIMARY KEY(action_id,revision));
CREATE TABLE IF NOT EXISTS replenishment_receipts(actor TEXT NOT NULL, operation TEXT NOT NULL, digest TEXT NOT NULL, response TEXT NOT NULL, PRIMARY KEY(actor,operation));
CREATE TABLE IF NOT EXISTS replenishment_deliveries(event_id TEXT PRIMARY KEY REFERENCES demo_events(id), action_id TEXT NOT NULL REFERENCES replenishment_actions(id));
CREATE TRIGGER IF NOT EXISTS replenishment_history_no_update BEFORE UPDATE ON replenishment_history BEGIN SELECT RAISE(ABORT,'History is immutable'); END;
CREATE TRIGGER IF NOT EXISTS replenishment_history_no_delete BEFORE DELETE ON replenishment_history BEGIN SELECT RAISE(ABORT,'History is immutable'); END;
CREATE TRIGGER IF NOT EXISTS replenishment_actions_no_delete BEFORE DELETE ON replenishment_actions BEGIN SELECT RAISE(ABORT,'Retain decision history'); END;
"""


def migrate(path):
    with connect(path) as db:
        state(db,'config')
        db.executescript('BEGIN IMMEDIATE;'+SCHEMA)
        db.commit()


def ready(db):
    return bool(db.execute("SELECT 1 FROM sqlite_master WHERE name='replenishment_actions'").fetchone())


def permitted(ctx, store, write=False):
    authorize(ctx,'analytics.read',store)
    if write and ctx.role not in {Role.ADMIN,Role.STORE_MANAGER}:
        raise AccessDenied('Manager review required')


def owner_ids(grants,store,now):
    return sorted({g.principal_id for g in grants if (g.expires_at is None or g.expires_at>now) and
                   (g.role==Role.ADMIN or g.role==Role.STORE_MANAGER and store in g.store_ids)})


def get(db,ctx,identity):
    reader(ctx)
    if not ready(db): raise HTTPException(503,'Initialize decision storage before use.')
    row=db.execute('SELECT * FROM replenishment_actions WHERE id=?',(identity,)).fetchone()
    if not row: raise HTTPException(404,'Decision not found')
    permitted(ctx,row['store_id'])
    return json.loads(row['payload'])


def reader(ctx):
    if ctx.role not in {Role.ADMIN,Role.STORE_MANAGER,Role.ANALYST}:
        raise AccessDenied('Retail decision access required')


def listing(path,ctx,offset=0,limit=25,snapshot=None):
    reader(ctx)
    with connect(path) as db:
        result={'configured':ready(db),'rows':[],'total':0,'offset':offset,'limit':limit,'snapshot':0,'can_review':ctx.role in {Role.ADMIN,Role.STORE_MANAGER}}
        if not result['configured']: return result
        db.execute('BEGIN')
        where='1=1' if ctx.role==Role.ADMIN else 'store_id IN ('+','.join('?' for _ in ctx.store_ids)+')'
        args=[] if ctx.role==Role.ADMIN else list(ctx.store_ids)
        # Keep new proposals from shifting offsets during a browsing session.
        # Existing decision revisions remain current; this is not an archived report.
        ceiling=snapshot if snapshot is not None else db.execute('SELECT COALESCE(MAX(rowid),0) FROM replenishment_actions WHERE '+where,args).fetchone()[0]
        where+=' AND rowid<=?';args.append(ceiling)
        total=db.execute('SELECT COUNT(*) FROM replenishment_actions WHERE '+where,args).fetchone()[0]
        rows=[json.loads(r[0]) for r in db.execute('SELECT payload FROM replenishment_actions WHERE '+where+' ORDER BY rowid DESC LIMIT ? OFFSET ?',[*args,limit,offset])]
        return result | {'rows':rows,'total':total,'snapshot':ceiling}


def detail(path,ctx,identity):
    with connect(path) as db:
        return {'row':get(db,ctx,identity),'can_review':ctx.role in {Role.ADMIN,Role.STORE_MANAGER}}


def history(path,ctx,identity):
    with connect(path) as db:
        get(db,ctx,identity)
        return [json.loads(r[0]) for r in db.execute('SELECT payload FROM replenishment_history WHERE action_id=? ORDER BY revision',(identity,))]


def history_page(path,ctx,identity,offset=0,limit=25):
    with connect(path) as db:
        db.execute('BEGIN')
        get(db,ctx,identity)
        total=db.execute('SELECT COUNT(*) FROM replenishment_history WHERE action_id=?',(identity,)).fetchone()[0]
        rows=[json.loads(r[0]) for r in db.execute('SELECT payload FROM replenishment_history WHERE action_id=? ORDER BY revision LIMIT ? OFFSET ?',(identity,limit,offset))]
        return {'rows':rows,'total':total,'offset':offset,'limit':limit}


def outcome(db,action,now):
    result={'status':'pending','proposed_units':action['evidence']['suggested_units'],
            'approved_units':action.get('approved_units'),'received_units':None,'remaining_units':None,
            'observed_at':now.isoformat(),'source':action['evidence']['source'], 'window_end':action.get('window_end'),
            'reason':'Review and linked delivery evidence are required.'}
    delivery=action.get('delivery_id')
    if not delivery or not action.get('window_end'): return result
    row=db.execute('SELECT * FROM demo_events WHERE id=?',(delivery,)).fetchone()
    if not row or row['kind']!='delivery' or (row['store_id'],row['sku_id'])!=(action['store_id'],action['sku_id']):
        raise HTTPException(422,'Delivery must match the authorized store and SKU')
    # Only the explicitly linked delivery and its explicitly linked adjustment corrections count.
    corrections=list(db.execute("SELECT * FROM demo_events WHERE original_id=? AND kind='adjustment' AND received_at<=? ORDER BY id",(delivery,now.isoformat())))
    reversals=[]
    for c in corrections:
        if (c['store_id'],c['sku_id'])!=(action['store_id'],action['sku_id']): raise HTTPException(422,'Correction scope mismatch')
        reversals.extend(db.execute("SELECT * FROM demo_events WHERE original_id=? AND kind='reversal' AND received_at<=? ORDER BY id",(c['id'],now.isoformat())).fetchall())
    rows=[row,*corrections,*reversals]
    if any(r['synthetic']!=1 or (r['store_id'],r['sku_id'])!=(action['store_id'],action['sku_id']) for r in rows):
        raise HTTPException(422,'Outcome evidence must retain simulated provenance and matching store/SKU')
    units=sum(r['stock_delta'] or 0 for r in rows)
    if units<0: raise HTTPException(422,'Corrected received quantity is negative; review evidence')
    result.update(delivery_id=delivery,delivery_at=row['occurred_at'],delivery_source=row['source'],
                  records=[{'id':r['id'],'kind':r['kind'],'source':r['source'],'synthetic':bool(r['synthetic']),
                            'received_at':r['received_at'],'stock_delta':r['stock_delta']} for r in rows],
                  evidence_sha256=hashlib.sha256(json.dumps([(r['id'],r['digest']) for r in rows],sort_keys=True).encode()).hexdigest())
    if now.isoformat()<action['window_end']:
        return result | {'reason':'Observation window is still open.'}
    return result | {'status':'observed','received_units':units,'remaining_units':max(0,action['approved_units']-units),
                     'excess_units':max(0,units-action['approved_units']),'reason':'Linked delivery quantity only; no stockout reduction or causal benefit claimed.'}


def mutate(path,ctx,body,now,grants=()):
    operation=body['operation_id'];command=body['command'];identity=body.get('id')
    digest=hashlib.sha256(json.dumps(body,sort_keys=True).encode()).hexdigest()
    # Compute a snapshot with the existing read-only planning function. Its cutoff remains explicit.
    evidence=None
    if command=='propose':
        policy=Replenishment.model_validate(body['policy']);permitted(ctx,policy.store_id,True)
    with connect(path,write=True) as db:
        if not ready(db): raise HTTPException(503,'Initialize decision storage before use.')
        action=get(db,ctx,identity) if command!='propose' else None
        if action: permitted(ctx,action['store_id'],True)
        if body.get('owner') and body['owner'] not in owner_ids(grants,action['store_id'] if action else policy.store_id,now):
            raise HTTPException(422,'Choose a currently authorized retail owner')
        receipt=db.execute('SELECT digest,response FROM replenishment_receipts WHERE actor=? AND operation=?',(ctx.principal_id,operation)).fetchone()
        if receipt:
            if receipt['digest']!=digest: raise HTTPException(409,'Operation ID already used with different input')
            return json.loads(receipt['response'])
        if command=='propose':
            evidence=plan(path,policy,now)
            if evidence['status']!='success': raise HTTPException(422,evidence.get('reason','Missing recommendation evidence'))
            identity=uuid.uuid4().hex
            action={'id':identity,'store_id':policy.store_id,'sku_id':policy.sku_id,'status':'proposed','revision':0,
                    'created_at':now.isoformat(),'evidence':evidence,'owner':None,'delivery_id':None,'outcome':None}
        elif body['expected_revision']!=action['revision']:
            raise HTTPException(409,'Decision changed. Refresh before reviewing.')
        if command in {'approve','reject'}:
            if action['status']!='proposed': raise HTTPException(409,'Only proposed decisions can be reviewed')
            action['status']='approved' if command=='approve' else 'rejected'
            if command=='approve':
                if body.get('approved_units') is None: raise HTTPException(422,'Approved quantity is required')
                action.update(approved_units=body['approved_units'],approved_at=now.isoformat(),owner=body.get('owner'))
                days=action['evidence']['policy']['lead_days']+action['evidence']['policy']['review_days']
                action['window_end']=instant(now.astimezone(TZ).date()+timedelta(days=days+1),0).isoformat()
        elif command=='assign':
            if action['status']!='approved' or not body.get('owner'): raise HTTPException(422,'Assign an approved decision to an eligible owner')
            action['owner']=body['owner']
        elif command=='complete':
            if action['status']!='approved' or not action['owner']: raise HTTPException(409,'Approve and assign the decision first')
            if action['owner'] not in owner_ids(grants,action['store_id'],now): raise HTTPException(422,'Assigned owner is no longer authorized; reassign first')
            action['status']='completed'
        elif command=='link_delivery':
            if action['status'] not in {'approved','completed','evaluated'}: raise HTTPException(409,'Approve before linking delivery evidence')
            delivery=db.execute('SELECT * FROM demo_events WHERE id=?',(body.get('delivery_id'),)).fetchone()
            if not delivery or delivery['kind']!='delivery' or (delivery['store_id'],delivery['sku_id'])!=(action['store_id'],action['sku_id']) or delivery['synthetic']!=1 or delivery['received_at']>now.isoformat() or delivery['occurred_at']<action['approved_at'] or delivery['occurred_at']>=action['window_end']:
                raise HTTPException(422,'Choose a simulated delivery for this store/SKU within the approved observation window')
            existing=db.execute('SELECT action_id FROM replenishment_deliveries WHERE event_id=?',(delivery['id'],)).fetchone()
            if existing and existing[0]!=identity: raise HTTPException(409,'Delivery already linked to another decision')
            if action['delivery_id'] and action['delivery_id']!=delivery['id']: raise HTTPException(409,'Existing delivery links cannot be rewritten')
            action['delivery_id']=delivery['id']
        elif command=='evaluate':
            if action['status'] not in {'completed','evaluated'}: raise HTTPException(409,'Mark complete before evaluation')
        elif command!='propose': raise HTTPException(422,'Unknown decision command')
        if command=='link_delivery':
            db.execute('INSERT OR IGNORE INTO replenishment_deliveries VALUES(?,?)',(action['delivery_id'],identity))
        if command in {'link_delivery','evaluate'}:
            action['outcome']=outcome(db,action,now)
            if command=='evaluate' and action['outcome']['status']=='observed': action['status']='evaluated'
        action.update(revision=action['revision']+1,actor=ctx.principal_id,at=now.isoformat(),reason=body['reason'],command=command)
        payload=json.dumps(action,sort_keys=True)
        db.execute('INSERT INTO replenishment_actions VALUES(?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET revision=excluded.revision,payload=excluded.payload',
                   (identity,action['store_id'],action['sku_id'],action['revision'],payload))
        db.execute('INSERT INTO replenishment_history VALUES(?,?,?,?,?)',(identity,action['revision'],now.isoformat(),ctx.principal_id,payload))
        db.execute('INSERT INTO replenishment_receipts VALUES(?,?,?,?)',(ctx.principal_id,operation,digest,payload))
        return action


def daily(path,ctx,now):
    day=now.astimezone(TZ).date()-timedelta(days=1)
    if ctx.role not in {Role.ADMIN,Role.STORE_MANAGER,Role.ANALYST}:
        return {'status':'restricted','rows':[]}
    with connect(path) as db:
        if not ready(db): return {'status':'unconfigured','rows':[]}
        rows=[]
        for row in db.execute('SELECT h.payload,a.store_id FROM replenishment_history h JOIN replenishment_actions a ON a.id=h.action_id WHERE h.at>=? AND h.at<? ORDER BY h.at,h.revision',(instant(day,0).isoformat(),instant(day+timedelta(days=1),0).isoformat())):
            if ctx.role!=Role.ADMIN and row['store_id'] not in ctx.store_ids: continue
            a=json.loads(row['payload'])
            rows.append({k:a.get(k) for k in ['id','revision','command','status','store_id','sku_id','actor','at','owner','reason','approved_units','outcome']})
        return {'status':'available','rows':rows[:100],'total':len(rows)}
