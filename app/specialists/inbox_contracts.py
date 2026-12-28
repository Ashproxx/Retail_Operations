"""HTTP draft contracts with no database-model import side effects."""

from typing import Literal
from uuid import UUID

from pydantic import Field, model_validator

from app.specialists.contracts import ClientQuery, Strict


class CreateDraft(Strict):
    operation_id: UUID
    query: ClientQuery

    @model_validator(mode="after")
    def outbound_mode(self):
        if self.query.mode not in {"overview", "ticket", "weekly_report"}:
            raise ValueError("Read-only evidence is not an outbound draft.")
        return self


class EditDraft(Strict):
    operation_id: UUID
    expected_version: int = Field(ge=1)
    subject: str = Field(min_length=1, max_length=200)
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
