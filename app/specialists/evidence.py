"""Bind structured and visible report fields to the authorized results for this turn."""

import re

from app.specialists.contracts import SpecialistResult, Strict
from app.specialists.drafts import verified_draft
from app.specialists.interpretation import Topic
from app.specialists.merge import (
    capacity_gap,
    client_record,
    project_velocities,
    requested_metrics,
    ticket_status,
    workforce_details,
)
from app.specialists.notices import CLARIFICATIONS, VERIFICATION_FAILURE, Refusal
from app.specialists.project_answers import project_details
from app.specialists.supervisor_contracts import Answer, Claim, ReportView, Step, quotation_claim
from app.specialists.weekly_report import report_claim


def report_view(topic: Topic | None, mode: str, message: str) -> ReportView:
    return ReportView(
        topic=topic,
        weekly=mode == "weekly_report",
        skills=bool(re.search(r"\bskills?\b", message, re.I)),
        allocations=bool(re.search(r"\ballocation history\b", message, re.I)),
        velocities=topic == Topic.PROJECT_VELOCITY
        or bool(re.search(r"\b(?:velocit(?:y|ies)|points\s+per\s+sprint)\b", message, re.I)),
        extra_metrics=sorted(requested_metrics(message)),
    )


def details(results: dict[str, SpecialistResult], selected: dict[str, str], view: ReportView) -> list[Claim]:
    claims = []
    if (
        view.topic == Topic.SUPPLIER_LEAD
        and "inventory" in results
        and "quoted_lead_days" in results["inventory"].metrics
    ):
        metrics = results["inventory"].metrics
        lead = metrics.get("lead_time_used") or metrics["quoted_lead_days"]
        label = (
            "Recent average supplier delivery time"
            if "supplier" in lead.sources
            else "Quoted supplier delivery time"
        )
        claims.append(
            Claim(
                id="inventory.lead_explanation",
                kind="summary",
                text=f"{label} for {selected['sku_id']} is {lead.value} days.",
                sources=["inventory/" + key for key in lead.sources],
            )
        )
    if (
        view.topic == Topic.PROJECT_LEAD
        and "projects" in results
        and "mean_lead_days" in results["projects"].metrics
    ):
        lead = results["projects"].metrics["mean_lead_days"]
        detail = (
            f"Completed tasks took {lead.value} days on average from opening to closure."
            if lead.value is not None
            else "There is insufficient task history to calculate lead time."
        )
        claims.append(
            Claim(
                id="projects.lead_explanation",
                kind="summary",
                text=detail + " The project completion date cannot be inferred from this measure.",
                sources=["projects/" + key for key in lead.sources],
            )
        )
    if "employees" in results:
        claims.extend(
            workforce_details(results["employees"], skills=view.skills, allocations=view.allocations)
        )
    if "projects" in results:
        if view.velocities:
            claims.extend(project_velocities(results["projects"]))
        claims.extend(project_details(results["projects"], view.topic))
    if "clients" in results and view.weekly:
        if not selected.get("project_id"):
            raise ValueError("Weekly evidence requires a project.")
        claims.append(report_claim(results["clients"], selected["project_id"], view.topic))
    return claims


def render(
    results: dict[str, SpecialistResult],
    selected: dict[str, str],
    claims: list[Claim],
    steps: list[Step],
    view: ReportView,
) -> str:
    portfolio = not any(k in selected for k in ("project_id", "sku_id", "ticket_id"))
    lines = [
        "SYNTHETIC snapshot evidence for the "
        + ("authorized client portfolio" if portfolio else "selected records")
        + "; not today's live data. Denied or missing scopes are not included in totals."
    ]
    for name, result in results.items():
        lines.append(f"{name}: as of {result.as_of.isoformat()}.")
    headline_metrics = {
        "inventory.on_hand",
        "inventory.previous_day_date",
        "inventory.previous_day_sold_units",
        "inventory.previous_day_revenue_cents",
        "inventory.reorder_point",
        "inventory.forecast_14_days",
        "inventory.promotion_forecast_14_days",
        "inventory.supplier_p90_lead_days",
        "projects.mean_cycle_days",
        "projects.overdue_open_tasks",
        "projects.spi",
        "projects.cpi",
        "inventory.lead_time_used",
        "employees.roster_count",
        "employees.next_7_day_assigned_capacity",
        "employees.approved_leave_workdays_next_7",
        "projects.rag",
        "projects.velocity",
        "inventory.catalog_skus",
        "inventory.included_locations",
        "inventory.missing_stock_cells",
        "projects.project_count",
        "projects.portfolio_rag",
        "projects.projects_unknown",
        "projects.required_weekly_hours",
        "clients.open_tickets",
        "clients.overdue_tickets",
        "clients.project_rag",
    }
    headline_metrics.update(view.extra_metrics)
    if view.topic == Topic.PROJECT_LEAD:
        headline_metrics.add("projects.mean_lead_days")
    for claim in claims:
        if view.weekly and claim.id.startswith("clients.") and claim.id != "clients.weekly_report":
            continue
        if (
            claim.kind != "metric"
            or claim.id in headline_metrics
            or claim.id.startswith("projects.velocity.")
        ):
            lines.append(claim.text + " [" + ", ".join(claim.sources) + "]")
    for step in steps:
        if step.status not in {"success", "insufficient_data"}:
            lines.append(f"{step.agent}: {step.status}; no answer was inferred.")
    return "\n".join(lines)


def same_evidence(actual, expected) -> bool:
    """Python equality treats True, 1 and 1.0 as interchangeable, even inside models."""
    if type(actual) is not type(expected):
        return False
    if isinstance(actual, Strict):
        return same_evidence(vars(actual), vars(expected))
    if isinstance(actual, dict):
        return actual.keys() == expected.keys() and all(
            same_evidence(value, expected[key]) for key, value in actual.items()
        )
    if isinstance(actual, list):
        return len(actual) == len(expected) and all(
            same_evidence(a, e) for a, e in zip(actual, expected, strict=True)
        )
    return actual == expected


def _valid_notice(answer: Answer) -> bool:
    """A route may stop before dispatch, or every dispatched tool may have failed."""
    if answer.steps:
        if [step.agent for step in answer.steps] != answer.plan or len(set(answer.plan)) != len(answer.plan):
            return False
        failures = {"denied", "timeout", "busy", "unavailable", "invalid"}
        if any(step.cached or step.status not in failures for step in answer.steps):
            return False
    if answer.status == "unavailable" and answer.answer == VERIFICATION_FAILURE:
        return True
    if not answer.steps:
        if answer.status == "clarification":
            return answer.answer in CLARIFICATIONS
        return answer.status == "denied" and answer.answer in tuple(Refusal)
    status = "denied" if all(step.status == "denied" for step in answer.steps) else "unavailable"
    return answer.status == status and answer.answer == render(
        {}, answer.selection, [], answer.steps, answer.view
    )


def verify(answer: Answer) -> None:
    """Check a candidate against the specialist outputs, never against its own prose."""
    if not answer.results:
        if answer.claims or answer.sources or not _valid_notice(answer):
            raise ValueError("Unverified response without specialist evidence.")
        return
    pending = {c.id: c for c in answer.claims}
    if len(pending) != len(answer.claims):
        raise ValueError("Duplicate report field.")

    def require(expected: Claim) -> None:
        candidate = pending.pop(expected.id, None)
        if not same_evidence(candidate, expected):
            if expected.kind == "quotation":
                raise ValueError("Quotations and citations must match the original specialist rows.")
            raise ValueError("Unsupported or missing report field.")

    for agent, result in answer.results.items():

        def refs(keys: list[str], prefix: str = agent) -> list[str]:
            return [f"{prefix}/{key}" for key in keys]

        require(
            Claim(
                id=f"{agent}.summary",
                kind="summary",
                text=result.summary,
                sources=refs(result.summary_sources),
            )
        )
        for key, metric in result.metrics.items():
            display = "insufficient data" if metric.value is None else str(metric.value)
            require(
                Claim(
                    id=f"{agent}.{key}",
                    kind="metric",
                    value=metric.value,
                    unit=metric.unit,
                    text=f"{key}: {display} ({metric.unit}).",
                    sources=refs(metric.sources),
                )
            )
        for kind, findings in (("alert", result.alerts), ("recommendation", result.recommendations)):
            for i, finding in enumerate(findings):
                require(
                    Claim(
                        id=f"{agent}.{kind}.{i}",
                        kind=kind,
                        text=finding.message,
                        sources=refs(finding.sources),
                    )
                )
        for i, row in enumerate(result.rows):
            if row.kind == "quotation":
                require(quotation_claim(agent, i, row))
            if agent != "clients":
                continue
            if row.kind == "ticket" and answer.selection.get("ticket_id") == row.fields["id"]:
                require(ticket_status(row))
            if text := client_record(row.kind, row.fields):
                require(
                    Claim(id=f"clients.{row.kind}.{i}", kind="summary", text=text, sources=refs(row.sources))
                )
        # Supervisor requests always use neutral tone. Never accept a supplied body as evidence.
        if agent == "clients" and not verified_draft(result, answer.selection.get("project_id"), "neutral"):
            raise ValueError("Draft does not match the authorized report.")

    for claim in capacity_gap(answer.results, answer.selection):
        require(claim)
    for claim in details(answer.results, answer.selection, answer.view):
        require(claim)
    if pending:
        raise ValueError("Unknown report field.")
    if answer.answer != render(answer.results, answer.selection, answer.claims, answer.steps, answer.view):
        raise ValueError("Unverified text outside cited claims.")
