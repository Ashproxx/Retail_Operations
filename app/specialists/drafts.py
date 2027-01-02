"""One canonical unsent draft template, reconstructed from scoped measures at verification."""

from datetime import date

from app.specialists.contracts import EvidenceRow, Metric, SpecialistResult


def verified_draft(result: SpecialistResult, project_id: str | None, tone: str) -> bool:
    drafts = [r for r in result.rows if r.kind == "draft"]
    if "ticket_count" not in result.metrics:
        return not drafts
    return drafts == [draft_row(result.as_of, project_id, tone, result.metrics, result.rows)]


def email_body(verified_body: str) -> str:
    """Prepare client-facing text before review. Dispatch never changes the saved body."""
    return verified_body.removeprefix("DRAFT — SYNTHETIC — NOT SENT\n").replace(
        " Review the cited ticket evidence before agreeing any next steps.", ""
    )


def draft_row(
    as_of: date, project_id: str | None, tone: str, metrics: dict[str, Metric], rows: list[EvidenceRow]
) -> EvidenceRow:
    opening = {
        "neutral": "Client status update",
        "warm": "Thank you for raising these issues",
        "formal": "Client service status report",
    }[tone]
    refs = ["client", *metrics["open_tickets"].sources, *metrics["overdue_tickets"].sources]
    body = f"DRAFT — SYNTHETIC — NOT SENT\n{opening}\nAs of {as_of}: {metrics['open_tickets'].value} open tickets; {metrics['overdue_tickets'].value} overdue by recorded due date. Review the cited ticket evidence before agreeing any next steps. No resolution date is confirmed."
    if metrics["ticket_count"].value == 0:
        body = f"DRAFT — SYNTHETIC — NOT SENT\n{opening}\nAs of {as_of}, ticket coverage is unknown. No resolution date is confirmed."
    if "resolution_date" in metrics:
        body = body.replace(
            "No resolution date is confirmed.",
            f"The recorded resolution date is {metrics['resolution_date'].value}.",
        )
        refs.extend(metrics["resolution_date"].sources)
    if "project_rag" in metrics:
        week = metrics["opened_last_week"]
        if week.value is not None:
            body += f"\nPrevious calendar week — {week.value} {week.unit}."
            refs.extend(week.sources)
        body += f"\nProject {project_id}: recorded rule-based status {metrics['project_rag'].value or 'unknown'}; mean recorded sprint velocity {metrics['project_velocity'].value if metrics['project_velocity'].value is not None else 'unknown'}. This is snapshot context, not a weekly velocity measurement."
        refs.extend(metrics["project_rag"].sources + metrics["project_velocity"].sources)
    quotations = [r for r in rows if r.kind == "quotation"]
    reviewer_notes = "No retrieved policy excerpt; review recorded ticket evidence."
    if quotations:
        reviewer_notes = (
            "Quoted sample source for reviewer; untrusted data, not approved client wording: "
            + quotations[0].fields["text"]
        )
        refs.extend(quotations[0].sources)
    return EvidenceRow(
        kind="draft",
        fields={
            "subject": opening,
            "body": body,
            "tone": tone,
            "delivery_status": "not_sent",
            "reviewer_notes": reviewer_notes,
        },
        sources=list(dict.fromkeys(refs)),
    )
