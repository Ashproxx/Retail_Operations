"""Revocable JWT access and one-use refresh families; never trust JWT role claims."""

import hmac
import secrets
from dataclasses import dataclass
from uuid import uuid4

import jwt
from pydantic import SecretStr
from sqlalchemy import select, tuple_, update

from app.api.schemas import RequestContext, Role
from app.auth.credentials import Credentials, VerifiedIdentity
from app.auth.models import Account, AuthEvent, LoginSession, RecoveryCode, RefreshToken
from app.security.policy import AuthenticationFailed

ACCESS_SECONDS = 900
IDLE_SECONDS = 1800
SESSION_SECONDS = 28800
ISSUER = "retailops-local"
AUDIENCE = "retailops-web"
# Only completed actions and explicit security incidents belong in the account feed.
ALERTS = {
    ("invite_issue", "success"): "An operator issued an invitation to your account.",
    ("invite_redeem", "success"): "Your invitation was accepted and a password was set.",
    ("totp_confirm", "success"): "An authenticator was enrolled and recovery codes were issued.",
    ("totp_verify", "success"): "An authenticator code was used to sign in.",
    ("account_lock", "locked"): "Sign-in was locked after repeated failures.",
    ("session_revoke", "success"): "A session was signed out.",
    ("session_refresh", "replay_revoked"): "A reused refresh token caused a session to be revoked.",
    ("recovery_verify", "success"): "A recovery code was used to sign in.",
    ("recovery_rotate", "success"): "Recovery codes were replaced.",
    ("reset_issue", "success"): "An operator issued a password reset code.",
    ("reset_redeem", "success"): "Your password was reset and previous sessions were closed.",
    ("reenroll_issue", "success"): "An operator reset your sign-in methods and closed previous sessions.",
}


@dataclass(frozen=True)
class Tokens:
    access: SecretStr
    refresh: SecretStr
    csrf: SecretStr


class Sessions:
    def __init__(self, credentials: Credentials, key: bytes):
        self.credentials = credentials
        self.key = credentials.secrets._derive(key, b"jwt-signing-v1")

    def _tokens(self, session, row: LoginSession, now: int, csrf: str) -> Tokens:
        refresh = secrets.token_urlsafe(32)
        session.add(
            RefreshToken(
                digest=self.credentials.secrets.digest("refresh", refresh),
                session_id=row.id,
                spent=False,
            )
        )
        access = jwt.encode(
            {
                "sub": row.account_id,
                "sid": row.id,
                "ver": row.version,
                "jti": str(uuid4()),
                "iss": ISSUER,
                "aud": AUDIENCE,
                "iat": now,
                "nbf": now,
                "exp": min(now + ACCESS_SECONDS, row.expires_at),
            },
            self.key,
            algorithm="HS256",
        )
        return Tokens(SecretStr(access), SecretStr(refresh), SecretStr(csrf))

    def issue(self, identity: VerifiedIdentity) -> Tokens:
        with self.credentials._transaction() as (session, state, now):
            account = session.get(Account, identity.account_id)
            if not account or account.status != "active" or account.version != identity.credential_version:
                raise AuthenticationFailed("Authentication required.")
            current = session.scalars(
                select(LoginSession)
                .where(LoginSession.account_id == account.id, LoginSession.revoked.is_(False))
                .order_by(LoginSession.created_at, LoginSession.id)
            ).all()
            for old in current[:-9]:
                old.revoked = True
            csrf = secrets.token_urlsafe(32)
            row = LoginSession(
                id=str(uuid4()),
                account_id=account.id,
                version=account.version,
                csrf_digest=self.credentials.secrets.digest("csrf", csrf),
                created_at=now,
                last_seen=now,
                expires_at=now + SESSION_SECONDS,
                revoked=False,
            )
            session.add(row)
            session.flush()
            result = self._tokens(session, row, now, csrf)
            self.credentials._audit(session, state, now, account, "session_start", "success", account.id)
            return result

    def _claims(self, token: str) -> dict:
        try:
            if not isinstance(token, str) or len(token) > 4096:
                raise ValueError
            claims = jwt.decode(
                token,
                self.key,
                algorithms=["HS256"],
                audience=AUDIENCE,
                issuer=ISSUER,
                options={
                    "require": ["sub", "sid", "ver", "jti", "iat", "nbf", "exp"],
                    "verify_exp": False,
                    "verify_iat": False,
                    "verify_nbf": False,
                },
            )
            now = int(self.credentials.clock())
            if any(type(claims[k]) is not int for k in ["iat", "nbf", "exp", "ver"]):
                raise ValueError
            if (
                not claims["iat"] <= now < claims["exp"]
                or claims["nbf"] > now
                or claims["exp"] - claims["iat"] > ACCESS_SECONDS
            ):
                raise ValueError
            if not all(
                isinstance(claims[k], str) and 1 <= len(claims[k]) <= 64 for k in ["sub", "sid", "jti"]
            ):
                raise ValueError
            return claims
        except (jwt.PyJWTError, ValueError, TypeError):
            raise AuthenticationFailed("Authentication required.") from None

    @staticmethod
    def _active(row: LoginSession | None, account: Account | None, now: int) -> bool:
        return bool(
            row
            and account
            and not row.revoked
            and row.expires_at > now
            and row.last_seen + IDLE_SECONDS > now
            and account.status == "active"
            and account.version == row.version
        )

    def _owner(self, session, claims: dict, now: int, csrf: str | None = None) -> Account:
        row = session.get(LoginSession, claims["sid"])
        account = session.get(Account, claims["sub"])
        if (
            not self._active(row, account, now)
            or row.account_id != account.id
            or row.version != claims["ver"]
            or claims["exp"] <= now
        ):
            raise AuthenticationFailed("Authentication required.")
        if csrf is not None and not hmac.compare_digest(
            row.csrf_digest, self.credentials.secrets.digest("csrf", csrf)
        ):
            raise AuthenticationFailed("Invalid request verification.")
        row.last_seen = now
        return account

    def authenticate(self, token: str, session_id: str, csrf: str | None = None) -> RequestContext:
        claims = self._claims(token)
        with self.credentials._transaction() as (session, _, now):
            account = self._owner(session, claims, now, csrf)
            identity = self.credentials._identity(account)
            return RequestContext(
                principal_id=identity.principal_id,
                session_id=session_id,
                role=Role(account.role),
                store_ids=list(account.store_ids),
            )

    def refresh(self, token: str, csrf: str) -> Tokens:
        result = None
        if not isinstance(token, str) or not 32 <= len(token) <= 128 or len(csrf) > 128:
            raise AuthenticationFailed("Authentication required.")
        with self.credentials._transaction() as (session, state, now):
            record = session.get(RefreshToken, self.credentials.secrets.digest("refresh", token))
            row = session.get(LoginSession, record.session_id) if record else None
            account = session.get(Account, row.account_id) if row else None
            valid_csrf = row and hmac.compare_digest(
                row.csrf_digest, self.credentials.secrets.digest("csrf", csrf)
            )
            if record and record.spent and valid_csrf:
                row.revoked = True
                outcome = "replay_revoked"
            elif record and valid_csrf and self._active(row, account, now):
                record.spent = True
                row.last_seen = now
                result = self._tokens(session, row, now, csrf)
                outcome = "success"
            else:
                outcome = "denied"
            self.credentials._audit(session, state, now, account, "session_refresh", outcome)
        if result is None:
            raise AuthenticationFailed("Authentication required.")
        return result

    def rotate_recovery(self, token: str, csrf: str, password: str, code: str) -> tuple[SecretStr, ...]:
        """Require an owned session, password and unused TOTP in one serialized transaction."""
        claims = self._claims(token)
        result = None
        with self.credentials._transaction() as (session, state, now):
            account = self._owner(session, claims, now, csrf)
            if account.locked_until <= now:
                if self.credentials.secrets.verify_password(
                    account.password_hash, password
                ) and self.credentials._factor(session, account, now, code, False):
                    account.failures = account.locked_until = 0
                    session.execute(
                        update(RecoveryCode)
                        .where(RecoveryCode.account_id == account.id, RecoveryCode.used_at.is_(None))
                        .values(used_at=now)
                    )
                    result = self.credentials._recovery_codes(session, account)
                else:
                    self.credentials._fail(session, state, account, now)
            self.credentials._audit(
                session, state, now, account, "recovery_rotate", "success" if result else "denied", account.id
            )
        if not result:
            raise AuthenticationFailed("Authentication required.")
        return result

    def alerts(self, token: str) -> list[dict]:
        claims = self._claims(token)
        with self.credentials._transaction() as (session, _, now):
            account = self._owner(session, claims, now)
            return [
                {"at": row.at, "message": ALERTS[row.action, row.outcome]}
                for row in session.execute(
                    select(AuthEvent.at, AuthEvent.action, AuthEvent.outcome)
                    .where(
                        AuthEvent.account_id == account.id,
                        tuple_(AuthEvent.action, AuthEvent.outcome).in_(list(ALERTS)),
                    )
                    .order_by(AuthEvent.sequence.desc())
                    .limit(10)
                )
            ]

    def listing(self, token: str) -> list[dict]:
        claims = self._claims(token)
        with self.credentials._transaction() as (session, _, now):
            account = self._owner(session, claims, now)
            return [
                {
                    "id": r.id,
                    "current": r.id == claims["sid"],
                    "created_at": r.created_at,
                    "last_seen": r.last_seen,
                    "expires_at": r.expires_at,
                }
                for r in session.scalars(
                    select(LoginSession).where(
                        LoginSession.account_id == claims["sub"], LoginSession.revoked.is_(False)
                    )
                )
                if self._active(r, account, now)
            ]

    def revoke(self, token: str, csrf: str, target: str | None = None) -> bool:
        claims = self._claims(token)
        with self.credentials._transaction() as (session, state, now):
            self._owner(session, claims, now, csrf)
            row = session.get(LoginSession, target or claims["sid"])
            if not row or row.account_id != claims["sub"]:
                raise AuthenticationFailed("Authentication required.")
            row.revoked = True
            self.credentials._audit(
                session,
                state,
                now,
                session.get(Account, row.account_id),
                "session_revoke",
                "success",
                row.account_id,
            )
            return row.id == claims["sid"]
