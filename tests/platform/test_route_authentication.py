"""Anonymous requests must reach authentication on every registered workspace operation."""

from fastapi import routing

from tests.platform.test_credentials import EMAIL, PASSWORD
from tests.platform.test_role_access import CHAT, CLIENT, DRAFTS, ITEM, PROJECT
from tests.platform.test_role_access import candidate as candidate
from tests.platform.test_role_access import client as client

# Pre-session forms accept anonymous requests but reject missing credentials.
PUBLIC = {("GET", "/login"): 200, ("GET", "/health"): 200}
PUBLIC.update(
    {
        ("POST", "/api/password/" + action): 422
        for action in ("begin", "setup", "enroll", "complete", "accept-invite", "reset")
    }
)
DISABLED = {("POST", "/api/auth/request"), ("POST", "/api/auth/verify")}

# Supply valid request shapes so a validation error cannot masquerade as an authentication check.
ID = "00000000-0000-4000-8000-000000000001"
DAY = "2026-01-01"
TURN = {"session_id": "test", "message": "Inventory"}
CHANGE = {"operation_id": ID, "expected_version": 1, "reason": "test"}
BODIES = {
    "/api/auth/request": {"email": EMAIL},
    "/api/auth/verify": {"email": EMAIL, "token": ID},
    "/api/password/recovery/rotate": {"password": PASSWORD, "code": "000000"},
    "/api/password/revoke": {"session_id": ID},
    "/api/chat": TURN,
    "/api/forecast": TURN,
    "/api/query": {"session_id": "test", "agent": "inventory"},
    "/api/rag/ingest": {
        "session_id": "test",
        "document": dict.fromkeys(
            ("document_id", "version", "source", "domain", "access_tag", "text"), "test"
        ),
    },
    "/api/rag/query": {"session_id": "test", "question": "test", "store_id": "S1", "domain": "test"},
    "/api/feedback": {"session_id": "test", "request_id": ID, "rating": 1},
    "/api/conversation": TURN,
    "/api/retail/chat": TURN,
    "/api/employees/chat": TURN,
    "/api/briefing/ask": {"question": "test", "report_id": "a" * 64},
    "/api/business/scenario": {
        "opportunity_id": "test",
        "team_id": "test",
        "start": DAY,
        "end": DAY,
        "required_hours": 1,
        "price_minor": 1,
    },
    "/api/business/records/{kind}/{identity}": {
        **CHANGE,
        "store_id": "S1",
        "source": "simulated",
        "data": {},
    },
    "/api/business/evidence": {"query": "test"},
    "/api/business/cases/experiment": {
        "csv": "test",
        "as_of": DAY,
        "outcome_days": 1,
        "primary_metric": "test",
        "licence_confirmation": "test",
    },
    "/api/business/cases/olist": dict.fromkeys(
        ("orders_csv", "items_csv", "customers_csv", "reviews_csv", "licence_confirmation"), "test"
    ),
    "/api/specialists/inventory": ITEM,
    "/api/specialists/dashboard": {"section": "inventory", "client_id": "client-1"},
    "/api/specialists/employees": PROJECT,
    "/api/specialists/projects": PROJECT,
    "/api/specialists/clients": CLIENT,
    DRAFTS: {"operation_id": ID, "query": CLIENT},
    DRAFTS + "/{identity}": {**CHANGE, "subject": "test", "body": "test"},
    DRAFTS + "/{identity}/review": {**CHANGE, "decision": "approved"},
    DRAFTS + "/{identity}/dispatch": {"operation_id": ID, "expected_version": 1, "delivery": "local"},
    DRAFTS + "/{identity}/reconcile": {
        "operation_id": ID,
        "expected_version": 1,
        "outcome": "server_accepted",
        "evidence_reference": "provider-ref-1",
    },
    CHAT: TURN,
    "/api/supervisor/dashboard": CLIENT,
    "/api/supervisor/dashboard/{kind}": {**CLIENT, "report_id": "a" * 64},
}
EXAMPLES = {
    "/api/datasets/{kind}": "/api/datasets/products",
    "/api/employees/search": "/api/employees/search?q=test",
    "/api/retail/shoppers/owners": "/api/retail/shoppers/owners?scope_id=test",
    "/api/retail/shoppers/{kind}": "/api/retail/shoppers/scopes",
    "/api/retail/shoppers/{command}": "/api/retail/shoppers/import",
    "/api/retail/shoppers/ml/list/{kind}": "/api/retail/shoppers/ml/list/models",
    "/api/retail/shoppers/ml/read/{kind}/{identity}": "/api/retail/shoppers/ml/read/batch/test",
    "/api/retail/shoppers/ml/{command}": "/api/retail/shoppers/ml/release",
    DRAFTS: DRAFTS + "?client_id=client-1",
    "/api/supervisor/dashboard/{kind}": "/api/supervisor/dashboard/pdf",
}


def test_anonymous_password_workspace_routes(client):
    # Include routes hidden from OpenAPI and support both nested and flat FastAPI routers.
    routes = getattr(routing, "iter_route_contexts", iter)(client.app.routes)
    operations = {
        (method, route.path_format)
        for route in routes
        if isinstance(getattr(route, "original_route", route), routing.APIRoute)
        for method in route.methods
    }
    assert PUBLIC.keys() | DISABLED | {("POST", CHAT), ("GET", "/api/audit")} <= operations
    print(f"Checking {len(operations)} password workspace route/method pairs")
    for method, path in sorted(operations):
        url = EXAMPLES.get(path, path).format(identity=ID, store_id="S1", kind="account")
        body = None if method == "GET" else BODIES.get(path, {})
        response = client.request(method, url, json=body, follow_redirects=False)
        operation = (method, path)
        if operation in PUBLIC:
            assert response.status_code == PUBLIC[operation], operation
        elif operation in DISABLED:
            assert response.status_code == 404, operation
        elif path.startswith("/api/"):
            assert response.status_code == 401, operation
            assert response.json()["code"] == "authentication_failed", operation
        else:
            assert response.status_code == 303 and response.headers["location"] == "/login", operation
