"""Present scoped weekly evidence without retaining the prior report or its text."""

from datetime import timedelta
from decimal import Decimal

from app.specialists.contracts import SpecialistResult
from app.specialists.interpretation import Topic
from app.specialists.supervisor_contracts import Claim


def report_claim(result: SpecialistResult, project: str, topic: Topic | None) -> Claim:
    metrics = result.metrics
    sources = ["client"]
    if "projects:project" in result.sources:
        sources.append("projects:project")

    def value(key: str):
        metric = metrics.get(key)
        if metric:
            sources.extend(metric.sources)
            if metric.value is not None:
                return metric.value
        return "unknown"

    if topic == Topic.REPORT_TICKETS:
        if value("ticket_count") == 0:
            text = "No ticket observations are available, so the backlog is unknown."
        else:
            start = result.as_of - timedelta(days=7)
            end = result.as_of - timedelta(days=1)
            text = (
                f"{value('open_tickets')} open tickets, {value('overdue_tickets')} overdue, "
                f"{value('due_on_snapshot_date')} due on {result.as_of} and "
                f"{value('missing_sla_dates')} without a due date. "
                f"{value('opened_last_7_days')} tickets opened from {start} through {end}."
            )
            if "overdue" in result.sources:
                ids = result.sources["overdue"].record_ids
                text += " Overdue tickets include " + ", ".join(ids[:5]) + "."
                if len(ids) > 5:
                    text += " The full list is in the cited overdue records."
    elif topic == Topic.REPORT_STATUS:
        rag = value("project_rag")
        risk = value("project_highest_open_risk_score")
        available = value("project_next_7_day_assigned_capacity")
        required = value("project_required_weekly_hours")
        text = (
            f"The recorded project rating is {rag}. The highest open risk score is {risk}. "
            f"Leave-adjusted assigned hours over the next seven days are {available} "
            f"against a weekly requirement of {required}."
        )
        if (
            isinstance(available, (float, int))
            and isinstance(required, (float, int))
            and available < required
        ):
            gap = Decimal(str(required)) - Decimal(str(available))
            text += f" The capacity shortfall is {gap} hours."
        if rag == "unknown":
            text += " Evidence is incomplete, so no rating can be inferred."
        else:
            text += f" Rating {metrics['project_rag'].unit}. This does not establish the cause of any delay."
    elif topic == Topic.REPORT_VELOCITY:
        text = (
            f"Mean sprint velocity is {value('project_velocity')} points per recorded sprint. "
            "The report does not measure weekly throughput."
        )
    else:
        draft = next(
            (r for r in result.rows if r.kind == "draft" and r.fields.get("delivery_status") == "not_sent"),
            None,
        )
        if draft and value("ticket_count") != 0:
            text = str(draft.fields["body"])
            sources.extend(draft.sources)
        else:
            text = "The weekly draft lacks supporting evidence. No update was sent."

    return Claim(
        id="clients.weekly_report",
        kind="summary",
        text=f"Weekly report for {project}. {text}",
        sources=list(dict.fromkeys(f"clients/{key}" for key in sources)),
    )
