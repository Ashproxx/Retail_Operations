"""Bounded, authenticated local shopper storage APIs. No raw IDs in audit logs."""
import sqlite3
from typing import Literal
from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool
from app.integration.routes import context, audit_operation
from app.live_demo.store import now_utc
from app.ml import shopper_history as history
from app.ml import shopper_models as models

router = APIRouter(prefix='/api/retail/shoppers')


def path(request):
    value = getattr(request.app.state.retail, 'live_demo_path', None)
    if value is None:
        raise HTTPException(503, 'Start the configured local retail website to use saved shopper history.')
    return value


def execute(request, name, callback):
    ctx = context(request, 'shopper-'+name)
    status = 'denied'
    try:
        history.permitted(ctx)
        result = callback(path(request), ctx)
        status = 'success'
        return JSONResponse(result, headers={'Cache-Control': 'no-store'})
    except ValueError:
        raise HTTPException(422, 'Invalid shopper history: check stable IDs, unique orders, linked refunds, dates and exact integer limits.') from None
    except sqlite3.OperationalError:
        raise HTTPException(503, 'Shopper storage is temporarily unavailable. Retry the same operation after checking the local database.') from None
    finally:
        audit_operation(request.app.state.runtime, ctx, 'retail.shoppers.'+name, status)


@router.get('/owners')
def owners(request: Request, scope_id: str):
    def read(p, ctx):
        with history.connect(p) as db:
            history.require(db)
            s = history.scope(db, ctx, scope_id)
        return {'owners': history.owners(request.app.state.runtime.auth.grants(), s['store_id'], now_utc())}
    return execute(request, 'owners', read)


@router.get('/snapshots/{identity}')
def snapshot(request: Request, identity: str, offset: int = Query(0, ge=0), limit: int = Query(25, ge=1, le=100), export: bool = False):
    return execute(request, 'snapshot.read', lambda p, ctx: history.read_snapshot(p, ctx, identity, offset, limit, export))


@router.get('/actions/{identity}/history')
def action_history(request: Request, identity: str, offset: int = Query(0, ge=0), limit: int = Query(25, ge=1, le=100)):
    return execute(request, 'action.history', lambda p, ctx: history.action_history(p, ctx, identity, offset, limit))


@router.get('/{kind}')
def listing(request: Request, kind: Literal['scopes', 'snapshots', 'actions'], offset: int = Query(0, ge=0), limit: int = Query(25, ge=1, le=100)):
    return execute(request, kind+'.list', lambda p, ctx: history.listing(p, ctx, kind, offset, limit))


@router.post('/{command}')
async def mutate(request: Request, command: Literal['import', 'snapshot', 'review']):
    # Authorize before reading any potentially private body; sanitize validation errors.
    ctx = context(request, 'shopper-write')
    try:
        history.permitted(ctx)
        raw = bytearray()
        async for chunk in request.stream():
            if len(raw)+len(chunk) > 10_000_000:
                raise HTTPException(413, 'Shopper input must be at most 10 MB')
            raw.extend(chunk)
        schema = {'import': history.Import, 'snapshot': history.Snapshot, 'review': history.Review}[command]
        try:
            body = schema.model_validate_json(bytes(raw))
        except ValueError:
            raise HTTPException(422, 'Invalid shopper request. Check required fields, dates, identities and integer values.') from None
    except Exception:
        audit_operation(request.app.state.runtime, ctx, 'retail.shoppers.'+command, 'denied')
        raise
    def run(p, verified):
        if command == 'import': return history.ingest(p, verified, body, now_utc())
        if command == 'snapshot': return history.capture(p, verified, body, now_utc())
        return history.review(p, verified, body, now_utc(), request.app.state.runtime.auth.grants())
    return await run_in_threadpool(execute, request, command, run)


@router.get('/ml/list/{kind}')
def model_list(request: Request, kind: Literal['models','batches'], offset: int = Query(0, ge=0), limit: int = Query(25, ge=1, le=100)):
    return execute(request, 'ml.'+kind, lambda p,ctx: models.listing(p,ctx,kind,offset,limit))


@router.get('/ml/read/{kind}/{identity}')
def model_read(request: Request, kind: Literal['model-history','batch','observation','observation-history'], identity: str, offset: int = Query(0, ge=0), limit: int = Query(25, ge=1, le=100)):
    return execute(request, 'ml.'+kind, lambda p,ctx: models.read(p,ctx,kind,identity,offset,limit))


@router.post('/ml/{command}')
async def model_mutate(request: Request, command: Literal['release','predict','observe']):
    ctx=context(request,'shopper-model-write')
    try:
        models.administrator(ctx) if command=='release' else history.permitted(ctx)
        raw=bytearray()
        async for chunk in request.stream():
            if len(raw)+len(chunk)>100_000:raise HTTPException(413,'Model commands must be at most 100 KB; data comes from saved local history.')
            raw.extend(chunk)
        try:
            body={'release':models.Release,'predict':models.Batch,'observe':models.Observe}[command].model_validate_json(bytes(raw))
        except ValueError:
            raise HTTPException(422,'Invalid model command: check dates, references and integer parameters.') from None
    except Exception:
        audit_operation(request.app.state.runtime,ctx,'retail.shoppers.ml.'+command,'denied')
        raise
    return await run_in_threadpool(execute, request, 'ml.'+command, lambda p,verified: getattr(models,command)(p,verified,body,now_utc()))
