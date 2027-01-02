"""Interpret bounded ticket event periods in an authorized snapshot."""

import re
from datetime import date, timedelta

from app.specialists.contracts import Metric
from app.specialists.notices import Clarification

_ROLLING = r"(?:last|past|previous|rolling|trailing) {number} (?:(?:completed?|calendar) )?days?"
_PERIOD = re.compile(
    r"\b(?:"
    r"(?P<opened_yesterday>yesterday|(?:previous|prior) day)"
    r"|(?P<opened_this_week>(?:this|current) (?:calendar )?week|week to date|since monday)"
    r"|(?P<opened_last_week>(?:last|previous|prior) (?:calendar )?week)"
    rf"|(?P<opened_last_7_days>past week|{_ROLLING.format(number='(?:7|seven)')})"
    rf"|(?P<opened_last_30_days>{_ROLLING.format(number='(?:30|thirty)')})"
    r")\b"
)
_OTHER_TIME = re.compile(
    r"\b(?:days?|weeks?|months?|quarters?|years?|hours?|today|tomorrow|before|after|since|until|"
    r"between|morning|afternoon|evening|night|weekends?|[a-z]+day|\d{4})\b"
)
_TICKETS = re.compile(r"\b(?:tickets?|issues?|support requests?|complaints?|cases?)\b")
_OPENED = re.compile(
    r"\b(?:opened|created|raised|logged|filed|submitted|received|openings?|"
    r"new (?:support )?(?:tickets?|issues?|requests?|complaints?|cases?)|"
    r"did (?:we|they|customers?|clients?) (?:open|create|raise|submit|file))\b"
)
_RESOLVED = re.compile(r"\b(?:resolved|closed|resolutions?|closures?|did (?:we|they) (?:close|resolve))\b")

_FILTERS = re.compile(
    r"\b(?:billing|invoic\w*|payment\w*|stock mismatches|stock mismatch|slow reports?|report performance|"
    r"pos sync\w*|overdue|due today|due on the snapshot date|open|unresolved|closed|resolved|pending|"
    r"reopened|priority|urgent|department\w*|category|assigned to|assigned by|refund\w*|"
    r"escalated|unassigned|page \d+|past due|still active)\b"
)


def _normalize(message: str) -> str:
    return re.sub(r"[\s-]+", " ", message.casefold()).strip(" .?!")


def ticket_period(message: str) -> tuple[str | None, str | None]:
    """Return the requested opening metric or a clarification. Ignore other ticket events."""
    text = _normalize(message)
    if re.search(r"\bticket ?\d+\b|\b(?:when (?:was|did)|what date)\b.*\b(?:ticket|issue)\b", text):
        return None, None
    if not _TICKETS.search(text):
        return None, None
    if not _OPENED.search(text):
        return None, None
    periods = list(_PERIOD.finditer(text))
    if len(periods) != 1 or _OTHER_TIME.search(_PERIOD.sub(" ", text)):
        return None, Clarification.TICKET_PERIOD
    return periods[0].lastgroup, None


def ticket_metric_names(message: str) -> list[str]:
    """For one common window, bind each verb to its own event date."""
    text = _normalize(message)
    periods = list(_PERIOD.finditer(text))
    if not _TICKETS.search(text) or len(periods) != 1 or _OTHER_TIME.search(_PERIOD.sub(" ", text)):
        return []
    opened = periods[0].lastgroup
    keys = [opened] if _OPENED.search(text) else []
    if _RESOLVED.search(text):
        keys.append(opened.replace("opened_", "resolved_"))
    return keys


def ticket_filter_needed(message: str) -> bool:
    """Unfiltered opening counts already share the same authorized period cache."""
    text = _normalize(message)
    return bool(_TICKETS.search(text) and (_FILTERS.search(text) or _RESOLVED.search(text)))


def ticket_period_follow_up(message: str) -> tuple[str | None, str | None]:
    """Recognize a period-only continuation after a ticket-opening question."""
    text = re.sub(
        r"^(?:and )?(?:(?:what|how) about )?(?:(?:for|over|in|during) )?(?:the )?",
        "",
        _normalize(message),
    )
    text = re.sub(r" (?:please|instead)$", "", text)
    if match := _PERIOD.fullmatch(text):
        return match.lastgroup, None
    if re.fullmatch(r"(?:(?:past|last|this|next|previous) )?(?:\w+ )?(?:days?|weeks?|months?|years?)", text):
        return None, Clarification.TICKET_PERIOD
    return None, None


def ticket_windows(as_of: date) -> dict[str, tuple[date, date]]:
    yesterday = as_of - timedelta(days=1)
    monday = as_of - timedelta(days=as_of.weekday())
    return {
        "opened_yesterday": (yesterday, yesterday),
        "opened_this_week": (monday, yesterday),
        "opened_last_week": (monday - timedelta(days=7), monday - timedelta(days=1)),
        "opened_last_7_days": (as_of - timedelta(days=7), yesterday),
        "opened_last_30_days": (as_of - timedelta(days=30), yesterday),
    }


def ticket_opening_metrics(as_of: date, opened: list[str]) -> dict[str, Metric]:
    """Count all scoped opening dates, including resolved tickets, before pagination."""
    metrics = {}
    for name, (start, end) in ticket_windows(as_of).items():
        unit = f"tickets opened on {start}" if start == end else f"tickets opened from {start} through {end}"
        count = None
        if start > end:
            unit = f"no completed days this week as of Monday {as_of}"
        elif opened:
            first, last = start.isoformat(), end.isoformat()
            count = sum(first <= day <= last for day in opened)
        metrics[name] = Metric(value=count, unit=unit, sources=["tickets"])
    return metrics
