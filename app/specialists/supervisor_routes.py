"""One authenticated entry point into the candidate's four existing specialists."""

from fastapi import APIRouter, HTTPException, Request, Response

from app.api.schemas import AuditEvent
from app.integration.routes import context
from app.specialists.discovery import options
from app.specialists.outbox import Delivery
from app.specialists.supervisor_contracts import Answer, Question

router = APIRouter(prefix="/api/supervisor")


@router.get("/options")
def discover(request: Request, response: Response) -> dict:
    principal = context(request, "supervisor-discovery")
    supervisor = getattr(request.app.state, "candidate_supervisor", None)
    if supervisor is None:
        raise HTTPException(503, "The synthetic candidate supervisor is not configured.")
    result = options(
        supervisor.registry,
        principal,
        inbox_enabled=getattr(request.app.state, "candidate_inbox", None) is not None,
    )
    result["email_enabled"] = Delivery.local().enabled
    records = sorted(
        {row["id"] for key in ("clients", "projects", "locations", "skus") for row in result[key]}
    )
    request.app.state.runtime.audit.append(
        AuditEvent(
            request_id=principal.request_id,
            session_id=principal.session_id,
            actor_id=principal.principal_id,
            user_role=principal.role,
            tools_called=["supervisor.discover"],
            documents_retrieved=records,
            subject_ids=records,
            confidence=0,
            latency_ms=0,
            final_status="success",
        )
    )
    response.headers["Cache-Control"] = "no-store"
    return result


@router.post("/chat", response_model=Answer)
async def chat(body: Question, request: Request, response: Response) -> Answer:
    principal = context(request, body.session_id)
    supervisor = getattr(request.app.state, "candidate_supervisor", None)
    if supervisor is None:
        raise HTTPException(503, "The synthetic candidate supervisor is not configured.")
    response.headers["Cache-Control"] = "no-store"
    return await supervisor.run(body, principal)
