"""Persisted password/MFA transitions; session issuance lives in app.auth.sessions."""

import hashlib
import hmac
import json
import re
import secrets
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from uuid import uuid4

import pyotp
from pydantic import SecretStr
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.api.schemas import RequestContext, Role
from app.auth.crypto import SecretCorrupted, Secrets, email_key
from app.auth.models import Account, AuthEvent, AuthState, Challenge, RecoveryCode
from app.security.policy import AccessDenied, AuthenticationFailed
from app.services.database_service import Database

ZERO = "0" * 64
CHALLENGE_SECONDS = 300
LOCK_SECONDS = 900
FAILURE_LIMIT = 5


@dataclass(frozen=True)
class PasswordProof:
    token: SecretStr
    purpose: str
    expires_at: int


@dataclass(frozen=True)
class VerifiedIdentity:
    account_id: str
    principal_id: str = field(repr=False)
    role: Role
    store_ids: tuple[str, ...]
    credential_version: int


@dataclass(frozen=True)
class Enrollment:
    identity: VerifiedIdentity
    recovery_codes: tuple[SecretStr, ...]


def event_hash(body: dict) -> str:
    return hashlib.sha256(json.dumps(body, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


class Credentials:
    def __init__(self, database: Database, master_key: bytes, *, clock: Callable[[], float] = time.time):
        if database.schema_mode != "migrated":
            raise ValueError("Credential storage requires an explicitly migrated platform database.")
        database.prepare_schema()
        self.database = database
        self.secrets = Secrets(master_key)
        self.clock = clock
        self._bind_key()
        self.verify_audit()

    def _bind_key(self) -> None:
        expected = self.secrets.digest("key-binding", "credential-storage-v1")
        with self._transaction() as (session, state, now):
            if state.key_check is None:
                if state.sequence != 0 or session.scalar(select(Account.id).limit(1)):
                    raise RuntimeError("Credential key binding is missing from initialized storage.")
                state.key_check = expected
                self._audit(session, state, now, None, "key_bind", "success", "system")
            elif not hmac.compare_digest(state.key_check, expected):
                raise ValueError("Credential key does not match initialized storage.")

    @contextmanager
    def _transaction(self) -> Iterator[tuple[Session, AuthState, int]]:
        with self.database.engine.begin() as connection:
            if connection.dialect.name == "sqlite":
                connection.exec_driver_sql("BEGIN IMMEDIATE")
            with Session(bind=connection, expire_on_commit=False) as session:
                state = session.scalars(select(AuthState).where(AuthState.id == 1).with_for_update()).one()
                yield session, state, int(self.clock())
                session.flush()

    def _audit(
        self,
        session: Session,
        state: AuthState,
        now: int,
        account: Account | None,
        action: str,
        outcome: str,
        actor: str = "anonymous",
    ) -> None:
        body = {
            "sequence": state.sequence + 1,
            "actor_digest": self.secrets.digest("actor", actor),
            "account_id": account.id if account else None,
            "action": action,
            "outcome": outcome,
            "at": now,
            "previous_hash": state.head,
        }
        digest = event_hash(body)
        session.add(AuthEvent(**body, hash=digest))
        state.sequence += 1
        state.head = digest

    def verify_audit(self, anchor: dict | None = None) -> dict:
        with self._transaction() as (session, state, _):
            previous, count = ZERO, 0
            for row in session.scalars(select(AuthEvent).order_by(AuthEvent.sequence)):
                body = {c.name: getattr(row, c.name) for c in AuthEvent.__table__.columns if c.name != "hash"}
                count += 1
                if row.sequence != count or row.previous_hash != previous or event_hash(body) != row.hash:
                    raise RuntimeError("Credential audit integrity check failed.")
                previous = row.hash
            observed = {"sequence": count, "head": previous}
            if observed != {"sequence": state.sequence, "head": state.head} or anchor and observed != anchor:
                raise RuntimeError("Credential audit anchor check failed.")
            return observed

    def provision(
        self,
        admin: RequestContext,
        *,
        email: str,
        password: str,
        principal_id: str,
        role: Role,
        store_ids: list[str],
    ) -> str:
        identity = None
        with self._transaction() as (session, state, now):
            if admin.role != Role.ADMIN:
                self._audit(session, state, now, None, "provision", "denied", admin.principal_id)
            else:
                address = email_key(email)
                if not principal_id.strip() or len(principal_id) > 254:
                    raise ValueError("Invalid principal identity.")
                if (
                    not isinstance(role, Role)
                    or len(store_ids) > 100
                    or any(not isinstance(s, str) or not re.fullmatch(r"[\w.-]{1,128}", s) for s in store_ids)
                ):
                    raise ValueError("Invalid server-owned role or store scope.")
                lookup = self.secrets.digest("email", address)
                if session.scalar(select(Account.id).where(Account.email_lookup == lookup)):
                    raise ValueError("Account already provisioned.")
                identity = str(uuid4())
                account = Account(
                    id=identity,
                    email_lookup=lookup,
                    email_cipher=self.secrets.seal(identity, "email", address),
                    principal_cipher=self.secrets.seal(identity, "principal", principal_id),
                    role=role.value,
                    store_ids=sorted(set(store_ids)),
                    password_hash=self.secrets.hash_password(password),
                    status="pending",
                    totp_cipher=None,
                    pending_totp_cipher=None,
                    last_totp_step=-1,
                    failures=0,
                    locked_until=0,
                    version=1,
                    created_at=now,
                )
                session.add(account)
                session.flush()
                self._audit(session, state, now, account, "provision", "success", admin.principal_id)
        if identity is None:
            raise AccessDenied("Only an authenticated administrator may provision credentials.")
        return identity

    @staticmethod
    def _fail(session: Session, account: Account, now: int) -> None:
        account.failures += 1
        if account.failures >= FAILURE_LIMIT:
            account.locked_until = now + LOCK_SECONDS
            session.execute(delete(Challenge).where(Challenge.account_id == account.id))
            account.pending_totp_cipher = None

    def begin(self, email: str, password: str) -> PasswordProof:
        address = email_key(email)
        result = None
        with self._transaction() as (session, state, now):
            account = session.scalar(
                select(Account).where(Account.email_lookup == self.secrets.digest("email", address))
            )
            correct = self.secrets.verify_password(account.password_hash if account else None, password)
            usable = account and account.status in {"pending", "active"} and account.locked_until <= now
            if usable:
                if account.failures >= FAILURE_LIMIT:
                    account.failures = 0
                    account.locked_until = 0
                if correct:
                    if self.secrets.passwords.check_needs_rehash(account.password_hash):
                        account.password_hash = self.secrets.hash_password(password)
                    session.execute(delete(Challenge).where(Challenge.account_id == account.id))
                    account.pending_totp_cipher = None
                    token = secrets.token_urlsafe(32)
                    purpose = "enroll" if account.status == "pending" else "login"
                    session.add(
                        Challenge(
                            digest=self.secrets.digest("challenge", token),
                            account_id=account.id,
                            purpose=purpose,
                            expires_at=now + CHALLENGE_SECONDS,
                            version=account.version,
                        )
                    )
                    result = PasswordProof(SecretStr(token), purpose, now + CHALLENGE_SECONDS)
                else:
                    self._fail(session, account, now)
            self._audit(
                session, state, now, account, "password", "challenge" if result else "denied", address
            )
        if result is None:
            raise AuthenticationFailed("Invalid credentials or temporarily unavailable account.")
        return result

    def _challenge(
        self, session: Session, token: str, purpose: str, now: int
    ) -> tuple[Challenge, Account] | None:
        if not isinstance(token, str) or not 32 <= len(token) <= 128:
            return None
        challenge = session.get(Challenge, self.secrets.digest("challenge", token))
        if not challenge or challenge.purpose != purpose or challenge.expires_at <= now:
            return None
        account = session.get(Account, challenge.account_id)
        expected = "pending" if purpose == "enroll" else "active"
        if account.status != expected or account.locked_until > now or account.version != challenge.version:
            return None
        return challenge, account

    def setup_totp(self, token: str) -> SecretStr:
        result = None
        with self._transaction() as (session, state, now):
            pair = self._challenge(session, token, "enroll", now)
            account = pair[1] if pair else None
            if account:
                if not account.pending_totp_cipher:
                    account.pending_totp_cipher = self.secrets.seal(
                        account.id, "pending_totp", pyotp.random_base32()
                    )
                secret = self.secrets.open(account.id, "pending_totp", account.pending_totp_cipher)
                address = self.secrets.open(account.id, "email", account.email_cipher)
                result = SecretStr(pyotp.TOTP(secret).provisioning_uri(name=address, issuer_name="RetailOps"))
            self._audit(session, state, now, account, "totp_setup", "success" if result else "denied")
        if result is None:
            raise AuthenticationFailed("Invalid or expired authentication challenge.")
        return result

    @staticmethod
    def _step(secret: str, code: str, now: int, last: int) -> int | None:
        if not isinstance(code, str) or not re.fullmatch(r"[0-9]{6}", code):
            return None
        totp = pyotp.TOTP(secret)
        for step in (now // 30 + 1, now // 30, now // 30 - 1):
            if step > last and hmac.compare_digest(totp.at(step * 30), code):
                return step
        return None

    def _identity(self, account: Account) -> VerifiedIdentity:
        return VerifiedIdentity(
            account.id,
            self.secrets.open(account.id, "principal", account.principal_cipher),
            Role(account.role),
            tuple(account.store_ids),
            account.version,
        )

    def _recovery_codes(self, session: Session, account: Account) -> tuple[SecretStr, ...]:
        codes = tuple(SecretStr(secrets.token_urlsafe(18)) for _ in range(10))
        for code in codes:
            session.add(
                RecoveryCode(
                    digest=self.secrets.digest("recovery/" + account.id, code.get_secret_value()),
                    account_id=account.id,
                    used_at=None,
                )
            )
        return codes

    def confirm_totp(self, token: str, code: str) -> Enrollment:
        result = None
        with self._transaction() as (session, state, now):
            pair = self._challenge(session, token, "enroll", now)
            account = pair[1] if pair else None
            step = None
            if account and account.pending_totp_cipher:
                try:
                    secret = self.secrets.open(account.id, "pending_totp", account.pending_totp_cipher)
                    step = self._step(secret, code, now, account.last_totp_step)
                except SecretCorrupted:
                    pass
            if account and step is not None:
                account.totp_cipher = self.secrets.seal(account.id, "totp", secret)
                account.pending_totp_cipher = None
                account.last_totp_step, account.failures, account.locked_until = step, 0, 0
                account.status = "active"
                account.version += 1
                session.delete(pair[0])
                result = Enrollment(self._identity(account), self._recovery_codes(session, account))
            elif account:
                self._fail(session, account, now)
            self._audit(session, state, now, account, "totp_confirm", "success" if result else "denied")
        if result is None:
            raise AuthenticationFailed("Invalid or expired authentication challenge.")
        return result

    def verify(self, token: str, code: str, *, recovery: bool = False) -> VerifiedIdentity:
        result = None
        with self._transaction() as (session, state, now):
            pair = self._challenge(session, token, "login", now)
            account = pair[1] if pair else None
            accepted = False
            if account:
                if recovery and isinstance(code, str) and re.fullmatch(r"[A-Za-z0-9_-]{24}", code):
                    record = session.get(RecoveryCode, self.secrets.digest("recovery/" + account.id, code))
                    if record and record.account_id == account.id and record.used_at is None:
                        record.used_at = now
                        accepted = True
                elif not recovery and account.totp_cipher:
                    try:
                        secret = self.secrets.open(account.id, "totp", account.totp_cipher)
                        step = self._step(secret, code, now, account.last_totp_step)
                        if step is not None:
                            account.last_totp_step = step
                            accepted = True
                    except SecretCorrupted:
                        pass
                if accepted:
                    result = self._identity(account)
                    account.failures, account.locked_until = 0, 0
                    session.delete(pair[0])
                else:
                    self._fail(session, account, now)
            action = "recovery_verify" if recovery else "totp_verify"
            self._audit(session, state, now, account, action, "success" if result else "denied")
        if result is None:
            raise AuthenticationFailed("Invalid or expired authentication challenge.")
        return result

    def disable(self, admin: RequestContext, account_id: str) -> None:
        accepted = False
        with self._transaction() as (session, state, now):
            account = session.get(Account, account_id) if admin.role == Role.ADMIN else None
            if account:
                account.status = "disabled"
                account.version += 1
                account.pending_totp_cipher = None
                session.execute(delete(Challenge).where(Challenge.account_id == account.id))
                accepted = True
            self._audit(
                session,
                state,
                now,
                account,
                "disable",
                "success" if accepted else "denied",
                admin.principal_id,
            )
        if not accepted:
            raise AccessDenied("Account administration is not permitted.")
