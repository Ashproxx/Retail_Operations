"""Minimal follow-up state in the existing expiring session repository, separate from legacy chat."""

import hashlib
import json
from datetime import date
from math import isfinite
from typing import TYPE_CHECKING, Protocol, TypedDict

from app.api.schemas import RequestContext
from app.specialists.interpretation import Topic
from app.specialists.supervisor_contracts import Intent, Question

if TYPE_CHECKING:
    from app.specialists.registry import Registry


class SessionMemory(Protocol):
    def memory(self, context: RequestContext) -> dict | None: ...

    def remember(self, context: RequestContext, payload: dict) -> None: ...


class SelectionMemory(TypedDict):
    intent: Intent
    selection: dict[str, str]
    topic: Topic | None
    opening: str | None
    filtered: bool
    pending_change: float | None


class Conversation:
    def __init__(self, repository: SessionMemory, registry: "Registry") -> None:
        self.repository, self.registry = repository, registry

    def _context(self, context: RequestContext) -> RequestContext:
        session = hashlib.sha256(context.session_id.encode()).hexdigest()
        return context.model_copy(update={"session_id": "specialist-supervisor:" + session})

    def signature(self, context: RequestContext) -> str:
        data = [
            context.role.value,
            sorted(context.store_ids),
            [
                (
                    name,
                    owner.sha256,
                    owner.fingerprint,
                    owner.as_of.isoformat(),
                    sorted(owner.grants.get(context.principal_id, ())),
                )
                for name, owner in sorted(self.registry._owners.items())
            ],
        ]
        return hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()

    def read(self, context: RequestContext) -> SelectionMemory | None:
        payload = self.repository.memory(self._context(context))
        if not isinstance(payload, dict) or payload.get("scope_signature") != self.signature(context):
            return None
        try:
            intent = Intent.model_validate(payload["intent"])
            topic = Topic(payload["topic"]) if "topic" in payload else None
            selected = Question(message="selection", **payload["selection"]).model_dump(exclude_none=True)
            selected = {k: v for k, v in selected.items() if k.endswith("_id") and k != "session_id"}
        except (KeyError, ValueError, TypeError):
            return None
        from app.specialists.ticket_periods import ticket_windows

        opening = payload.get("opening")
        change = payload.get("pending_change")
        if opening is not None and (
            not isinstance(opening, str) or opening not in ticket_windows(date.today())
        ):
            return None
        if change is not None and (
            type(change) not in (int, float) or not isfinite(change) or not -0.5 <= change <= 1
        ):
            return None
        return {
            "intent": intent,
            "selection": selected,
            "topic": topic,
            "opening": opening,
            "filtered": bool(payload.get("filtered")),
            "pending_change": change,
        }

    def remember(
        self,
        context: RequestContext,
        intent: Intent,
        selection: dict[str, str],
        topic: Topic | None = None,
        *,
        opening: str | None = None,
        filtered: bool = False,
        pending_change: float | None = None,
    ) -> None:
        self.repository.remember(
            self._context(context),
            {
                "scope_signature": self.signature(context),
                "intent": intent.model_dump(),
                "selection": selection,
                **({"topic": topic.value} if topic else {}),
                **({"opening": opening} if opening else {}),
                **({"filtered": True} if filtered else {}),
                **({"pending_change": pending_change} if pending_change is not None else {}),
            },
        )
