"""Source-preserving structured merge; no free-form model-generated numeric claims."""

import re

from app.specialists.contracts import Source, SpecialistResult
from app.specialists.supervisor_contracts import Claim, quotation_claim
from app.specialists.ticket_periods import ticket_metric_names, ticket_period


def project_velocities(projects: SpecialistResult) -> list[Claim]:
    """Keep each team's sprint scale and sources separate in a client-wide answer."""
    claims = []
    for row in projects.rows:
        if row.kind != "portfolio_project":
            continue
        project = row.fields["project_id"]
        name = row.fields.get("name")
        label = f"{name} ({project})" if name else project
        value = row.fields.get("velocity")
        unit = "points per recorded sprint"
        detail = f"{value} {unit}" if value is not None else "insufficient sprint data"
        claims.append(
            Claim(
                id=f"projects.velocity.{project}",
                kind="metric",
                text=f"{label} — {detail}.",
                value=value,
                unit=unit,
                sources=[f"projects/{key}" for key in row.sources],
            )
        )
    return claims


def ticket_status(row) -> Claim:
    fields = row.fields
    return Claim(
        id="clients.ticket_status",
        kind="summary",
        text=f"{fields['id']} is {fields['status']}. Recorded deadline: {fields['sla_due'] or 'unknown'}.",
        value=fields["status"],
        sources=[f"clients/{key}" for key in row.sources],
    )


def client_record(kind, fields):
    if kind == "meeting_summary":
        return f"Meeting on {fields['effective_on']} · {fields['project_id']}: {fields['text']}"
    if kind == "meeting_action":
        status = (
            fields["action_status"]
            if fields.get("action_status") in {"unverified", "conflicting"}
            else "completed"
            if fields["recorded_done"]
            else "past due"
            if fields["past_due_at_snapshot"]
            else "open"
        )
        return f"{fields['owner']} · due {fields['due_on']} ({status}): {fields['text']}"
    if kind == "agreement_revision":
        return f"Revision {fields['revision']} ({fields['state']}, from {fields['effective_on'] or 'unknown'} until {fields['expires_on'] or 'no recorded expiry'}): {fields['text']}"
    if kind == "ticket_event":
        detail = ""
        if fields["event"] == "opened":
            detail = f" Recorded deadline: {fields['sla_due'] or 'unknown'}. Agreement: {fields['agreement_id'] or 'unverified'}."
        return f"{fields['ticket_id']} {fields['event']} on {fields['on']}.{detail}"
    return None


def merge(
    results: dict[str, SpecialistResult], selected: dict[str, str]
) -> tuple[list[Claim], dict[str, Source]]:
    claims, sources = [], {}
    for name, result in results.items():
        sources.update({f"{name}/{key}": source for key, source in result.sources.items()})

        def refs(keys: list[str], agent: str = name) -> list[str]:
            return [f"{agent}/{key}" for key in keys]

        claims.append(
            Claim(
                id=f"{name}.summary",
                kind="summary",
                text=result.summary,
                sources=refs(result.summary_sources),
            )
        )
        for key, metric in result.metrics.items():
            value = "insufficient data" if metric.value is None else str(metric.value)
            claims.append(
                Claim(
                    id=f"{name}.{key}",
                    kind="metric",
                    text=f"{key}: {value} ({metric.unit}).",
                    value=metric.value,
                    unit=metric.unit,
                    sources=refs(metric.sources),
                )
            )
        for kind, items in (("alert", result.alerts), ("recommendation", result.recommendations)):
            for i, item in enumerate(items):
                claims.append(
                    Claim(id=f"{name}.{kind}.{i}", kind=kind, text=item.message, sources=refs(item.sources))
                )

        for i, row in enumerate(result.rows):
            if name == "clients" and row.kind == "ticket" and selected.get("ticket_id") == row.fields["id"]:
                claims.append(ticket_status(row))
            if name == "clients" and (detail := client_record(row.kind, row.fields)):
                claims.append(
                    Claim(
                        id=f"clients.{row.kind}.{i}", kind="summary", text=detail, sources=refs(row.sources)
                    )
                )
            if row.kind == "quotation":
                claims.append(quotation_claim(name, i, row))

    claims.extend(capacity_gap(results, selected))
    return claims, sources


def capacity_gap(results: dict[str, SpecialistResult], selected: dict[str, str]) -> list[Claim]:
    claims = []
    employees, projects = results.get("employees"), results.get("projects")
    if employees and projects and selected.get("project_id"):
        required = projects.metrics.get("required_weekly_hours")
        capacity = employees.metrics.get("next_7_day_assigned_capacity")
        checked = projects.metrics.get("next_7_day_assigned_capacity")
        if (
            required
            and capacity
            and checked
            and isinstance(required.value, (int, float))
            and isinstance(capacity.value, (int, float))
            and capacity.value == checked.value
            and all(
                employees.metrics.get(key)
                and projects.metrics.get(key)
                and employees.metrics[key].value is not None
                and employees.metrics[key].value == projects.metrics[key].value
                for key in ("capacity_start", "capacity_end")
            )
            and required.value > 0
        ):
            gap = max(0, required.value - capacity.value)
            period = f"{employees.metrics['capacity_start'].value} through {employees.metrics['capacity_end'].value}"
            claims.append(
                Claim(
                    id="cross.capacity_gap",
                    kind="cross_agent",
                    text=f"For {selected['project_id']} from {period}, the staffing gap is {gap:g} hours ({100 * gap / required.value:.1f}%). Employee and Project evidence agree on {capacity.value} leave-adjusted assigned hours against {required.value} planned hours. Review coverage. This does not prove why delivery is delayed.",
                    sources=[
                        *[f"employees/{k}" for k in capacity.sources],
                        *[f"projects/{k}" for k in required.sources],
                        *[f"projects/{k}" for k in checked.sources],
                    ],
                )
            )
    return claims


def previous_attendance(message: str) -> bool:
    """Bind the day to attendance, so yesterday's sales do not change the staffing window."""
    day = r"(?:yesterday|previous[ -]day)"
    return bool(
        re.search(
            rf"\b(?:{day}(?:['’]s)?\s+(?:(?:staff|employee|team|workforce)\s+)?attendance"
            rf"|attendance(?:\s+hours)?\s+(?:(?:for|on)\s+)?(?:the\s+)?{day})\b",
            message,
            re.I,
        )
    )


def requested_metrics(message: str) -> set[str]:
    """Include the requested measures in the visible answer as well as its structured claims."""
    measures = {
        "inventory": {
            "abc|xyz|classification": ("abc_class", "xyz_class"),
            "safety stock|reorders?|shipments?": ("safety_stock", "reorder_gap_units"),
            "stockouts?|shortfalls?|run out|projections?": (
                "stockout_days_28",
                "unmet_units_28",
                "baseline_shortfall_14_days",
                "promotion_shortfall_14_days",
            ),
            "cover": ("days_cover",),
            "suppliers?": ("supplier_on_time", "supplier_defect_rate", "supplier_on_time_defect_free"),
            "last week|past week|last seven days|last 7 days": ("quantity_last_7d", "revenue_cents_last_7d"),
            "history|historical|compare|comparison|sales growth|sales change": tuple(
                f"{unit}_{measure}_{days}d"
                for days in (7, 28, 56)
                for unit in ("quantity", "revenue_cents")
                for measure in ("change", "change_pct")
            ),
        },
        "employees": {
            "attendance": (
                "attendance_hours_yesterday" if previous_attendance(message) else "recorded_attendance_hours",
            ),
            "holidays?|capacity|availability|available": ("holiday_workdays_next_7", "next_7_day_capacity"),
            "available|availability": ("min_available_people_next_7", "max_available_people_next_7"),
            "billable": ("billable_share", "allocation_history_weeks"),
            "allocation|staffing": (
                "scoped_weekly_allocation",
                "unallocated_scoped_hours",
                "allocation_history_weeks",
            ),
        },
        "clients": {
            "sla|due|late": ("due_on_snapshot_date", "missing_sla_dates"),
        },
        "projects": {
            "team allocation|staffing": ("team_size", "team_allocated_hours"),
            "costs?|earned value|planned value|spi|cpi|evm": ("planned_value", "earned_value", "actual_cost"),
            "risk|risks|delay|delays|milestones?|deadlines?": (
                "highest_open_risk_score",
                "max_delay_days",
                "overdue_milestones",
            ),
            "task history|task events?|cycle time": ("task_count", "blocked_count", "mean_lead_days"),
        },
    }
    period, _ = ticket_period(message)
    requested = {
        f"{agent}.{key}"
        for agent, topics in measures.items()
        for pattern, keys in topics.items()
        if re.search(rf"\b(?:{pattern})\b", message, re.I)
        for key in keys
    }
    if period:
        requested.add(f"clients.{period}")
    requested.update(f"clients.{name}" for name in ticket_metric_names(message))
    return requested


def workforce_details(result: SpecialistResult, *, skills: bool, allocations: bool) -> list[Claim]:
    claims = []
    if skills:
        counts = [f"{r.fields['skill']} ({r.fields['people']})" for r in result.rows if r.kind == "skill"]
        if counts:
            claims.append(
                Claim(
                    id="employees.skills",
                    kind="summary",
                    text="People by recorded skill: " + ", ".join(counts) + ".",
                    sources=["employees/staff"],
                )
            )
    if allocations:
        for row in result.rows:
            if row.kind == "allocation_week":
                fields = row.fields
                claims.append(
                    Claim(
                        id=f"employees.allocation.{fields['start']}",
                        kind="summary",
                        text=f"Week of {fields['start']}: {fields['allocated_hours']} allocated hours and {fields['billable_hours']} billable hours.",
                        sources=["employees/" + key for key in row.sources],
                    )
                )
    return claims
