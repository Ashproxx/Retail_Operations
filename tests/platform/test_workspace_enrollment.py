"""Fresh demo accounts retain enrollment and workspace access across an app restart."""

import pyotp
from fastapi.testclient import TestClient
from pydantic import SecretStr

from app.api.schemas import Role
from app.auth.http import ACCESS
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


def test_workspace_enrollment_survives_restart(tmp_path, candidate):
    auth = tmp_path / "auth.db"
    passwords = create_accounts(auth, KEY)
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

    with TestClient(create_app(config), base_url=ORIGIN, headers=HEADERS) as client:
        for email, password in passwords.items():
            proof = begin(client, email, password, "login")
            factor = {**proof, "code": recovery[email], "recovery": True}
            assert client.post("/api/password/complete", json=factor).status_code == 200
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
