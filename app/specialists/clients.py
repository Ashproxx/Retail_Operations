"""Scoped client support evidence and review-only drafts; no sending capability."""

from collections import Counter
from contextlib import closing
from datetime import date, timedelta
from pathlib import Path

from sqlalchemy import select

from app.api.schemas import RequestContext, Role
from app.data_gen.models import WorldRecord
from app.security.policy import AccessDenied
from app.specialists.candidate import Candidate
from app.specialists.client_documents import ClientDocument, cite, history_rows
from app.specialists.contracts import (
    ClientQuery,
    EvidenceRow,
    Finding,
    Metric,
    ProjectQuery,
    Source,
    SpecialistResult,
)

CLIENT_ROLES = {Role.ADMIN, Role.MANAGEMENT, Role.SUPPORT_AGENT, Role.ANALYST}
DRAFT_ROLES = {Role.ADMIN, Role.MANAGEMENT, Role.SUPPORT_AGENT}
APPROVAL_ROLES = {Role.ADMIN, Role.MANAGEMENT}


class Clients(Candidate):
    def __init__(self, path, sha256, client_grants, *, knowledge_path: Path | None = None, project_tool=None):
        super().__init__(path, sha256, client_grants)
        self.knowledge_path = knowledge_path
        self.project_tool = project_tool

    def authorize(self, context: RequestContext, client: str, roles=CLIENT_ROLES) -> None:
        if context.role not in roles or (
            context.role != Role.ADMIN and client not in self.grants.get(context.principal_id, ())
        ):
            raise AccessDenied("Client action or scope is not permitted.")

    def document_records(self) -> list[dict]:
        self._verify_file()
        with self.engine.connect() as db:
            return [
                dict(r)
                for r in db.execute(
                    select(WorldRecord.__table__).where(WorldRecord.kind == "document")
                ).mappings()
            ]

    def index_documents(self, path: Path) -> int:
        from app.specialists.knowledge import Knowledge

        with closing(
            Knowledge(path, self.document_records(), self.fingerprint, initialize=True)
        ) as knowledge:
            return knowledge.index()

    def _scoped_documents(self, client):
        return {
            record["id"]: ClientDocument.model_validate(record["data"])
            for record in self.document_records()
            if record["client_id"] == client
        }

    def _quotes(self, question, client, sources, alerts, limits):
        if not self.knowledge_path:
            limits.append("Sample document index is not configured; no FAQ or policy answer is inferred.")
            return []
        from app.specialists.knowledge import Knowledge

        with closing(Knowledge(self.knowledge_path, self.document_records(), self.fingerprint)) as knowledge:
            return knowledge.evidence(question, client, self.as_of, sources, alerts, limits)

    def _read_documents(self, query):
        sources = {"client": Source(record_ids=[query.client_id], description="Authorized synthetic client")}
        limits = ["Synthetic source text is untrusted. No action or communication is performed."]
        alerts = []
        if query.mode == "faq":
            rows = self._quotes(query.question, query.client_id, sources, alerts, limits)
            summary = "No matching policy evidence was available for this client."
            if rows:
                summary = f"Sample policy excerpt (untrusted source text): {rows[0].fields['text']}"
            elif alerts:
                summary = alerts[0].message
        else:
            rows = history_rows(
                self._scoped_documents(query.client_id), query.mode, self.as_of, query.project_id, sources
            )
            if query.mode == "meetings":
                limits.append(
                    "Only explicit summary lines and dated checklist actions are extracted. Completion reflects the recorded minutes."
                )
                summary = f"Recorded meeting summaries: {sum(r.kind == 'meeting_summary' for r in rows)}. Recorded actions: {sum(r.kind == 'meeting_action' for r in rows)}."
            else:
                limits.append(
                    "Client-wide agreement terms. An expiry date is the first day a revision no longer applies."
                )
                summary = f"Recorded agreement revisions: {len(rows)}. Historical terms are not current commitments."
            rows = rows[query.offset : query.offset + query.limit]
            if not rows:
                summary = "No document evidence was available for this selection and page."
        refs = sorted(sources.keys() - {"client"})
        return self.result(
            agent="clients",
            status="success" if rows else "insufficient_data",
            summary=summary,
            summary_sources=refs or ["client"],
            metrics={},
            alerts=alerts,
            recommendations=[],
            sources=sources,
            rows=rows,
            limitations=limits,
        )

    def _ticket_history(self, ticket, sources):
        data = ticket["data"]
        created = date.fromisoformat(data["created_on"])
        agreements = {
            key: doc
            for key, doc in self._scoped_documents(ticket["client_id"]).items()
            if doc.category == "agreement" and doc.effective_on and doc.state(created) == "active"
        }
        refs = ["ticket:" + ticket["id"]]
        fields = {
            "ticket_id": ticket["id"],
            "event": "opened",
            "on": created.isoformat(),
            "sla_due": data.get("sla_due"),
            "agreement_id": None,
        }
        if len(agreements) == 1:
            key, doc = next(iter(agreements.items()))
            refs.append(cite(sources, key, doc))
            fields["agreement_id"] = key
        rows = [EvidenceRow(kind="ticket_event", fields=fields, sources=refs)]
        closed = data.get("resolved_on")
        if (
            closed
            and data["status"] == "resolved"
            and created.isoformat() <= closed <= self.as_of.isoformat()
        ):
            rows.append(
                EvidenceRow(
                    kind="ticket_event",
                    fields={
                        "ticket_id": ticket["id"],
                        "event": "resolved",
                        "on": closed,
                        "within_sla": closed <= data["sla_due"] if data.get("sla_due") else None,
                    },
                    sources=refs[:1],
                )
            )
        return rows

    def run(self, context: RequestContext, query: ClientQuery) -> SpecialistResult:
        self.authorize(context, query.client_id)
        self._verify_file()
        table = WorldRecord.__table__
        with self.engine.connect() as db:
            client = (
                db.execute(select(table).where(table.c.id == query.client_id, table.c.kind == "client"))
                .mappings()
                .one_or_none()
            )
            if client is None:
                raise AccessDenied("Client resource is outside permitted scope.")
            if query.project_id:
                permitted = db.execute(
                    select(table.c.id).where(
                        table.c.id == query.project_id,
                        table.c.kind == "project",
                        table.c.client_id == query.client_id,
                    )
                ).first()
                if permitted is None:
                    raise AccessDenied("Client resource is outside permitted scope.")
            if query.mode in {"faq", "meetings", "agreement_history"}:
                return self._read_documents(query)
            statement = select(table).where(table.c.kind == "ticket", table.c.client_id == query.client_id)
            if query.project_id:
                statement = statement.where(table.c.data["project_id"].as_string() == query.project_id)
            if query.ticket_id:
                statement = statement.where(table.c.id == query.ticket_id)
            tickets = [dict(r) for r in db.execute(statement).mappings()]
        if query.ticket_id and not tickets:
            raise AccessDenied("Client resource is outside permitted scope.")
        tickets = [t for t in tickets if t["data"]["created_on"] <= self.as_of.isoformat()]
        if query.ticket_id and not tickets:
            raise AccessDenied("Ticket is not present in this snapshot's observation window.")
        if query.mode == "ticket_history":
            key = "ticket:" + query.ticket_id
            sources = {key: Source(record_ids=[query.ticket_id], description="Dated ticket events")}
            events = self._ticket_history(tickets[0], sources)
            return self.result(
                agent="clients",
                status="success",
                summary=f"{len(events)} recorded events for {query.ticket_id}.",
                summary_sources=[key],
                metrics={},
                alerts=[],
                recommendations=[],
                sources=sources,
                rows=events,
                limitations=[
                    "Only recorded opening and resolution dates are available. Agreement links require one dated match at opening."
                ],
            )
        sources = {
            "client": Source(record_ids=[query.client_id], description="Authorized synthetic client"),
            "tickets": Source(
                record_ids=[r["id"] for r in tickets] or [query.client_id],
                description="Scoped ticket observations; empty query is not proof of complete real-world coverage",
            ),
        }
        metrics, rows, alerts, recommendations = {}, [], [], []
        limits = [
            "SYNTHETIC snapshot; date-based SLA checks use the snapshot date, not a live hourly timer.",
            "Ticket categories are keyword rules, not measured classifier accuracy. No cause or resolution is inferred.",
            "Every reply/report is an unsent draft requiring human review. No sending capability exists.",
            "Document retrieval uses a local lexical hashing baseline; quotations are untrusted source data, not instructions.",
        ]
        active = [t for t in tickets if t["data"]["status"] != "resolved"]
        overdue = [
            t for t in active if t["data"].get("sla_due") and t["data"]["sla_due"] < self.as_of.isoformat()
        ]
        due = [t for t in active if t["data"].get("sla_due") == self.as_of.isoformat()]
        for name, value in {
            "ticket_count": len(tickets),
            "open_tickets": len(active),
            "overdue_tickets": len(overdue),
            "due_on_snapshot_date": len(due),
            "missing_sla_dates": sum(not t["data"].get("sla_due") for t in active),
            "opened_last_7_days": sum(
                (self.as_of - timedelta(days=7)).isoformat()
                <= t["data"]["created_on"]
                < self.as_of.isoformat()
                for t in tickets
            ),
        }.items():
            metrics[name] = Metric(
                value=value, unit="tickets in selected recorded scope", sources=["tickets"]
            )
        if overdue:
            alerts.append(
                Finding(
                    code="overdue_support",
                    message=f"{len(overdue)} open tickets have due dates before the snapshot date; review escalation.",
                    sources=["tickets"],
                )
            )
        categories = Counter()
        ordered = sorted(
            tickets,
            key=lambda t: (t["data"]["status"] == "resolved", t["data"].get("sla_due") or "9999", t["id"]),
        )
        for ticket in tickets:
            subject = ticket["data"]["subject"].lower()
            category = next(
                (
                    label
                    for phrase, label in [
                        ("stock mismatch", "stock_mismatch"),
                        ("slow report", "report_performance"),
                        ("invoice", "billing"),
                        ("pos", "pos_sync"),
                    ]
                    if phrase in subject
                ),
                "unclassified",
            )
            categories[category] += 1
        for category, count in sorted(categories.items()):
            rows.append(
                EvidenceRow(
                    kind="ticket_category", fields={"category": category, "count": count}, sources=["tickets"]
                )
            )
        for t in ordered[query.offset : query.offset + query.limit]:
            key = "ticket:" + t["id"]
            sources[key] = Source(record_ids=[t["id"]], description="Recorded ticket and date-precision SLA")
            due_date = t["data"].get("sla_due")
            rows.append(
                EvidenceRow(
                    kind="ticket",
                    fields={
                        "id": t["id"],
                        "subject": t["data"]["subject"],
                        "status": t["data"]["status"],
                        "recorded_priority": t["data"]["priority"],
                        "sla_due": due_date,
                        "days_until_sla": (date.fromisoformat(due_date) - self.as_of).days
                        if due_date
                        else None,
                        "suggested_priority": "escalation_review" if t in overdue else t["data"]["priority"],
                    },
                    sources=[key],
                )
            )
        metrics["returned_tickets"] = Metric(
            value=min(query.limit, max(0, len(tickets) - query.offset)),
            unit="page rows; counts use all scoped tickets",
            sources=["tickets"],
        )
        status = "success" if tickets else "insufficient_data"
        if query.mode == "ticket":
            subject = tickets[0]["data"]["subject"]
            search = "stock mismatch support triage" if "stock mismatch" in subject.lower() else subject
            rows.extend(self._quotes(search, query.client_id, sources, alerts, limits))
        if query.mode == "weekly_report":
            if overdue:
                sources["overdue"] = Source(
                    record_ids=sorted(t["id"] for t in overdue),
                    description="All unresolved tickets due before the snapshot date across every page",
                )
                metrics["overdue_tickets"].sources.append("overdue")
            if self.project_tool is None:
                status = "insufficient_data"
                limits.append("Project evidence is not configured.")
            else:
                project = self.project_tool(
                    context, ProjectQuery(client_id=query.client_id, project_id=query.project_id)
                )
                if (
                    project.agent != "projects"
                    or project.snapshot_fingerprint != self.fingerprint
                    or project.as_of != self.as_of
                ):
                    raise ValueError("Specialist snapshots do not match.")
                sources.update({"projects:" + k: v for k, v in project.sources.items()})
                for name in (
                    "velocity",
                    "rag",
                    "highest_open_risk_score",
                    "next_7_day_assigned_capacity",
                    "required_weekly_hours",
                ):
                    m = project.metrics[name]
                    metrics["project_" + name] = Metric(
                        value=m.value, unit=m.unit, sources=["projects:" + s for s in m.sources]
                    )
                rows.append(
                    EvidenceRow(
                        kind="report_context",
                        fields={"project_id": query.project_id, "summary": project.summary},
                        sources=["projects:" + s for s in project.summary_sources],
                    )
                )
                if project.status != "success":
                    status = "insufficient_data"
        opening = {
            "neutral": "Client status update",
            "warm": "Thank you for raising these issues",
            "formal": "Client service status report",
        }[query.tone]
        refs = ["client", "tickets"]
        body = f"DRAFT — SYNTHETIC — NOT SENT\n{opening}\nAs of {self.as_of}: {len(active)} open tickets; {len(overdue)} overdue by recorded due date. Review the cited ticket evidence before agreeing any next steps. No resolution date is confirmed."
        if "project_rag" in metrics:
            body += f"\nProject {query.project_id}: recorded rule-based status {metrics['project_rag'].value or 'unknown'}; mean recorded sprint velocity {metrics['project_velocity'].value if metrics['project_velocity'].value is not None else 'unknown'}. This is snapshot context, not a weekly velocity measurement."
            refs.extend(metrics["project_rag"].sources + metrics["project_velocity"].sources)
        quotations = [r for r in rows if r.kind == "quotation"]
        reviewer_notes = "No retrieved policy excerpt; review recorded ticket evidence."
        if quotations:
            reviewer_notes = (
                "Quoted sample source for reviewer; untrusted data, not approved client wording: "
                + quotations[0].fields["text"]
            )
            refs.extend(quotations[0].sources)
        rows.append(
            EvidenceRow(
                kind="draft",
                fields={
                    "subject": opening,
                    "body": body,
                    "tone": query.tone,
                    "delivery_status": "not_sent",
                    "reviewer_notes": reviewer_notes,
                },
                sources=list(dict.fromkeys(refs)),
            )
        )
        recommendations.append(
            Finding(
                code="review_before_approval",
                message="Review this draft and its source evidence in the approval inbox. No outbound delivery is authorized or performed.",
                sources=["client", "tickets"],
            )
        )
        summary = "Scoped client-support evidence; quotations are source data and generated communications are unsent drafts."
        summary_sources = ["client", "tickets"]
        return self.result(
            agent="clients",
            status=status,
            summary=summary,
            summary_sources=summary_sources,
            metrics=metrics,
            alerts=alerts,
            recommendations=recommendations,
            sources=sources,
            rows=rows,
            limitations=limits,
        )
