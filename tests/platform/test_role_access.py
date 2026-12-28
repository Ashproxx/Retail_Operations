"""Exercise server-owned workspace grants through password/TOTP sessions and actual data APIs."""

from uuid import uuid4

import pyotp
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from app.api.schemas import Role
from app.auth.models import Account
from app.auth.roles import resolve_role
from app.business.store import migrate
from app.db.migrate import upgrade
from app.integration.config import RuntimeSettings
from app.main import create_app
from app.specialists.inbox import initialize
from tests.platform.test_credentials import ADMIN, KEY, PASSWORD
from tests.platform.test_inventory_specialist import candidate as candidate

ORIGIN = "https://testserver"
CHAT = "/api/supervisor/chat"
TOOLS = "/api/specialists/"
DRAFTS = TOOLS + "clients/drafts"
CLIENT = {"client_id": "client-1"}
PROJECT = {**CLIENT, "project_id": "project-1"}
ITEM = {**CLIENT, "sku_id": "sku-001", "location_id": "location-2"}
PRIVATE = {**PROJECT, "mode": "private", "employee_id": "employee-005"}
QUERIES = {"inventory": ITEM, "employees": PROJECT, "projects": PROJECT, "clients": CLIENT}


@pytest.fixture
def client(candidate, tmp_path):
    auth_url = "sqlite+pysqlite:///" + (tmp_path / "auth.db").as_posix()
    upgrade(auth_url)
    initialize(tmp_path / "inbox.db")
    migrate(tmp_path / "planning.db")
    settings = RuntimeSettings(
        _env_file=None,
        password_login=True,
        email_login=False,
        auth_origin=ORIGIN,
        auth_database_url=SecretStr(auth_url),
        auth_key=SecretStr(KEY.hex()),
        database_url=SecretStr("sqlite+pysqlite:///" + (tmp_path / "app.db").as_posix()),
        state_dir=tmp_path / "state",
        llm_provider="deterministic",
        supervisor_provider="rules",
        business_database=tmp_path / "planning.db",
        candidate_database=candidate[0],
        candidate_sha256=candidate[1],
        candidate_private_key=SecretStr((b"t" * 32).hex()),
        candidate_client_grants={name: ["client-1"] for name in ("HR", "Manager", "Viewer", "HR_USER")},
        candidate_inbox_database=tmp_path / "inbox.db",
    )
    with TestClient(create_app(settings), base_url=ORIGIN) as browser:
        browser.headers.update({"Origin": ORIGIN, "X-RetailOps-Request": "1"})
        yield browser


def sign_in(client, name):
    """Provision each synthetic principal once, then let the HTTP provider issue the session."""
    email = name.lower() + "@example.test"
    account_id = client.app.state.password_auth.credentials.provision(
        ADMIN,
        email=email,
        password=PASSWORD,
        principal_id=name,
        role=resolve_role(name),
        store_ids=["location-2"],
    )
    client.cookies.clear()
    client.headers.pop("X-CSRF-Token", None)
    proof = client.post("/api/password/begin", json={"email": email, "password": PASSWORD}).json()
    challenge = {"challenge": proof["challenge"]}
    setup = client.post("/api/password/setup", json=challenge).json()
    code = pyotp.TOTP(setup["setup_key"]).now()
    assert client.post("/api/password/enroll", json={**challenge, "code": code}).status_code == 200
    client.headers["X-CSRF-Token"] = client.cookies["retailops_csrf"]
    return account_id


def assert_no_private_fields(response):
    for marker in ("salary_cents_month", "display_name", "private_cipher", "@example.test"):
        assert marker not in response.text


@pytest.mark.parametrize(
    "name,role,allowed",
    [
        ("Admin", Role.ADMIN, {"inventory", "employees", "projects", "clients"}),
        ("HR", Role.HR_ADMIN, {"employees", "projects"}),
        ("Manager", Role.MANAGEMENT, {"employees", "projects", "clients"}),
        ("Viewer", Role.ANALYST, {"projects", "clients"}),
        ("HR_USER", Role.HR_USER, {"employees", "projects"}),
    ],
)
def test_workspace_role_enforced_by_each_api(client, name, role, allowed):
    sign_in(client, name)
    assert client.get("/api/auth/session").json()["role"] == role.value
    options = client.get("/api/supervisor/options").json()
    visible = {"client-1", "client-2", "client-3"} if role == Role.ADMIN else {"client-1"}
    assert {row["id"]: set(row["agents"]) for row in options["clients"]} == dict.fromkeys(visible, allowed)
    for agent, query in QUERIES.items():
        response = client.post(TOOLS + agent, json=query)
        assert response.status_code == (200 if agent in allowed else 403)
        assert_no_private_fields(response)
        if agent in allowed:
            assert response.json()["agent"] == agent
            assert response.json()["sources"]
    overall = client.post(CHAT, json={**ITEM, **PROJECT, "message": "Overall status"})
    assert_no_private_fields(overall)
    answer = overall.json()
    assert set(answer["results"]) == allowed
    assert {s["agent"] for s in answer["steps"] if s["status"] == "denied"} == set(QUERIES) - allowed
    assert {key.split("/")[0] for key in answer["sources"]} == allowed
    assert answer["status"] == ("success" if role == Role.ADMIN else "partial")

    # Even a global operator cannot combine a valid client with a different client's project.
    wrong_project = {**PROJECT, "project_id": "project-2"}
    assert client.post(TOOLS + "projects", json=wrong_project).status_code == 403
    other = {"client_id": "client-2", "project_id": "project-2"}
    assert client.post(TOOLS + "projects", json=other).status_code == (200 if role == Role.ADMIN else 403)
    if role != Role.ADMIN:
        denied = client.post(CHAT, json={**other, "message": "projects"}).json()
        assert denied["status"] == "denied" and not denied["results"] and not denied["sources"]

    # HR's explicit private endpoint is separate from aggregate and model-readable results.
    denied = client.post(CHAT, json={**PROJECT, "message": "Show employee salary"}).json()
    assert denied["status"] == "denied" and not denied["steps"] and not denied["results"]
    private = client.post(TOOLS + "employees", json=PRIVATE)
    event = client.app.state.runtime.audit.read()[-1]["event"]
    assert event["actor_id"] == name and event["user_role"] == role.value
    if role == Role.HR_ADMIN:
        assert private.status_code == 200 and private.headers["cache-control"] == "no-store"
        fields = private.json()["rows"][0]["fields"]
        assert fields["salary_cents_month"] > 0 and fields["email"].endswith("@example.test")
        assert fields["email"] not in str(event) and str(fields["salary_cents_month"]) not in str(event)
        assert client.post(TOOLS + "employees", json={**PRIVATE, **other}).status_code == 403
    else:
        assert private.status_code == 403 and event["fields_accessed"] == [] and event["subject_ids"] == []
        assert_no_private_fields(private)
    assert client.post(TOOLS + "employees", json={**PRIVATE, "role": "HR_ADMIN"}).status_code == 422

    legacy = {
        "/api/audit": {Role.ADMIN},
        "/api/retail/options": {Role.ADMIN, Role.ANALYST},
        "/api/employees/options": {Role.ADMIN, Role.HR_ADMIN, Role.HR_USER, Role.ANALYST},
        "/api/business/records": {Role.ADMIN, Role.MANAGEMENT, Role.HR_ADMIN},
    }
    for path, roles in legacy.items():
        assert client.get(path).status_code == (200 if role in roles else 403)


def test_existing_session_rechecks_role_and_client_before_cached_reads(client):
    account_id = sign_in(client, "HR")
    assert client.post(TOOLS + "employees", json=PRIVATE).status_code == 200
    query = {**PROJECT, "message": "Overall status"}
    assert "employees" in client.post(CHAT, json=query).json()["results"]
    with client.app.state.password_auth.database.session() as session:
        session.get(Account, account_id).role = Role.ANALYST.value
    assert client.post(TOOLS + "employees", json=PRIVATE).status_code == 403
    assert client.get("/api/employees/search?q=Test").status_code == 403
    assert set(client.post(CHAT, json=query).json()["results"]) == {"projects", "clients"}
    project = {**PROJECT, "message": "projects"}
    assert client.post(CHAT, json=project).json()["status"] == "success"
    assert client.post(CHAT, json=project).json()["steps"][0]["cached"]
    state = client.app.state
    for reader in (
        state.candidate_inventory,
        state.candidate_employees,
        state.candidate_projects,
        state.candidate_clients,
    ):
        reader.grants.pop("HR")
    assert client.get("/api/supervisor/options").json()["clients"] == []
    assert client.post(TOOLS + "projects", json=PROJECT).status_code == 403
    revoked = client.post(CHAT, json=project).json()
    assert revoked["status"] == "denied" and not revoked["results"] and not revoked["sources"]
    assert not any(step["cached"] for step in revoked["steps"])


def test_draft_read_author_review_and_revocation(client):
    sign_in(client, "Manager")
    create = {"query": CLIENT, "operation_id": str(uuid4())}
    review = {
        "operation_id": str(uuid4()),
        "expected_version": 1,
        "decision": "approved",
        "reason": "Checked",
    }
    draft = client.post(DRAFTS, json=create).json()
    path = DRAFTS + "/" + draft["id"]
    assert client.post(path + "/review", json=review).status_code == 403
    assert client.get(path + "/history").json()["total"] == 1
    client.app.state.candidate_clients.grants.pop("Manager")
    assert client.post(DRAFTS, json=create).status_code == 403
    assert client.get(path).status_code == client.get(path + "/history").status_code == 403
    for name, read_status in (("HR", 403), ("Viewer", 200)):
        sign_in(client, name)
        assert client.get(DRAFTS, params=CLIENT).status_code == client.get(path).status_code == read_status
        assert client.post(DRAFTS, json={**create, "operation_id": str(uuid4())}).status_code == 403
        assert client.post(path + "/review", json=review).status_code == 403
    sign_in(client, "Admin")
    reviewed = client.post(path + "/review", json=review).json()
    assert reviewed["data"]["status"] == "approved" and reviewed["data"]["delivery_status"] == "not_sent"
    assert client.get(path + "/history").json()["total"] == 2
