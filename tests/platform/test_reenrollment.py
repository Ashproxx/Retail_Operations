"""Loss of both MFA methods requires a verified operator and a complete new enrollment."""

import sys
import time
import warnings
from concurrent.futures import ThreadPoolExecutor

import pyotp
import pytest
from sqlalchemy import select

from app.api.schemas import RequestContext, Role
from app.auth import __main__ as cli
from app.auth.credentials import HANDOFF_SECONDS, LOCAL_OPERATOR
from app.auth.models import Account, AuthEvent, Challenge, LoginSession, RecoveryCode
from app.auth.sessions import Sessions
from app.security.policy import AccessDenied, AuthenticationFailed
from tests.platform.test_credentials import ADMIN, EMAIL, KEY, PASSWORD, enroll, provision
from tests.platform.test_credentials import auth as auth

OPERATOR = RequestContext(principal_id=LOCAL_OPERATOR, session_id="reenroll", role=Role.ADMIN)
NEW_PASSWORD = "new synthetic password after verification"


def reenroll(service, email=EMAIL):
    return service.issue_handoff(OPERATOR, email=email, purpose="reenroll", identity_verified=True)


def test_reenrollment_retires_all_old_credentials_before_invite_exchange(auth):
    service, clock, database, path = auth
    account_id, old_otp, previous = enroll(service, clock)
    sessions = Sessions(service, KEY)
    old_sessions = [sessions.issue(previous.identity) for _ in range(2)]
    login = service.begin(EMAIL, PASSWORD).token.get_secret_value()
    recovery_code = previous.recovery_codes[0].get_secret_value()
    with database.session() as session:
        account = session.get(Account, account_id)
        old_hash = account.password_hash
        account.pending_totp_cipher = "stale"

    proof = reenroll(service, EMAIL.upper())
    token = proof.token.get_secret_value()
    assert proof.purpose == "invite" and proof.expires_at == clock[0] + HANDOFF_SECONDS
    assert token not in repr(proof)
    with database.session() as session:
        account = session.get(Account, account_id)
        assert account.status == "invited" and account.version == previous.identity.credential_version + 1
        assert account.password_hash != old_hash
        assert not service.secrets.verify_password(account.password_hash, PASSWORD)
        assert account.totp_cipher is account.pending_totp_cipher is None and account.last_totp_step == -1
        assert session.scalar(select(RecoveryCode)) is None
        assert session.scalar(select(LoginSession).where(LoginSession.revoked.is_(False))) is None
        assert session.scalars(select(Challenge)).one().purpose == "invite"
        event = session.scalars(select(AuthEvent).where(AuthEvent.action == "reenroll_issue")).one()
        assert event.outcome == "success" and event.account_id == account_id
        assert event.actor_digest == service.secrets.digest("actor", LOCAL_OPERATOR)

    for old in old_sessions:
        with pytest.raises(AuthenticationFailed):
            sessions.authenticate(old.access.get_secret_value(), "test")
        with pytest.raises(AuthenticationFailed):
            sessions.refresh(old.refresh.get_secret_value(), old.csrf.get_secret_value())
    with pytest.raises(AuthenticationFailed):
        service.verify(login, recovery_code, recovery=True)
    with pytest.raises(AuthenticationFailed):
        service.begin(EMAIL, PASSWORD)
    with pytest.raises(AuthenticationFailed):
        service.setup_totp(token)
    with pytest.raises(AuthenticationFailed):
        service.redeem(token, purpose="reset", password=NEW_PASSWORD, code=recovery_code, recovery=True)
    service.redeem(token, purpose="invite", password=NEW_PASSWORD)
    with pytest.raises(AuthenticationFailed):
        service.redeem(token, purpose="invite", password=PASSWORD)
    with pytest.raises(AuthenticationFailed):
        service.begin(EMAIL, PASSWORD)
    with pytest.raises(AuthenticationFailed):
        sessions.issue(previous.identity)
    setup = service.begin(EMAIL, NEW_PASSWORD)
    assert setup.purpose == "enroll"
    challenge = setup.token.get_secret_value()
    with pytest.raises(AuthenticationFailed):
        service.verify(challenge, recovery_code, recovery=True)
    otp = pyotp.parse_uri(service.setup_totp(challenge).get_secret_value())
    assert otp.secret != old_otp.secret
    renewed = service.confirm_totp(challenge, otp.at(clock[0]))
    assert renewed.identity.account_id == account_id
    assert renewed.identity.principal_id == previous.identity.principal_id
    assert renewed.identity.role == previous.identity.role
    assert renewed.identity.store_ids == previous.identity.store_ids
    assert len(renewed.recovery_codes) == 10
    with pytest.raises(AuthenticationFailed):
        sessions.issue(previous.identity)
    login = service.begin(EMAIL, NEW_PASSWORD).token.get_secret_value()
    with pytest.raises(AuthenticationFailed):
        service.verify(login, recovery_code, recovery=True)
    identity = service.verify(login, renewed.recovery_codes[0].get_secret_value(), recovery=True)
    access = sessions.issue(identity).access.get_secret_value()
    assert sessions.authenticate(access, "test").principal_id == EMAIL
    service.verify_audit()
    contents = path.read_bytes()
    for secret in (EMAIL, LOCAL_OPERATOR, token, recovery_code, old_otp.secret, otp.secret, NEW_PASSWORD):
        assert secret.encode() not in contents


def test_expiry_cannot_restore_old_password_or_bypass_operator_verification(auth):
    service, clock, _, _ = auth
    _, _, old = enroll(service, clock)
    reset = service.issue_handoff(ADMIN, email=EMAIL, purpose="reset")
    invitation = reenroll(service)
    with pytest.raises(AuthenticationFailed):
        service.redeem(
            reset.token.get_secret_value(),
            purpose="reset",
            password=NEW_PASSWORD,
            code=old.recovery_codes[0].get_secret_value(),
            recovery=True,
        )
    clock[0] = invitation.expires_at
    with pytest.raises(AuthenticationFailed):
        service.redeem(invitation.token.get_secret_value(), purpose="invite", password=NEW_PASSWORD)
    with pytest.raises(AuthenticationFailed):
        service.begin(EMAIL, PASSWORD)
    with pytest.raises(AccessDenied):
        reenroll(service)
    with pytest.raises(AccessDenied):
        service.issue_handoff(OPERATOR, email=EMAIL, purpose="invite")
    with pytest.raises(AccessDenied):
        service.issue_handoff(ADMIN, email=EMAIL, purpose="invite", identity_verified=True)
    replacement = service.issue_handoff(OPERATOR, email=EMAIL, purpose="invite", identity_verified=True)
    service.redeem(replacement.token.get_secret_value(), purpose="invite", password=NEW_PASSWORD)
    assert service.begin(EMAIL, NEW_PASSWORD).purpose == "enroll"


def test_wrong_actor_or_unverified_identity_preserves_live_account(auth):
    service, clock, database, _ = auth
    _, _, old = enroll(service, clock)
    login = service.begin(EMAIL, PASSWORD).token.get_secret_value()
    viewer = OPERATOR.model_copy(update={"role": Role.ANALYST})
    for actor, verified in [(viewer, True), (ADMIN, True), (OPERATOR, False), (OPERATOR, "true")]:
        with pytest.raises(AccessDenied):
            service.issue_handoff(actor, email=EMAIL, purpose="reenroll", identity_verified=verified)
    with database.session() as session:
        events = session.scalars(select(AuthEvent).where(AuthEvent.action == "reenroll_issue")).all()
        assert len(events) == 4 and all(event.outcome == "denied" for event in events)
    assert service.verify(login, old.recovery_codes[0].get_secret_value(), recovery=True) == old.identity
    service.verify_audit()


def test_reenrollment_leaves_other_accounts_untouched(auth):
    service, clock, _, _ = auth
    enroll(service, clock)
    other = "other@example.test"
    _, _, unaffected = enroll(service, clock, other)
    sessions = Sessions(service, KEY)
    active = sessions.issue(unaffected.identity)
    challenge = service.begin(other, PASSWORD).token.get_secret_value()

    reenroll(service)

    assert sessions.authenticate(active.access.get_secret_value(), "test").principal_id == other
    assert sessions.refresh(active.refresh.get_secret_value(), active.csrf.get_secret_value())
    recovery = unaffected.recovery_codes[0].get_secret_value()
    assert service.verify(challenge, recovery, recovery=True) == unaffected.identity


def test_unknown_pending_locked_or_disabled_account_cannot_be_reenrolled(auth):
    service, clock, database, _ = auth
    with pytest.raises(AccessDenied):
        reenroll(service)
    provision(service, "pending@example.test")
    with pytest.raises(AccessDenied):
        reenroll(service, "pending@example.test")
    account_id, _, _ = enroll(service, clock)
    with database.session() as session:
        session.get(Account, account_id).locked_until = clock[0] + 900
    with pytest.raises(AccessDenied):
        reenroll(service)
    with database.session() as session:
        assert session.get(Account, account_id).locked_until == clock[0] + 900
    clock[0] += 900
    service.disable(ADMIN, account_id)
    with pytest.raises(AccessDenied):
        reenroll(service)
    with database.session() as session:
        assert session.get(Account, account_id).status == "disabled"


def test_reenrollment_rolls_back_on_audit_failure(auth, monkeypatch):
    service, clock, _, _ = auth
    _, _, previous = enroll(service, clock)
    sessions = Sessions(service, KEY)
    access = sessions.issue(previous.identity).access.get_secret_value()
    login = service.begin(EMAIL, PASSWORD).token.get_secret_value()
    anchor = service.verify_audit()

    def fail(*args):
        raise RuntimeError("injected audit failure")

    with monkeypatch.context() as patch:
        patch.setattr(service, "_audit", fail)
        with pytest.raises(RuntimeError, match="injected"):
            reenroll(service)
    service.verify_audit(anchor)
    assert sessions.authenticate(access, "test").principal_id == EMAIL
    assert service.verify(login, previous.recovery_codes[0].get_secret_value(), recovery=True)
    assert service.begin(EMAIL, PASSWORD).purpose == "login"


def test_competing_reenrollments_issue_only_one_invitation(auth):
    service, clock, _, _ = auth
    enroll(service, clock)

    def issue():
        try:
            return reenroll(service)
        except AccessDenied:
            return None

    with ThreadPoolExecutor(max_workers=2) as pool:
        requests = [pool.submit(issue) for _ in range(2)]
        proofs = [request.result() for request in requests]
    assert proofs.count(None) == 1
    issued = next(proof for proof in proofs if proof)
    service.redeem(issued.token.get_secret_value(), purpose="invite", password=NEW_PASSWORD)
    service.verify_audit()


def test_private_cli_replaces_invitation_only_after_fresh_verification(auth, monkeypatch, capsys):
    service, clock, _, path = auth
    clock[0] = int(time.time())
    enroll(service, clock)
    monkeypatch.setenv("RETAILOPS_AUTH_DATABASE_URL", "sqlite+pysqlite:///" + path.as_posix())
    monkeypatch.setenv("RETAILOPS_AUTH_KEY", KEY.hex())
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(sys.stdout, "isatty", lambda: True)
    monkeypatch.setattr(cli.getpass, "getpass", lambda prompt: EMAIL)
    monkeypatch.setattr("builtins.input", lambda prompt: "VERIFIED")
    invitations = []
    for action in ("reenroll", "reinvite"):
        monkeypatch.setattr(sys, "argv", ["app.auth", "--action", action])
        cli.main()
        output = capsys.readouterr()
        assert not output.err and EMAIL not in output.out
        assert f"{HANDOFF_SECONDS // 60} minutes" in output.out
        token = output.out.splitlines()[-1]
        assert output.out.count(token) == 1 and token.encode() not in path.read_bytes()
        invitations.append(token)

    with pytest.raises(AuthenticationFailed):
        service.redeem(invitations[0], purpose="invite", password=NEW_PASSWORD)
    service.redeem(invitations[1], purpose="invite", password=NEW_PASSWORD)
    assert service.begin(EMAIL, NEW_PASSWORD).purpose == "enroll"
    service.verify_audit()


@pytest.mark.parametrize(
    ("action", "extra", "stdin_tty", "stdout_tty", "answer"),
    [
        ("reenroll", [EMAIL], True, True, "VERIFIED"),
        ("reenroll", ["--role", "Admin"], True, True, "VERIFIED"),
        ("reenroll", ["--store", "S1"], True, True, "VERIFIED"),
        ("reenroll", [], False, True, "VERIFIED"),
        ("reenroll", [], True, False, "VERIFIED"),
        ("reenroll", [], True, True, ""),
        ("reinvite", [], True, True, "yes"),
    ],
)
def test_cli_rejects_unsafe_actions_before_opening_database(
    monkeypatch, capsys, action, extra, stdin_tty, stdout_tty, answer
):
    monkeypatch.setattr(sys, "argv", ["app.auth", "--action", action, *extra])
    monkeypatch.setattr(sys.stdin, "isatty", lambda: stdin_tty)
    monkeypatch.setattr(sys.stdout, "isatty", lambda: stdout_tty)
    monkeypatch.setattr(cli.getpass, "getpass", lambda prompt: EMAIL)
    monkeypatch.setattr("builtins.input", lambda prompt: answer)
    monkeypatch.setattr(cli, "Database", lambda *a, **kw: pytest.fail("Unexpected database access"))
    with pytest.raises(SystemExit) as error:
        cli.main()
    assert error.value.code == 2
    output = capsys.readouterr()
    assert EMAIL not in output.out + output.err


def test_cli_cancels_if_the_terminal_cannot_hide_input(monkeypatch, capsys):
    def unsafe_prompt(prompt):
        warnings.warn("Unable to hide input", cli.getpass.GetPassWarning, stacklevel=2)
        pytest.fail("Must stop before falling back to echoing input")

    monkeypatch.setattr(sys, "argv", ["app.auth", "--action", "reenroll"])
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(sys.stdout, "isatty", lambda: True)
    monkeypatch.setattr(cli.getpass, "getpass", unsafe_prompt)
    with pytest.raises(SystemExit) as error:
        cli.main()
    assert error.value.code == 1
    assert "hide input" in capsys.readouterr().err
