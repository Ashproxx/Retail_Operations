"""Integrated FastAPI candidate; bearer grants are server-owned."""
from contextlib import asynccontextmanager
from uuid import uuid4
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.exception_handlers import http_exception_handler
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException
from app.dashboard.errors import browser_error
from app.core.config import Settings
from app.integration.config import RuntimeSettings
from app.integration.runtime import Runtime
from app.integration.routes import router
from app.core.exceptions import RetailOpsError
from app.core.logging import configure_logging
from app.services.database_service import Database
from app.enterprise.retail import RetailService
from app.employees.service import EmployeeService


def create_app(settings: Settings | None = None, runtime_factory=None) -> FastAPI:
    config = settings or RuntimeSettings()
    if not isinstance(config, RuntimeSettings):
        config = RuntimeSettings(**config.model_dump())
    logger = configure_logging(config.log_level)

    @asynccontextmanager
    async def lifespan(api: FastAPI):
        database = Database(config.database_url.get_secret_value(), schema_mode=config.schema_mode)
        api.state.database = database
        from app.enterprise.email_auth import EmailAuth
        api.state.email_auth = EmailAuth(config) if config.email_login else None
        api.state.password_auth = None
        api.state.candidate_inventory = None
        api.state.candidate_employees = None
        api.state.candidate_projects = None
        api.state.candidate_registry = None
        api.state.candidate_clients = None
        api.state.candidate_inbox = None
        api.state.candidate_supervisor = None
        try:
            if config.password_login:
                from app.auth.http import PasswordAuth
                api.state.password_auth = PasswordAuth(config)
            api.state.runtime = runtime_factory(database, config) if runtime_factory else Runtime(database, config)
            from threading import Lock
            api.state.retail=RetailService(api.state.runtime)
            api.state.employees=EmployeeService(api.state.runtime)
            # ponytail: one-worker turn lock; use per-session distributed locks for multi-worker deployment.
            api.state.workspace_lock=Lock()
            from app.business.service import Service
            api.state.business = Service(config.business_database) if config.business_database else None
            if config.candidate_database:
                from app.specialists.clients import Clients
                from app.specialists.employees import EmployeeAgent
                from app.specialists.inventory import InventoryAgent
                from app.specialists.projects import ProjectAgent
                from app.specialists.registry import Registry, audited

                snapshot = (config.candidate_database, config.candidate_sha256, config.candidate_client_grants)
                private_key = bytes.fromhex(config.candidate_private_key.get_secret_value()) if config.candidate_private_key else None
                api.state.candidate_inventory = InventoryAgent(*snapshot)
                api.state.candidate_employees = EmployeeAgent(*snapshot, private_key=private_key)
                api.state.candidate_projects = ProjectAgent(*snapshot)

                def audit(event):
                    api.state.runtime.audit.append(event)

                def project_tool(ctx, query):
                    return audited(ctx, 'projects', lambda: api.state.candidate_projects.run(ctx, query), audit)

                api.state.candidate_clients = Clients(
                    *snapshot, knowledge_path=config.candidate_knowledge_dir, project_tool=project_tool)
                api.state.candidate_registry = Registry(
                    api.state.candidate_inventory, api.state.candidate_employees, api.state.candidate_projects,
                    audit, api.state.candidate_clients)
                from app.specialists.supervisor import Supervisor
                model = None
                if config.supervisor_provider == 'ollama':
                    from app.llm.client import LocalClient
                    model = LocalClient(config.ollama_url, config.ollama_model, config.llm_timeout_seconds)
                api.state.candidate_supervisor = Supervisor(
                    api.state.candidate_registry, audit, model=model,
                    tool_timeout=config.supervisor_tool_timeout, model_timeout=config.llm_timeout_seconds,
                    cache_seconds=config.supervisor_cache_seconds, repository=api.state.runtime.repository)
                if config.candidate_inbox_database:
                    from app.specialists.inbox import Inbox
                    api.state.candidate_inbox = Inbox(config.candidate_inbox_database, api.state.candidate_clients,
                        lambda event: api.state.runtime.audit.append(event))
            yield
        finally:
            if api.state.candidate_supervisor is not None:
                api.state.candidate_supervisor.close()
            if api.state.candidate_clients is not None:
                api.state.candidate_clients.close()
            if api.state.candidate_projects is not None:
                api.state.candidate_projects.close()
            if api.state.candidate_employees is not None:
                api.state.candidate_employees.close()
            if api.state.candidate_inventory is not None:
                api.state.candidate_inventory.close()
            if api.state.password_auth is not None:
                api.state.password_auth.close()
            database.close()

    api = FastAPI(title=config.app_name, version="0.1.0", lifespan=lifespan)

    api.include_router(router)
    from app.enterprise.email_auth import router as auth_router
    api.include_router(auth_router)
    if config.password_login:
        from app.auth.http import router as password_router
        from fastapi.staticfiles import StaticFiles
        from pathlib import Path
        api.include_router(password_router)
        api.mount('/password-assets', StaticFiles(directory=Path(__file__).parent/'auth'/'static'), name='password-assets')
    from app.conversation.routes import router as conversation_router, mount_assistant
    api.include_router(conversation_router)
    mount_assistant(api)
    from app.dashboard.routes import mount_dashboard
    mount_dashboard(api)
    from app.enterprise.routes import mount as mount_enterprise, page as enterprise_page
    mount_enterprise(api)
    from app.enterprise.briefing import router as briefing_router
    api.include_router(briefing_router)
    from app.business.routes import router as business_router
    api.include_router(business_router)
    from app.specialists.routes import router as specialist_router
    api.include_router(specialist_router)
    from app.specialists.inbox_routes import router as client_inbox_router
    api.include_router(client_inbox_router)
    from app.specialists.supervisor_routes import router as supervisor_router
    api.include_router(supervisor_router)

    @api.middleware("http")
    async def request_metadata(request: Request, call_next):
        request.state.request_id = str(uuid4())
        try:
            password_auth = getattr(request.app.state, 'password_auth', None)
            if password_auth:
                denied = await password_auth.guard(request)
                if denied is not None:
                    response = denied
                else:
                    response = await password_dispatch(request, call_next, password_auth)
                response.headers.update({'Cache-Control':'no-store','X-Content-Type-Options':'nosniff',
                    'Referrer-Policy':'no-referrer','X-Frame-Options':'DENY',
                    'Content-Security-Policy':"default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"})
                if password_auth.secure: response.headers['Strict-Transport-Security']='max-age=31536000'
                response.headers['X-Request-ID']=request.state.request_id
                return response
            from app.enterprise.email_auth import COOKIE
            from app.security.policy import AuthenticationFailed
            from fastapi.responses import RedirectResponse
            auth = request.app.state.email_auth
            if auth and request.url.path in ['/', '/models', '/retail', '/employees', '/employee-work', '/management', '/datasets', '/assistant', '/dashboard']:
                try:
                    auth.authenticate(request.cookies.get(COOKIE, ''), 'page')
                except AuthenticationFailed:
                    return RedirectResponse('/login', status_code=303)
            response = await call_next(request)
        except Exception:
            # Never return or log raw exception text, payloads or credentials.
            response = error(request, 500, "internal_error", "An internal error occurred.")
        response.headers["X-Request-ID"] = request.state.request_id
        logger.info("request", extra={"event": "http_request", "request_id": request.state.request_id,
                                      "status_code": response.status_code})
        return response

    async def password_dispatch(request, call_next, auth):
        from app.security.policy import AuthenticationFailed
        from fastapi.responses import RedirectResponse
        if request.url.path in ['/', '/models', '/retail', '/employees', '/employee-work', '/management', '/datasets', '/assistant', '/dashboard']:
            try:
                auth.authenticate_request(request, 'page')
            except AuthenticationFailed:
                return RedirectResponse('/login', status_code=303)
        return await call_next(request)

    def error(request: Request, status: int, code: str, message: str):
        page = browser_error(request, status)
        if page is not None:
            return page
        return JSONResponse(status_code=status, content={"code": code, "message": message,
                            "request_id": request.state.request_id})

    @api.exception_handler(StarletteHTTPException)
    async def http_error(request: Request, exc: StarletteHTTPException):
        page = browser_error(request, exc.status_code)
        if page is not None:
            return page
        return await http_exception_handler(request, exc)

    @api.exception_handler(RetailOpsError)
    async def domain_error(request: Request, exc: RetailOpsError):
        # Class-specific messages are deliberately fixed to avoid data leaks.
        messages = {401: "Authentication required.", 403: "Access denied.", 404: "Requested resource was not found.", 422: "Invalid data.",
                    503: "Required component is unavailable."}
        return error(request, exc.status_code, exc.code, messages.get(exc.status_code, "An internal error occurred."))

    @api.exception_handler(RequestValidationError)
    async def invalid_request(request: Request, exc: RequestValidationError):
        return error(request, 422, "invalid_request", "Request does not match the required schema.")

    @api.get("/")
    def root(request: Request):
        if 'text/html' in request.headers.get('accept',''):return enterprise_page(request)
        return {"service": config.app_name, "stage": "integration-candidate", "docs": "/docs"}

    @api.get("/health")
    def health(request: Request):
        try:
            if not request.app.state.database.ping():
                raise RuntimeError("Database unavailable")
        except Exception:
            return error(request, 503, "database_unavailable", "Database health check failed.")
        return {"status": "ok", "database": "ok", "stage": "integration-candidate"}

    return api


app = create_app()
