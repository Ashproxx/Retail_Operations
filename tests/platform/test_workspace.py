"""Unified UI discovery reuses tool scope, with no private fields or hidden grants."""

import hashlib

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from app.api.schemas import Role
from app.integration.config import RuntimeSettings
from app.main import create_app
from app.security.policy import Grant, TokenAuthenticator
from app.specialists.discovery import options
from tests.platform.test_supervisor import candidate as candidate
from tests.platform.test_supervisor import ctx
from tests.platform.test_supervisor import setup as setup


@pytest.mark.parametrize(
    "role,agents,inbox",
    [
        (Role.ADMIN, {"inventory", "employees", "projects", "clients"}, True),
        (Role.MANAGEMENT, {"employees", "projects", "clients"}, True),
        (Role.HR_ADMIN, {"employees", "projects"}, False),
        (Role.HR_USER, {"employees", "projects"}, False),
        (Role.ANALYST, {"projects", "clients"}, True),
        (Role.STORE_MANAGER, {"inventory"}, False),
        (Role.SUPPORT_AGENT, {"clients"}, True),
    ],
)
def test_discovery_tool_scopes_and_private_exclusion(setup, role, agents, inbox):
    supervisor, _ = setup
    result = options(supervisor.registry, ctx(role), inbox_enabled=True)
    assert {c["id"] for c in result["clients"]} == (
        {"client-1", "client-2", "client-3"} if role == Role.ADMIN else {"client-1"}
    )
    assert set(result["clients"][0]["agents"]) == agents
    assert result["inbox"]["read"] == inbox
    assert result["inbox"]["review"] == (role in {Role.ADMIN, Role.MANAGEMENT})
    assert result["inbox"]["create"] == (role in {Role.ADMIN, Role.MANAGEMENT, Role.SUPPORT_AGENT})
    assert bool(result["projects"]) == ("projects" in agents)
    assert {p["client_id"] for p in result["projects"]} <= {c["id"] for c in result["clients"]}
    assert {location["id"] for location in result["locations"]} == (
        {"location-1", "location-2", "location-3"}
        if role == Role.ADMIN
        else {"location-2"}
        if "inventory" in agents
        else set()
    )
    assert "salary" not in str(result) and "email" not in str(result) and "employee-" not in str(result)
    assert result["as_of"] == "2026-12-01"


def test_discovery_revocation_and_no_client_grants(setup):
    supervisor, _ = setup
    assert (
        options(supervisor.registry, ctx(Role.MANAGEMENT, principal="unassigned"), inbox_enabled=False)[
            "clients"
        ]
        == []
    )
    for reader in supervisor.registry._owners.values():
        reader.grants["manager"] = []
    result = options(supervisor.registry, ctx(Role.MANAGEMENT), inbox_enabled=False)
    assert result["clients"] == result["projects"] == result["locations"] == []
    assert not any(result["inbox"].values())


def test_workspace_http_scope_audit_and_shell(candidate, tmp_path):
    settings = RuntimeSettings(
        database_url=SecretStr("sqlite+pysqlite:///:memory:"),
        state_dir=tmp_path / "state",
        llm_provider="deterministic",
        candidate_database=candidate[0],
        candidate_sha256=candidate[1],
        candidate_client_grants={"viewer": ["client-1"]},
    )
    app = create_app(settings)
    token = "synthetic-workspace-test-token-000"
    with TestClient(app) as client:
        app.state.runtime.auth = TokenAuthenticator(
            [
                Grant(
                    token_sha256=hashlib.sha256(token.encode()).hexdigest(),
                    principal_id="viewer",
                    role=Role.ANALYST,
                )
            ]
        )
        assert client.get("/api/supervisor/options").status_code == 401
        response = client.get("/api/supervisor/options", headers={"Authorization": "Bearer " + token})
        assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
        assert len(response.json()["clients"]) == 1
        assert app.state.runtime.audit.read()[-1]["event"]["tools_called"] == ["supervisor.discover"]
        assert app.state.runtime.audit.read()[-1]["event"]["actor_id"] == "viewer"
        assert app.state.runtime.audit.read()[-1]["event"]["documents_retrieved"] == ["client-1"]
        for route in ["/", "/models"]:
            shell = client.get(route, headers={"Accept": "text/html"})
            assert shell.status_code in (200, 503)
            if shell.status_code == 200:
                assert "/console-assets/" in shell.text
                assert "script-src 'self'" in shell.headers["content-security-policy"]
            else:
                assert "build:workspace" in shell.text
        assert "/workspace-assets/" in client.get("/retail").text


def test_unconfigured_legacy_entry_and_no_candidate_leak(tmp_path):
    app = create_app(
        RuntimeSettings(
            database_url=SecretStr("sqlite+pysqlite:///:memory:"),
            state_dir=tmp_path / "state",
            llm_provider="deterministic",
        )
    )
    with TestClient(app) as client:
        assert "/workspace-assets/" in client.get("/models").text
        assert "/workspace-assets/" in client.get("/", headers={"Accept": "text/html"}).text
        assert client.get("/api/supervisor/options").status_code == 401
