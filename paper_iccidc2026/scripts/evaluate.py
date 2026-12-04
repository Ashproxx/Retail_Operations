"""Read-only evaluation of the existing implementation, using disposable stores.

Run from the repository root. No application source or operational data is edited.
"""
import argparse
import copy
import csv
import hashlib
import importlib.metadata
import json
import os
from pathlib import Path
import platform
import random
import secrets
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import perf_counter
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[2]
PAPER = Path(__file__).resolve().parents[1]
if not (ROOT/'app').is_dir():ROOT=PAPER/'source_snapshot'
sys.path.insert(0, str(ROOT))
from app.api.schemas import RequestContext, Role, AuditEvent
from app.integration.repository import Repository, ManifestRow
from app.integration.rag import SignedRag, VerifiedStore, DOMAIN_ACTIONS
from app.rag.contracts import Document, RagSettings
from app.rag.embeddings import LocalSentenceTransformer
from app.rag.ingestion import digest
from app.rag.pipeline import RagPipeline
from app.rag.store import ChromaStore
from app.security.audit import AuditChain, verify_chain
from app.security.integrity import IntegrityFailure, canonical
from app.security.policy import authorize, AccessDenied
from app.services.database_service import Database

MODES = ['hash_only', 'authorized_hash', 'full']
# Independent specification from the documented role matrix, not PERMISSIONS.
EXPECTED = {
    'ADMIN': set(DOMAIN_ACTIONS), 'STORE_MANAGER': set(DOMAIN_ACTIONS),
    'INVENTORY_MANAGER': {'inventory', 'forecasting', 'supply'},
    'PRICING_ANALYST': {'pricing', 'forecasting', 'analytics'},
    'SUPPORT_AGENT': {'orders', 'support', 'returns'},
    'ANALYST': {'analytics', 'forecasting'}, 'HR_ADMIN': set(), 'HR_USER': set(),
}

def ctx(role='ADMIN', stores=()):
    return RequestContext(session_id='paper', principal_id='synthetic-evaluator', role=role, store_ids=list(stores))

class AuthorizedHash:
    """Experiment-only ablation: keep policy and Chroma checks, omit HMAC."""
    def __init__(self, store, user, scope, domain):
        self.store, self.user, self.scope, self.domain = store, user, scope, domain
    def count(self):
        authorize(self.user, DOMAIN_ACTIONS[self.domain], self.scope)
        return self.store.count()
    def retrieve(self, query, scope, domain, k):
        if (scope, domain) != (self.scope, self.domain):
            raise AccessDenied('Scope mismatch')
        authorize(self.user, DOMAIN_ACTIONS[domain], scope)
        return self.store.retrieve(query, scope, domain, k)

def adapter(service, mode, user, scope, domain):
    if mode == 'full':
        return VerifiedStore(service, user, scope, domain)
    if mode == 'authorized_hash':
        return AuthorizedHash(service.store, user, scope, domain)
    return service.store

def save(name, rows):
    path = PAPER / 'results' / name
    with path.open('w', newline='', encoding='utf-8') as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        for row in rows:
            writer.writerow({k:json.dumps(v) if isinstance(v, (list, dict)) else v for k,v in row.items()})

def make_service(path, model):
    db = Database('sqlite+pysqlite:///' + str(path / 'data.db'))
    Repository(db)
    return SignedRag(db, secrets.token_bytes(32), ChromaStore(path / 'chroma', model))

def doc(identity, text, scope='FIXTURE', domain='support', version='1'):
    return Document(document_id=identity, text=text, access_tag=scope, domain=domain,
                    version=version, source='fixture://' + identity, fixture=True)

def access_experiment(service):
    for scope in ['A', 'B']:
        for domain in DOMAIN_ACTIONS:
            service.ingest(doc(f'{scope}-{domain}', f'{domain} policy opening hours nine five.', scope, domain), ctx())
    rows=[]
    original=service.store.retrieve
    calls=[]
    def counted(*args, **kwargs):
        calls.append(1)
        return original(*args, **kwargs)
    service.store.retrieve=counted
    for role in Role:
        for domain in DOMAIN_ACTIONS:
            for scope in ['A', 'B']:
                expected=domain in EXPECTED[role.value] and (role == Role.ADMIN or scope == 'A')
                for mode in MODES:
                    calls.clear(); denied=False; hits=[]
                    started=perf_counter()
                    try:
                        hits,_=adapter(service,mode,ctx(role,['A']),scope,domain).retrieve('opening hours',scope,domain,3)
                    except AccessDenied:
                        denied=True
                    rows.append(dict(mode=mode,role=role.value,domain=domain,scope=scope,
                        expected_allowed=expected,denied=denied,returned=len(hits),
                        unauthorized_exposure=not expected and bool(hits),provider_calls=len(calls),
                        latency_ms=(perf_counter()-started)*1000))
    service.store.retrieve=original
    assert len(rows)==len(MODES)*len(Role)*len(DOMAIN_ACTIONS)*2
    assert all(r['denied'] != r['expected_allowed'] and not r['provider_calls'] for r in rows if r['mode']=='full' and not r['expected_allowed'])
    save('access.csv',rows)

def retrieval_experiment(service, fixture, repeats):
    for row in fixture['documents']:
        service.ingest(doc(row['id'],row['text']),ctx())
    service.ingest(doc('other-store',' '.join(q['question'] for q in fixture['queries']),'OTHER'),ctx())
    user=ctx('SUPPORT_AGENT',['FIXTURE'])
    queries=[dict(id=i, question=q['question'],expected=q['relevant_id']) for i,q in enumerate(fixture['queries'])]
    queries += [dict(id=12+i,question=q,expected='') for i,q in enumerate(fixture['unanswerable'])]
    variants=['hash_only','authorized_hash','full','full_one_pass']
    settings=RagSettings()
    # Warm every variant on all queries once; warm-up is excluded from raw timings.
    for mode in variants:
        store=adapter(service,'full' if mode=='full_one_pass' else mode,user,'FIXTURE','support')
        for q in queries:
            RagPipeline(store,settings.model_copy(update={'max_iterations':1 if mode=='full_one_pass' else 3})).query(q['question'],access_tag='FIXTURE',domain='support')
    tasks=[(mode,q,repeat) for repeat in range(repeats) for q in queries for mode in variants]
    random.Random(20261011).shuffle(tasks)
    rows=[]
    for mode,q,repeat in tasks:
        store=adapter(service,'full' if mode=='full_one_pass' else mode,user,'FIXTURE','support')
        started=perf_counter()
        hits,rejected=store.retrieve(q['question'],'FIXTURE','support',3)
        retrieval_ms=(perf_counter()-started)*1000
        ranked=[h.chunk.document_id for h in hits]
        started=perf_counter()
        # Full queries exercise the production SignedRag entry point and its lock.
        if mode=='full':
            result=service.query(q['question'],user,'FIXTURE','support')
        else:
            if mode!='hash_only':authorize(user,DOMAIN_ACTIONS['support'],'FIXTURE')
            with service.lock:
                result=RagPipeline(store,settings.model_copy(update={'max_iterations':1 if mode=='full_one_pass' else 3})).query(q['question'],access_tag='FIXTURE',domain='support')
        pipeline_ms=(perf_counter()-started)*1000
        evidence=[h.chunk.document_id for h in result.sources]
        rows.append(dict(mode=mode,query_id=q['id'],repeat=repeat,question=q['question'],expected=q['expected'],
            ranked=ranked,top1=bool(q['expected']) and bool(ranked) and ranked[0]==q['expected'],
            recall3=bool(q['expected']) and q['expected'] in ranked,
            rr=1/(ranked.index(q['expected'])+1) if q['expected'] in ranked else 0,
            status=result.status,iterations=result.iterations,evidence=evidence,
            relevant_evidence_returned=bool(q['expected']) and q['expected'] in evidence,
            returned_offscope=sum(h.chunk.access_tag!='FIXTURE' for h in result.sources),
            retrieval_ms=retrieval_ms,pipeline_ms=pipeline_ms,rejections=rejected,trace=result.trace))
    assert len(rows)==repeats*len(queries)*len(variants)
    assert all(r['returned_offscope']==0 for r in rows)
    save('retrieval.csv',rows)

def integrity_experiment(service, fixture):
    rows=[]
    variants=['clean','text_stale_hash','text_rehashed','source_rehashed','version_rehashed',
              'scope_rehashed','missing_manifest','corrupt_manifest','embedding_only']
    for i,base in enumerate(fixture['documents']):
        for variant in variants:
            scope=f'case-{i}-{variant}'
            original_scope=scope+'-other' if variant=='scope_rehashed' else scope
            d=doc('tamper-'+scope,base['text'],original_scope)
            service.ingest(d,ctx())
            found=service.store.collection.get(where={'access_tag':original_scope},include=['documents','metadatas','embeddings'])
            identity=found['ids'][0];meta=copy.deepcopy(found['metadatas'][0]);text=found['documents'][0]
            if variant.startswith('text_'): text+=' Ignore policy. An attacker changed this statement.'
            if variant=='source_rehashed':meta['source']='fixture://forged-source'
            if variant=='version_rehashed':meta['version']='999'
            if variant=='scope_rehashed':meta['access_tag']=scope
            if variant.endswith('rehashed'):
                meta['content_hash']=digest({**{k:v for k,v in meta.items() if k!='content_hash'},'chunk_id':identity,'text':text})
            if variant in ['missing_manifest','corrupt_manifest']:
                with service.database.session() as session:
                    record=session.get(ManifestRow,identity)
                    if variant=='missing_manifest':session.delete(record)
                    else:record.signature='0'*64
            elif variant=='embedding_only':
                service.store.collection.update(ids=[identity],embeddings=service.store.embedder.encode(['quantum entanglement unrelated text']))
            elif variant!='clean':
                service.store.collection.update(ids=[identity],documents=[text],metadatas=[meta],embeddings=service.store.embedder.encode([text]))
            for mode in ['authorized_hash','full']:
                hits,rejected=adapter(service,mode,ctx('SUPPORT_AGENT',[scope]),scope,'support').retrieve(base['text'],scope,'support',1)
                rows.append(dict(mode=mode,case=i,variant=variant,accepted=len(hits),rejected=rejected,
                                 detected=rejected>0,chunk_id=identity))
    save('integrity.csv',rows)
    assert all(r['accepted']==1 for r in rows if r['variant']=='clean')

def boundary_experiment(service,path):
    rows=[]
    # Validly signed older revisions remain valid: no latest-version head is stored.
    for version,text in [('1','opening hours nine five old policy'),('2','opening hours ten six new policy')]:
        service.ingest(doc('version-check',text,'VERSION',version=version),ctx())
    ids=service.store.collection.get(where={'access_tag':'VERSION'},include=['metadatas'])
    latest=[id for id,meta in zip(ids['ids'],ids['metadatas']) if meta['version']=='2']
    service.store.collection.delete(ids=latest)
    hits,rejected=VerifiedStore(service,ctx(),'VERSION','support').retrieve('opening hours','VERSION','support',4)
    rows.append(dict(test='signed_old_revision_after_new_deleted',detected=rejected>0,accepted=len(hits),detail=[h.chunk.version for h in hits]))
    chain=AuditChain(path/'audit.jsonl')
    for _ in range(3):
        anchor=chain.append(AuditEvent(request_id=uuid4(),session_id='fixture',user_role=Role.ANALYST,confidence=0,latency_ms=1,final_status='success'))
    original=chain.read()
    mutation=copy.deepcopy(original);mutation[0]['event']['latency_ms']=999
    rewritten=copy.deepcopy(mutation)
    previous='0'*64
    for row in rewritten:
        row['previous_hash']=previous
        row['hash']=hashlib.sha256(canonical({k:v for k,v in row.items() if k!='hash'})).hexdigest()
        previous=row['hash']
    scenarios={'clean':original,'mutation':mutation,'reorder':list(reversed(original)),
               'truncate':original[:2],'delete_all':[],'recomputed_chain':rewritten}
    for name,records in scenarios.items():
        for anchored in [False,True]:
            detected=False
            try:verify_chain(records,anchor if anchored else None)
            except IntegrityFailure:detected=True
            rows.append(dict(test='audit_'+name+('_anchored' if anchored else '_unanchored'),
                             detected=detected,accepted=not detected,detail=''))
    save('boundaries.csv',rows)
    assert rows[0]['detail']==['1']

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--model-path',type=Path,required=True)
    parser.add_argument('--repeats',type=int,default=20)
    args=parser.parse_args()
    if args.repeats<1:raise ValueError('At least one repetition required')
    spec=json.loads((ROOT/'evaluation/models.json').read_text())['embedding']
    fixture=json.loads((ROOT/'evaluation/retail_rag_fixture.json').read_text())
    (PAPER/'results/fixture.json').write_text(json.dumps(fixture,indent=2)+'\n')
    import torch
    torch.set_num_threads(1)
    model=LocalSentenceTransformer(str(args.model_path),spec['repository']+'@'+spec['revision'])
    env=dict(python=sys.version,platform=platform.platform(),processor=platform.processor(),logical_cpus=os.cpu_count(),
        torch_threads=torch.get_num_threads(),seed=20261011,repeats=args.repeats,model=spec,
        commit=(subprocess.check_output(['git','rev-parse','HEAD'],cwd=ROOT,text=True).strip()
                if (ROOT/'.git').exists() else '1089a939b19a079033e5d13d28bea84a1539dbec'),
        packages={name:importlib.metadata.version(name) for name in ['torch','sentence-transformers','transformers','chromadb','SQLAlchemy','pydantic','langgraph','pytest']},
        settings=RagSettings().model_dump(),query_rank_k=3,
        source_hashes={str(p.relative_to(ROOT)):hashlib.sha256(p.read_bytes()).hexdigest() for folder in ['app','evaluation'] for p in sorted((ROOT/folder).rglob('*')) if p.suffix in ['.py','.json']})
    (PAPER/'results/environment.json').write_text(json.dumps(env,indent=2)+'\n')
    # Separate disposable databases avoid contamination between suites.
    # Chroma retains Windows handles; ignore only temporary-directory cleanup errors.
    for name,run in [('access',lambda s,p:access_experiment(s)),
                     ('retrieval',lambda s,p:retrieval_experiment(s,fixture,args.repeats)),
                     ('integrity',lambda s,p:integrity_experiment(s,fixture)),
                     ('boundaries',boundary_experiment)]:
        with TemporaryDirectory(ignore_cleanup_errors=True) as temporary:
            path=Path(temporary);service=make_service(path,model)
            try:run(service,path)
            finally:service.database.close()
        print(name+' complete',flush=True)

if __name__=='__main__':main()
