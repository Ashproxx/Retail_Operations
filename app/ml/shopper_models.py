"""Frozen local inactivity models, explicit release review and durable inference.

Proxy labels and completeness are supplied evidence, never independent accuracy.
"""
from datetime import date, timedelta
import json
import math
from pathlib import Path
import platform
from typing import Literal
import uuid

from fastapi import HTTPException
from pydantic import Field, model_validator
import sklearn
from app.api.schemas import Contract, Role
from app.live_demo.config import TZ, instant
from app.ml import shopper_history as h
from app.ml.customer_cohorts import CohortInput, FEATURES
from app.ml.customer_evaluation import evaluate, threshold_metrics
from app.ml.customer_predict import preview
from app.ml.registry import fingerprint
from app.auxiliary.evaluation import classification_metrics
from app.security.policy import AccessDenied

SCHEMA = """
CREATE TABLE IF NOT EXISTS shopper_ml_schema(version INTEGER PRIMARY KEY CHECK(version=1));
INSERT OR IGNORE INTO shopper_ml_schema VALUES(1);
CREATE TABLE IF NOT EXISTS shopper_models(id TEXT PRIMARY KEY,scope_id TEXT NOT NULL REFERENCES shopper_scopes(id),slot_id TEXT NOT NULL,status TEXT NOT NULL,revision INTEGER NOT NULL,payload TEXT NOT NULL CHECK(json_valid(payload)));
CREATE UNIQUE INDEX IF NOT EXISTS shopper_one_active_model ON shopper_models(slot_id) WHERE status='active';
CREATE TABLE IF NOT EXISTS shopper_model_slots(id TEXT PRIMARY KEY,scope_id TEXT NOT NULL REFERENCES shopper_scopes(id),revision INTEGER NOT NULL,active_id TEXT REFERENCES shopper_models(id));
CREATE TABLE IF NOT EXISTS shopper_model_history(model_id TEXT NOT NULL REFERENCES shopper_models(id),revision INTEGER NOT NULL,payload TEXT NOT NULL CHECK(json_valid(payload)),PRIMARY KEY(model_id,revision));
CREATE TABLE IF NOT EXISTS shopper_opened_tests(scope_id TEXT NOT NULL REFERENCES shopper_scopes(id),model_id TEXT PRIMARY KEY REFERENCES shopper_models(id),label_end TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS shopper_batches(id TEXT PRIMARY KEY,scope_id TEXT NOT NULL REFERENCES shopper_scopes(id),snapshot_id TEXT NOT NULL REFERENCES shopper_snapshots(id),payload TEXT NOT NULL CHECK(json_valid(payload)));
CREATE TABLE IF NOT EXISTS shopper_batch_observations(batch_id TEXT NOT NULL REFERENCES shopper_batches(id),revision INTEGER NOT NULL,payload TEXT NOT NULL CHECK(json_valid(payload)),PRIMARY KEY(batch_id,revision));
CREATE INDEX IF NOT EXISTS shopper_model_history_at ON shopper_model_history(json_extract(payload,'$.at'));
CREATE INDEX IF NOT EXISTS shopper_batches_at ON shopper_batches(json_extract(payload,'$.created_at'));
CREATE INDEX IF NOT EXISTS shopper_observations_at ON shopper_batch_observations(json_extract(payload,'$.at'));
"""


class Definition(Contract):
    feature_days: int = Field(default=61, ge=2, le=3650, strict=True)
    inactivity_days: int = Field(default=90, ge=1, le=3650, strict=True)
    horizon_days: int = Field(default=30, ge=1, le=365, strict=True)


class Protocol(Definition):
    training_cutoff: date
    validation_cutoff: date
    test_cutoff: date

    @model_validator(mode='after')
    def chronological(self):
        if not self.training_cutoff+timedelta(days=self.horizon_days) < self.validation_cutoff or not self.validation_cutoff+timedelta(days=self.horizon_days) < self.test_cutoff:
            raise ValueError('Earlier labels must close strictly before the next feature cutoff')
        return self


class Release(h.Operation):
    command: Literal['capture','evaluate','approve','reject','activate','rollback','fallback']
    scope_id: str | None = Field(default=None, max_length=128)
    expected_scope_revision: int = Field(default=0, ge=0, strict=True)
    protocol: Protocol | None = None
    id: str | None = Field(default=None, max_length=128)
    expected_revision: int = Field(default=0, ge=0, strict=True)
    deployment_revision: int = Field(default=0, ge=0, strict=True)


class Batch(h.Operation):
    snapshot_id: str = Field(min_length=1, max_length=128)
    definition: Definition


class Observe(h.Operation):
    batch_id: str = Field(min_length=1, max_length=128)
    expected_revision: int = Field(default=0, ge=0, strict=True)


def identity():
    root = Path(__file__).resolve().parents[2]
    files = ['app/ml/shopper_models.py','app/ml/shopper_history.py','app/ml/customer_segments.py','app/ml/customer_cohorts.py','app/ml/customer_evaluation.py','app/ml/customer_predict.py','app/ml/registry.py','app/auxiliary/evaluation.py']
    import hashlib
    return fingerprint({'python':platform.python_version(), 'sklearn':sklearn.__version__, 'files':{p:hashlib.sha256((root/p).read_bytes()).hexdigest() for p in files}})


LOADED_CODE = identity()


def migrate(path):
    with h.connect(path) as db:
        h.require(db)
        triggers = ''
        for table in ['shopper_model_history','shopper_opened_tests','shopper_batches','shopper_batch_observations']:
            for command in ['UPDATE','DELETE']:
                triggers += f"CREATE TRIGGER IF NOT EXISTS {table}_no_{command.lower()} BEFORE {command} ON {table} BEGIN SELECT RAISE(ABORT,'Model evidence is immutable'); END;"
        db.executescript('BEGIN IMMEDIATE;'+SCHEMA+triggers)
        db.commit()


def ready(db):
    return bool(db.execute("SELECT 1 FROM sqlite_master WHERE name='shopper_ml_schema'").fetchone())


def require(db):
    if not ready(db): raise HTTPException(503, 'Initialize shopper model storage with init-shopper-models.')


def administrator(ctx):
    h.permitted(ctx)
    if ctx.role != Role.ADMIN: raise AccessDenied('Shopper model release changes require ADMIN')


def definition(protocol):
    return {k:protocol[k] for k in ['feature_days','inactivity_days','horizon_days']}


def get_model(db, ctx, id):
    row = db.execute('SELECT payload FROM shopper_models WHERE id=?', (id,)).fetchone()
    if not row: raise HTTPException(404, 'Shopper model not found')
    value = json.loads(row[0]); h.scope(db, ctx, value['scope_id'])
    return value


def slot(db, id):
    row = db.execute('SELECT revision,active_id FROM shopper_model_slots WHERE id=?', (id,)).fetchone()
    return dict(row) if row else {'revision':0, 'active_id':None}


def record(db, row, ctx, command, reason, now):
    row.update(revision=row['revision']+1, actor=ctx.principal_id, at=now.isoformat(), command=command, reason=reason)
    db.execute('INSERT INTO shopper_models VALUES(?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET status=excluded.status,revision=excluded.revision,payload=excluded.payload',
               (row['id'],row['scope_id'],row['slot_id'],row['status'],row['revision'],h.encode(row)))
    db.execute('INSERT INTO shopper_model_history VALUES(?,?,?)', (row['id'],row['revision'],h.encode(row)))


def _gate(row):
    a = row['artifact']; report = a.get('evaluation', {})
    checks = {'evaluated': report.get('status')=='evaluated_local_proxy_labels',
              'artifact_intact':fingerprint(a)==row['artifact_sha256'],
              'compatible_code':a['code_sha256']==LOADED_CODE==identity(),
              'features':report.get('features')==FEATURES,
              'coverage_declared':a['followup_complete']}
    if checks['evaluated']:
        test = report['test']
        candidate = test['logistic']['brier']
        baseline = test['base_rate']['brier']
        rate = test['training_base_rate']
        observed = test['logistic']['positive_rate']
        checks['finite_brier'] = all(type(v) in (float, int) and math.isfinite(v) and 0 <= v <= 1
                                     for v in (candidate, baseline, rate, observed))
        checks['same_holdout'] = test['logistic']['n'] == test['base_rate']['n'] == report['splits']['test']['n']
        checks['both_test_classes'] = 0 < observed < 1
        checks['valid_base_rate'] = math.isclose(baseline, observed * (1-rate)**2 + (1-observed)*rate**2)
        checks['beats_training_base_rate'] = candidate < baseline
        checks['supported_threshold'] = (report['selected_threshold'] in [.25,.5,.75]
                                         and report['threshold_policy']=='validation-f1-025-050-075-v1')
    return {'passed':all(checks.values()), 'checks':checks,
            'note':'Approval requires lower holdout Brier error than the frozen training rate. Proxy results remain uncertain and do not establish a retention benefit.'}


def gate(row):
    try:return _gate(row)
    except (KeyError,TypeError,ValueError,IndexError,OverflowError,OSError):
        return {'passed':False,'checks':{'supported_intact_artifact':False},'note':'Model evidence is malformed or its implementation cannot be verified.'}


def protocol_input(db, s, artifact, cutoff):
    spec = artifact['protocol']
    return h.history_input(db,s,{'cutoff':str(cutoff),'history_start':str(cutoff-timedelta(days=spec['feature_days']-1)),
                                'recent_days':spec['inactivity_days'],'repeat_orders':2,'high_value_minor':1}, artifact['scope_revision'])


def frozen_hash(db, s, artifact):
    body = protocol_input(db,s,artifact,date.fromisoformat(artifact['protocol']['test_cutoff']))
    return fingerprint(body.model_dump(mode='json'))


def release(path, ctx, request, now):
    administrator(ctx)
    body = request.model_dump(mode='json') | {'kind':'shopper-model-release'}
    with h.connect(path,write=True) as db:
        require(db)
        if request.command=='capture':
            if not request.protocol: raise HTTPException(422,'A chronological evaluation protocol is required')
            s = h.scope(db,ctx,request.scope_id)
            row = None
        else:
            row = get_model(db,ctx,request.id); s = h.scope(db,ctx,row['scope_id'])
        retry = h.receipt(db,ctx,body)
        if retry: return retry
        command = request.command
        if command in ['capture','evaluate'] and identity()!=LOADED_CODE:
            raise HTTPException(503,'Implementation changed after process start. Restart before capturing or evaluating.')
        if command=='capture':
            if request.expected_scope_revision != s['revision']: raise HTTPException(409,'Shopper imports changed. Select the latest scope revision.')
            if request.expected_revision != 0: raise HTTPException(409,'New candidates start at revision zero')
            spec = request.protocol.model_dump(mode='json')
            end = request.protocol.test_cutoff+timedelta(days=spec['horizon_days'])
            h.closed_cutoff(end,now)
            latest = json.loads(db.execute('SELECT payload FROM shopper_imports WHERE scope_id=? ORDER BY revision DESC LIMIT 1',(s['id'],)).fetchone()[0])
            earliest = min(request.protocol.training_cutoff-timedelta(days=spec['feature_days']-1),request.protocol.training_cutoff+timedelta(days=spec['horizon_days']-spec['inactivity_days']-1))
            complete = bool(latest['complete_from'] and latest['complete_from']<=str(earliest) and latest['complete_through']>=str(end))
            artifact = {'protocol':spec,'scope_revision':s['revision'],'coverage_import_id':latest['id'],'followup_complete':complete,
                        'code_sha256':LOADED_CODE,'python':platform.python_version(),'sklearn':sklearn.__version__,
                        'source':s['source'],'store_id':s['store_id'],'currency':s['currency'],
                        'protocol_version':'fixed-logistic-inactivity-2','availability':'Retrospective supplied history; historical known_on and completeness are declarations, not independent vintages.'}
            artifact['data_sha256'] = frozen_hash(db,s,artifact)
            row = {'id':uuid.uuid4().hex,'scope_id':s['id'],'slot_id':fingerprint([s['id'],definition(spec)]),'revision':0,'status':'candidate','artifact':artifact,'artifact_sha256':fingerprint(artifact)}
        else:
            if row['revision'] != request.expected_revision: raise HTTPException(409,'Model revision changed. Refresh before editing.')
            if command=='evaluate':
                if row['status']!='candidate': raise HTTPException(409,'Only a frozen candidate can be evaluated once.')
                a = row['artifact']; spec = a['protocol']
                if fingerprint(a)!=row['artifact_sha256'] or a['code_sha256']!=LOADED_CODE or frozen_hash(db,s,a)!=a['data_sha256']:
                    raise HTTPException(409,'Frozen candidate evidence is incompatible or changed.')
                test_start = date.fromisoformat(spec['test_cutoff'])+timedelta(days=spec['horizon_days']-spec['inactivity_days'])
                prior = db.execute('SELECT MAX(label_end) FROM shopper_opened_tests WHERE scope_id=?',(s['id'],)).fetchone()[0]
                if prior and (str(test_start)<prior or spec['test_cutoff']<=prior):
                    raise HTTPException(409,'These final labels overlap previously opened evidence. Reserve a genuinely later unopened test window.')
                cohorts=[]
                for name in ['training','validation','test']:
                    cutoff=date.fromisoformat(spec[name+'_cutoff'])
                    cohorts.append(CohortInput(history=protocol_input(db,s,a,cutoff),inactivity_days=spec['inactivity_days'],horizon_days=spec['horizon_days'],observed_through=cutoff+timedelta(days=spec['horizon_days']),followup_complete=a['followup_complete']))
                a['evaluation']=evaluate(*cohorts)
                row['artifact_sha256']=fingerprint(a); row['gate']=gate(row); row['status']='evaluated'
                db.execute('INSERT INTO shopper_opened_tests VALUES(?,?,?)',(s['id'],row['id'],str(cohorts[-1].observed_through)))
            elif command in ['approve','reject']:
                if row['status'] not in (['evaluated'] if command=='approve' else ['candidate','evaluated']): raise HTTPException(409,'This model is no longer awaiting review.')
                if command=='approve' and not gate(row)['passed']: raise HTTPException(422,'Model evidence does not pass approval gates.')
                row['status']='approved' if command=='approve' else 'rejected'
            elif command in ['activate','rollback','fallback']:
                current=slot(db,row['slot_id'])
                if current['revision']!=request.deployment_revision: raise HTTPException(409,'Active model changed. Refresh its deployment revision.')
                if command!='fallback':
                    allowed = row['status']=='approved' if command=='activate' else row['status']=='retired' and row.get('ever_active')
                    if not allowed or not gate(row)['passed']: raise HTTPException(422,'Choose an approved compatible version, or a previously active compatible version for rollback.')
                elif current['active_id']!=row['id']: raise HTTPException(409,'Only the active version can be returned to fallback.')
                if current['active_id'] and current['active_id']!=row['id']:
                    previous=get_model(db,ctx,current['active_id']);previous['status']='retired';record(db,previous,ctx,'superseded',request.reason,now)
                row['status']='retired' if command=='fallback' else 'active'
                if command!='fallback': row['ever_active']=True
                db.execute('INSERT INTO shopper_model_slots VALUES(?,?,?,?) ON CONFLICT(id) DO UPDATE SET revision=excluded.revision,active_id=excluded.active_id',
                           (row['slot_id'],s['id'],current['revision']+1,None if command=='fallback' else row['id']))
        record(db,row,ctx,command,request.reason,now)
        return h.save_receipt(db,ctx,body,{'model':row,'deployment':slot(db,row['slot_id'])})


def get_batch(db,ctx,id):
    require(db)
    row=db.execute('SELECT payload FROM shopper_batches WHERE id=?',(id,)).fetchone()
    if not row: raise HTTPException(404,'Prediction batch not found')
    result=json.loads(row[0]);h.scope(db,ctx,result['scope_id'])
    if result['sha256']!=fingerprint({k:v for k,v in result.items() if k!='sha256'}): raise HTTPException(409,'Prediction batch integrity check failed.')
    return result


def predict(path,ctx,request,now):
    h.permitted(ctx)
    body=request.model_dump(mode='json') | {'kind':'shopper-batch'}
    with h.connect(path,write=True) as db:
        require(db)
        saved,history=h.snapshot_input(db,ctx,request.snapshot_id)
        retry=h.receipt(db,ctx,body)
        if retry:return retry
        spec=request.definition.model_dump(mode='json');s=h.scope(db,ctx,saved['scope_id'])
        if (history.cutoff-history.history_start).days+1 != spec['feature_days']: raise HTTPException(422,'Prediction window duration must match the saved snapshot.')
        current=slot(db,fingerprint([s['id'],spec]));model=None;computed=None
        reason='No approved active model for this exact store/currency/source and label definition.'
        if current['active_id']:
            try:
                model=get_model(db,ctx,current['active_id'])
                if model['status']!='active' or not gate(model)['passed']:raise ValueError('incompatible')
                computed=preview(model['artifact']['evaluation'],history)
            except (ValueError,KeyError,TypeError,OverflowError):
                reason='Active evidence is incompatible, corrupt, or not earlier than this snapshot. Using the explicit rule fallback.'
        assignments=saved['report']['payload']['assignments']
        eligible=[a for a in assignments if a['frequency_orders']>=2 and a['recency_days'] is not None and a['recency_days']<spec['inactivity_days']]
        features={a['customer_id']:{k:a[k] for k in FEATURES} for a in eligible}
        predictions=computed['predictions'] if computed else [{'customer_id':a['customer_id'],'inactivity_probability':None,'flagged_for_review':a['recency_days']+spec['horizon_days']>=spec['inactivity_days'],'log_odds_contributions':None,'retention_review':None} for a in eligible]
        for row in predictions:row['features']=features[row['customer_id']]
        result={'id':uuid.uuid4().hex,'scope_id':s['id'],'snapshot_id':saved['id'],'snapshot_sha256':saved['report']['sha256'],'input_sha256':saved['report']['payload']['observed_sha256'],
                'created_at':now.isoformat(),'actor':ctx.principal_id,'reason':request.reason,'definition':spec,'feature_cutoff':str(history.cutoff),
                'source':s['source'],'store_id':s['store_id'],'currency':s['currency'],'deployment_revision':current['revision'],
                'model_id':model['id'] if computed else None,'active_reference':current['active_id'],'model_sha256':model['artifact_sha256'] if computed else None,
                'method':'approved_local_logistic' if computed else 'inactivity_rule_fallback','fallback_reason':None if computed else reason,
                'threshold':computed['selected_threshold'] if computed else None,'predictions':predictions,
                'training_base_rate':model['artifact']['evaluation']['test']['training_base_rate'] if computed else None,
                'exclusions':[{'customer_id':a['customer_id'],'reason':'not_an_active_repeat_shopper'} for a in assignments if a['customer_id'] not in features],
                'data_shift':computed['data_shift'] if computed else None,
                'limitations':['Saved local inference, not an independent accuracy claim. The source may be simulated or copied-unverified.',
                               'Rule fallback flags are not probabilities. Missing/ineligible customers are not assigned invented risks.',
                               'Feature contributions and mean shifts are descriptive, not causal reasons or measured degradation.',
                               'No outreach or operational change occurs. Review flags require separate human approval.']}
        result['sha256']=fingerprint(result)
        if len(h.encode(result).encode())>10_000_000:raise HTTPException(413,'Prediction batch exceeds 10 MB.')
        db.execute('INSERT INTO shopper_batches VALUES(?,?,?,?)',(result['id'],s['id'],saved['id'],h.encode(result)))
        return h.save_receipt(db,ctx,body,{'batch_id':result['id'],'method':result['method'],'predicted':len(predictions),'excluded':len(result['exclusions'])})


def observe(path,ctx,request,now):
    h.permitted(ctx)
    body=request.model_dump(mode='json') | {'kind':'shopper-batch-observation'}
    with h.connect(path,write=True) as db:
        require(db);batch=get_batch(db,ctx,request.batch_id)
        retry=h.receipt(db,ctx,body)
        if retry:return retry
        previous=db.execute('SELECT COALESCE(MAX(revision),0) FROM shopper_batch_observations WHERE batch_id=?',(batch['id'],)).fetchone()[0]
        if previous!=request.expected_revision:raise HTTPException(409,'Observation changed. Refresh before evaluating again.')
        s=h.scope(db,ctx,batch['scope_id']);spec=batch['definition'];cutoff=date.fromisoformat(batch['feature_cutoff']);end=cutoff+timedelta(days=spec['horizon_days']);start=end-timedelta(days=spec['inactivity_days'])
        latest=json.loads(db.execute('SELECT payload FROM shopper_imports WHERE scope_id=? ORDER BY revision DESC LIMIT 1',(s['id'],)).fetchone()[0])
        mature = now.astimezone(TZ).date()>end
        complete=bool(latest['complete_from'] and latest['complete_from']<=str(start+timedelta(days=1)) and latest['complete_through']>=str(end))
        observed=mature and complete
        rows=[];evidence=[]
        if observed:
            for row in db.execute('SELECT payload FROM shopper_events WHERE scope_id=? ORDER BY id',(s['id'],)):
                e=json.loads(row[0])
                if e['kind']=='sale' and str(start)<e['occurred_on']<=str(end) and e['known_on']<=str(now.astimezone(TZ).date()):evidence.append(e)
        buyers={e['customer_id'] for e in evidence}
        for prediction in batch['predictions']:
            rows.append({'customer_id':prediction['customer_id'],'inactive_at_horizon':int(prediction['customer_id'] not in buyers) if observed else None})
        metrics=None;flags=None
        if observed and rows:
            labels=[r['inactive_at_horizon'] for r in rows]
            flags=threshold_metrics(labels,[int(p['flagged_for_review']) for p in batch['predictions']],.5)
            if batch['method']=='approved_local_logistic':
                metrics=classification_metrics(labels,[p['inactivity_probability'] for p in batch['predictions']])
                if batch.get('training_base_rate') is not None:
                    reference=classification_metrics(labels,[batch['training_base_rate']]*len(labels))
                    metrics.update(base_rate_brier=reference['brier'],review_rollback=metrics['brier']>=reference['brier'])
        result={'batch_id':batch['id'],'revision':previous+1,'actor':ctx.principal_id,'at':now.isoformat(),'reason':request.reason,
                'status':'observed_proxy_labels' if observed else 'pending','pending_reason':None if observed else 'Observation window is open.' if not mature else 'Latest import does not declare complete label-window coverage.',
                'label_start_exclusive':str(start),'label_end':str(end),'coverage_import_id':latest['id'],'scope_revision':s['revision'],
                'rows':rows,'metrics':metrics,'flag_metrics':flags,'evidence_sha256':fingerprint(evidence) if observed else None,
                'interpretation':'Later declared-complete inactivity proxy labels for this saved batch. No causal effect, independent-customer accuracy or statistically established degradation. Predictions and model parameters are unchanged.'}
        db.execute('INSERT INTO shopper_batch_observations VALUES(?,?,?)',(batch['id'],result['revision'],h.encode(result)))
        return h.save_receipt(db,ctx,body,{'batch_id':batch['id'],'revision':result['revision'],'status':result['status']})


def listing(path,ctx,kind='models',offset=0,limit=25):
    h.permitted(ctx)
    with h.connect(path) as db:
        if not ready(db):return {'configured':False,'rows':[],'total':0,'can_manage':ctx.role==Role.ADMIN}
        db.execute('BEGIN')
        where='1=1' if ctx.role==Role.ADMIN else 's.store_id IN ('+','.join('?' for _ in ctx.store_ids)+')'
        args=[] if ctx.role==Role.ADMIN else list(ctx.store_ids)
        table='shopper_models' if kind=='models' else 'shopper_batches'
        source=f'{table} t JOIN shopper_scopes s ON s.id=t.scope_id WHERE '+where
        total=db.execute('SELECT COUNT(*) FROM '+source,args).fetchone()[0]
        rows=[]
        for r in db.execute('SELECT t.payload FROM '+source+' ORDER BY t.rowid DESC LIMIT ? OFFSET ?',[*args,limit,offset]):
            value=json.loads(r[0])
            if kind=='models':
                value['deployment']=slot(db,value['slot_id'])
                value['compatible']=gate(value)['passed'] if value['artifact'].get('evaluation') else None
            else:
                value['predicted']=len(value.pop('predictions'));value['excluded']=len(value.pop('exclusions'))
                value['observation_revision']=db.execute('SELECT COALESCE(MAX(revision),0) FROM shopper_batch_observations WHERE batch_id=?',(value['id'],)).fetchone()[0]
            rows.append(value)
        return {'configured':True,'rows':rows,'total':total,'offset':offset,'limit':limit,'can_manage':ctx.role==Role.ADMIN}


def read(path,ctx,kind,id,offset=0,limit=25):
    h.permitted(ctx)
    with h.connect(path) as db:
        require(db)
        if kind=='model-history':
            get_model(db,ctx,id)
            total=db.execute('SELECT COUNT(*) FROM shopper_model_history WHERE model_id=?',(id,)).fetchone()[0]
            rows=[json.loads(r[0]) for r in db.execute('SELECT payload FROM shopper_model_history WHERE model_id=? ORDER BY revision LIMIT ? OFFSET ?',(id,limit,offset))]
            return {'rows':rows,'total':total,'offset':offset,'limit':limit}
        batch=get_batch(db,ctx,id)
        if kind=='batch':
            predictions=batch.pop('predictions');batch.pop('exclusions')
            return batch | {'rows':predictions[offset:offset+limit],'total':len(predictions),'offset':offset,'limit':limit}
        if kind=='observation-history':
            total=db.execute('SELECT COUNT(*) FROM shopper_batch_observations WHERE batch_id=?',(id,)).fetchone()[0]
            rows=[]
            for row in db.execute('SELECT payload FROM shopper_batch_observations WHERE batch_id=? ORDER BY revision DESC LIMIT ? OFFSET ?',(id,limit,offset)):
                data=json.loads(row[0]);labels=data.pop('rows');data['observed_labels']=sum(r['inactive_at_horizon'] is not None for r in labels);data['inactive_count']=sum(r['inactive_at_horizon']==1 for r in labels) if data['observed_labels'] else None;rows.append(data)
            return {'rows':rows,'total':total,'offset':offset,'limit':limit}
        observation=db.execute('SELECT payload FROM shopper_batch_observations WHERE batch_id=? ORDER BY revision DESC LIMIT 1',(id,)).fetchone()
        if not observation:return {'rows':[],'total':0,'offset':offset,'limit':limit,'revision':0,'status':'not_observed'}
        result=json.loads(observation[0]);rows=result.pop('rows')
        return result | {'rows':rows[offset:offset+limit],'total':len(rows),'offset':offset,'limit':limit}


def daily(path,ctx,now):
    if ctx.role not in h.ROLES:return {'status':'restricted','rows':[],'total':0}
    if path is None:return {'status':'unconfigured','rows':[],'total':0}
    day=now.astimezone(TZ).date()-timedelta(days=1)
    with h.connect(path) as db:
        if not ready(db):return {'status':'unconfigured','rows':[],'total':0}
        db.execute('BEGIN');rows=[];total=0
        for kind,table,join,at in [
            ('version','shopper_model_history','JOIN shopper_models m ON m.id=t.model_id JOIN shopper_scopes s ON s.id=m.scope_id','at'),
            ('prediction_batch','shopper_batches','JOIN shopper_scopes s ON s.id=t.scope_id','created_at'),
            ('outcome_check','shopper_batch_observations','JOIN shopper_batches b ON b.id=t.batch_id JOIN shopper_scopes s ON s.id=b.scope_id','at')]:
            where=f"json_extract(t.payload,'$.{at}')>=? AND json_extract(t.payload,'$.{at}')<?"
            args=[instant(day,0).isoformat(),instant(day+timedelta(days=1),0).isoformat()]
            if ctx.role!=Role.ADMIN:
                where+=' AND s.store_id IN ('+','.join('?' for _ in ctx.store_ids)+')';args+=list(ctx.store_ids)
            source=f'{table} t {join} WHERE {where}'
            total+=db.execute('SELECT COUNT(*) FROM '+source,args).fetchone()[0]
            for record in db.execute(f"SELECT t.payload,s.store_id,s.source FROM {source} ORDER BY json_extract(t.payload,'$.{at}'),t.rowid LIMIT 100",args):
                value=json.loads(record['payload'])
                row={'model_activity':kind,'id':value.get('id',value.get('batch_id')),'store_id':record['store_id'],'source':record['source'],
                     'actor':value['actor'],'at':value[at],'status':value.get('status',value.get('method')),'command':value.get('command',kind),'revision':value.get('revision'), 'reason':value['reason']}
                if kind=='prediction_batch':row.update(predicted=len(value['predictions']),excluded=len(value['exclusions']))
                rows.append(row)
        rows.sort(key=lambda row:(row['at'],row['model_activity'],row['id'],row['revision'] or 0))
        return {'status':'available','rows':rows[:100],'total':total}
