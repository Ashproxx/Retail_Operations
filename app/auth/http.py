"""Opt-in password/MFA HTTP boundary; same-origin cookies and bounded auth traffic."""

import time
from collections import defaultdict, deque
from pathlib import Path
from threading import Lock
from urllib.parse import urlsplit

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, ConfigDict, Field, SecretStr
from sqlalchemy.exc import SQLAlchemyError
from starlette.concurrency import run_in_threadpool

from app.auth.credentials import Credentials
from app.auth.limits import GLOBAL, PER_ADDRESS, WINDOW, SharedLimits
from app.auth.sessions import Sessions, Tokens
from app.security.policy import AuthenticationFailed
from app.services.database_service import Database

ACCESS = "retailops_access"
REFRESH = "retailops_refresh"
CSRF = "retailops_csrf"
router = APIRouter(prefix="/api/password")


class PasswordInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    email: str = Field(min_length=3, max_length=254)
    password: SecretStr = Field(min_length=15, max_length=128)


class ProofInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    challenge: SecretStr = Field(min_length=32, max_length=128)


class FactorInput(ProofInput):
    code: SecretStr = Field(min_length=6, max_length=24)
    recovery: bool = False


class InvitationInput(ProofInput):
    password: SecretStr = Field(min_length=15, max_length=128)


class ResetInput(FactorInput):
    password: SecretStr = Field(min_length=15, max_length=128)


class RotationInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    password: SecretStr = Field(min_length=15, max_length=128)
    code: SecretStr = Field(min_length=6, max_length=6)


class RevokeInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    session_id: str = Field(min_length=36, max_length=36)


class PasswordAuth:
    def __init__(self, config):
        origin = urlsplit(config.auth_origin)
        if (
            origin.path not in {"", "/"}
            or origin.query
            or origin.fragment
            or origin.username
            or not origin.netloc
        ):
            raise ValueError("Configure an exact authentication origin.")
        self.secure = origin.scheme == "https"
        if not self.secure and not (
            origin.scheme == "http"
            and origin.hostname in {"127.0.0.1", "localhost", "::1"}
            and config.auth_allow_local_http
        ):
            raise ValueError(
                "Authentication requires HTTPS; local HTTP needs an explicit loopback exception."
            )
        if config.email_login or not config.auth_database_url or not config.auth_key:
            raise ValueError(
                "Configure one login provider, an isolated migrated auth database and a private key."
            )
        try:
            key = bytes.fromhex(config.auth_key.get_secret_value())
        except ValueError:
            raise ValueError("Credential key must contain 64 hexadecimal characters.") from None
        self.origin = config.auth_origin.rstrip("/")
        self.database = Database(config.auth_database_url.get_secret_value(), schema_mode="migrated")
        try:
            self.credentials = Credentials(self.database, key)
            self.sessions = Sessions(self.credentials, key)
            self.shared_limits = SharedLimits(config) if config.auth_rate_limit_url else None
        except Exception:
            self.database.close()
            raise
        self.lock = Lock()
        self.attempts = defaultdict(deque)
        self.global_attempts = deque()

    def close(self):
        if self.shared_limits:
            self.shared_limits.engine.dispose()
        self.database.close()

    def limit(self, address: str) -> bool:
        if self.shared_limits:
            return self.shared_limits.allow(self.credentials.secrets.digest("rate-limit-address", address))
        with self.lock:
            now = time.monotonic()
            for queue in [self.global_attempts, self.attempts[address]]:
                while queue and queue[0] <= now - WINDOW:
                    queue.popleft()
            if len(self.attempts) > 2048:
                self.attempts = defaultdict(
                    deque, {k: v for k, v in self.attempts.items() if v and v[-1] > now - WINDOW}
                )
            if len(self.global_attempts) >= GLOBAL or len(self.attempts[address]) >= PER_ADDRESS:
                return False
            self.global_attempts.append(now)
            self.attempts[address].append(now)
            return True

    def authenticate_request(self, request: Request, session_id: str):
        unsafe = request.method not in {"GET", "HEAD", "OPTIONS"}
        csrf = request.headers.get("x-csrf-token", "") if unsafe else None
        return self.sessions.authenticate(request.cookies.get(ACCESS, ""), session_id, csrf)

    def cookies(self, response: Response, tokens: Tokens) -> None:
        for name, value, httponly, age in [
            (ACCESS, tokens.access, True, 900),
            (REFRESH, tokens.refresh, True, 28800),
            (CSRF, tokens.csrf, False, 28800),
        ]:
            response.set_cookie(
                name,
                value.get_secret_value(),
                httponly=httponly,
                secure=self.secure,
                samesite="strict",
                max_age=age,
                path="/",
            )
        response.headers["Cache-Control"] = "no-store"

    def clear(self, response: Response) -> None:
        for name in [ACCESS, REFRESH, CSRF]:
            response.delete_cookie(
                name, path="/", secure=self.secure, httponly=name != CSRF, samesite="strict"
            )
        response.headers["Cache-Control"] = "no-store"

    async def guard(self, request: Request):
        if str(request.base_url).rstrip("/") != self.origin:
            return JSONResponse({"detail": "Invalid origin."}, status_code=403)
        unsafe = request.method not in {"GET", "HEAD", "OPTIONS"}
        if unsafe and (
            request.headers.get("origin") != self.origin
            or request.headers.get("sec-fetch-site") == "cross-site"
        ):
            return JSONResponse({"detail": "Invalid origin."}, status_code=403)
        if request.url.path.startswith("/api/password/") and unsafe:
            if (
                request.headers.get("x-retailops-request") != "1"
                or request.headers.get("content-type", "").split(";")[0] != "application/json"
            ):
                return JSONResponse({"detail": "Invalid authentication request."}, status_code=403)
            length = request.headers.get("content-length", "")
            if not length.isdigit() or int(length) > 8192:
                return JSONResponse(
                    {"detail": "Authentication request too large or missing length."}, status_code=413
                )
            address = request.client.host if request.client else "unknown"
            try:
                allowed = (
                    await run_in_threadpool(self.limit, address)
                    if self.shared_limits
                    else self.limit(address)
                )
            except SQLAlchemyError:
                return JSONResponse({"detail": "Authentication temporarily unavailable."}, status_code=503)
            if not allowed:
                return JSONResponse(
                    {"detail": "Too many attempts. Try again shortly."},
                    status_code=429,
                    headers={"Retry-After": str(WINDOW)},
                )
            body = bytearray()
            async for chunk in request.stream():
                body.extend(chunk)
                if len(body) > 8192:
                    return JSONResponse({"detail": "Authentication request too large."}, status_code=413)
            # Starlette's cached request body is reused by the downstream router.
            request._body = bytes(body)
        return None


def service(request: Request) -> PasswordAuth:
    value = getattr(request.app.state, "password_auth", None)
    if value is None:
        raise HTTPException(404)
    return value


def login_page() -> FileResponse:
    return FileResponse(
        Path(__file__).parent / "static" / "login.html", headers={"Cache-Control": "no-store"}
    )


@router.post("/accept-invite")
def accept_invite(body: InvitationInput, request: Request):
    service(request).credentials.redeem(
        body.challenge.get_secret_value(), purpose="invite", password=body.password.get_secret_value()
    )
    return {"ok": True}


@router.post("/reset")
def reset_password(body: ResetInput, request: Request):
    service(request).credentials.redeem(
        body.challenge.get_secret_value(),
        purpose="reset",
        password=body.password.get_secret_value(),
        code=body.code.get_secret_value(),
        recovery=body.recovery,
    )
    return {"ok": True}


@router.post("/begin")
def begin(body: PasswordInput, request: Request):
    try:
        proof = service(request).credentials.begin(body.email, body.password.get_secret_value())
    except ValueError:
        raise AuthenticationFailed("Invalid credentials.") from None
    return {
        "challenge": proof.token.get_secret_value(),
        "purpose": proof.purpose,
        "expires_at": proof.expires_at,
    }


@router.post("/setup")
def setup(body: ProofInput, request: Request):
    uri = service(request).credentials.setup_totp(body.challenge.get_secret_value())
    # Provisioning material is returned only to the password-verified enrollment flow.
    import pyotp

    return {"setup_key": pyotp.parse_uri(uri.get_secret_value()).secret}


@router.post("/complete")
def complete(body: FactorInput, request: Request, response: Response):
    auth = service(request)
    identity = auth.credentials.verify(
        body.challenge.get_secret_value(), body.code.get_secret_value(), recovery=body.recovery
    )
    auth.cookies(response, auth.sessions.issue(identity))
    return {"ok": True}


@router.post("/enroll")
def enroll(body: FactorInput, request: Request, response: Response):
    if body.recovery:
        raise AuthenticationFailed("Authenticator verification required.")
    auth = service(request)
    result = auth.credentials.confirm_totp(body.challenge.get_secret_value(), body.code.get_secret_value())
    auth.cookies(response, auth.sessions.issue(result.identity))
    return {"recovery_codes": [c.get_secret_value() for c in result.recovery_codes]}


@router.post("/refresh")
def refresh(request: Request, response: Response):
    auth = service(request)
    auth.cookies(
        response,
        auth.sessions.refresh(request.cookies.get(REFRESH, ""), request.headers.get("x-csrf-token", "")),
    )
    return {"ok": True}


@router.get("/sessions")
def listing(request: Request):
    return {"sessions": service(request).sessions.listing(request.cookies.get(ACCESS, ""))}


@router.get("/alerts")
def alerts(request: Request):
    return {"alerts": service(request).sessions.alerts(request.cookies.get(ACCESS, ""))}


@router.post("/recovery/rotate")
def rotate_recovery(body: RotationInput, request: Request):
    codes = service(request).sessions.rotate_recovery(
        request.cookies.get(ACCESS, ""),
        request.headers.get("x-csrf-token", ""),
        body.password.get_secret_value(),
        body.code.get_secret_value(),
    )
    return {"recovery_codes": [c.get_secret_value() for c in codes]}


@router.post("/revoke")
def revoke(body: RevokeInput, request: Request, response: Response):
    auth = service(request)
    current = auth.sessions.revoke(
        request.cookies.get(ACCESS, ""), request.headers.get("x-csrf-token", ""), body.session_id
    )
    if current:
        auth.clear(response)
    return {"ok": True}
