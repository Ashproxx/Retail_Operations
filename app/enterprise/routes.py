"""Separate authenticated data APIs and public, data-free workspace shells."""
from pathlib import Path
from fastapi import APIRouter,Request,HTTPException,Query
from fastapi.responses import FileResponse,JSONResponse
from fastapi.staticfiles import StaticFiles
from app.integration.routes import context,audit_operation
from app.enterprise.contracts import WorkspaceTurn
from app.employees.security import AGGREGATE_ONLY, audit
from typing import Literal
from collections import Counter
from sqlalchemy import select
from app.api.schemas import Role
from app.enterprise.data import Product, Sale
from app.enterprise.retail import filters

router=APIRouter(prefix='/api')
ASSETS=Path(__file__).parent/'static'
CONSOLE=Path(__file__).resolve().parents[2]/'web'/'dist'


def page(request:Request):
    target=ASSETS/'index.html'
    if request.url.path in ('/', '/models') and getattr(request.app.state, 'candidate_supervisor', None) is not None:
        target=CONSOLE/'index.html'
        if not target.is_file():
            raise HTTPException(503,'Build the unified workspace with npm run build:workspace before starting the candidate demo.')
    return FileResponse(target,headers={'Cache-Control':'no-store','X-Content-Type-Options':'nosniff',
        'Content-Security-Policy':"default-src 'self'; script-src 'self'; style-src 'self'; connect-src 'self'; img-src 'self' data:; object-src 'none'; base-uri 'none'; frame-ancestors 'none'"})


def mount(api):
    api.include_router(router)
    from app.enterprise.shopper_routes import router as shopper_router
    api.include_router(shopper_router)
    api.mount('/workspace-assets',StaticFiles(directory=ASSETS),name='workspace-assets')
    api.mount('/console-assets',StaticFiles(directory=CONSOLE,check_dir=False),name='console-assets')
    for path in ['/models','/retail','/employees','/employee-work','/management','/datasets']:
        api.add_api_route(path,page,methods=['GET'],include_in_schema=False)


@router.get('/datasets/{kind}')
def dataset(request:Request,kind:Literal['products','employees'],offset:int=Query(0,ge=0),limit:int=Query(25,ge=1,le=100),summary_only:bool=False):
    ctx=context(request,'dataset-browser');runtime=request.app.state.runtime
    subjects=[];fields=[];status='denied'
    try:
        demo_path=getattr(request.app.state.retail,'live_demo_path',None)
        if summary_only and (not demo_path or kind != 'employees'):
            raise HTTPException(422, 'Attendance summaries require simulated employee records.')
        if demo_path:
            from app.live_demo.datasets import dataset as live_dataset
            result=live_dataset(demo_path,ctx,kind,offset,0 if summary_only else limit)
            fields=list(result['rows'][0]) if result['rows'] else []
            subjects=[r['employee_id'] for r in result['rows']] if kind=='employees' else []
        elif kind=='products':
            clauses=filters(ctx,{})
            with request.app.state.database.session() as s:
                records=list(s.scalars(select(Product).where(Product.sku_id.in_(select(Sale.sku_id).where(*clauses))).order_by(Product.sku_id)))
            counts=dict(Counter(r.payload.get('normalized_category') or r.payload.get('category') or 'Not recorded' for r in records))
            fields=['category','style_name','gender','color','size']
            rows=[{'sku_id':r.sku_id,**{k:r.payload.get(k) for k in fields}} for r in records[offset:offset+limit]]
            result={'total':len(records),'metrics':{'Catalog products':len(records)},'groups':counts,'rows':rows,
                    'note':'Products recorded in authorized sales history. On-hand inventory was not supplied; these counts are distinct SKUs, not stock units.',
                    'chart_title':'Product catalog by category','source':'POC Navi Mumbai Sales Dataset'}
        else:
            service=request.app.state.employees
            overview=service.overview(ctx)
            aggregate_only=ctx.role in AGGREGATE_ONLY
            records=[] if aggregate_only else service.rows(ctx,detail=True)
            page=records[offset:offset+limit]
            fields=['full_name','store_location','city','department','designation','shift','employment_status'] if page else []
            subjects=[r['employee_id'] for r in page]
            result={'total':None if aggregate_only else len(records),
                    'metrics':{k:v for k,v in overview['metrics'].items() if k in ['Employees','Active employees','Privacy']},
                    'groups':overview['groups'].get('employment_status',{}),
                    'rows':[{k:r.get(k) for k in fields} for r in page],
                    'note':'Recorded employment status from the supplied HR snapshot, not live attendance or who is on duty.' + (' Your role allows aggregates only.' if aggregate_only else ''),
                    'chart_title':'Staff by recorded employment status','source':'POC Navi Mumbai Employee Dataset'}
        status='success'
        return JSONResponse({**result,'offset':offset,'limit':limit,'synthetic':True},headers={'Cache-Control':'no-store'})
    finally:
        audit(runtime,ctx,'dataset.'+kind,status,subjects,fields if status=='success' else [])


@router.get('/retail/options')
def retail_options(request:Request):
    ctx=context(request,'retail-discovery');status='denied'
    try:
        result=request.app.state.retail.options(ctx);status='success';return result
    finally:audit_operation(request.app.state.runtime,ctx,'retail.discover',status)


@router.post('/retail/chat')
def retail_chat(body:WorkspaceTurn,request:Request):
    ctx=context(request,body.session_id)
    try:
        with request.app.state.workspace_lock:return request.app.state.retail.run(body,ctx)
    except ValueError:raise HTTPException(422,'Choose a valid option, date or bounded forecast horizon.') from None


@router.post('/retail/shopper-segments')
async def shopper_segments(request:Request):
    from app.ml.customer_segments import SegmentInput, segment
    from app.ml.registry import fingerprint
    ctx=context(request,'shopper-segment-preview');status='denied'
    try:
        if ctx.role not in [Role.ADMIN,Role.MANAGEMENT,Role.STORE_MANAGER]:
            raise HTTPException(403,'Shopper previews require management access')
        raw=bytearray()
        async for chunk in request.stream():
            if len(raw)+len(chunk)>10_000_000:
                raise HTTPException(413,'Shopper input must be at most 10 MB')
            raw.extend(chunk)
        try:body=SegmentInput.model_validate_json(bytes(raw))
        except ValueError:raise HTTPException(422,'Invalid shopper JSON: check identities, dates, currency and integer amounts') from None
        if ctx.role!=Role.ADMIN and body.store_id not in ctx.store_ids:
            raise HTTPException(403,'Store is outside your access scope')
        if any(value>2**53-1 for value in [body.high_value_minor,body.repeat_orders,*(e.amount_minor for e in body.events)]):
            raise HTTPException(422,'Website numbers must be exact safe integers. Use the local CLI for larger values.')
        try:result=segment(body)
        except ValueError:raise HTTPException(422,'Invalid purchase history: check unique orders and linked refunds') from None
        if any(row['net_monetary_minor']>2**53-1 for row in result['assignments']):
            raise HTTPException(422,'Shopper totals exceed exact website integer limits. Use the local CLI.')
        status='success'
        return JSONResponse({'payload':result,'sha256':fingerprint(result)},headers={'Cache-Control':'no-store'})
    finally:audit_operation(request.app.state.runtime,ctx,'retail.shopper.preview',status)


@router.get('/employees/options')
def employee_options(request:Request):
    ctx=context(request,'employee-discovery');status='denied'
    try:
        result=request.app.state.employees.options(ctx);status='success';return result
    finally:audit(request.app.state.runtime,ctx,'employee.discover',status,fields=['aggregate_dimensions'] if status=='success' else [])


@router.get('/employees/search')
def employee_search(request:Request,q:str=Query(min_length=1,max_length=200)):
    return request.app.state.employees.search(q,context(request,'employee-search'))


@router.get('/employees/overview')
def employee_overview(request:Request):
    ctx=context(request,'employee-overview');result=None
    try:
        result=request.app.state.employees.overview(ctx);return result
    finally:audit(request.app.state.runtime,ctx,'employee.overview','success' if result else 'denied',fields=list((result or {}).get('metrics',{})))


@router.post('/employees/chat')
def employee_chat(body:WorkspaceTurn,request:Request):
    ctx=context(request,body.session_id)
    try:
        with request.app.state.workspace_lock:return request.app.state.employees.run(body,ctx)
    except ValueError:raise HTTPException(422,'Choose a valid employee option.') from None
