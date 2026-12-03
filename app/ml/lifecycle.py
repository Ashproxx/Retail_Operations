"""Local, data-only forecast releases. Review never trains or purchases anything."""
import json
import math
import platform
from pathlib import Path
from typing import Literal
import uuid
from fastapi import HTTPException
from pydantic import Field
from app.api.schemas import Contract, Role
from app.security.policy import authorize, AccessDenied
from app.live_demo.store import connect, state
from app.ml.registry import fingerprint
from app.ml.operational_forecast import VERSION, FAMILIES

SCHEMA = '''
CREATE TABLE IF NOT EXISTS ml_release_schema(version INTEGER PRIMARY KEY);
CREATE TABLE IF NOT EXISTS ml_candidates(id TEXT PRIMARY KEY, scope TEXT NOT NULL, store_id TEXT NOT NULL,
 revision INTEGER NOT NULL, status TEXT NOT NULL, payload TEXT NOT NULL CHECK(json_valid(payload)));
CREATE INDEX IF NOT EXISTS ml_candidate_scope ON ml_candidates(scope);
CREATE UNIQUE INDEX IF NOT EXISTS ml_single_active_scope ON ml_candidates(scope) WHERE status='active';
CREATE TABLE IF NOT EXISTS ml_deployments(scope TEXT PRIMARY KEY, revision INTEGER NOT NULL,
 active_id TEXT REFERENCES ml_candidates(id));
CREATE TABLE IF NOT EXISTS ml_release_history(sequence INTEGER PRIMARY KEY, id TEXT NOT NULL REFERENCES ml_candidates(id),
 revision INTEGER NOT NULL, actor TEXT NOT NULL, at TEXT NOT NULL, snapshot TEXT NOT NULL CHECK(json_valid(snapshot)), UNIQUE(id,revision));
CREATE TABLE IF NOT EXISTS ml_release_receipts(actor TEXT NOT NULL, operation TEXT NOT NULL, digest TEXT NOT NULL,
 response TEXT NOT NULL, PRIMARY KEY(actor,operation));
CREATE TRIGGER IF NOT EXISTS ml_release_history_no_update BEFORE UPDATE ON ml_release_history BEGIN SELECT RAISE(ABORT,'Immutable release history'); END;
CREATE TRIGGER IF NOT EXISTS ml_release_history_no_delete BEFORE DELETE ON ml_release_history BEGIN SELECT RAISE(ABORT,'Immutable release history'); END;
CREATE TRIGGER IF NOT EXISTS ml_candidates_no_delete BEFORE DELETE ON ml_candidates BEGIN SELECT RAISE(ABORT,'Retire instead of deleting'); END;
'''


class Mutation(Contract):
    command: Literal['capture','evaluate','approve','reject','activate','rollback','fallback']
    operation_id: str = Field(min_length=1,max_length=128)
    reason: str = Field(min_length=1,max_length=1000)
    candidate_id: str | None = Field(default=None,max_length=128)
    expected_revision: int = Field(default=0,ge=0,strict=True)
    deployment_revision: int = Field(default=0,ge=0,strict=True)
    policy: dict | None = None


def migrate(path):
    with connect(path) as db:
        state(db,'config')  # This first adapter is explicitly limited to the demo ledger.
        if ready(db) and db.execute('SELECT MAX(version) FROM ml_release_schema').fetchone()[0] != 1:
            raise ValueError('Unsupported release schema')
        db.executescript('BEGIN IMMEDIATE;'+SCHEMA)
        db.execute('INSERT OR IGNORE INTO ml_release_schema VALUES(1)')
        db.commit()


def ready(db):
    return bool(db.execute("SELECT 1 FROM sqlite_master WHERE name='ml_release_schema'").fetchone())


def code_identity():
    root=Path(__file__).resolve().parents[2]
    paths=['app/ml/operational_forecast.py','app/ml/models.py','app/ml/intermittent.py',
           'app/ml/features.py','app/ml/evaluation.py','app/ml/intervals.py',
           'app/conversation/forecast.py','app/conversation/dates.py','app/ml/registry.py',
           'app/live_demo/replenishment.py','app/ml/lifecycle.py']
    import hashlib
    return fingerprint({'python':platform.python_version(),
                        'files':{p:hashlib.sha256((root/p).read_bytes()).hexdigest() for p in paths}})


LOADED_IMPLEMENTATION = code_identity()


def scope_key(store,sku,horizon):
    return fingerprint(['simulated',store,sku,horizon])


def access(ctx,store=None,write=False):
    if ctx.role not in {Role.ADMIN,Role.ANALYST,Role.STORE_MANAGER}:
        raise AccessDenied('Retail model access required')
    if write and ctx.role!=Role.ADMIN:
        raise AccessDenied('Model release changes require administrator review')
    if store is not None: authorize(ctx,'analytics.read',store)


def deployment(db,scope):
    row=db.execute('SELECT revision,active_id FROM ml_deployments WHERE scope=?',(scope,)).fetchone()
    return dict(row) if row else {'revision':0,'active_id':None}


def get(db,ctx,identity):
    row=db.execute('SELECT payload FROM ml_candidates WHERE id=?',(identity,)).fetchone()
    if row is None: raise HTTPException(404,'Model candidate not found')
    result=json.loads(row[0]);access(ctx,result['store_id'])
    return result


def gates(row):
    artifact=row['artifact'];f=artifact['forecast'];v=f['validation'];holdout=v.get('holdout') or {}
    metrics=holdout.get('metrics') or {};calibration=v.get('calibration') or []
    checks={'horizon_evaluation':v['status']=='horizon_evaluated',
            'finite_mae':isinstance(metrics.get('mae'),(int,float)) and math.isfinite(metrics['mae']) and metrics['mae']>=0,
            'interval_evaluation':v.get('intervals') is not None,
            'calibration_precedes_holdout':bool(calibration and holdout and calibration[-1]['targets'][-1]<holdout['targets'][0]),
            'known_implementation':artifact['implementation_sha256']==code_identity()==LOADED_IMPLEMENTATION and f['version']==VERSION,
            'matching_scope':artifact['scope']=={'store_id':row['store_id'],'sku_id':row['sku_id'],'horizon':row['horizon'],'source':'simulated'},
            'intact_artifact':fingerprint(artifact)==row['artifact_sha256'],
            'supported_family':f['model'] in FAMILIES}
    return {'passed':all(checks.values()),'checks':checks,
            'policy':'evidence-completeness-1',
            'note':'Engineering evidence gates only. Simulated metrics are not real-world accuracy or proof of superiority. Human review remains required.'}


def resolve(db,store,sku,horizon):
    fallback={'status':'fallback','candidate_id':None,'deployment_revision':0,
              'reason':'No approved active release; chronological baseline selection.'}
    if not ready(db): return fallback
    slot=deployment(db,scope_key(store,sku,horizon));fallback['deployment_revision']=slot['revision']
    if not slot['active_id']: return fallback
    stored=db.execute('SELECT payload FROM ml_candidates WHERE id=?',(slot['active_id'],)).fetchone()
    try:
        row=json.loads(stored[0]);artifact=row['artifact']
        if row['status']!='active' or row['scope']!=scope_key(store,sku,horizon) or not gates(row)['passed']:
            raise ValueError('Incompatible release')
        return {'status':'active','candidate_id':row['id'],'deployment_revision':slot['revision'],
                'artifact_sha256':row['artifact_sha256'],'model':artifact['forecast']['model'],
                'approved_at':row['approved_at'],'reference_values':[r['units'] for r in artifact['history']],
                'reason':'Approved fixed family, refitted only on observations available through the request cutoff.'}
    except (KeyError,TypeError,ValueError,IndexError,OSError):
        return fallback | {'rejected_candidate_id':slot['active_id'],'reason':'Active release failed integrity or compatibility checks. Baseline fallback used; review the release.'}


def listing(path,ctx,offset=0,limit=25):
    access(ctx)
    with connect(path) as db:
        if not ready(db): return {'configured':False,'rows':[],'total':0,'can_manage':ctx.role==Role.ADMIN}
        where='1=1' if ctx.role==Role.ADMIN else 'store_id IN ('+','.join('?' for _ in ctx.store_ids)+')'
        args=[] if ctx.role==Role.ADMIN else ctx.store_ids
        total=db.execute('SELECT COUNT(*) FROM ml_candidates WHERE '+where,args).fetchone()[0]
        rows=[]
        for r in db.execute('SELECT payload FROM ml_candidates WHERE '+where+' ORDER BY rowid DESC LIMIT ? OFFSET ?',[*args,limit,offset]):
            row=json.loads(r[0]);row['deployment']=deployment(db,row['scope']);rows.append(row)
        return {'configured':True,'rows':rows,'total':total,'can_manage':ctx.role==Role.ADMIN,'offset':offset,'limit':limit}


def history(path,ctx,identity):
    access(ctx)
    with connect(path) as db:
        if not ready(db): raise HTTPException(503,'Initialize model release storage first')
        get(db,ctx,identity)
        return [json.loads(r[0]) for r in db.execute('SELECT snapshot FROM ml_release_history WHERE id=? ORDER BY revision',(identity,))]


def save_row(db,row,ctx,command,reason,now):
    row.update(revision=row['revision']+1,actor=ctx.principal_id,at=now.isoformat(),command=command,reason=reason)
    payload=json.dumps(row,sort_keys=True,allow_nan=False)
    db.execute('INSERT INTO ml_candidates VALUES(?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET revision=excluded.revision,status=excluded.status,payload=excluded.payload',
               (row['id'],row['scope'],row['store_id'],row['revision'],row['status'],payload))
    db.execute('INSERT INTO ml_release_history(id,revision,actor,at,snapshot) VALUES(?,?,?,?,?)',
               (row['id'],row['revision'],ctx.principal_id,now.isoformat(),payload))


def mutate(path,ctx,body,now):
    access(ctx,write=True)
    if not body.reason.strip(): raise HTTPException(422,'A review reason is required')
    digest=fingerprint(body.model_dump(mode='json'));cmd=body.command
    with connect(path,write=True) as db:
        if not ready(db): raise HTTPException(503,'Initialize model release storage first')
        receipt=db.execute('SELECT digest,response FROM ml_release_receipts WHERE actor=? AND operation=?',(ctx.principal_id,body.operation_id)).fetchone()
        if receipt:
            if receipt['digest']!=digest: raise HTTPException(409,'Operation ID reused with different input')
            return json.loads(receipt['response'])
        if cmd=='capture':
            from app.live_demo.replenishment import plan,Replenishment
            if body.policy is None or body.expected_revision!=0: raise HTTPException(422,'Supply a recommendation policy for a new candidate')
            if code_identity()!=LOADED_IMPLEMENTATION:
                raise HTTPException(503,'Implementation files changed. Restart before capturing a version.')
            from pydantic import ValidationError
            try: policy=Replenishment.model_validate(body.policy)
            except ValidationError: raise HTTPException(422,'Invalid recommendation policy') from None
            snapshot=plan(path,policy,now,use_registry=False)
            if snapshot['status']!='success': raise HTTPException(422,snapshot['reason'])
            horizon=policy.lead_days+policy.review_days
            artifact={'source':'simulated','scope':{'store_id':policy.store_id,'sku_id':policy.sku_id,'horizon':horizon,'source':'simulated'},
                      'forecast':snapshot['forecast'],'history':snapshot['history'],
                      'ledger_sha256':snapshot['ledger_sha256'],'ledger_records':snapshot['ledger_records'],
                      'features':['contiguous recorded daily units','calendar date'],
                      'training_configuration':{'family':snapshot['forecast']['model'],'sba_alpha':.1,'random_seed':None,'deterministic':True},
                      'implementation_sha256':code_identity(),'python':platform.python_version(),
                      'data_policy':'No copied observations, anonymous shopper identities, or frozen research test labels.'}
            row={'id':uuid.uuid4().hex,'scope':scope_key(policy.store_id,policy.sku_id,horizon),
                 'store_id':policy.store_id,'sku_id':policy.sku_id,'horizon':horizon,'revision':0,
                 'status':'candidate','created_at':now.isoformat(),'artifact':artifact,'artifact_sha256':fingerprint(artifact),'evaluation':None}
        else:
            row=get(db,ctx,body.candidate_id)
            if row['revision']!=body.expected_revision: raise HTTPException(409,'Candidate changed. Refresh before review.')
        if cmd=='evaluate':
            if row['status']!='candidate': raise HTTPException(409,'Evaluate a new candidate')
            row.update(status='evaluated',evaluation=gates(row))
        elif cmd in {'approve','reject'}:
            if row['status']!='evaluated': raise HTTPException(409,'Evaluate the candidate before review')
            if cmd=='approve' and not gates(row)['passed']: raise HTTPException(422,'Evidence gates failed. Capture a new candidate after resolving missing or changed evidence.')
            row['status']='approved' if cmd=='approve' else 'rejected'
            if cmd=='approve': row.update(approved_at=now.isoformat(),approved_by=ctx.principal_id)
        elif cmd in {'activate','rollback','fallback'}:
            slot=deployment(db,row['scope'])
            if body.deployment_revision!=slot['revision']: raise HTTPException(409,'Active release changed. Refresh before switching.')
            required={'activate':'approved','rollback':'retired','fallback':'active'}[cmd]
            if row['status']!=required or cmd=='rollback' and not row.get('last_activated_at'):
                raise HTTPException(409,'Candidate is not eligible for this release transition')
            if cmd!='fallback' and not gates(row)['passed']: raise HTTPException(422,'Release compatibility or evidence gates failed')
            if cmd=='fallback' and slot['active_id']!=row['id']: raise HTTPException(409,'Choose the current active release')
            if slot['active_id'] and slot['active_id']!=row['id']:
                prior=get(db,ctx,slot['active_id']);prior['status']='retired'
                save_row(db,prior,ctx,'superseded',body.reason,now)
            row['status']='retired' if cmd=='fallback' else 'active'
            if cmd!='fallback': row['last_activated_at']=now.isoformat()
            db.execute('INSERT INTO ml_deployments VALUES(?,?,?) ON CONFLICT(scope) DO UPDATE SET revision=excluded.revision,active_id=excluded.active_id',
                       (row['scope'],slot['revision']+1,None if cmd=='fallback' else row['id']))
        elif cmd!='capture': raise HTTPException(422,'Unsupported transition')
        save_row(db,row,ctx,cmd,body.reason,now)
        result={'candidate':row,'deployment':deployment(db,row['scope'])}
        db.execute('INSERT INTO ml_release_receipts VALUES(?,?,?,?)',(ctx.principal_id,body.operation_id,digest,json.dumps(result,sort_keys=True)))
        return result
