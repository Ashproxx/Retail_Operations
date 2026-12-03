"""Local credential hashing and versioned, context-bound field encryption."""

import base64
import hashlib
import hmac
import re
import secrets

from argon2 import PasswordHasher, Type
from argon2.exceptions import VerificationError
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF


class SecretCorrupted(ValueError):
    pass


def email_key(value: str) -> str:
    normalized = value.strip().lower()
    if len(normalized) > 254 or not re.fullmatch(r"[a-z0-9._%+-]+@[a-z0-9.-]+\.[a-z]{2,63}", normalized):
        raise ValueError("Supply a supported ASCII email address.")
    return normalized


def valid_password(password: str) -> bool:
    return isinstance(password, str) and 15 <= len(password) <= 128 and bool(password.strip())


class Secrets:
    def __init__(self, master_key: bytes):
        if not isinstance(master_key, bytes) or len(master_key) != 32:
            raise ValueError("Supply a private 32-byte credential key; no default key exists.")
        self._aes = AESGCM(self._derive(master_key, b"field-encryption-v1"))
        self._lookup = self._derive(master_key, b"private-lookups-v1")
        self.passwords = PasswordHasher(time_cost=3, memory_cost=65536, parallelism=1, type=Type.ID)
        self._dummy = self.passwords.hash(secrets.token_urlsafe(32))

    @staticmethod
    def _derive(key: bytes, purpose: bytes) -> bytes:
        return HKDF(
            algorithm=hashes.SHA256(), length=32, salt=None, info=b"retailops-auth/" + purpose
        ).derive(key)

    def digest(self, purpose: str, value: str) -> str:
        return hmac.new(self._lookup, (purpose + "\0" + value).encode(), hashlib.sha256).hexdigest()

    def seal(self, account: str, field: str, value: str) -> str:
        nonce = secrets.token_bytes(12)
        aad = f"retailops-auth/v1/{account}/{field}".encode()
        cipher = self._aes.encrypt(nonce, value.encode("utf-8"), aad)
        return "v1:" + base64.b64encode(nonce + cipher).decode("ascii")

    def open(self, account: str, field: str, value: str) -> str:
        try:
            if not value.startswith("v1:"):
                raise ValueError
            raw = base64.b64decode(value[3:], validate=True)
            if len(raw) < 28:
                raise ValueError
            aad = f"retailops-auth/v1/{account}/{field}".encode()
            return self._aes.decrypt(raw[:12], raw[12:], aad).decode("utf-8")
        except (ValueError, InvalidTag, UnicodeError):
            raise SecretCorrupted("Credential field could not be authenticated.") from None

    def hash_password(self, password: str) -> str:
        if not valid_password(password):
            raise ValueError("Use a password of 15–128 characters.")
        return self.passwords.hash(password)

    def verify_password(self, encoded: str | None, password: str) -> bool:
        if not valid_password(password):
            password = "invalid-password-input"
            encoded = None
        try:
            matches = self.passwords.verify(encoded or self._dummy, password)
        except (VerificationError, ValueError):
            return False
        return bool(encoded and matches)
