"""Source-preserving structured merge; no free-form model-generated numeric claims."""

import re

from app.specialists.contracts import Source, SpecialistResult
from app.specialists.supervisor_contracts import Claim, quotation_claim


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


def client_record(kind, fields):
    if kind == "meeting_summary":
        return f"Meeting on {fields['effective_on']} · {fields['project_id']}: {fields['text']}"
    if kind == "meeting_action":
        status = (
            "completed"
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
            if name == "clients" and (detail := client_record(row.kind, row.fields)):
                claims.append(
                    Claim(
                        id=f"clients.{row.kind}.{i}", kind="summary", text=detail, sources=refs(row.sources)
                    )
                )
            if row.kind == "quotation":
                claims.append(quotation_claim(name, i, row))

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
            and capacity.value < required.value
        ):
            claims.append(
                Claim(
                    id="cross.capacity_gap",
                    kind="cross_agent",
                    text=f"For {selected['project_id']}, Employee and Project evidence agree on {capacity.value} leave-adjusted assigned hours against {required.value} planned hours. Review coverage; this does not prove why delivery is delayed.",
                    sources=[
                        *[f"employees/{k}" for k in capacity.sources],
                        *[f"projects/{k}" for k in required.sources],
                        *[f"projects/{k}" for k in checked.sources],
                    ],
                )
            )
    return claims, sources


def requested_metrics(message: str) -> set[str]:
    """Include the requested measures in the visible answer as well as its structured claims."""
    measures = {
        "inventory": {
            "abc|xyz|classification": ("abc_class", "xyz_class"),
            "safety stock|reorder": ("safety_stock", "reorder_gap_units"),
            "stockouts?|shortfalls?|run out|projections?": (
                "stockout_days_28",
                "unmet_units_28",
                "baseline_shortfall_14_days",
                "promotion_shortfall_14_days",
            ),
            "cover": ("days_cover",),
            "suppliers?": ("supplier_on_time", "supplier_defect_rate", "supplier_on_time_defect_free"),
            "history|historical|compare|comparison": tuple(
                f"{unit}_change_{days}d" for days in (7, 28, 56) for unit in ("quantity", "revenue_cents")
            ),
        },
        "employees": {
            "attendance": ("recorded_attendance_hours",),
            "holidays?|capacity|availability": ("holiday_workdays_next_7", "next_7_day_capacity"),
            "allocation|staffing": (
                "scoped_weekly_allocation",
                "unallocated_scoped_hours",
                "allocation_history_weeks",
            ),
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
    return {
        f"{agent}.{key}"
        for agent, topics in measures.items()
        for pattern, keys in topics.items()
        if re.search(rf"\b(?:{pattern})\b", message, re.I)
        for key in keys
    }


def workforce_details(result: SpecialistResult, message: str) -> list[Claim]:
    claims = []
    if re.search(r"\bskills?\b", message, re.I):
        skills = [f"{r.fields['skill']} ({r.fields['people']})" for r in result.rows if r.kind == "skill"]
        if skills:
            claims.append(
                Claim(
                    id="employees.skills",
                    kind="summary",
                    text="People by recorded skill: " + ", ".join(skills) + ".",
                    sources=["employees/staff"],
                )
            )
    if re.search(r"\ballocation history\b", message, re.I):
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
