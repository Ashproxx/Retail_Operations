"""Explicit user commands for the draft inbox; never registered as model tools."""

from fastapi import APIRouter, HTTPException, Query, Request, Response

from app.api.schemas import AuditEvent
from app.integration.routes import context
from app.security.policy import AccessDenied
from app.specialists.inbox_contracts import CreateDraft, DispatchDraft, EditDraft, ReconcileDraft, ReviewDraft

router = APIRouter(prefix="/api/specialists/clients/drafts")


def call(request, response, operation, *, write=False):
    ctx = context(request, "client-inbox")
    inbox = getattr(request.app.state, "candidate_inbox", None)
    if inbox is None:
        raise HTTPException(503, "The client draft inbox is not configured.")
    audit = request.app.state.runtime.audit.append
    try:
        result = operation(inbox, ctx)
    except (AccessDenied, HTTPException):
        audit(
            AuditEvent(
                request_id=ctx.request_id,
                session_id=ctx.session_id,
                user_role=ctx.role,
                actor_id=ctx.principal_id,
                tools_called=["clients.inbox"],
                confidence=0,
                latency_ms=0,
                final_status="denied",
            )
        )
        raise
    if not write:
        ids = [result["id"]] if "id" in result else sorted({r["id"] for r in result.get("items", [])})
        audit(
            AuditEvent(
                request_id=ctx.request_id,
                session_id=ctx.session_id,
                user_role=ctx.role,
                actor_id=ctx.principal_id,
                tools_called=["clients.inbox.read"],
                subject_ids=ids,
                documents_retrieved=ids,
                confidence=0,
                latency_ms=0,
                final_status="success",
            )
        )
    response.headers["Cache-Control"] = "no-store"
    return result


@router.post("")
def create(body: CreateDraft, request: Request, response: Response):
    return call(request, response, lambda box, ctx: box.create(ctx, body), write=True)


@router.get("")
def page(
    request: Request,
    response: Response,
    client_id: str = Query(pattern=r"^client-[1-3]$"),
    limit: int = Query(25, ge=1, le=100),
    before: int | None = Query(None, ge=0),
    snapshot: int | None = Query(None, ge=0),
):
    return call(
        request,
        response,
        lambda box, ctx: box.page(ctx, client_id, limit=limit, before=before, snapshot=snapshot),
    )


@router.get("/{identity}")
def get(identity: str, request: Request, response: Response):
    return call(request, response, lambda box, ctx: box.get(ctx, identity))


@router.get("/{identity}/history")
def history(
    identity: str,
    request: Request,
    response: Response,
    after: int = Query(0, ge=0),
    limit: int = Query(25, ge=1, le=100),
):
    return call(request, response, lambda box, ctx: box.history(ctx, identity, after=after, limit=limit))


@router.patch("/{identity}")
def edit(identity: str, body: EditDraft, request: Request, response: Response):
    return call(request, response, lambda box, ctx: box.change(ctx, identity, body), write=True)


@router.post("/{identity}/review")
def review(identity: str, body: ReviewDraft, request: Request, response: Response):
    return call(request, response, lambda box, ctx: box.change(ctx, identity, body), write=True)


@router.post("/{identity}/dispatch")
def dispatch(identity: str, body: DispatchDraft, request: Request, response: Response):
    return call(request, response, lambda box, ctx: box.dispatch(ctx, identity, body), write=True)


@router.post("/{identity}/reconcile")
def reconcile(identity: str, body: ReconcileDraft, request: Request, response: Response):
    return call(request, response, lambda box, ctx: box.reconcile(ctx, identity, body), write=True)
