"""Scoped ticket cohorts. Count events before paging and never treat missing filters as matches."""

import re
from dataclasses import dataclass
from datetime import date
from typing import Literal

from app.specialists.contracts import ClientQuery, EvidenceRow, Metric, Source
from app.specialists.ticket_periods import _normalize, ticket_metric_names, ticket_windows

CATEGORIES = {
    "billing": r"\b(?:billing|invoices?|invoicing|payments?)\b",
    "stock_mismatch": r"\bstock mismatch(?:es)?\b",
    "report_performance": r"\b(?:slow reports?|report performance)\b",
    "pos_sync": r"\bpos sync\w*\b",
}
STATUSES = {"open", "resolved"}
PRIORITIES = {"high", "normal", "low"}


def event_day(raw) -> date | None:
    if not isinstance(raw, str):
        return None
    try:
        parsed = date.fromisoformat(raw)
    except ValueError:
        return None
    return parsed if parsed.isoformat() == raw else None


def resolution(data: dict, as_of: date) -> date | None:
    created = event_day(data.get("created_on"))
    closed = event_day(data.get("resolved_on"))
    if data.get("status") == "resolved" and created and closed and created <= closed <= as_of:
        return closed
    return None


def _day(value: date) -> str:
    return f"{value.strftime('%b')} {value.day}, {value.year}"


def deadline_summary(data: dict, as_of: date) -> str:
    closed = resolution(data, as_of)
    due = event_day(data.get("sla_due"))
    if not closed:
        return "A valid resolution date is unavailable. The deadline comparison is unknown."
    if not due or due < event_day(data["created_on"]):
        return f"Resolved {_day(closed)}. A valid deadline is unavailable."
    relation = "before" if closed < due else "on" if closed == due else "after"
    return f"Resolved {_day(closed)}, {relation} the recorded {_day(due)} deadline."


@dataclass(frozen=True)
class TicketRequest:
    events: tuple[str, ...]
    category: str | None
    priority: str | None
    status: Literal["open", "resolved", "due", "overdue"] | None
    offset: int


def parse(query: ClientQuery) -> TicketRequest:
    text = _normalize(query.request or "")
    events = tuple(ticket_metric_names(text))
    categories = [key for key, pattern in CATEGORIES.items() if re.search(pattern, text)]
    priorities = [p for p in PRIORITIES if re.search(rf"\b{p} priority\b", text)]
    if (
        len(categories) > 1
        or len(priorities) > 1
        or re.search(
            r"\b(?:department\w*|assigned (?:to|by)|reopened|pending|urgent|refund\w*|escalated|unassigned|except|excluding|not|non)\b",
            text,
        )
        or ("priority" in text and not priorities)
        or ("category" in text and not categories)
    ):
        raise ValueError("That ticket filter is unavailable. Specify one supported category and priority.")
    overdue = bool(re.search(r"\b(?:overdue(?! (?:project )?tasks?)|past due)\b", text))
    due = bool(re.search(r"\bdue (?:today|on the snapshot date)\b", text))
    if due and overdue:
        raise ValueError("Ask for due today or overdue tickets separately.")
    if (overdue or due) and (
        events or re.search(r"\b(?:yesterday|tomorrow|week|month|days?|resolved)\b", text)
    ):
        raise ValueError("Deadline lists only cover unresolved tickets on the snapshot date.")
    status = None
    if overdue or due:
        status = "overdue" if overdue else "due"
    elif re.search(r"\b(?:open|unresolved|still active)\b", text) and "did we open" not in text:
        status = "open"
    elif not events and re.search(r"\b(?:closed|resolved)\b", text):
        status = "resolved"
    if (
        not events
        and not (due or overdue)
        and re.search(r"\b(?:today|yesterday|tomorrow|months?|weeks?|days?|years?|\d{4})\b", text)
    ):
        raise ValueError("That ticket period or combination of events is unsupported.")
    offset = query.offset
    page = re.search(r"\bpage (\d+)\b", text)
    if page:
        offset = (int(page[1]) - 1) * query.limit
        if offset < 0 or offset > 100000 or (query.offset and offset != query.offset):
            raise ValueError("Specify one valid ticket page number.")
    return TicketRequest(
        events, categories[0] if categories else None, priorities[0] if priorities else None, status, offset
    )


def cohort(tickets: list[dict], request: TicketRequest, as_of: date) -> list[dict]:
    if not tickets:
        raise ValueError("No ticket observations are available for this selection. Counts are unknown.")
    data = [t["data"] for t in tickets]
    if request.category and any(d.get("category") not in CATEGORIES for d in data):
        raise ValueError(
            f"{request.category.replace('_', ' ').title()} category unavailable. Classification is incomplete for this selection."
        )
    if request.priority and any(d.get("priority") not in PRIORITIES for d in data):
        raise ValueError("Ticket priorities are incomplete for this selection.")
    filtered = [
        t
        for t in tickets
        if (not request.category or t["data"]["category"] == request.category)
        and (not request.priority or t["data"]["priority"] == request.priority)
    ]
    if request.status:
        if any(t["data"].get("status") not in STATUSES for t in filtered):
            raise ValueError("Ticket statuses are incomplete for this selection.")
        status = "resolved" if request.status == "resolved" else "open"
        filtered = [t for t in filtered if t["data"]["status"] == status]
        if request.status in ("due", "overdue"):
            if any(not event_day(t["data"].get("sla_due")) for t in filtered):
                raise ValueError("A deadline is missing or invalid. The complete due count is unknown.")
            filtered = [
                t
                for t in filtered
                if (
                    event_day(t["data"]["sla_due"]) == as_of
                    if request.status == "due"
                    else event_day(t["data"]["sla_due"]) < as_of
                )
            ]
    return filtered


def matches(rows: list[dict], key: str, as_of: date) -> tuple[str, list[dict]]:
    event, _, window = key.partition("_")
    start, end = ticket_windows(as_of)["opened_" + window]
    if start > end:
        raise ValueError("There are no completed days in this week yet.")
    selected = []
    for ticket in rows:
        data = ticket["data"]
        if event == "opened":
            day = event_day(data.get("created_on"))
        else:
            if data.get("status") == "open" and not data.get("resolved_on"):
                continue
            day = resolution(data, as_of)
        if not day:
            raise ValueError(f"The {event} event dates are incomplete or inconsistent.")
        if start <= day <= end:
            selected.append(ticket)
    return f"tickets {event} from {start} through {end}", selected


def ticket_report(query: ClientQuery, tickets: list[dict], as_of: date) -> dict:
    """IDs, event counts and rows are all derived from the same authorized observations."""
    sources = {"client": Source(record_ids=[query.client_id], description="Authorized synthetic client")}
    metrics, selected, summary, warnings = {}, {}, [], []
    result = dict(
        status="insufficient_data",
        rows=[],
        sources=sources,
        metrics=metrics,
        summary_sources=["client"],
        alerts=[],
        recommendations=[],
        limitations=[
            "Recorded dates are day precision. Counts do not establish backlog changes, reopenings or transfers."
        ],
    )

    def cite(key, rows, description):
        sources[key] = Source(
            record_ids=sorted(t["id"] for t in rows) or [query.client_id], description=description
        )
        return [key]

    try:
        req = parse(query)
        filtered = cohort(tickets, req, as_of)
    except ValueError as exc:
        return dict(result, summary=str(exc))
    for event in req.events:
        try:
            unit, matching = matches(filtered, event, as_of)
        except ValueError as exc:
            warnings.append(str(exc))
            metrics[event] = Metric(
                value=None, unit="ticket events with incomplete dates", sources=["client"]
            )
            continue
        selected.update({t["id"]: t for t in matching})
        metrics[event] = Metric(value=len(matching), unit=unit, sources=cite(event, matching, unit))
        summary.append(f"{len(matching)} {unit}.")
    if not req.events:
        selected = {t["id"]: t for t in filtered}
        key, label = {
            "open": ("open_tickets", "open tickets"),
            "resolved": ("resolved_tickets", "resolved tickets"),
            "due": ("due_on_snapshot_date", "unresolved tickets due today"),
            "overdue": ("overdue_tickets", "overdue tickets"),
            None: ("matching_tickets", "matching tickets"),
        }[req.status]
        metrics[key] = Metric(value=len(filtered), unit=label, sources=["tickets"])
        summary.append(f"{len(filtered)} {label} as of {as_of}.")
    ordered = sorted(selected.values(), key=lambda t: (t["data"].get("sla_due") or "9999", t["id"]))
    page = ordered[req.offset : req.offset + query.limit]
    if summary:
        result["summary_sources"] = cite("tickets", ordered, "All matching ticket IDs before paging")
        metrics["returned_tickets"] = Metric(
            value=len(page), unit="distinct tickets on this page", sources=["tickets"]
        )
        if page:
            last = req.offset + len(page)
            summary.append(
                f"Showing {req.offset + 1}–{last} of {len(ordered)}: "
                + ", ".join(t["id"] for t in page)
                + "."
            )
            if last < len(ordered):
                summary.append(
                    f"{len(ordered) - last} more. Request the same filters with page {last // query.limit + 1}."
                )
        elif ordered:
            summary.append(f"No rows at offset {req.offset}. There are {len(ordered)} matching tickets.")
        for t in page:
            d = t["data"]
            result["rows"].append(
                EvidenceRow(
                    kind="ticket",
                    fields={
                        "id": t["id"],
                        "subject": d.get("subject"),
                        "recorded_priority": d.get("priority"),
                        "category": d.get("category"),
                        "created_on": d["created_on"],
                        "resolved_on": d.get("resolved_on"),
                        "status": d.get("status"),
                        "sla_due": d.get("sla_due"),
                    },
                    sources=cite("ticket:" + t["id"], [t], "Scoped ticket event evidence"),
                )
            )
    scope = " · ".join(
        s.replace("_", " ") for s in [req.category, req.priority, req.status if req.events else None] if s
    )
    if scope:
        summary.insert(0, f"Filtered by {scope}.")
    if warnings and selected:
        summary.insert(0, "Partial result.")
    return dict(
        result, status="insufficient_data" if warnings else "success", summary=" ".join(summary + warnings)
    )
