"""Credential metadata for explicitly migrated, isolated platform databases."""

from sqlalchemy import JSON, BigInteger, Boolean, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.models.database import Base


class Account(Base):
    __tablename__ = "auth_accounts"
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    email_lookup: Mapped[str] = mapped_column(String(64), unique=True)
    email_cipher: Mapped[str] = mapped_column(Text)
    principal_cipher: Mapped[str] = mapped_column(Text)
    role: Mapped[str] = mapped_column(String(32))
    store_ids: Mapped[list] = mapped_column(JSON)
    password_hash: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(16))
    totp_cipher: Mapped[str | None] = mapped_column(Text, nullable=True)
    pending_totp_cipher: Mapped[str | None] = mapped_column(Text, nullable=True)
    last_totp_step: Mapped[int] = mapped_column(BigInteger)
    failures: Mapped[int] = mapped_column(Integer)
    locked_until: Mapped[int] = mapped_column(BigInteger)
    version: Mapped[int] = mapped_column(Integer)
    created_at: Mapped[int] = mapped_column(BigInteger)


class Challenge(Base):
    __tablename__ = "auth_challenges"
    digest: Mapped[str] = mapped_column(String(64), primary_key=True)
    account_id: Mapped[str] = mapped_column(ForeignKey("auth_accounts.id"), unique=True)
    purpose: Mapped[str] = mapped_column(String(16))
    expires_at: Mapped[int] = mapped_column(BigInteger)
    version: Mapped[int] = mapped_column(Integer)


class RecoveryCode(Base):
    __tablename__ = "auth_recovery_codes"
    digest: Mapped[str] = mapped_column(String(64), primary_key=True)
    account_id: Mapped[str] = mapped_column(ForeignKey("auth_accounts.id"), index=True)
    used_at: Mapped[int | None] = mapped_column(BigInteger, nullable=True)


class AuthState(Base):
    __tablename__ = "auth_state"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    sequence: Mapped[int] = mapped_column(BigInteger)
    head: Mapped[str] = mapped_column(String(64))
    key_check: Mapped[str | None] = mapped_column(String(64), nullable=True)


class AuthEvent(Base):
    __tablename__ = "auth_events"
    sequence: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=False)
    actor_digest: Mapped[str] = mapped_column(String(64))
    account_id: Mapped[str | None] = mapped_column(ForeignKey("auth_accounts.id"), nullable=True)
    action: Mapped[str] = mapped_column(String(32))
    outcome: Mapped[str] = mapped_column(String(16))
    at: Mapped[int] = mapped_column(BigInteger)
    previous_hash: Mapped[str] = mapped_column(String(64))
    hash: Mapped[str] = mapped_column(String(64))


class LoginSession(Base):
    __tablename__ = "auth_sessions"
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    account_id: Mapped[str] = mapped_column(ForeignKey("auth_accounts.id"), index=True)
    version: Mapped[int] = mapped_column(Integer)
    csrf_digest: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[int] = mapped_column(BigInteger)
    last_seen: Mapped[int] = mapped_column(BigInteger)
    expires_at: Mapped[int] = mapped_column(BigInteger)
    revoked: Mapped[bool] = mapped_column(Boolean)


class RefreshToken(Base):
    __tablename__ = "auth_refresh_tokens"
    digest: Mapped[str] = mapped_column(String(64), primary_key=True)
    session_id: Mapped[str] = mapped_column(ForeignKey("auth_sessions.id"), index=True)
    spent: Mapped[bool] = mapped_column(Boolean)
