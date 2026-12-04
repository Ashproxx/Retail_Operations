"""Isolated session expiry, replay, ownership and HTTP security acceptance."""

import time
from concurrent.futures import ThreadPoolExecutor

import jwt
import pyotp
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from app.auth.http import PasswordAuth
from app.auth.models import Account
from app.auth.sessions import Sessions
from app.db.migrate import upgrade
from app.integration.config import RuntimeSettings
from app.main import create_app
from app.security.policy import AuthenticationFailed
from tests.platform.test_credentials import ADMIN, EMAIL, KEY, PASSWORD, enroll, provision
from tests.platform.test_credentials import auth as auth


def test_revoking_current_session_clears_only_its_browser_cookies(tmp_path):
    url = "sqlite+pysqlite:///" + (tmp_path / "auth.db").as_posix()
    upgrade(url)
    config = RuntimeSettings(
        _env_file=None,
        password_login=True,
        auth_origin="https://testserver",
        auth_database_url=SecretStr(url),
        auth_key=SecretStr(KEY.hex()),
        database_url=SecretStr("sqlite+pysqlite:///:memory:"),
        state_dir=tmp_path / "state",
        llm_provider="deterministic",
    )
    with TestClient(create_app(config), base_url="https://testserver") as client:
        auth = client.app.state.password_auth
        _, _, enrollment = enroll(auth.credentials, [int(time.time())])
        first = auth.sessions.issue(enrollment.identity)
        auth.sessions.issue(enrollment.identity)
        for name, value in [
            ("retailops_access", first.access),
            ("retailops_refresh", first.refresh),
            ("retailops_csrf", first.csrf),
        ]:
            client.cookies.set(name, value.get_secret_value(), domain="testserver.local", path="/")
        headers = {
            "Origin": "https://testserver",
            "X-RetailOps-Request": "1",
            "X-CSRF-Token": first.csrf.get_secret_value(),
        }
        sessions = auth.sessions.listing(first.access.get_secret_value())
        other = next(row["id"] for row in sessions if not row["current"])
        current = next(row["id"] for row in sessions if row["current"])
        response = client.post("/api/password/revoke", json={"session_id": other}, headers=headers)
        assert response.status_code == 200 and not response.headers.get_list("set-cookie")
        assert client.get("/api/auth/session").status_code == 200
        response = client.post("/api/password/revoke", json={"session_id": current}, headers=headers)
        assert response.status_code == 200
        cleared = response.headers.get_list("set-cookie")
        assert len(cleared) == 3 and all("Max-Age=0" in value and "Secure" in value for value in cleared)
        assert not any(name.startswith("retailops_") for name in client.cookies)
        assert client.get("/api/auth/session").status_code == 401


def test_rotation_replay_revokes_entire_family(auth):
    credentials, clock, _, _ = auth
    _, _, result = enroll(credentials, clock)
    sessions = Sessions(credentials, KEY)
    first = sessions.issue(result.identity)
    context = sessions.authenticate(first.access.get_secret_value(), "test")
    assert context.store_ids == ["S1"]
    payload = jwt.decode(first.access.get_secret_value(), options={"verify_signature": False})
    assert EMAIL not in str(payload) and "role" not in payload
    with pytest.raises(AuthenticationFailed):
        sessions.refresh(first.refresh.get_secret_value(), "wrong-csrf")
    next_tokens = sessions.refresh(first.refresh.get_secret_value(), first.csrf.get_secret_value())
    assert sessions.authenticate(next_tokens.access.get_secret_value(), "test")
    with pytest.raises(AuthenticationFailed):
        sessions.refresh(first.refresh.get_secret_value(), first.csrf.get_secret_value())
    with pytest.raises(AuthenticationFailed):
        sessions.authenticate(next_tokens.access.get_secret_value(), "test")
    assert credentials.verify_audit()["sequence"] > 0


def test_expiry_idle_account_changes_and_session_ownership(auth):
    credentials, clock, database, _ = auth
    account_id, _, result = enroll(credentials, clock)
    sessions = Sessions(credentials, KEY)
    first = sessions.issue(result.identity)
    second = sessions.issue(result.identity)
    assert len(sessions.listing(first.access.get_secret_value())) == 2
    target = next(r["id"] for r in sessions.listing(first.access.get_secret_value()) if not r["current"])
    with pytest.raises(AuthenticationFailed):
        sessions.revoke(first.access.get_secret_value(), "wrong", target)
    sessions.revoke(first.access.get_secret_value(), first.csrf.get_secret_value(), target)
    with pytest.raises(AuthenticationFailed):
        sessions.authenticate(second.access.get_secret_value(), "test")
    clock[0] += 901
    with pytest.raises(AuthenticationFailed):
        sessions.authenticate(first.access.get_secret_value(), "test")
    renewed = sessions.refresh(first.refresh.get_secret_value(), first.csrf.get_secret_value())
    with database.session() as session:
        session.get(Account, account_id).store_ids = ["S2"]
    assert sessions.authenticate(renewed.access.get_secret_value(), "test").store_ids == ["S2"]
    clock[0] += 1801
    with pytest.raises(AuthenticationFailed):
        sessions.refresh(renewed.refresh.get_secret_value(), renewed.csrf.get_secret_value())
    active = sessions.issue(result.identity)
    credentials.disable(ADMIN, account_id)
    with pytest.raises(AuthenticationFailed):
        sessions.authenticate(active.access.get_secret_value(), "test")


def test_concurrent_refresh_is_single_use_and_fails_closed(auth):
    credentials, clock, _, _ = auth
    _, _, result = enroll(credentials, clock)
    sessions = Sessions(credentials, KEY)
    tokens = sessions.issue(result.identity)

    def attempt(_):
        try:
            return sessions.refresh(tokens.refresh.get_secret_value(), tokens.csrf.get_secret_value())
        except AuthenticationFailed:
            return None

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(attempt, range(2)))
    winner = [r for r in results if r is not None]
    assert len(winner) == 1
    with pytest.raises(AuthenticationFailed):
        sessions.authenticate(winner[0].access.get_secret_value(), "test")


def test_jwt_signature_scope_ownership_and_absolute_expiry(auth):
    credentials, clock, _, _ = auth
    _, _, owner = enroll(credentials, clock)
    _, _, stranger = enroll(credentials, clock, "stranger@example.test")
    sessions = Sessions(credentials, KEY)
    tokens = sessions.issue(owner.identity)
    other = sessions.issue(stranger.identity)
    other_id = sessions.listing(other.access.get_secret_value())[0]["id"]
    with pytest.raises(AuthenticationFailed):
        sessions.revoke(tokens.access.get_secret_value(), tokens.csrf.get_secret_value(), other_id)
    assert sessions.authenticate(other.access.get_secret_value(), "still-active")
    payload = jwt.decode(tokens.access.get_secret_value(), options={"verify_signature": False})
    with pytest.raises(AuthenticationFailed):
        sessions.authenticate(jwt.encode(payload, b"z" * 32, algorithm="HS256"), "forged")
    with pytest.raises(AuthenticationFailed):
        sessions.authenticate(jwt.encode(payload, "", algorithm="none"), "unsigned")
    for _ in range(31):
        clock[0] += 900
        tokens = sessions.refresh(tokens.refresh.get_secret_value(), tokens.csrf.get_secret_value())
    clock[0] += 900
    with pytest.raises(AuthenticationFailed):
        sessions.refresh(tokens.refresh.get_secret_value(), tokens.csrf.get_secret_value())


def test_provider_rejects_insecure_or_ambiguous_configuration():
    for origin in [
        "http://example.test",
        "https://example.test/path",
        "https://user@example.test",
        "file:///tmp",
    ]:
        with pytest.raises(ValueError):
            PasswordAuth(RuntimeSettings(_env_file=None, auth_origin=origin))
    with pytest.raises(ValueError):
        PasswordAuth(RuntimeSettings(_env_file=None, email_login=True, auth_origin="https://example.test"))


def test_password_http_cookie_csrf_origin_and_logout(tmp_path):
    auth_url = "sqlite+pysqlite:///" + (tmp_path / "auth.db").as_posix()
    upgrade(auth_url)
    cfg = RuntimeSettings(
        _env_file=None,
        password_login=True,
        auth_origin="https://testserver",
        auth_database_url=SecretStr(auth_url),
        auth_key=SecretStr(KEY.hex()),
        database_url=SecretStr("sqlite:///" + str(tmp_path / "app.db")),
        state_dir=tmp_path / "state",
    )
    headers = {"Origin": "https://testserver", "X-RetailOps-Request": "1"}
    with TestClient(create_app(cfg), base_url="https://testserver") as client:
        service = client.app.state.password_auth.credentials
        provision(service)
        assert client.get("/models", follow_redirects=False).status_code == 303
        page = client.get("/login")
        assert page.status_code == 200 and "authenticator" in page.text
        assert "frame-ancestors" in page.headers["content-security-policy"]
        data = {"email": EMAIL, "password": PASSWORD}
        assert client.post("/api/password/begin", json=data).status_code == 403
        assert (
            client.post(
                "/api/password/begin", json=data, headers={**headers, "Origin": "https://evil.test"}
            ).status_code
            == 403
        )
        proof = client.post("/api/password/begin", json=data, headers=headers).json()
        setup = client.post(
            "/api/password/setup", json={"challenge": proof["challenge"]}, headers=headers
        ).json()
        response = client.post(
            "/api/password/enroll",
            json={"challenge": proof["challenge"], "code": pyotp.TOTP(setup["setup_key"]).now()},
            headers=headers,
        )
        assert response.status_code == 200 and len(response.json()["recovery_codes"]) == 10
        cookies = response.headers.get_list("set-cookie")
        assert all("Secure" in c and "SameSite=strict" in c for c in cookies)
        assert all("HttpOnly" in c for c in cookies if not c.startswith("retailops_csrf="))
        assert response.headers["cache-control"] == "no-store"
        assert client.get("/api/auth/session").json()["mode"] == "password"
        assert client.get("/models").status_code == 200
        assert client.post("/api/auth/logout", json={}, headers=headers).status_code == 401
        csrf = client.cookies.get("retailops_csrf")
        listed = client.get("/api/password/sessions").json()["sessions"]
        assert len(listed) == 1 and listed[0]["current"]
        assert (
            client.post(
                "/api/password/refresh", json={}, headers={**headers, "X-CSRF-Token": csrf}
            ).status_code
            == 200
        )
        assert (
            client.post("/api/auth/logout", json={}, headers={**headers, "X-CSRF-Token": csrf}).status_code
            == 200
        )
        assert client.get("/api/auth/session").status_code == 401
        assert (
            client.post(
                "/api/password/begin",
                json={"email": EMAIL, "password": PASSWORD, "role": "ADMIN"},
                headers=headers,
            ).status_code
            == 422
        )
        assert (
            client.post(
                "/api/password/begin",
                content="x" * 9000,
                headers={**headers, "Content-Type": "application/json"},
            ).status_code
            == 413
        )
        auth_service = client.app.state.password_auth
        # Use the limiter clock independently; does not weaken the persisted account lockout.
        auth_service.attempts.clear()
        auth_service.global_attempts.clear()
        for _ in range(30):
            assert auth_service.limit("fixture-ip")
        assert not auth_service.limit("fixture-ip")
        assert auth_service.limit("different-fixture-ip")
