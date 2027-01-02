"""HTTP draft contracts with no database-model import side effects."""

from typing import Annotated, Literal
from uuid import UUID

from pydantic import Field, StrictBool, model_validator

from app.specialists.contracts import ClientQuery, Strict

Address = Annotated[
    str,
    Field(
        max_length=254, pattern=r"^[a-zA-Z0-9_+%-]+(?:\.[a-zA-Z0-9_+%-]+)*@[a-zA-Z0-9-]+(?:\.[a-zA-Z0-9-]+)+$"
    ),
]


class DispatchDraft(Strict):
    operation_id: UUID
    expected_version: int = Field(ge=1)
    delivery: Literal["local", "gmail"]


class ReconcileDraft(Strict):
    operation_id: UUID
    expected_version: int = Field(ge=1)
    outcome: Literal["server_accepted", "confirmed_failed"]
    evidence_reference: str = Field(min_length=3, max_length=180, pattern=r"^[a-zA-Z0-9][a-zA-Z0-9._/@:+-]+$")


class CreateDraft(Strict):
    operation_id: UUID
    recipient: Address | None = None
    query: ClientQuery

    @model_validator(mode="after")
    def outbound_mode(self):
        if self.query.mode not in {"overview", "ticket", "weekly_report"}:
            raise ValueError("Read-only evidence is not an outbound draft.")
        return self


class EditDraft(Strict):
    operation_id: UUID
    recipient: Address | None = None
    reopen: StrictBool = False
    expected_version: int = Field(ge=1)
    subject: str = Field(min_length=1, max_length=200, pattern=r"^[^\x00-\x1f\x7f]+$")
    body: str = Field(min_length=1, max_length=10000)
    reason: str = Field(min_length=1, max_length=1000)

    @model_validator(mode="after")
    def nonempty(self):
        if not all(v.strip() for v in (self.subject, self.body, self.reason)):
            raise ValueError("Draft text and reason must be nonempty.")
        return self


class ReviewDraft(Strict):
    operation_id: UUID
    expected_version: int = Field(ge=1)
    decision: Literal["approved", "rejected", "withdrawn"]
    reason: str = Field(min_length=1, max_length=1000)

    @model_validator(mode="after")
    def nonempty(self):
        if not self.reason.strip():
            raise ValueError("Review reason must be nonempty.")
        return self
