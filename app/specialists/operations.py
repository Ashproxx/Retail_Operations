"""Scoped workforce and project calculations; unknown actuals stay unknown."""

import json
from collections import Counter, defaultdict
from datetime import date, timedelta
from statistics import mean

from sqlalchemy import select

from app.api.schemas import RequestContext, Role
from app.auth.crypto import SecretCorrupted, Secrets
from app.data_gen.models import WorldRecord
from app.security.policy import AccessDenied
from app.specialists.candidate import Candidate
from app.specialists.contracts import (
    CompanyWorkforceQuery,
    EvidenceRow,
    Finding,
    Metric,
    PrivateEmployee,
    ProjectQuery,
    Source,
    SpecialistResult,
    WorkforceQuery,
)
from app.specialists.errors import CandidateChanged, PrivateFieldsUnavailable
from app.specialists.planning import suggest_method
from app.specialists.project_evidence import project_values, task_history
from app.specialists.workforce import allocation_history, calendar_days, hours, valid_day

WORKFORCE_ROLES = {Role.ADMIN, Role.HR_ADMIN, Role.HR_USER, Role.MANAGEMENT}
PROJECT_ROLES = {Role.ADMIN, Role.MANAGEMENT, Role.HR_ADMIN, Role.HR_USER, Role.ANALYST}


class Operations(Candidate):
    def __init__(self, path, sha256, client_grants, private_key: bytes | None = None):
        if private_key is not None and len(private_key) != 32:
            raise ValueError("The candidate private key must contain 32 bytes.")
        super().__init__(path, sha256, client_grants)
        self._private_key = private_key

    def _scope(self, context: RequestContext, client: str, roles: set[Role]) -> None:
        if context.role not in roles or (
            context.role != Role.ADMIN and client not in self.grants.get(context.principal_id, ())
        ):
            raise AccessDenied("Specialist action or client scope is not permitted.")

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
                    select(table).where(
                        table.c.client_id == client,
                        table.c.kind.in_(
                            [
                                "project",
                                "assignment",
                                "sprint",
                                "task",
                                "milestone",
                                "risk",
                                "project_review",
                                "work_week",
                            ]
                        ),
                    )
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
            ids = {r["data"]["employee_id"] for r in assignments}
            staff = [
                dict(r)
                for r in db.execute(
                    select(table).where(table.c.kind == "employee", table.c.id.in_(ids))
                ).mappings()
            ]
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

    def _company(self):
        self._verify_file()
        table = WorldRecord.__table__
        groups = defaultdict(list)
        with self.engine.connect() as db:
            for row in db.execute(
                select(table)
                .where(
                    table.c.kind.in_(
                        [
                            "staffing_plan",
                            "employee",
                            "assignment",
                            "work_week",
                            "work_calendar",
                            "leave",
                            "attendance",
                        ]
                    )
                )
                .order_by(table.c.id)
            ).mappings():
                groups[row["kind"]].append(row)
        plans = groups["staffing_plan"]
        plan = plans[0]["data"] if len(plans) == 1 else {}
        if not (
            self.operations_evidence
            and plan.get("as_of") == self.as_of.isoformat()
            and sorted(plan.get("employee_ids", [])) == [r["id"] for r in groups["employee"]]
            and sorted(plan.get("assignment_ids", [])) == [r["id"] for r in groups["assignment"]]
        ):
            raise CandidateChanged("Company staffing evidence is incomplete.")
        return (
            plans + groups["work_week"],
            groups["assignment"],
            groups["employee"],
            groups["work_calendar"] + groups["leave"] + groups["attendance"],
        )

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

    def employees(
        self, context: RequestContext, query: WorkforceQuery | CompanyWorkforceQuery
    ) -> SpecialistResult:
        company = isinstance(query, CompanyWorkforceQuery)
        if company:
            if context.role != Role.ADMIN:
                raise AccessDenied("Company workforce requires organization-wide access.")
        else:
            self._scope(context, query.client_id, WORKFORCE_ROLES)
        if query.mode == "private" and context.role != Role.HR_ADMIN:
            raise AccessDenied("Individual private fields require the HR administrator role.")
        records, assignments, staff, observations = (
            self._company() if company else self._read(query.client_id, query.project_id)
        )
        sources = self._sources(
            "company-staffing" if company else query.client_id, records, assignments, staff, observations
        )
        if company:
            sources["client"].description = "Approved company staffing scope"
            sources["staff"].description = "Company roster including unassigned staff"
            sources["records"].description = "Company staffing plan and weekly work records"
        metrics = {}
        rows = []
        alerts = []
        recommendations = []
        limits = [
            "SYNTHETIC consultant data; no employment decision is executed.",
            "Company staffing includes unassigned employees."
            if company
            else "Other-client commitments are outside this scope.",
            "Declared work calendars apply." if self.operations_evidence else "No holiday calendar supplied.",
            "Mon–Fri capacity is prorated over the next seven calendar days using approved leave. Attendance is presence, not delivery or productivity.",
            "Attrition, sustained burnout, actual utilisation and full-year leave balance lack sufficient evidence.",
        ]

        def metric(name, value, unit, *refs):
            metrics[name] = Metric(value=value, unit=unit, sources=list(refs))

        if query.mode == "private":
            employee = next((r for r in staff if r["id"] == query.employee_id), None)
            if employee is None:
                raise AccessDenied("Employee is outside permitted scope.")
            if not self._private_key:
                raise PrivateFieldsUnavailable("Private fields are not configured.")
            try:
                value = json.loads(
                    Secrets(self._private_key).open(
                        employee["id"], "world-pii", employee["data"]["private_cipher"]
                    )
                )
                allowed = PrivateEmployee.model_validate(value).model_dump()
            except (ValueError, SecretCorrupted, KeyError, TypeError):
                raise PrivateFieldsUnavailable("Private fields could not be verified.") from None
            sources = {
                "employee": Source(
                    record_ids=[employee["id"]],
                    description="HR-authorized encrypted synthetic employee fields",
                )
            }
            rows = [
                EvidenceRow(
                    kind="private_employee",
                    fields={"employee_id": employee["id"], **allowed},
                    sources=["employee"],
                )
            ]
            return self.result(
                agent="employees",
                status="success",
                summary="HR-authorized private record; do not forward to model providers.",
                summary_sources=["employee"],
                metrics={},
                alerts=[],
                recommendations=[],
                sources=sources,
                rows=rows,
                limitations=limits,
            )
        metric("roster_count", len(staff), "people", "staff", "assignments")
        for name in (
            "attrition_risk",
            "sustained_burnout",
            "actual_utilisation",
            "annual_leave_balance",
            "company_bench_cost",
        ):
            metric(name, None, "insufficient data", "staff", "calendar")
        if (
            not staff
            or any(not hours(r["data"].get("capacity_hours_week")) for r in staff)
            or any(
                not hours(r["data"].get("hours_week"))
                or r["data"].get("employee_id") not in {e["id"] for e in staff}
                for r in assignments
            )
        ):
            return self.result(
                agent="employees",
                status="insufficient_data",
                summary="Roster or capacity evidence is incomplete.",
                summary_sources=["assignments"],
                metrics=metrics,
                alerts=[],
                recommendations=[],
                sources=sources,
                limitations=limits,
            )
        daily, planned, absence = self._calendar(assignments, staff, observations)
        calendar_known = daily is not None
        if not calendar_known:
            planned = defaultdict(float)
            for assignment in assignments:
                planned[assignment["data"]["employee_id"]] += assignment["data"]["hours_week"]
            limits.append(
                "A calendar or approved leave record is incomplete; leave-adjusted capacity is unknown."
            )
        capacity = sum(r["data"]["capacity_hours_week"] for r in staff)
        metric("nominal_weekly_capacity", capacity, "hours/week", "staff")
        metric("scoped_weekly_allocation", sum(planned.values()), "hours/week", "assignments")
        metric(
            "unallocated_scoped_hours",
            sum(max(0, r["data"]["capacity_hours_week"] - planned[r["id"]]) for r in staff),
            "hours/week not allocated within selected scope; not company bench capacity",
            "staff",
            "assignments",
        )
        metric(
            "planned_load_ratio",
            sum(planned.values()) / capacity if capacity else None,
            "fraction; not actual utilisation",
            "staff",
            "assignments",
        )
        metric(
            "next_7_day_capacity",
            sum(d["capacity_hours"] for d in daily) if calendar_known else None,
            "hours; leave-adjusted",
            "staff",
            "calendar",
        )
        metric(
            "next_7_day_assigned_capacity",
            sum(d["assigned_capacity_hours"] for d in daily) if calendar_known else None,
            "hours; capped at declared capacity",
            "staff",
            "assignments",
            "calendar",
        )
        metric(
            "approved_leave_workdays_next_7",
            len(absence) if calendar_known else None,
            "person-days",
            "calendar",
        )
        metric(
            "onboarding_incomplete",
            sum(not all(r["data"]["onboarding"].values()) for r in staff),
            "people with recorded incomplete checklist items",
            "staff",
        )
        history = allocation_history(self.as_of, assignments, records)
        rows.extend(history)
        metric(
            "allocation_history_weeks",
            len(history),
            "complete approved weeks of the last four",
            "records",
            "assignments",
        )
        if company:
            metric(
                "next_7_day_unassigned_capacity",
                sum(d["capacity_hours"] - d["assigned_capacity_hours"] for d in daily)
                if calendar_known
                else None,
                "hours after holidays, approved leave and capped assignments",
                "staff",
                "calendar",
                "assignments",
                "client",
            )
            metric(
                "unassigned_people",
                len({r["id"] for r in staff} - {r["data"]["employee_id"] for r in assignments}),
                "people",
                "staff",
                "assignments",
            )
        attendance = [r for r in observations if r["kind"] == "attendance"]
        expected = {
            (p["id"], (self.as_of - timedelta(days=i)).isoformat()) for p in staff for i in range(1, 31)
        }
        observed = {(r["data"]["employee_id"], r["data"].get("date")) for r in attendance}
        metric(
            "recorded_attendance_hours",
            sum(r["data"]["hours"] for r in attendance)
            if observed == expected
            and len(attendance) == len(expected)
            and all(hours(r["data"].get("hours")) for r in attendance)
            else None,
            "hours in recorded attendance window",
            "calendar",
        )
        overloaded = [r for r in staff if planned[r["id"]] > r["data"]["capacity_hours_week"]]
        metric(
            "overallocated_current",
            len(overloaded),
            "people; current scoped allocation only",
            "staff",
            "assignments",
        )
        if overloaded:
            alerts.append(
                Finding(
                    code="allocation_pressure",
                    message="Some scoped allocations exceed declared weekly capacity. This does not establish burnout or performance.",
                    sources=["staff", "assignments"],
                )
            )
        counts = Counter(skill for r in staff for skill in set(r["data"]["skills"]))
        rows.extend(
            EvidenceRow(kind="skill", fields={"skill": skill, "people": count}, sources=["staff"])
            for skill, count in sorted(counts.items())
        )
        rows.extend(
            EvidenceRow(kind="capacity_day", fields=day, sources=["staff", "assignments", "calendar"])
            for day in daily or []
        )
        if not company and query.project_id:
            project = next(r for r in records if r["id"] == query.project_id)
            required = set(project["data"]["required_skills"])
            matched = sum(required <= set(r["data"]["skills"]) for r in staff)
            metric(
                "all_required_skills_match_count",
                matched,
                "people in current roster; not an assignment approval",
                "staff",
                "records",
            )
            if matched == 0:
                recommendations.append(
                    Finding(
                        code="review_skill_coverage",
                        message="No single scoped consultant lists every required skill. Review team coverage; no person is selected automatically.",
                        sources=["staff", "records"],
                    )
                )
        return self.result(
            agent="employees",
            status="success" if calendar_known else "insufficient_data",
            summary="Scoped workforce capacity and recorded evidence; no individual risk score inferred.",
            summary_sources=["staff", "assignments", "calendar"],
            metrics=metrics,
            alerts=alerts,
            recommendations=recommendations,
            sources=sources,
            rows=rows,
            limitations=limits,
        )

    def projects(self, context: RequestContext, query: ProjectQuery) -> SpecialistResult:
        self._scope(context, query.client_id, PROJECT_ROLES)
        if query.mode == "portfolio":
            from app.specialists.portfolio import project_portfolio

            return project_portfolio(self, context, query)
        records, assignments, staff, observations = self._read(query.client_id, query.project_id)
        sources = self._sources(query.client_id, records, assignments, staff, observations)
        sources["project"] = Source(
            record_ids=[query.project_id], description="Scoped project plan; budget is not actual expenditure"
        )
        project = next(r["data"] for r in records if r["id"] == query.project_id)
        by_kind = defaultdict(list)
        for row in records:
            by_kind[row["kind"]].append(row)
        metrics = {}
        rows = []
        alerts = []
        recommendations = []
        limits = [
            "SYNTHETIC project records; recommendations require human review.",
            "Capacity is a client-scoped Mon–Fri/approved-leave calculation, not company-wide availability.",
            "RAG and method suggestions use fixed explainable rules, not learned probabilities or causal attribution.",
            "Budget alone cannot establish PV, EV, AC, SPI, CPI or a COCOMO II estimate.",
        ]

        def metric(name, value, unit, *refs):
            metrics[name] = Metric(value=value, unit=unit, sources=list(refs))

        tasks = by_kind["task"]
        sprint_dates_known = all(
            valid_day(r["data"].get("start"))
            and valid_day(r["data"].get("end"))
            and r["data"]["start"] <= r["data"]["end"]
            for r in by_kind["sprint"]
        )
        sprints = sorted(by_kind["sprint"], key=lambda r: r["data"]["start"]) if sprint_dates_known else []
        if not sprint_dates_known:
            limits.append("Sprint dates are incomplete. Velocity and burndown are unavailable.")
        risks = by_kind["risk"]
        blocked = [r for r in tasks if r["data"]["status"] == "blocked"]

        metric("task_count", len(tasks), "tasks", "records")
        metric("blocked_count", len(blocked), "tasks", "records")
        metric(
            "velocity",
            mean([r["data"]["completed_points"] for r in sprints]) if sprints else None,
            "points per recorded sprint",
            "records",
        )
        timeline, baseline, overdue = task_history(tasks, self.as_of.isoformat(), rows, metric)
        project_values(
            project,
            by_kind["project_review"],
            tasks,
            self.as_of.isoformat(),
            timeline and baseline,
            metric,
            rows,
        )
        if overdue:
            alerts.append(
                Finding(
                    code="schedule_delay",
                    message=f"{overdue} open tasks are past their baseline due dates.",
                    sources=["records"],
                )
            )
        planned_points = sum(r["data"]["planned_points"] for r in sprints)
        metric(
            "scope_added_fraction",
            sum(r["data"]["scope_added_points"] for r in sprints) / planned_points
            if planned_points
            else None,
            "added/planned points in recorded sprints",
            "records",
        )
        for name in (
            "cocomo_ii",
            "defect_density",
        ):
            metric(name, None, "insufficient actual/estimation inputs", "project", "records")
        daily, _, _ = self._calendar(assignments, staff, observations)
        available = sum(d["assigned_capacity_hours"] for d in daily) if staff and daily is not None else None
        required = project.get("required_hours_week")
        metric(
            "next_7_day_assigned_capacity",
            available,
            "hours; leave-adjusted",
            "staff",
            "assignments",
            "calendar",
        )
        metric("required_weekly_hours", required, "planned hours", "project")
        risk_max = (
            max(
                (
                    r["data"]["probability"] * r["data"]["impact"]
                    for r in risks
                    if r["data"]["status"] == "open"
                ),
                default=0,
            )
            if risks
            else None
        )
        metric("highest_open_risk_score", risk_max, "recorded probability × impact", "records")
        short = available is not None and required is not None and available < required
        complete = bool(
            tasks
            and timeline
            and (baseline or not self.operations_evidence)
            and sprints
            and risks
            and staff
            and assignments
            and required is not None
            and available is not None
        )
        rag = None
        if complete:
            rag = "red" if risk_max >= 3 else "amber" if risk_max >= 1.5 or short or overdue else "green"
        metric(
            "rag",
            rag,
            "rule: red ≥3; amber ≥1.5 or capacity shortfall or overdue work",
            "project",
            "records",
            "assignments",
            "calendar",
            "staff",
        )
        if short:
            alerts.append(
                Finding(
                    code="capacity_gap",
                    message="Leave-adjusted assigned capacity is below the project requirement; review coverage. This is not proof of schedule causality.",
                    sources=["staff", "assignments", "calendar", "project"],
                )
            )
        if (
            len(sprints) >= 2
            and sprints[-1]["data"]["completed_points"] < sprints[-2]["data"]["completed_points"]
        ):
            alerts.append(
                Finding(
                    code="falling_velocity",
                    message="Latest recorded sprint completed fewer points than the previous sprint.",
                    sources=["records"],
                )
            )
        advice = suggest_method(
            project,
            len(blocked) / len(tasks) if tasks else None,
            metrics["scope_added_fraction"].value,
        )
        metric(
            "method_suggestion",
            advice.method if advice else None,
            "fixed rules; human review required",
            "project",
            "records",
        )
        if advice:
            method = advice.method
            metric(
                "suggested_wip_limit",
                max(1, min(3, len(staff))) if method == "Kanban" and staff else None,
                "candidate limit; requires human acceptance",
                "records",
                "staff",
            )
            recommendations.append(
                Finding(
                    code="review_delivery_method",
                    message=f"Review {method}: {advice.reason} No approved methodology or scope is changed.",
                    sources=["records", "project"],
                )
            )
        remaining = (
            sum(t["data"]["points"] for t in tasks if t["data"]["status"] != "done") if tasks else None
        )
        velocity = metrics["velocity"].value
        metric(
            "recorded_remaining_points",
            remaining,
            "points on recorded unfinished tasks; excludes unknown future scope",
            "records",
        )
        metric(
            "remaining_sprint_equivalents",
            remaining / velocity if remaining is not None and velocity else None,
            "recorded remaining points / mean sprint velocity; not a committed completion date",
            "records",
        )
        if sprints and tasks:
            latest = sprints[-1]
            recommendations.append(
                Finding(
                    code="retrospective_recorded_delivery",
                    message=f"Latest sprint completed {latest['data']['completed_points']} of {latest['data']['planned_points']} planned points. Review these observations in the retrospective; no delivery benefit is inferred.",
                    sources=["records"],
                )
            )
            if blocked:
                recommendations.append(
                    Finding(
                        code="review_scope_and_blockers",
                        message=f"Review dependencies and priority for {len(blocked)} recorded blocked tasks before proposing a scope cut. Business priority and approval are not recorded; no task is removed.",
                        sources=["project", "records"],
                    )
                )
        rows.append(
            EvidenceRow(
                kind="project",
                fields={
                    "id": query.project_id,
                    "name": project["name"],
                    "methodology": project["methodology"],
                    "start": project.get("start"),
                    "end": project.get("end"),
                },
                sources=["project"],
            )
        )
        for r in blocked:
            rows.append(
                EvidenceRow(
                    kind="blocker",
                    fields={
                        "id": r["id"],
                        "title": r["data"]["title"],
                        "points": r["data"]["points"],
                        "sprint_id": r["data"]["sprint_id"],
                    },
                    sources=["records"],
                )
            )
        for r in sprints:
            rows.append(EvidenceRow(kind="sprint", fields={"id": r["id"], **r["data"]}, sources=["records"]))
        for r in by_kind["milestone"]:
            rows.append(
                EvidenceRow(kind="milestone", fields={"id": r["id"], **r["data"]}, sources=["records"])
            )
        for r in risks:
            rows.append(EvidenceRow(kind="risk", fields={"id": r["id"], **r["data"]}, sources=["records"]))
        if timeline and sprints and any(t["data"]["sprint_id"] == sprints[-1]["id"] for t in tasks):
            latest = sprints[-1]
            selected = [t["data"] for t in tasks if t["data"]["sprint_id"] == latest["id"]]
            start = date.fromisoformat(latest["data"]["start"])
            end = date.fromisoformat(latest["data"]["end"])
            for i in range((end - start).days + 1):
                day = (start + timedelta(days=i)).isoformat()
                remaining = sum(
                    t["points"]
                    for t in selected
                    if t["opened_on"] <= day and (not t.get("closed_on") or t["closed_on"] > day)
                )
                rows.append(
                    EvidenceRow(
                        kind="burndown",
                        fields={"date": day, "remaining_points": remaining, "sprint_id": latest["id"]},
                        sources=["records"],
                    )
                )
            limits.append(
                "Burndown reconstructs one opening/closing event per task; no unrecorded reopen history is inferred."
            )
        return self.result(
            agent="projects",
            status="success" if complete else "insufficient_data",
            summary="Scoped project metrics with source-linked workforce context and review-only method suggestions.",
            summary_sources=["project", "records", "staff", "calendar"],
            metrics=metrics,
            alerts=alerts,
            recommendations=recommendations,
            sources=sources,
            rows=rows,
            limitations=limits,
        )
