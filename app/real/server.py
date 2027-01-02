"""Local, token-authenticated real profile. No demo, model or legacy data routes."""

from types import SimpleNamespace
from uuid import uuid4

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware

from app.core.exceptions import RetailOpsError
from app.enterprise.routes import ASSETS, CONSOLE, page
from app.integration.routes import audit_operation, context
from app.real.counts import PhysicalCount, review, submit
from app.real.ledger import Entry, Identifier, Ledger
from app.real.supervisor import Question, RealSupervisor
from app.realtime.config import RealtimeSettings
from app.realtime.connectors.open_meteo import OpenMeteo
from app.realtime.routes import ingest
from app.security.audit import AuditChain
from app.security.policy import TokenAuthenticator


def create_app(path, grants, *, coordinates=None, store_coordinates=None):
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
    mapped = {}
    if store_coordinates:
        with ledger.connect() as db:
            valid = {r[0] for r in db.execute("SELECT id FROM stores")}
        if set(store_coordinates) - valid:
            raise ValueError("Unknown store in weather settings.")
        for store, (lat, lon) in store_coordinates.items():
            mapped[store] = OpenMeteo(
                RealtimeSettings(
                    weather_enabled=True,
                    weather_lat=lat,
                    weather_lon=lon,
                    weather_url=settings.weather_url,
                    weather_allowed_hosts=settings.weather_allowed_hosts,
                )
            )
    supervisor = RealSupervisor(ledger, OpenMeteo(settings) if coordinates else None, mapped)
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

    @api.get("/api/stock/missing")
    def missing(
        request: Request, client_id: Identifier, location_id: Identifier, after: Identifier | None = None
    ):
        ctx = context(request, "stock-missing")
        with ledger.connect() as db:
            ledger.scope(db, ctx, client_id, location_id, "inventory.read")
            pending = db.execute(
                """SELECT sku,updated,(SELECT opened FROM real_ledger) AS unknown_since
                FROM positions WHERE store=? AND sku>? AND quantity IS NULL ORDER BY sku LIMIT 101""",
                (location_id, after or ""),
            ).fetchall()
        audit_operation(api.state.runtime, ctx, "real.count.missing")
        return {
            "source": "REAL",
            "positions": [dict(r) for r in pending[:100]],
            "next": pending[99]["sku"] if len(pending) > 100 else None,
        }

    @api.get("/api/stock/entries")
    def history(
        request: Request,
        client_id: Identifier,
        location_id: Identifier,
        sku_id: Identifier,
        limit: int = Query(25, ge=1, le=100),
    ):
        ctx = context(request, "store-history")
        with ledger.connect() as db:
            ledger.scope(db, ctx, client_id, location_id, "inventory.read")
            ledger.scope(db, ctx, client_id, location_id, "analytics.read")
            rows = db.execute(
                """SELECT m.txn,m.sku,m.kind,CASE WHEN m.kind='sale' THEN -m.units
                WHEN m.kind='quarantined_return' THEN 0 ELSE m.units END AS units,
                CASE WHEN m.kind='quarantined_return' THEN m.units ELSE 0 END AS quarantined,
                COALESCE(s.source,'workspace') AS source, COALESCE(s.occurred_at,m.stamp) AS occurred_at,m.stamp AS received_at
                FROM movements m LEFT JOIN sales_events s ON m.txn=s.txn_id
                WHERE m.store=? AND m.sku=? ORDER BY m.stamp DESC,m.rowid DESC LIMIT ?""",
                (location_id, sku_id, limit),
            )
            movements = [dict(r) for r in rows]
        audit_operation(api.state.runtime, ctx, "real.movements")
        return {"source": "REAL", "movements": movements}

    @api.post("/api/stock/counts")
    def count(body: PhysicalCount, request: Request):
        ctx = context(request, "stock-count")
        try:
            result = submit(ledger, ctx, body)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from None
        audit_operation(api.state.runtime, ctx, "real.count.submit")
        return result

    @api.get("/api/stock/counts/{identity}")
    @api.post("/api/stock/counts/{identity}/approve")
    def check_count(identity: str, request: Request):
        ctx = context(request, "stock-count")
        approve = request.method == "POST"
        try:
            result = review(ledger, ctx, identity, approve=approve)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from None
        audit_operation(api.state.runtime, ctx, "real.count.approve" if approve else "real.count.review")
        return result

    api.add_api_route("/api/stream/ingest", ingest, methods=["POST"])
    api.mount("/workspace-assets", StaticFiles(directory=ASSETS))
    api.mount("/console-assets", StaticFiles(directory=CONSOLE, check_dir=False))
    for route in ["/", "/models"]:
        api.add_api_route(route, page, methods=["GET"])
    return api
