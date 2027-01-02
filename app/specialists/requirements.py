"""Bind explicit requests to supported evidence before and after specialist execution."""

import re
from dataclasses import dataclass

from app.specialists.notices import Clarification, Refusal
from app.specialists.supervisor_contracts import Intent


@dataclass(frozen=True)
class Requirements:
    issue: Clarification | Refusal | None = None
    staffing: bool = False
    combined_support: bool = False
    rank_projects: bool = False


def requirements(message: str) -> Requirements:
    text = " ".join(message.casefold().split())
    if re.search(r"\b(?:resign(?:ation|ing|s)?|quit|attrition|burn(?:ed|t)?[ -]?out)\b", text) and re.search(
        r"\b(?:who|which (?:employee|person|staff)|employee[- ]?\d+|predict|rank|individual|likely|risk score)\b",
        text,
    ):
        return Requirements(Refusal.INDIVIDUAL_RISK)
    if re.search(r"\b(?:profits?|profitability|profit margins?|gross margin)\b", text):
        return Requirements(Clarification.PROFIT)
    if re.search(r"\b(?:last year|prior year|previous year|year over year|year-on-year|yoy)\b", text):
        return Requirements(Clarification.PRIOR_YEAR)
    if re.search(r"\b(?:penalt(?:y|ies)|liquidated damages)\b", text):
        return Requirements(Clarification.PENALTY)
    if re.search(r"\benough\b.*\b(?:stock|inventory)\b.*\b(?:staff|people|employees)\b", text):
        return Requirements(Clarification.SUFFICIENCY)
    staffing = bool(
        re.search(
            r"\b(?:hours (?:are we |are they |is (?:the )?project[- ]?\d+ )?short|(?:staffing|capacity|staff|hours?) (?:gap|shortfall)|short(?:age)? (?:of|on) (?:staff|hours))\b",
            text,
        )
    )
    if staffing and re.search(
        r"\b(?:(?:this|next|last) (?:calendar )?week|month|yesterday|tomorrow|today)\b", text
    ):
        return Requirements(Clarification.STAFF_WEEK)
    return Requirements(
        staffing=staffing,
        combined_support=bool(
            re.search(r"\b(?:support issues?|tickets?|support requests?)\b", text)
            and re.search(r"\b(?:delivery risks?|(?:late|overdue|blocked) (?:project )?tasks?)\b", text)
        ),
        rank_projects=bool(
            re.search(r"\bprojects?\b", text)
            and re.search(r"\b(?:most|highest|rank)\b", text)
            and re.search(r"\b(?:overdue|late)\b", text)
        ),
    )


def compatible(rules: Intent, proposal: Intent) -> bool:
    """A classifier can fill an unknown topic but cannot discard explicit readers or switch operations."""
    if rules.agents and set(rules.agents) != set(proposal.agents):
        return False
    if rules.client_mode != "overview" or "clients" in rules.agents:
        return rules.client_mode == proposal.client_mode
    return proposal.client_mode == "overview" or "clients" in proposal.agents


def missing_evidence(arguments, selection, results, claims, required):
    """Validate requested scopes against executed calls and dated measures against the verified claims."""
    for name, args in arguments.items():
        keys = ("client_id", "location_id", "sku_id") if name == "inventory" else ("client_id", "project_id")
        for key in keys:
            if args.get(key) != selection.get(key):
                raise ValueError("Reader scope differs from selected scope.")
        if args.get("mode") in {"ticket", "ticket_history"} and args.get("ticket_id") != selection.get(
            "ticket_id"
        ):
            raise ValueError("Ticket scope differs from selection.")
    fields = {item.id: item for item in claims}
    for key in required:
        owner = key.split(".")[0]
        if owner != "cross" and owner not in results:
            continue
        if key not in fields or (fields[key].kind == "metric" and fields[key].value is None):
            return True
    return False
