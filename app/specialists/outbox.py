"""Explicitly requested delivery of one approved version. No background sender."""

import os
from dataclasses import dataclass, field
from email.message import EmailMessage
from pathlib import Path

from dotenv import dotenv_values
from fastapi import HTTPException
from pydantic import SecretStr, TypeAdapter, ValidationError

from app.enterprise.email_auth import send_starttls
from app.security.policy import AccessDenied
from app.specialists.inbox_contracts import Address

SENDER = "projectmini2005@gmail.com"


@dataclass(frozen=True)
class Delivery:
    enabled: bool = False
    recipients: frozenset[str] = frozenset()
    password: SecretStr | None = field(default=None, repr=False)

    @classmethod
    def local(cls):
        values = dotenv_values(Path(".env"), interpolate=False)
        enabled = os.environ.get("SEND_EMAIL", values.get("SEND_EMAIL") or "false").strip().lower() == "true"
        if not enabled:
            return cls()
        allowed = os.environ.get("ALLOWED_RECIPIENTS", values.get("ALLOWED_RECIPIENTS") or "")
        password = values.get("GMAIL_APP_PASSWORD")
        return cls(
            True,
            frozenset(a.strip() for a in allowed.split(",") if a.strip()),
            SecretStr(password) if password else None,
        )

    def prepare(self, data):
        if not self.enabled:
            raise HTTPException(409, "Gmail delivery is disabled. The draft remains local.")
        try:
            recipient = TypeAdapter(Address).validate_python(data.get("recipient"))
        except ValidationError:
            raise HTTPException(409, "A single approved recipient is required.") from None
        if recipient not in self.recipients:
            raise AccessDenied("The approved recipient is not allowlisted.")
        if "DRAFT — SYNTHETIC — NOT SENT" in data["body"]:
            raise HTTPException(409, "Remove the draft marker and request fresh approval before sending.")
        if not self.password:
            raise HTTPException(503, "Gmail delivery is not configured.")
        message = EmailMessage()
        message["From"] = SENDER
        message["To"] = recipient
        message["Subject"] = f"[SYNTHETIC · data as of {data['evidence']['as_of']}] {data['subject']}"
        message.set_content(data["body"])
        return message

    def send(self, message):
        send_starttls(message, "smtp.gmail.com", 587, SENDER, self.password)
