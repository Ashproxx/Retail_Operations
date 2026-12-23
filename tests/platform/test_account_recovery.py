"""The operator can issue a code but cannot bypass the user's second factor."""

import pytest

from app.api.schemas import RequestContext, Role
from app.auth.credentials import HANDOFF_SECONDS
from app.auth.roles import resolve_role, target_role
from app.auth.sessions import Sessions
from app.security.policy import AccessDenied, AuthenticationFailed
from tests.platform.test_credentials import ADMIN, EMAIL, KEY, PASSWORD, enroll
from tests.platform.test_credentials import auth as auth

NEW_PASSWORD = "a separate fixture password for tests"


def test_target_role_labels_do_not_change_legacy_grants():
    for role in Role:
        assert target_role(role).value in {"Admin", "HR", "Manager", "Viewer"}
        assert resolve_role(role.value) == role
    assert resolve_role("HR") == Role.HR_ADMIN
    assert resolve_role("manager") == Role.MANAGEMENT
    assert resolve_role("viewer") == Role.ANALYST
    assert resolve_role("hr_user") == Role.HR_USER


def test_invitation_expires_and_replacement_needs_authenticator_enrollment(auth):
    service, clock, _, _ = auth
    first = service.invite(ADMIN, email=EMAIL, principal_id="new", role=Role.ANALYST, store_ids=[])
    with pytest.raises(AuthenticationFailed):
        service.begin(EMAIL, PASSWORD)
    clock[0] += HANDOFF_SECONDS
    with pytest.raises(AuthenticationFailed):
        service.redeem(first.token.get_secret_value(), purpose="invite", password=PASSWORD)
    viewer = RequestContext(principal_id="viewer", session_id="issue", role=Role.ANALYST)
    with pytest.raises(AccessDenied):
        service.issue_handoff(viewer, email=EMAIL, purpose="invite")
    second = service.issue_handoff(ADMIN, email=EMAIL, purpose="invite")
    third = service.issue_handoff(ADMIN, email=EMAIL, purpose="invite")
    with pytest.raises(AuthenticationFailed):
        service.redeem(second.token.get_secret_value(), purpose="invite", password=PASSWORD)
    token = third.token.get_secret_value()
    with pytest.raises(AuthenticationFailed):
        service.redeem(token, purpose="reset", password=PASSWORD)
    service.redeem(token, purpose="invite", password=PASSWORD)
    with pytest.raises(AuthenticationFailed):
        service.redeem(token, purpose="invite", password=NEW_PASSWORD)
    assert service.begin(EMAIL, PASSWORD).purpose == "enroll"


@pytest.mark.parametrize("recovery", [False, True])
def test_reset_needs_second_factor_and_closes_all_sessions(auth, recovery):
    credentials, clock, _, path = auth
    _, otp, enrolled = enroll(credentials, clock)
    sessions = Sessions(credentials, KEY)
    prior = [sessions.issue(enrolled.identity) for _ in range(2)]
    clock[0] += 30
    token = credentials.issue_handoff(ADMIN, email=EMAIL, purpose="reset").token.get_secret_value()
    with pytest.raises(AuthenticationFailed):
        credentials.redeem(token, purpose="reset", password=NEW_PASSWORD)
    assert sessions.alerts(prior[0].access.get_secret_value())
    code = enrolled.recovery_codes[0].get_secret_value() if recovery else otp.at(clock[0])
    credentials.redeem(token, purpose="reset", password=NEW_PASSWORD, code=code, recovery=recovery)
    for session in prior:
        with pytest.raises(AuthenticationFailed):
            sessions.authenticate(session.access.get_secret_value(), "test")
        with pytest.raises(AuthenticationFailed):
            sessions.refresh(session.refresh.get_secret_value(), session.csrf.get_secret_value())
    with pytest.raises(AuthenticationFailed):
        credentials.redeem(token, purpose="reset", password=PASSWORD, code=code, recovery=recovery)
    with pytest.raises(AuthenticationFailed):
        credentials.begin(EMAIL, PASSWORD)
    proof = credentials.begin(EMAIL, NEW_PASSWORD).token.get_secret_value()
    with pytest.raises(AuthenticationFailed):
        credentials.verify(proof, code, recovery=recovery)
    clock[0] += 30
    verified = credentials.verify(proof, otp.at(clock[0]))
    assert verified.principal_id == enrolled.identity.principal_id
    assert token.encode() not in path.read_bytes() and NEW_PASSWORD.encode() not in path.read_bytes()
    assert credentials.verify_audit()["sequence"] > 0


def test_rotate_codes_requires_current_password_and_fresh_totp(auth):
    service, clock, _, _ = auth
    _, otp, enrolled = enroll(service, clock)
    sessions = Sessions(service, KEY)
    session = sessions.issue(enrolled.identity)
    access, csrf = session.access.get_secret_value(), session.csrf.get_secret_value()
    with pytest.raises(AuthenticationFailed):
        sessions.rotate_recovery(access, csrf, PASSWORD, otp.at(clock[0]))
    clock[0] += 30
    with pytest.raises(AuthenticationFailed):
        sessions.rotate_recovery(access, csrf, NEW_PASSWORD, otp.at(clock[0]))
    with pytest.raises(AuthenticationFailed):
        sessions.rotate_recovery(access, "invalid", PASSWORD, otp.at(clock[0]))
    replacement = sessions.rotate_recovery(access, csrf, PASSWORD, otp.at(clock[0]))
    assert len(replacement) == 10
    assert sessions.alerts(access)[0]["message"] == "Recovery codes were replaced."
    proof = service.begin(EMAIL, PASSWORD).token.get_secret_value()
    with pytest.raises(AuthenticationFailed):
        service.verify(proof, enrolled.recovery_codes[0].get_secret_value(), recovery=True)
    assert service.verify(proof, replacement[0].get_secret_value(), recovery=True)
    proof = service.begin(EMAIL, PASSWORD).token.get_secret_value()
    with pytest.raises(AuthenticationFailed):
        service.verify(proof, replacement[0].get_secret_value(), recovery=True)
