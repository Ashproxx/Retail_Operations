"""Source-backed project answers shared by portfolio and single-project views."""

from decimal import Decimal

from app.specialists.contracts import EvidenceRow, SpecialistResult
from app.specialists.interpretation import Topic
from app.specialists.supervisor_contracts import Claim


def project_row(result: SpecialistResult, *, portfolio: bool) -> EvidenceRow:
    """Use the Project specialist's calculations and source keys in both scopes."""
    project = next(row for row in result.rows if row.kind == "project")
    pid = project.fields["id"]
    fields = {
        "project_id": pid,
        "name": project.fields["name"],
        "rating_rule": result.metrics["rag"].unit,
        "blocked_task_ids": [row.fields["id"] for row in result.rows if row.kind == "blocker"],
    }
    used = set(project.sources)
    for key in (
        "rag",
        "highest_open_risk_score",
        "task_count",
        "blocked_count",
        "overdue_open_tasks",
        "oldest_overdue_due_date",
        "velocity",
        "next_7_day_assigned_capacity",
        "required_weekly_hours",
        "method_suggestion",
    ):
        metric = result.metrics[key]
        fields[key] = metric.value
        used.update(metric.sources)
    prefix = f"{pid}/" if portfolio else ""
    return EvidenceRow(
        kind="portfolio_project", fields=fields, sources=[prefix + key for key in sorted(used)]
    )


def capacity_details(available, required) -> str:
    text = (
        f"Leave-adjusted assigned hours over the next seven days are {available} "
        f"against a weekly requirement of {required}."
    )
    if not isinstance(available, (float, int)) or not isinstance(required, (float, int)):
        return text + " The capacity gap is unknown."
    gap = Decimal(str(required)) - Decimal(str(available))
    if gap > 0:
        return text + f" The capacity shortfall is {gap} hours."
    return text + " Assigned hours cover the weekly requirement."


def status_details(rag, risk, available, required, rule: str) -> str:
    text = (
        f"The recorded project rating is {rag}. The highest open risk score is {risk}. "
        + capacity_details(available, required)
    )
    if rag == "unknown":
        return text + " Evidence is incomplete, so no rating can be inferred."
    return text + f" Rating {rule}. This does not establish the cause of any delay."


def project_details(result: SpecialistResult, topic: Topic | None) -> list[Claim]:
    if topic not in {Topic.PROJECT_STATUS, Topic.PROJECT_CAPACITY, Topic.PROJECT_BLOCKERS}:
        return []
    rows = [r for r in result.rows if r.kind == "portfolio_project"]
    if "rag" in result.metrics:
        rows = [project_row(result, portfolio=False)]
    claims = []
    if topic == Topic.PROJECT_STATUS and len(rows) > 1:
        if all(type(r.fields.get("overdue_open_tasks")) is int for r in rows):
            rows = sorted(rows, key=lambda r: (-r.fields["overdue_open_tasks"], r.fields["project_id"]))
            most = rows[0].fields["overdue_open_tasks"]
            leaders = [r for r in rows if r.fields["overdue_open_tasks"] == most]
            names = ", ".join(r.fields["project_id"] for r in leaders)
            claims.append(
                Claim(
                    id="projects.overdue_rank",
                    kind="summary",
                    text=f"Highest overdue task count is {most} for {names}.",
                    sources=sorted({f"projects/{s}" for row in rows for s in row.sources}),
                )
            )
        else:
            claims.append(
                Claim(
                    id="projects.overdue_rank",
                    kind="summary",
                    text="An overdue task ranking is unavailable until all project scopes are reconciled.",
                    sources=sorted({f"projects/{s}" for row in rows for s in row.sources}),
                )
            )
    for row in rows:
        fields = row.fields
        pid = fields["project_id"]
        label = f"{fields['name']} ({pid})" if fields.get("name") else pid
        available, required, risk, rag = (
            fields[k] if fields.get(k) is not None else "unknown"
            for k in (
                "next_7_day_assigned_capacity",
                "required_weekly_hours",
                "highest_open_risk_score",
                "rag",
            )
        )
        if topic == Topic.PROJECT_STATUS:
            text = status_details(rag, risk, available, required, fields["rating_rule"])
        elif topic == Topic.PROJECT_CAPACITY:
            text = capacity_details(available, required)
        elif not fields["task_count"]:
            text = "No task records are available. The number of blocked tasks is unknown."
        else:
            text = f"{fields['blocked_count']} of {fields['task_count']} recorded tasks are blocked."
            ids = fields["blocked_task_ids"]
            if ids:
                text += " Blocked tasks include " + ", ".join(ids[:5]) + "."
                if len(ids) > 5:
                    text += " All IDs appear in the project records."
        claims.append(
            Claim(
                id=f"projects.detail.{pid}",
                kind="summary",
                text=f"{label} — {text}",
                sources=[f"projects/{key}" for key in row.sources],
            )
        )
    return claims
