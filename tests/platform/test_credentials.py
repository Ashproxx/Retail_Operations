"""Real cryptography and persisted MFA state, using isolated synthetic accounts."""

import json
import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from uuid import uuid4

import pyotp
import pytest
from alembic import command
from sqlalchemy import create_engine, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import IntegrityError

from app.api.schemas import RequestContext, Role
from app.auth.credentials import Credentials
from app.auth.crypto import SecretCorrupted, Secrets
from app.auth.models import Account, AuthEvent, AuthState, Challenge, RecoveryCode
from app.db.migrate import configuration, upgrade, validated_url
from app.security.policy import AccessDenied, AuthenticationFailed
from app.services.database_service import Database

PASSWORD = "fixture password with long length"
EMAIL = "owner@example.test"
ADMIN = RequestContext(principal_id="fixture-admin", session_id="test", role=Role.ADMIN)
KEY = b"a" * 32


@pytest.fixture
def auth(tmp_path: Path):
    url = "sqlite+pysqlite:///" + (tmp_path / "auth.db").as_posix()
    upgrade(url)
    database = Database(url, schema_mode="migrated")
    clock = [1_800_000_000]
    service = Credentials(database, KEY, clock=lambda: clock[0])
    yield service, clock, database, tmp_path / "auth.db"
    database.close()


def provision(service: Credentials, email: str = EMAIL) -> str:
    return service.provision(
        ADMIN, email=email, password=PASSWORD, principal_id=email, role=Role.HR_ADMIN, store_ids=["S1"]
    )


def enroll(service: Credentials, clock: list[int], email: str = EMAIL):
    identity = provision(service, email)
    proof = service.begin(email, PASSWORD)
    uri = service.setup_totp(proof.token.get_secret_value())
    otp = pyotp.parse_uri(uri.get_secret_value())
    result = service.confirm_totp(proof.token.get_secret_value(), otp.at(clock[0]))
    return identity, otp, result


def test_password_enrollment_and_two_factor_login_are_separate(auth) -> None:
    service, clock, database, path = auth
    identity = provision(service)
    proof = service.begin(EMAIL.upper(), PASSWORD)
    assert proof.purpose == "enroll"
    with pytest.raises(AuthenticationFailed):
        service.verify(proof.token.get_secret_value(), "000000")
    uri = service.setup_totp(proof.token.get_secret_value())
    assert service.setup_totp(proof.token.get_secret_value()) == uri
    otp = pyotp.parse_uri(uri.get_secret_value())
    enrolled = service.confirm_totp(proof.token.get_secret_value(), otp.at(clock[0]))
    assert enrolled.identity.role == Role.HR_ADMIN
    assert enrolled.identity.store_ids == ("S1",)
    assert len(enrolled.recovery_codes) == 10
    assert len({c.get_secret_value() for c in enrolled.recovery_codes}) == 10
    with pytest.raises(AuthenticationFailed):
        service.confirm_totp(proof.token.get_secret_value(), otp.at(clock[0]))
    clock[0] += 30
    login = service.begin(EMAIL, PASSWORD)
    assert login.purpose == "login"
    with pytest.raises(AuthenticationFailed):
        service.setup_totp(login.token.get_secret_value())
    verified = service.verify(login.token.get_secret_value(), otp.at(clock[0]))
    assert verified.account_id == identity
    assert verified.principal_id == EMAIL
    assert verified.credential_version == 2
    with database.session() as session:
        account = session.get(Account, identity)
        assert account.password_hash.startswith("$argon2id$v=19$m=65536,t=3,p=1$")
        assert session.scalar(select(Challenge)) is None
        assert len(session.scalars(select(RecoveryCode)).all()) == 10
    contents = path.read_bytes()
    for secret in [
        PASSWORD,
        EMAIL,
        otp.secret,
        login.token.get_secret_value(),
        *[c.get_secret_value() for c in enrolled.recovery_codes],
    ]:
        assert secret.encode() not in contents
    assert EMAIL not in repr(enrolled)
    assert enrolled.recovery_codes[0].get_secret_value() not in repr(enrolled)
    assert service.verify_audit()["sequence"] >= 6


def test_totp_step_replay_and_old_challenge_are_rejected(auth) -> None:
    service, clock, _, _ = auth
    _, otp, _ = enroll(service, clock)
    first = service.begin(EMAIL, PASSWORD)
    second = service.begin(EMAIL, PASSWORD)
    clock[0] += 30
    with pytest.raises(AuthenticationFailed):
        service.verify(first.token.get_secret_value(), otp.at(clock[0]))
    service.verify(second.token.get_secret_value(), otp.at(clock[0]))
    third = service.begin(EMAIL, PASSWORD)
    with pytest.raises(AuthenticationFailed):
        service.verify(third.token.get_secret_value(), otp.at(clock[0]))
    clock[0] += 30
    service.verify(third.token.get_secret_value(), otp.at(clock[0]))


def test_expired_challenge_cannot_enroll_or_authenticate(auth) -> None:
    service, clock, database, _ = auth
    identity = provision(service)
    proof = service.begin(EMAIL, PASSWORD)
    uri = service.setup_totp(proof.token.get_secret_value())
    clock[0] = proof.expires_at
    with pytest.raises(AuthenticationFailed):
        service.confirm_totp(
            proof.token.get_secret_value(), pyotp.parse_uri(uri.get_secret_value()).at(clock[0])
        )
    with pytest.raises(AuthenticationFailed):
        service.setup_totp(proof.token.get_secret_value())
    with database.session() as session:
        assert session.get(Account, identity).status == "pending"
        assert session.scalar(select(RecoveryCode)) is None


def test_password_and_mfa_failures_share_persistent_lockout(auth) -> None:
    service, clock, database, _ = auth
    identity, otp, _ = enroll(service, clock)
    for _ in range(2):
        with pytest.raises(AuthenticationFailed):
            service.begin(EMAIL, "wrong password also long enough")
    for _ in range(3):
        proof = service.begin(EMAIL, PASSWORD)
        with pytest.raises(AuthenticationFailed):
            service.verify(proof.token.get_secret_value(), "invalid")
    with database.session() as session:
        assert session.get(Account, identity).failures == 5
        locked_until = session.get(Account, identity).locked_until
        assert locked_until == clock[0] + 900
    restarted = Credentials(database, KEY, clock=lambda: clock[0])
    with pytest.raises(AuthenticationFailed):
        restarted.begin(EMAIL, PASSWORD)
    with database.session() as session:
        assert session.get(Account, identity).locked_until == locked_until
    clock[0] = locked_until
    proof = restarted.begin(EMAIL, PASSWORD)
    restarted.verify(proof.token.get_secret_value(), otp.at(clock[0]))
    with database.session() as session:
        assert session.get(Account, identity).failures == 0


def test_recovery_code_is_single_use_and_account_bound(auth) -> None:
    service, clock, _, _ = auth
    _, _, enrolled = enroll(service, clock)
    enroll(service, clock, "other@example.test")
    code = enrolled.recovery_codes[0].get_secret_value()
    other = service.begin("other@example.test", PASSWORD)
    with pytest.raises(AuthenticationFailed):
        service.verify(other.token.get_secret_value(), code, recovery=True)
    first = service.begin(EMAIL, PASSWORD)
    service.verify(first.token.get_secret_value(), code, recovery=True)
    second = service.begin(EMAIL, PASSWORD)
    with pytest.raises(AuthenticationFailed):
        service.verify(second.token.get_secret_value(), code, recovery=True)
    service.verify(
        second.token.get_secret_value(), enrolled.recovery_codes[1].get_secret_value(), recovery=True
    )


@pytest.mark.parametrize("recovery", [False, True])
def test_concurrent_second_factor_consumes_proof_once(auth, recovery: bool) -> None:
    service, clock, database, _ = auth
    _, otp, enrolled = enroll(service, clock)
    clock[0] += 30
    proof = service.begin(EMAIL, PASSWORD)
    other = Credentials(database, KEY, clock=lambda: clock[0])
    code = enrolled.recovery_codes[0].get_secret_value() if recovery else otp.at(clock[0])

    def finish(target: Credentials) -> str:
        try:
            target.verify(proof.token.get_secret_value(), code, recovery=recovery)
            return "accepted"
        except AuthenticationFailed:
            return "denied"

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(finish, [service, other]))
    assert sorted(results) == ["accepted", "denied"]
    service.verify_audit()


def test_audit_failure_rolls_back_consumed_code_and_identity_transition(auth, monkeypatch) -> None:
    service, clock, _, _ = auth
    _, _, enrolled = enroll(service, clock)
    proof = service.begin(EMAIL, PASSWORD)
    code = enrolled.recovery_codes[0].get_secret_value()
    original = service._audit

    def fail(*args, **kwargs):
        raise RuntimeError("injected audit failure")

    monkeypatch.setattr(service, "_audit", fail)
    with pytest.raises(RuntimeError, match="injected"):
        service.verify(proof.token.get_secret_value(), code, recovery=True)
    monkeypatch.setattr(service, "_audit", original)
    service.verify(proof.token.get_secret_value(), code, recovery=True)
    service.verify_audit()


def test_admin_boundaries_and_disable_revoke_pending_challenges(auth) -> None:
    service, clock, database, _ = auth
    unprivileged = RequestContext(principal_id="fixture-viewer", session_id="test", role=Role.ANALYST)
    with pytest.raises(AccessDenied):
        service.provision(
            unprivileged, email=EMAIL, password=PASSWORD, principal_id=EMAIL, role=Role.ADMIN, store_ids=[]
        )
    with database.session() as session:
        assert session.scalar(select(Account)) is None
    identity, otp, _ = enroll(service, clock)
    proof = service.begin(EMAIL, PASSWORD)
    with pytest.raises(AccessDenied):
        service.disable(unprivileged, identity)
    service.disable(ADMIN, identity)
    clock[0] += 30
    with pytest.raises(AuthenticationFailed):
        service.verify(proof.token.get_secret_value(), otp.at(clock[0]))
    with pytest.raises(AuthenticationFailed):
        service.begin(EMAIL, PASSWORD)
    with database.session() as session:
        assert session.get(Account, identity).version == 3
        assert session.get(Account, identity).status == "disabled"


def test_audit_is_append_only_and_detects_external_anchor_mismatch(auth) -> None:
    service, clock, database, _ = auth
    anchor = service.verify_audit()
    enroll(service, clock)
    with pytest.raises(RuntimeError, match="anchor"):
        service.verify_audit(anchor)
    for statement in ["DELETE FROM auth_events", "UPDATE auth_events SET outcome='changed'"]:
        with pytest.raises(IntegrityError), database.session() as session:
            session.execute(text(statement))
    service.verify_audit()
    with database.session() as session:
        event = session.scalar(select(AuthEvent))
        assert EMAIL not in json.dumps({c.name: getattr(event, c.name) for c in AuthEvent.__table__.columns})
        session.get(AuthState, 1).head = "f" * 64
    with pytest.raises(RuntimeError, match="anchor"):
        Credentials(database, KEY, clock=lambda: clock[0])


def test_field_encryption_binds_account_field_and_key() -> None:
    cipher = Secrets(KEY)
    first = cipher.seal("one", "salary", "private fixture value")
    second = cipher.seal("one", "salary", "private fixture value")
    assert first != second
    assert cipher.open("one", "salary", first) == "private fixture value"
    for account, field in [("two", "salary"), ("one", "totp")]:
        with pytest.raises(SecretCorrupted):
            cipher.open(account, field, first)
    with pytest.raises(SecretCorrupted):
        Secrets(b"b" * 32).open("one", "salary", first)
    with pytest.raises(SecretCorrupted):
        cipher.open("one", "salary", "v1:not-a-ciphertext")
    assert cipher.digest("email", EMAIL) != cipher.digest("actor", EMAIL)


@pytest.mark.parametrize("key", [b"", b"a" * 16, b"a" * 31, "a" * 32])
def test_missing_or_wrong_sized_key_is_rejected(key) -> None:
    with pytest.raises(ValueError, match="32-byte"):
        Secrets(key)


def test_password_length_and_whitespace_are_not_silently_changed() -> None:
    cipher = Secrets(KEY)
    password = "  significant surrounding spaces  "
    hashed = cipher.hash_password(password)
    assert cipher.verify_password(hashed, password)
    assert not cipher.verify_password(hashed, password.strip())
    assert not cipher.verify_password(None, password)
    for value in ["short", "x" * 129, " " * 20]:
        with pytest.raises(ValueError):
            cipher.hash_password(value)


def test_upgrade_from_previous_baseline_preserves_existing_core_rows(tmp_path: Path) -> None:
    url = "sqlite+pysqlite:///" + (tmp_path / "previous-platform.db").as_posix()
    engine = create_engine(url)
    with engine.begin() as connection:
        config = configuration()
        config.attributes["connection"] = connection
        command.upgrade(config, "20261201_0001")
        connection.execute(text("INSERT INTO stores VALUES ('S1', 'Retained synthetic store')"))
    engine.dispose()
    upgrade(url)
    upgrade(url)
    database = Database(url, schema_mode="migrated")
    try:
        Credentials(database, KEY)
        with database.session() as session:
            assert session.execute(text("SELECT name FROM stores")).scalar_one() == "Retained synthetic store"
            assert session.scalar(select(Account)) is None
            assert session.get(AuthState, 1).sequence == 1
    finally:
        database.close()


def test_reopening_with_wrong_key_fails_without_changing_credentials(auth) -> None:
    service, clock, database, _ = auth
    enroll(service, clock)
    anchor = service.verify_audit()
    with pytest.raises(ValueError, match="key does not match"):
        Credentials(database, b"b" * 32, clock=lambda: clock[0])
    assert service.verify_audit(anchor) == anchor
    restarted = Credentials(database, KEY, clock=lambda: clock[0])
    assert restarted.begin(EMAIL, PASSWORD).purpose == "login"


def test_postgres_mfa_concurrency_and_immutable_audit() -> None:
    raw = os.environ.get("RETAILOPS_TEST_POSTGRES_URL")
    if not raw:
        pytest.skip("No disposable local PostgreSQL test service configured")
    parsed = make_url(validated_url(raw))
    assert parsed.host in {"localhost", "127.0.0.1"} and parsed.database.endswith("_test")
    schema = "retailops_test_" + uuid4().hex
    engine = create_engine(parsed, hide_parameters=True)
    database = None
    try:
        with engine.begin() as connection:
            connection.execute(text(f'CREATE SCHEMA "{schema}"'))
        url = parsed.update_query_dict({"options": f"-csearch_path={schema}"}).render_as_string(
            hide_password=False
        )
        upgrade(url)
        database = Database(url, schema_mode="migrated")
        clock = [1_800_000_000]
        service = Credentials(database, KEY, clock=lambda: clock[0])
        identity, otp, result = enroll(service, clock)
        clock[0] += 30
        proof = service.begin(EMAIL, PASSWORD)
        code = result.recovery_codes[0].get_secret_value()

        def verify_once() -> str:
            try:
                service.verify(proof.token.get_secret_value(), code, recovery=True)
                return "accepted"
            except AuthenticationFailed:
                return "denied"

        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(verify_once) for _ in range(2)]
            assert sorted(f.result() for f in futures) == ["accepted", "denied"]
        from sqlalchemy.exc import DBAPIError

        for statement in [
            "DELETE FROM auth_events",
            "UPDATE auth_events SET outcome='changed'",
            "TRUNCATE auth_events",
        ]:
            with pytest.raises(DBAPIError), database.session() as session:
                session.execute(text(statement))
        for _ in range(5):
            proof = service.begin(EMAIL, PASSWORD)
            with pytest.raises(AuthenticationFailed):
                service.verify(proof.token.get_secret_value(), "invalid")
        with pytest.raises(AuthenticationFailed):
            service.begin(EMAIL, PASSWORD)
        clock[0] += 900
        proof = service.begin(EMAIL, PASSWORD)
        assert service.verify(proof.token.get_secret_value(), otp.at(clock[0])).account_id == identity
        service.verify_audit()
    finally:
        if database:
            database.close()
        with engine.begin() as connection:
            connection.execute(text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))
        engine.dispose()
