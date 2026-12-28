"""Shared snapshot reads for separately authorized staffing and delivery analysis."""

from sqlalchemy import select

from app.api.schemas import RequestContext, Role
from app.data_gen.models import WorldRecord
from app.security.policy import AccessDenied
from app.specialists.candidate import Candidate
from app.specialists.contracts import Source
from app.specialists.workforce import calendar_days


class StaffingSnapshot(Candidate):
    roles: frozenset[Role]
    record_kinds: tuple[str, ...]

    def authorize(self, context: RequestContext, client: str) -> None:
        if context.role not in self.roles or (
            context.role != Role.ADMIN and client not in self.grants.get(context.principal_id, ())
        ):
            raise AccessDenied("Specialist action or client scope is not permitted.")

    def _staff(self, db, table, ids):
        # Project analysis requires only the employee ID and declared hours.
        statement = select(table.c.id, table.c.data["capacity_hours_week"].as_json()).where(
            table.c.kind == "employee", table.c.id.in_(ids)
        )
        return [
            {"id": key, "data": {"capacity_hours_week": capacity}} for key, capacity in db.execute(statement)
        ]

    def _read(self, client: str, project: str | None):
        self._verify_file()
        table = WorldRecord.__table__
        with self.engine.connect() as db:
            client_row = (
                db.execute(select(table).where(table.c.id == client, table.c.kind == "client"))
                .mappings()
                .one_or_none()
            )
            if not client_row:
                raise AccessDenied("Client/project is outside permitted scope.")
            records = [
                dict(r)
                for r in db.execute(
                    select(table)
                    .where(
                        table.c.client_id == client,
                        table.c.kind.in_(self.record_kinds),
                    )
                    .order_by(table.c.id)
                ).mappings()
            ]
            if project and not any(r["id"] == project and r["kind"] == "project" for r in records):
                raise AccessDenied("Client/project is outside permitted scope.")
            selected = [
                r
                for r in records
                if not project or r["id"] == project or r["data"].get("project_id") == project
            ]
            assignments = [r for r in selected if r["kind"] == "assignment"]
            ids = {r["data"]["employee_id"] for r in assignments if r["data"].get("employee_id")}
            staff = self._staff(db, table, ids)
            observations = [
                dict(r)
                for r in db.execute(
                    select(table).where(
                        table.c.kind.in_(["leave", "attendance", "work_calendar"]),
                        table.c.data["employee_id"].as_string().in_(ids),
                    )
                ).mappings()
            ]
        return selected, assignments, staff, observations

    def _calendar(self, assignments, staff, observations):
        return calendar_days(self.as_of, assignments, staff, observations, self.operations_evidence)

    @staticmethod
    def _sources(client, records, assignments, staff, observations):
        sources = {"client": Source(record_ids=[client], description="Authorized synthetic client scope")}
        for name, rows, description in [
            ("records", records, "Client/project records selected by parameterized query"),
            (
                "assignments",
                assignments,
                "Scoped assignment records; empty result does not establish company-wide availability",
            ),
            (
                "staff",
                staff,
                "Consultants linked through scoped assignments; private fields excluded from aggregate output",
            ),
            (
                "calendar",
                observations,
                "Recorded attendance and approved leave; Mon–Fri working calendar assumption",
            ),
        ]:
            sources[name] = Source(
                record_ids=sorted(r["id"] for r in rows) or [client], description=description
            )
        return sources
