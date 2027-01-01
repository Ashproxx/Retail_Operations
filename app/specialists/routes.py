"""Opt-in specialist API using the existing authentication and audit path."""

import hashlib
import json
from time import perf_counter
from typing import Literal

from fastapi import APIRouter, HTTPException, Request, Response

from app.api.schemas import AuditEvent
from app.integration.routes import context
from app.security.policy import AccessDenied
from app.specialists.contracts import (
    ClientQuery,
    CompanyWorkforceQuery,
    InventoryQuery,
    ProjectQuery,
    SpecialistResult,
    WorkforceQuery,
)
from app.specialists.dashboard import DashboardQuery, build_report
from app.specialists.dashboard_exports import export_response
from app.specialists.errors import CandidateChanged, PrivateFieldsUnavailable
from app.specialists.registry import audited

router = APIRouter(prefix="/api/specialists")


@router.post("/dashboard")
def dashboard(
    body: DashboardQuery,
    request: Request,
    response: Response,
    format: Literal["json", "csv", "xlsx", "pdf"] = "json",
):
    principal = context(request, "dashboard-" + body.section)
    state = request.app.state
    started = perf_counter()
    status = "error"
    try:
        registry = getattr(state, "candidate_registry", None)
        if registry is None:
            raise HTTPException(503, "The synthetic candidate is not configured.")
        report = build_report(registry, principal, body)
        # Compare only after reauthorizing and rebuilding from current evidence.
        # A downloaded report must still describe the values the viewer inspected.
        revision = hashlib.sha256(json.dumps(report, sort_keys=True).encode()).hexdigest()
        if format != "json" and request.headers.get("if-match") not in (None, f'"{revision}"'):
            status = "changed"
            raise HTTPException(412, "The report changed. Refresh the report before exporting.")
        if format == "json":
            report["revision"] = revision
        response.headers["Cache-Control"] = "no-store"
        result = report if format == "json" else export_response(report, format)
        status = "success"
        return result
    except AccessDenied:
        status = "denied"
        raise
    except CandidateChanged:
        status = "unavailable"
        raise HTTPException(503, "Candidate changed. Operator verification is required.") from None
    finally:
        state.runtime.audit.append(
            AuditEvent(
                request_id=principal.request_id,
                session_id=principal.session_id,
                user_role=principal.role,
                actor_id=principal.principal_id,
                tools_called=[f"dashboard.{body.section}.{format}"],
                subject_ids=[
                    v for v in (body.client_id, body.location_id, body.sku_id, body.project_id) if v
                ],
                confidence=0,
                latency_ms=(perf_counter() - started) * 1000,
                final_status=status,
            )
        )


@router.post("/inventory", response_model=SpecialistResult)
def inventory(body: InventoryQuery, request: Request, response: Response):
    return run("inventory", body, request, response)


@router.post("/employees", response_model=SpecialistResult)
def employees(body: WorkforceQuery | CompanyWorkforceQuery, request: Request, response: Response):
    return run("employees", body, request, response)


@router.post("/projects", response_model=SpecialistResult)
def projects(body: ProjectQuery, request: Request, response: Response):
    return run("projects", body, request, response)


@router.post("/clients", response_model=SpecialistResult)
def clients(body: ClientQuery, request: Request, response: Response):
    return run("clients", body, request, response)


def run(name, body, request, response):
    principal = context(request, "specialist-" + name)
    state = request.app.state
    registry = getattr(state, "candidate_registry", None)
    if registry is None:
        raise HTTPException(503, "The synthetic candidate is not configured.")
    try:
        if name == "employees" and body.mode in ("private", "company"):
            result = audited(
                principal,
                "employees",
                lambda: state.candidate_employees.run(principal, body),
                state.runtime.audit.append,
                private=body.mode == "private",
            )
        else:
            result = registry.invoke(name, principal, body.model_dump(exclude_none=True))
        response.headers["Cache-Control"] = "no-store"
        return result
    except CandidateChanged:
        raise HTTPException(503, "Candidate changed; operator verification is required.") from None
    except PrivateFieldsUnavailable:
        raise HTTPException(503, "Private fields require operator verification.") from None
