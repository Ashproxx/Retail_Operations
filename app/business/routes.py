"""Authenticated planning APIs reuse existing grants and metadata-only audit."""
from datetime import date, datetime
from zoneinfo import ZoneInfo
from typing import Literal
from fastapi import APIRouter, HTTPException, Request, Query
from fastapi.responses import JSONResponse
from pydantic import ValidationError
from app.business.contracts import Mutation, SCHEMAS, Brief, Scenario, EvidenceQuery, DEFAULT_STAGES
from app.business.scenarios import scenario
from app.business.insights import recommend, extract, planning, evidence
from app.business.cases import Experiment, Olist, experiment, olist
from app.business import reports
from app.integration.routes import context, audit_operation

router = APIRouter(prefix='/api/business')


def access(request):
    ctx = context(request, 'business-planning')
    if ctx.role.value not in ['ADMIN', 'MANAGEMENT', 'STORE_MANAGER', 'HR_ADMIN', 'TEAM_LEAD', 'EMPLOYEE']:
        raise HTTPException(403, 'Your role has no planning access')
    service = request.app.state.business
    if service is None:
        raise HTTPException(503, 'Planning is not configured. Initialize the separate planning database and restart with RETAILOPS_BUSINESS_DATABASE.')
    return ctx, service


def response(data):
    return JSONResponse(data, headers={'Cache-Control': 'no-store'})


@router.get('/schema')
def schema(request: Request):
    ctx, _ = access(request)
    return response({'schemas': {k: v.model_json_schema() for k, v in SCHEMAS.items()},
                     'default_pipeline_stages': DEFAULT_STAGES + ['lost'],
                     'scenario_schema': Scenario.model_json_schema(),
                     'role': ctx.role.value, 'principal': ctx.principal_id, 'stores': ctx.store_ids})


@router.post('/scenario')
def opportunity_scenario(request: Request, body: Scenario):
    ctx, service = access(request)
    if ctx.role.value not in ['ADMIN', 'MANAGEMENT', 'STORE_MANAGER']:
        raise HTTPException(403, 'Opportunity scenarios require management access')
    result = scenario(service.list(ctx), body)
    audit_operation(request.app.state.runtime, ctx, 'business.scenario')
    return response(result)


@router.get('/records')
def records(request: Request, source: Literal['operational', 'simulated', 'copied-unverified'] = 'simulated',
            store: str | None = Query(default=None, max_length=128)):
    ctx, service = access(request)
    rows = [r for r in service.list(ctx) if r['source'] == source and (store is None or r['store_id'] == store)]
    audit_operation(request.app.state.runtime, ctx, 'business.read')
    return response({'records': rows, 'source': source})


@router.post('/records/{kind}/{identity}')
def save(request: Request, kind: str, identity: str, body: Mutation):
    ctx, service = access(request)
    if not 1 <= len(identity) <= 128:
        raise HTTPException(422, 'Invalid record ID')
    if kind == 'member' and body.data.get('employee_id'):
        from sqlalchemy import select
        from app.employees.data import Employee
        with request.app.state.database.session() as session:
            person = session.scalar(select(Employee).where(Employee.employee_id == body.data['employee_id'], Employee.store_id == body.store_id))
        if person is None:
            raise HTTPException(422, 'Employee reference must exist in this store; omit it for an unlinked planning member')
    status = 'denied'
    try:
        result = service.save(ctx, kind, identity, body)
        status = 'success'
        return response(result)
    except ValidationError:
        raise HTTPException(422, 'Check required fields, dates and allowed values') from None
    finally:
        audit_operation(request.app.state.runtime, ctx, 'business.write.' + kind[:30], status)


@router.get('/history/{identity}')
def history(request: Request, identity: str):
    ctx, service = access(request)
    result = service.history(ctx, identity)
    audit_operation(request.app.state.runtime, ctx, 'business.history')
    return response({'history': result})


@router.get('/planning')
def overview(request: Request, source: Literal['operational', 'simulated', 'copied-unverified'] = 'simulated',
             as_of: date | None = None):
    ctx, service = access(request)
    rows = [r for r in service.list(ctx) if r['source'] == source]
    audit_operation(request.app.state.runtime, ctx, 'business.planning')
    return response(planning(rows, as_of or datetime.now(ZoneInfo('Asia/Kolkata')).date()) | {'source': source})


@router.post('/recommend')
def sepm(request: Request, body: Brief):
    ctx, _ = access(request)
    audit_operation(request.app.state.runtime, ctx, 'business.sepm')
    return response(recommend(body))


@router.post('/evidence')
def search_evidence(request: Request, body: EvidenceQuery):
    ctx, service = access(request)
    result = evidence(service.list(ctx), body)
    audit_operation(request.app.state.runtime, ctx, 'business.evidence')
    return response(result)


@router.get('/communications/{identity}/candidates')
def candidates(request: Request, identity: str):
    ctx, service = access(request)
    item = next((r for r in service.list(ctx) if r['id'] == identity and r['kind'] == 'communication'), None)
    if item is None:
        raise HTTPException(404, 'Communication not available in your scope')
    audit_operation(request.app.state.runtime, ctx, 'business.extract')
    return response(extract(item))


@router.post('/cases/experiment')
def experiment_case(request: Request, body: Experiment):
    ctx, service = access(request)
    if ctx.role.value != 'ADMIN':
        raise HTTPException(403, 'Case-study imports require an administrator')
    try:
        result = experiment(body)
    except (ValueError, TypeError, KeyError):
        raise HTTPException(422, 'Invalid experiment CSV: check unique users, variants, dates, mature windows and binary outcomes') from None
    audit_operation(request.app.state.runtime, ctx, 'case.experiment')
    return response(reports.save(service.path, ctx, 'experiment', body, result))


@router.post('/cases/olist')
def olist_case(request: Request, body: Olist):
    ctx, service = access(request)
    if ctx.role.value != 'ADMIN':
        raise HTTPException(403, 'Case-study imports require an administrator')
    try:
        result = olist(body)
    except (ValueError, TypeError, KeyError):
        raise HTTPException(422, 'Invalid case-study tables: check required columns, unique keys, dates, money and joins') from None
    audit_operation(request.app.state.runtime, ctx, 'case.olist')
    return response(reports.save(service.path, ctx, 'olist', body, result))


@router.get('/cases/reports')
def case_reports(request: Request, offset: int = Query(default=0, ge=0), limit: int = Query(default=25, ge=1, le=100)):
    ctx, service = access(request)
    result = reports.list_reports(service.path, ctx, offset, limit)
    audit_operation(request.app.state.runtime, ctx, 'case.reports')
    return response(result)


@router.get('/cases/reports/{identity}')
def case_report(request: Request, identity: str):
    ctx, service = access(request)
    result = reports.read(service.path, ctx, identity)
    audit_operation(request.app.state.runtime, ctx, 'case.report')
    return response(result)
