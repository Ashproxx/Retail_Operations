"""Exercise the account feed through real credential transitions in disposable databases."""

import pyotp
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from app.api.schemas import RequestContext, Role
from app.auth.credentials import FAILURE_LIMIT, LOCAL_OPERATOR
from app.auth.sessions import ACCESS_SECONDS, Sessions
from app.db.migrate import upgrade
from app.integration.config import RuntimeSettings
from app.main import create_app
from app.security.policy import AccessDenied, AuthenticationFailed
from tests.platform.test_credentials import ADMIN, EMAIL, KEY, PASSWORD, enroll
from tests.platform.test_credentials import auth as auth

ENROLLED = "An authenticator was enrolled and recovery codes were issued."
ACCEPTED = "Your invitation was accepted and a password was set."
RESET_ISSUED = "An operator issued a password reset code."
NEW_PASSWORD = "a separate fixture password for alerts"


def test_invitation_and_verified_reenrollment_preserve_account_history(auth):
    service, clock, _, _ = auth
    sessions = Sessions(service, KEY)

    def accept_and_enroll(invite, password):
        service.redeem(invite.token.get_secret_value(), purpose="invite", password=password)
        challenge = service.begin(EMAIL, password).token.get_secret_value()
        otp = pyotp.parse_uri(service.setup_totp(challenge).get_secret_value())
        with pytest.raises(AuthenticationFailed):
            service.confirm_totp(challenge, "invalid")
        result = service.confirm_totp(challenge, otp.at(clock[0]))
        return sessions.issue(result.identity).access.get_secret_value()

    first = service.invite(ADMIN, email=EMAIL, principal_id="test-viewer", role=Role.ANALYST, store_ids=[])
    old = accept_and_enroll(first, PASSWORD)
    initial = [
        {"at": clock[0], "message": ENROLLED},
        {"at": clock[0], "message": ACCEPTED},
        {"at": clock[0], "message": "An operator issued an invitation to your account."},
    ]
    assert sessions.alerts(old) == initial

    operator = RequestContext(principal_id=LOCAL_OPERATOR, session_id="test", role=Role.ADMIN)
    with pytest.raises(AccessDenied):
        service.issue_handoff(operator, email=EMAIL, purpose="reenroll")
    assert sessions.alerts(old) == initial
    clock[0] += 60
    replacement = service.issue_handoff(operator, email=EMAIL, purpose="reenroll", identity_verified=True)
    with pytest.raises(AuthenticationFailed):
        sessions.alerts(old)
    current = accept_and_enroll(replacement, NEW_PASSWORD)
    assert sessions.alerts(current) == [
        {"at": clock[0], "message": ENROLLED},
        {"at": clock[0], "message": ACCEPTED},
        {"at": clock[0], "message": "An operator reset your sign-in methods and closed previous sessions."},
        *initial,
    ]


def test_reset_and_recovery_alerts_distinguish_sign_in_from_password_reset(auth):
    service, clock, _, _ = auth
    sessions = Sessions(service, KEY)
    _, otp, enrolled = enroll(service, clock)
    old = sessions.issue(enrolled.identity).access.get_secret_value()
    reset = service.issue_handoff(ADMIN, email=EMAIL, purpose="reset").token.get_secret_value()
    with pytest.raises(AuthenticationFailed):
        service.redeem(reset, purpose="reset", password=NEW_PASSWORD, code="invalid")
    assert [a["message"] for a in sessions.alerts(old)] == [RESET_ISSUED, ENROLLED]
    code = enrolled.recovery_codes[0].get_secret_value()
    service.redeem(reset, purpose="reset", password=NEW_PASSWORD, code=code, recovery=True)
    with pytest.raises(AuthenticationFailed):
        sessions.alerts(old)

    clock[0] += 90
    challenge = service.begin(EMAIL, NEW_PASSWORD).token.get_secret_value()
    tokens = sessions.issue(service.verify(challenge, otp.at(clock[0])))
    access, csrf = tokens.access.get_secret_value(), tokens.csrf.get_secret_value()
    clock[0] += 90
    with pytest.raises(AuthenticationFailed):
        sessions.rotate_recovery(access, csrf, PASSWORD, otp.at(clock[0]))
    codes = sessions.rotate_recovery(access, csrf, NEW_PASSWORD, otp.at(clock[0]))
    challenge = service.begin(EMAIL, NEW_PASSWORD).token.get_secret_value()
    with pytest.raises(AuthenticationFailed):
        service.verify(challenge, code, recovery=True)
    service.verify(challenge, codes[0].get_secret_value(), recovery=True)
    assert [a["message"] for a in sessions.alerts(access)] == [
        "A recovery code was used to sign in.",
        "Recovery codes were replaced.",
        "An authenticator code was used to sign in.",
        "Your password was reset and previous sessions were closed.",
        RESET_ISSUED,
        ENROLLED,
    ]


def test_revocation_replay_and_lock_are_visible_from_another_live_session(auth):
    service, clock, _, _ = auth
    sessions = Sessions(service, KEY)
    _, _, enrolled = enroll(service, clock)
    observer = sessions.issue(enrolled.identity)
    access = observer.access.get_secret_value()
    second = sessions.issue(enrolled.identity)
    target = next(r["id"] for r in sessions.listing(access) if not r["current"])
    with pytest.raises(AuthenticationFailed):
        sessions.revoke(access, "wrong", target)
    sessions.revoke(access, observer.csrf.get_secret_value(), target)
    with pytest.raises(AuthenticationFailed):
        sessions.alerts(second.access.get_secret_value())

    third = sessions.issue(enrolled.identity)
    refresh, csrf = third.refresh.get_secret_value(), third.csrf.get_secret_value()
    rotated = sessions.refresh(refresh, csrf)
    with pytest.raises(AuthenticationFailed):
        sessions.refresh(refresh, "wrong")
    assert [a["message"] for a in sessions.alerts(access)] == ["A session was signed out.", ENROLLED]
    with pytest.raises(AuthenticationFailed):
        sessions.refresh(refresh, csrf)
    with pytest.raises(AuthenticationFailed):
        sessions.alerts(rotated.access.get_secret_value())

    for _ in range(FAILURE_LIMIT):
        with pytest.raises(AuthenticationFailed):
            service.begin(EMAIL, NEW_PASSWORD)
    assert [a["message"] for a in sessions.alerts(access)] == [
        "Sign-in was locked after repeated failures.",
        "A reused refresh token caused a session to be revoked.",
        "A session was signed out.",
        ENROLLED,
    ]


def test_alerts_api_only_returns_the_owners_latest_ten_safe_messages(tmp_path):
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
    with TestClient(create_app(config), base_url=config.auth_origin) as client:
        auth = client.app.state.password_auth
        clock = [1_800_000_000]
        auth.credentials.clock = lambda: clock[0]
        _, _, owner = enroll(auth.credentials, clock)
        tokens = auth.sessions.issue(owner.identity)
        start = clock[0]
        for _ in range(12):
            clock[0] += 1
            auth.credentials.issue_handoff(ADMIN, email=EMAIL, purpose="reset")
        clock[0] += 1
        other, _, _ = enroll(auth.credentials, clock, "other@example.test")
        endpoint = "/api/password/alerts"
        assert client.get(endpoint).status_code == 401
        client.cookies.set("retailops_access", tokens.access.get_secret_value())
        response = client.get(endpoint, params={"account_id": other})
        assert response.status_code == 200
        assert response.headers["cache-control"] == "no-store"
        assert response.json() == {
            "alerts": [{"at": start + i, "message": RESET_ISSUED} for i in range(12, 2, -1)]
        }
        clock[0] = start + ACCESS_SECONDS
        assert client.get(endpoint).status_code == 401
