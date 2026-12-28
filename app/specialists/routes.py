"""Opt-in specialist API using the existing authentication and audit path."""

from fastapi import APIRouter, HTTPException, Request, Response

from app.integration.routes import context
from app.specialists.contracts import (
    ClientQuery,
    CompanyWorkforceQuery,
    InventoryQuery,
    ProjectQuery,
    SpecialistResult,
    WorkforceQuery,
)
from app.specialists.errors import CandidateChanged, PrivateFieldsUnavailable
from app.specialists.registry import Registry, audited

router = APIRouter(prefix="/api/specialists")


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
    if (
        getattr(state, "candidate_inventory", None) is None
        or getattr(state, "candidate_operations", None) is None
    ):
        raise HTTPException(503, "The synthetic candidate is not configured.")
    try:
        if name == "employees" and body.mode in ("private", "company"):
            result = audited(
                principal,
                "employees",
                lambda: state.candidate_operations.employees(principal, body),
                state.runtime.audit.append,
                private=body.mode == "private",
            )
        else:
            result = Registry(
                state.candidate_inventory,
                state.candidate_operations,
                state.runtime.audit.append,
                clients=getattr(state, "candidate_clients", None),
            ).invoke(name, principal, body.model_dump(exclude_none=True))
        response.headers["Cache-Control"] = "no-store"
        return result
    except CandidateChanged:
        raise HTTPException(503, "Candidate changed; operator verification is required.") from None
    except PrivateFieldsUnavailable:
        raise HTTPException(503, "Private fields require operator verification.") from None
