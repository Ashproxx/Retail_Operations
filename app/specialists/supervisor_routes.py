"""One authenticated entry point into the candidate's four existing specialists."""

from fastapi import APIRouter, HTTPException, Request, Response

from app.integration.routes import context
from app.specialists.supervisor_contracts import Answer, Question

router = APIRouter(prefix="/api/supervisor")


@router.post("/chat", response_model=Answer)
async def chat(body: Question, request: Request, response: Response) -> Answer:
    principal = context(request, body.session_id)
    supervisor = getattr(request.app.state, "candidate_supervisor", None)
    if supervisor is None:
        raise HTTPException(503, "The synthetic candidate supervisor is not configured.")
    response.headers["Cache-Control"] = "no-store"
    return await supervisor.run(body, principal)
