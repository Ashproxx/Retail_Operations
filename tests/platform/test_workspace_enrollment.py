"""Fresh demo accounts retain enrollment and workspace access across an app restart."""

import sqlite3
from contextlib import closing

import pyotp
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from app.api.schemas import Role
from app.auth.http import ACCESS
from app.auth.role_audit import RoleAuditError, audit_roles
from app.integration.config import RuntimeSettings
from app.local_workspace import create_accounts, url
from app.main import create_app
from tests.platform.test_credentials import KEY
from tests.platform.test_inventory_specialist import candidate as candidate

ORIGIN = "https://testserver"
HEADERS = {"Origin": ORIGIN, "X-RetailOps-Request": "1"}
EXPECTED = {
    "admin": (Role.ADMIN, {"inventory", "employees", "projects", "clients"}),
    "reviewer": (Role.MANAGEMENT, {"employees", "projects", "clients"}),
    "hr": (Role.HR_ADMIN, {"employees", "projects"}),
    "viewer": (Role.ANALYST, {"projects", "clients"}),
}


def begin(client, email, password, purpose):
    client.cookies.clear()
    proof = client.post("/api/password/begin", json={"email": email, "password": password}).json()
    assert proof["purpose"] == purpose
    assert client.get("/api/auth/session").status_code == 401
    return {"challenge": proof["challenge"]}


@pytest.mark.parametrize("restore", [False, True], ids=["restart", "restore"])
def test_workspace_enrollment_survives_restart(tmp_path, candidate, restore):
    auth = tmp_path / "auth.db"
    passwords = create_accounts(auth, KEY)
    key_file = tmp_path / "demo.key"
    key_file.write_text(KEY.hex(), encoding="ascii")
    with pytest.raises(RoleAuditError, match="requires --workspace-key"):
        audit_roles(auth, require_enrolled=True)
    with pytest.raises(RoleAuditError, match="incomplete"):
        audit_roles(auth, workspace_key=key_file, require_enrolled=True)
    assert set(passwords) == {f"{name}@example.test" for name in EXPECTED}
    clients = ["client-1", "client-2", "client-3"]
    config = RuntimeSettings(
        _env_file=None,
        password_login=True,
        email_login=False,
        auth_origin=ORIGIN,
        auth_database_url=SecretStr(url(auth)),
        auth_key=SecretStr(KEY.hex()),
        database_url=SecretStr(url(tmp_path / "app.db")),
        state_dir=tmp_path / "state",
        llm_provider="deterministic",
        supervisor_provider="rules",
        candidate_database=candidate[0],
        candidate_sha256=candidate[1],
        candidate_private_key=SecretStr((b"t" * 32).hex()),
        candidate_client_grants={"reviewer": clients, "hr": ["client-1"], "viewer": ["client-1"]},
    )
    recovery = {}
    with TestClient(create_app(config), base_url=ORIGIN, headers=HEADERS) as client:
        for email, password in passwords.items():
            proof = begin(client, email, password, "enroll")
            setup = client.post("/api/password/setup", json=proof).json()
            code = pyotp.TOTP(setup["setup_key"]).now()
            enrolled = client.post("/api/password/enroll", json={**proof, "code": code})
            recovery[email] = enrolled.json()["recovery_codes"][0]
            assert client.get("/api/auth/session").json()["email"] == email.split("@")[0]
        anchor = client.app.state.password_auth.credentials.verify_audit()

    if restore:
        recovered = tmp_path / "restored.db"
        with closing(sqlite3.connect(auth.as_uri() + "?mode=ro", uri=True)) as source:
            with closing(sqlite3.connect(recovered)) as target:
                source.backup(target)
                assert target.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
                assert not target.execute("PRAGMA foreign_key_check").fetchall()
        config = config.model_copy(update={"auth_database_url": SecretStr(url(recovered))})

    active_db = recovered if restore else auth
    result = audit_roles(active_db, workspace_key=key_file, require_enrolled=True)
    assert result["workspace_enrollment_verified"] is True
    with TestClient(create_app(config), base_url=ORIGIN, headers=HEADERS) as client:
        client.app.state.password_auth.credentials.verify_audit(anchor)
        assert client.get("/api/auth/session").status_code == 401
        assert client.get("/api/auth/session", headers={"Host": "unexpected.test"}).status_code == 403
        for email, password in passwords.items():
            proof = begin(client, email, password, "login")
            factor = {**proof, "code": recovery[email], "recovery": True}
            response = client.post("/api/password/complete", json=factor)
            assert response.status_code == 200
            assert "max-age=" in response.headers["strict-transport-security"]
            assert response.headers["cache-control"] == "no-store"
            cookies = response.headers.get_list("set-cookie")
            assert len(cookies) == 3
            assert all("Secure" in c and "SameSite=strict" in c for c in cookies)
            principal = email.split("@")[0]
            role, agents = EXPECTED[principal]
            ctx = client.app.state.password_auth.sessions.authenticate(client.cookies[ACCESS], "test")
            assert ctx.store_ids == ["location-2", "location-3"]
            options = client.get("/api/supervisor/options").json()
            assert (options["principal_id"], options["role"]) == (principal, role.value)
            visible = clients if principal in {"admin", "reviewer"} else ["client-1"]
            assert {row["id"]: set(row["agents"]) for row in options["clients"]} == dict.fromkeys(
                visible, agents
            )
    if restore:
        with closing(sqlite3.connect(active_db)) as db, db:
            db.execute("UPDATE auth_accounts SET totp_cipher = 'invalid' WHERE role = 'ADMIN'")
        with pytest.raises(RoleAuditError, match="Cannot verify"):
            audit_roles(active_db, workspace_key=key_file, require_enrolled=True)
