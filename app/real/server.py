"""Local, token-authenticated real profile. No demo, model or legacy data routes."""

from types import SimpleNamespace
from uuid import uuid4

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware

from app.core.exceptions import RetailOpsError
from app.enterprise.routes import ASSETS, CONSOLE, page
from app.integration.routes import audit_operation, context
from app.real.ledger import Entry, Ledger
from app.real.supervisor import Question, RealSupervisor
from app.realtime.config import RealtimeSettings
from app.realtime.connectors.open_meteo import OpenMeteo
from app.realtime.routes import ingest
from app.security.audit import AuditChain
from app.security.policy import TokenAuthenticator


def create_app(path, grants, *, coordinates=None):
    ledger = Ledger(path, grants)
    settings = RealtimeSettings(
        stream_mode="webhook",
        weather_enabled=coordinates is not None,
        weather_url="https://api.open-meteo.com/v1/forecast",
        weather_allowed_hosts=["api.open-meteo.com"],
        **({"weather_lat": coordinates[0], "weather_lon": coordinates[1]} if coordinates else {}),
    )
    api = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    api.add_middleware(TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1", "testserver"])
    api.state.runtime = SimpleNamespace(
        auth=TokenAuthenticator(grants), audit=AuditChain(path.with_suffix(path.suffix + ".audit.jsonl"))
    )
    api.state.email_auth = None
    api.state.realtime = SimpleNamespace(settings=settings, ingestor=ledger)
    supervisor = RealSupervisor(ledger, OpenMeteo(settings) if coordinates else None)
    api.state.candidate_supervisor = supervisor

    @api.middleware("http")
    async def headers(request, call_next):
        request.state.request_id = str(uuid4())
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        return response

    @api.exception_handler(RetailOpsError)
    async def deny(request, exc):
        return JSONResponse({"detail": "Authentication or permission required."}, status_code=exc.status_code)

    @api.get("/api/auth/session")
    def session():
        return {"enabled": False, "source": "REAL"}

    @api.get("/api/supervisor/options")
    def options(request: Request):
        ctx = context(request, "supervisor-discovery")
        result = supervisor.options(ctx)
        audit_operation(api.state.runtime, ctx, "real.options")
        return result

    @api.post("/api/supervisor/chat")
    async def chat(body: Question, request: Request):
        ctx = context(request, body.session_id)
        result = await supervisor.run(body, ctx)
        audit_operation(api.state.runtime, ctx, "real.supervisor")
        return result

    @api.post("/api/stock/entries")
    def record(body: Entry, request: Request):
        ctx = context(request, "store-entry")
        try:
            result = ledger.record(ctx, body)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from None
        audit_operation(api.state.runtime, ctx, "real." + body.kind)
        return result

    api.add_api_route("/api/stream/ingest", ingest, methods=["POST"])
    api.mount("/workspace-assets", StaticFiles(directory=ASSETS))
    api.mount("/console-assets", StaticFiles(directory=CONSOLE, check_dir=False))
    for route in ["/", "/models"]:
        api.add_api_route(route, page, methods=["GET"])
    return api
