"""Fixed, review-only delivery-method rules over recorded signals."""

from dataclasses import dataclass


@dataclass(frozen=True)
class MethodAdvice:
    method: str
    reason: str


def suggest_method(
    plan: dict, blocked_fraction: float | None, added_fraction: float | None
) -> MethodAdvice | None:
    if added_fraction is not None and added_fraction >= 0.2:
        return MethodAdvice(
            "Scrum", "Recorded added scope is at least 20% of planned points; review shorter iterations."
        )
    if plan.get("mixed_delivery") is True:
        return MethodAdvice("Hybrid", "The recorded plan explicitly combines iterative and staged delivery.")
    if plan.get("fixed_scope") is True and plan.get("fixed_deadline") is True:
        if plan.get("verification_required") is True:
            return MethodAdvice(
                "V-model", "Fixed scope/date and explicit verification requirements are recorded."
            )
        return MethodAdvice("Waterfall", "The plan explicitly records fixed scope and a fixed deadline.")
    if plan.get("delivery_type") in {"support", "steady_flow"}:
        return MethodAdvice(
            "Kanban", "The plan records support or steady-flow work; review explicit WIP limits."
        )
    if blocked_fraction is not None and blocked_fraction >= 0.25:
        return MethodAdvice(
            "Kanban", "At least 25% of recorded tasks are blocked; review flow and WIP limits."
        )
    if plan.get("methodology") == "Scrum":
        return MethodAdvice(
            "Scrum", "Retain the recorded Scrum method pending stronger evidence for a change."
        )
    return None
