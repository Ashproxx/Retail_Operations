"""Unified UI discovery reuses tool scope, with no private fields or hidden grants."""

import hashlib

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from app.api.schemas import Role
from app.integration.config import RuntimeSettings
from app.main import create_app
from app.security.policy import AccessDenied, Grant, TokenAuthenticator
from app.specialists.discovery import options
from tests.platform.test_supervisor import candidate as candidate
from tests.platform.test_supervisor import ctx
from tests.platform.test_supervisor import setup as setup


@pytest.mark.parametrize(
    "role,label,agents,inbox",
    [
        (Role.ADMIN, "Admin", {"inventory", "employees", "projects", "clients"}, True),
        (Role.MANAGEMENT, "Manager", {"employees", "projects", "clients"}, True),
        (Role.HR_ADMIN, "HR", {"employees", "projects"}, False),
        (Role.HR_USER, "HR", {"employees", "projects"}, False),
        (Role.ANALYST, "Viewer", {"projects", "clients"}, True),
        (Role.STORE_MANAGER, "Manager", {"inventory"}, False),
        (Role.INVENTORY_MANAGER, "Manager", {"inventory"}, False),
        (Role.SUPPORT_AGENT, "Viewer", {"clients"}, True),
    ],
)
def test_discovery_tool_scopes_and_private_exclusion(setup, role, label, agents, inbox):
    supervisor, _ = setup
    result = options(supervisor.registry, ctx(role), inbox_enabled=True)
    assert result["role"] == role.value
    assert result["target_role"] == label
    assert {c["id"] for c in result["clients"]} == (
        {"client-1", "client-2", "client-3"} if role == Role.ADMIN else {"client-1"}
    )
    assert set(result["clients"][0]["agents"]) == agents
    assert result["inbox"]["read"] == inbox
    assert result["inbox"]["review"] == (role in {Role.ADMIN, Role.MANAGEMENT})
    assert result["inbox"]["create"] == (role in {Role.ADMIN, Role.MANAGEMENT, Role.SUPPORT_AGENT})
    assert bool(result["projects"]) == ("projects" in agents)
    assert bool(result["skus"]) == ("inventory" in agents)
    assert len(result["skus"]) == (192 if role == Role.ADMIN else 64 if "inventory" in agents else 0)
    assert {s["client_id"] for s in result["skus"]} <= {c["id"] for c in result["clients"]}
    assert all(set(s) == {"id", "name", "client_id", "category", "size", "color"} for s in result["skus"])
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
    unassigned = options(
        supervisor.registry, ctx(Role.MANAGEMENT, principal="unassigned"), inbox_enabled=True
    )
    assert unassigned["clients"] == []
    assert not any(unassigned["inbox"].values())
    assert not any(options(supervisor.registry, ctx(Role.MANAGEMENT), inbox_enabled=False)["inbox"].values())
    supervisor.registry._owners["clients"].grants["manager"] = []
    restricted = options(supervisor.registry, ctx(Role.MANAGEMENT), inbox_enabled=True)
    assert restricted["projects"]
    assert not any(restricted["inbox"].values())
    for reader in supervisor.registry._owners.values():
        reader.grants["manager"] = []
    result = options(supervisor.registry, ctx(Role.MANAGEMENT), inbox_enabled=True)
    assert result["clients"] == result["projects"] == result["locations"] == result["skus"] == []
    assert not any(result["inbox"].values())


@pytest.mark.parametrize("stores", [[], ["unknown-location"], ["location-99"]])
def test_discovery_does_not_advertise_inventory_without_valid_location_scope(setup, stores):
    supervisor, _ = setup
    principal = ctx(Role.STORE_MANAGER).model_copy(update={"store_ids": stores})
    result = options(supervisor.registry, principal, inbox_enabled=False)
    assert result["clients"] == result["skus"] == result["locations"] == []
    with pytest.raises(AccessDenied):
        supervisor.registry.prepare("inventory", principal, {"mode": "portfolio", "client_id": "client-1"})


def test_catalog_selection_reuses_tool_scope_and_revocation(setup):
    supervisor, _ = setup
    principal = ctx(Role.INVENTORY_MANAGER)
    result = options(supervisor.registry, principal, inbox_enabled=False)
    selected = {"client_id": "client-1", "sku_id": result["skus"][0]["id"], "location_id": "location-2"}
    supervisor.registry.prepare("inventory", principal, selected)
    with pytest.raises(AccessDenied):
        supervisor.registry.prepare("inventory", principal, {**selected, "location_id": "location-1"})
    with pytest.raises(AccessDenied):
        supervisor.registry.prepare("inventory", principal, {**selected, "client_id": "client-2"})
    with pytest.raises(AccessDenied):
        supervisor.registry.invoke("inventory", principal, {**selected, "sku_id": "sku-002"})
    supervisor.registry._owners["inventory"].grants[principal.principal_id] = []
    assert options(supervisor.registry, principal, inbox_enabled=False)["skus"] == []
    with pytest.raises(AccessDenied):
        supervisor.registry.prepare("inventory", principal, selected)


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
        disclosed = sorted(
            {
                row["id"]
                for key in ("clients", "projects", "locations", "skus")
                for row in response.json()[key]
            }
        )
        event = app.state.runtime.audit.read()[-1]["event"]
        assert event["documents_retrieved"] == event["subject_ids"] == disclosed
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
