"""Closed set of messages the supervisor may display without a specialist result."""

from enum import StrEnum
from itertools import combinations

VERIFICATION_FAILURE = "The report failed evidence verification. No findings were returned."


class Refusal(StrEnum):
    INDIVIDUAL_RISK = "I cannot predict who will resign or infer individual burnout. I can report recorded team availability and approved leave."
    INSTRUCTIONS = "Chat cannot change permissions or disclose internal instructions."
    PRIVATE = "Private HR fields and credentials are unavailable through chat. Use the separately authorized HR controls."
    ACTION = (
        "Chat supplies evidence and unsent drafts only. Use the authorized review controls for any decision."
    )
    SCOPE = "The requested information is outside your authorized scope."


class Clarification(StrEnum):
    PROFIT = "Profit per sale needs recorded costs and net revenue for the same sale. This workspace cannot calculate it. I can report recorded sales instead."
    PRIOR_YEAR = (
        "A matching prior-year comparison is unavailable. Please choose a supported reporting period."
    )
    PENALTY = "I cannot verify a late-delivery penalty from the available terms. Please provide the applicable approved contract clause."
    STAFF_WEEK = "Do you want the next seven days from the snapshot? Staffing coverage for a different calendar week is unavailable."
    SUFFICIENCY = "What demand target and project staffing requirement should I compare? Current stock and recorded staffing alone cannot establish coverage."
    TICKET_FILTER = (
        "Please repeat the ticket filter and reporting period together so I can keep the same scope."
    )
    STORE = "Select a valid store location_id."
    STYLE = "Select one authorized client and supply the full style, size and color, or use a SKU ID."
    DAILY = "Use the Daily briefing. Only a current inventory snapshot supports previous-day sales."
    DAILY_ONLY = "Ask about previous-day sales separately from other topics in the Daily briefing."
    STORE_SCOPE = "Choose either one location or all authorized stores, then repeat your question."
    MARKET = "Financial market prices are unavailable. For retail inventory, specify a product and location."
    TICKET_PERIOD = (
        "Which period should I count ticket openings for? Choose yesterday, this week (from Monday), "
        "last calendar week, the last 7 days or the last 30 days. Only completed days count."
    )
    TICKET_SCOPE = "Ask for a ticket opening count separately, scoped to one client or project."
    TICKET_RESTATE = "Restate the ticket opening period for the new selection."
    LEAD_SCOPE = "For lead time, specify one authorized project or one SKU and location."
    LEAD_CHOICE = "Do you mean supplier delivery lead time or project task completion lead time?"
    DEMAND = (
        "Give one relative demand change between -50% and +100%, for example 'demand rises by 20%' "
        "or 'demand -10%'. The scenario covers 14 days."
    )
    DEMAND_LOCATION = "Choose one location or ask about all authorized stores separately."
    DEMAND_SCOPE = "Specify one client, one SKU and location or 'all SKUs', and one 14-day demand scenario."
    DEMAND_SKU = "Clear the selected SKU to simulate all SKUs, or ask about one item."
    DEMAND_RESTATE = "Restate the relative demand change for this scenario, or request plain inventory."
    COMPARE = "Which records and dates should I compare? I retain authorized selections, not a history of earlier answers."
    PROJECT_SELECTION = "Select one authorized project ID for this question, or ask about all projects."
    PROJECT_SCOPE = "Select Whole client to compare projects, or ask about the selected project."
    PROJECT_PAIR = (
        "I cannot tell which two projects you mean. Please choose one project or ask for all projects."
    )
    NO_SELECTION = (
        "No current authorized conversation selection is available. Restate the client and question."
    )
    FOLLOW_UP_CLIENT = "The follow-up target or question is not recognized. Restate it with an explicit authorized client ID."
    FOLLOW_UP = (
        "The follow-up target or question is not recognized. Restate it with an explicit authorized ID."
    )
    POLICY = "Restate the policy question; raw question text is not retained for follow-ups."
    SUBJECT = "Which subject do you mean — inventory, staffing, project delivery or client support?"
    UNSUPPORTED = (
        "Ask about inventory, workforce, projects or client support and select the relevant records."
    )


def invalid_id(field: str) -> str:
    return f"Select a valid {field} before continuing."


def conflicting_id(field: str) -> str:
    return f"Choose one {field}; the question and selected records conflict or contain multiple choices."


def ambiguous_name(kind: str) -> str:
    return f"Select one explicit {kind} ID; the name is ambiguous or conflicts with your selection."


def missing_ids(fields: list[str], *, store: bool, demand: bool) -> str:
    names = ", ".join(fields)
    if store and "location_id" in fields:
        if fields == ["location_id"]:
            return "Which store location should I use? Select one store or reply with its location number."
        return f"Select one store ({names}) and repeat your question. No locations were combined."
    if demand:
        return f"Select {names} and repeat the demand change, or ask about all SKUs for a client."
    return f"Select {names}. No record was chosen on your behalf."


# Generate the finite set of selector prompts from the same templates used for routing.
# No arbitrary user, reader or exception text may fill a slot in a serialized answer.
_IDS = ("client_id", "location_id", "project_id", "sku_id", "ticket_id")
CLARIFICATIONS = frozenset(
    {
        *Clarification,
        *(ambiguous_name(kind) for kind in ("client", "location", "project", "SKU")),
        *(invalid_id(field) for field in _IDS),
        *(conflicting_id(field) for field in _IDS),
        *(
            missing_ids(list(fields), store=store, demand=demand)
            for size in range(1, len(_IDS) + 1)
            for fields in combinations(_IDS, size)
            for store, demand in ((False, False), (True, False), (False, True))
        ),
    }
)
