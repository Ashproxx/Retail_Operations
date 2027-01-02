"""Employee agent for scoped staffing and separately authorized private HR reads."""

import json
from collections import Counter, defaultdict
from datetime import timedelta

from sqlalchemy import select

from app.api.schemas import RequestContext, Role
from app.auth.crypto import SecretCorrupted, Secrets
from app.data_gen.models import WorldRecord
from app.security.policy import AccessDenied
from app.specialists.contracts import (
    CompanyWorkforceQuery,
    EvidenceRow,
    Finding,
    Metric,
    PrivateEmployee,
    Source,
    SpecialistResult,
    WorkforceQuery,
)
from app.specialists.errors import CandidateChanged, PrivateFieldsUnavailable
from app.specialists.staffing import StaffingSnapshot
from app.specialists.workforce import (
    allocation_history,
    attendance_hours,
    capacity_period,
    hours,
    matches_ids,
    skill_coverage,
    valid_day,
)


class EmployeeAgent(StaffingSnapshot):
    roles = frozenset({Role.ADMIN, Role.HR_ADMIN, Role.HR_USER, Role.MANAGEMENT})
    record_kinds = ("project", "assignment", "work_week")

    def __init__(self, path, sha256, client_grants, private_key: bytes | None = None):
        if private_key is not None and len(private_key) != 32:
            raise ValueError("The candidate private key must contain 32 bytes.")
        super().__init__(path, sha256, client_grants)
        self._private_key = private_key

    def _staff(self, db, table, ids):
        return [
            dict(r)
            for r in db.execute(
                select(table).where(table.c.kind == "employee", table.c.id.in_(ids))
            ).mappings()
        ]

    def _company(self, department=None):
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
            and matches_ids(plan.get("employee_ids"), groups["employee"])
            and matches_ids(plan.get("assignment_ids"), groups["assignment"])
        ):
            raise CandidateChanged("Company staffing evidence is incomplete.")
        if department:
            # This synthetic snapshot has four reporting lines, no HR department field.
            head = f"employee-{int(department):03}"
            groups["employee"] = [
                row for row in groups["employee"] if (row["data"].get("manager_id") or row["id"]) == head
            ]
            roster = {row["id"] for row in groups["employee"]}
            for kind in ("assignment", "work_week", "leave", "attendance", "work_calendar"):
                groups[kind] = [r for r in groups[kind] if r["data"].get("employee_id") in roster]
        return (
            plans + groups["work_week"],
            groups["assignment"],
            groups["employee"],
            groups["work_calendar"] + groups["leave"] + groups["attendance"],
        )

    def run(self, context: RequestContext, query: WorkforceQuery | CompanyWorkforceQuery) -> SpecialistResult:
        company = isinstance(query, CompanyWorkforceQuery)
        if company:
            if context.role != Role.ADMIN:
                raise AccessDenied("Company workforce requires organization-wide access.")
        else:
            self.authorize(context, query.client_id)
        if query.mode == "private" and context.role != Role.HR_ADMIN:
            raise AccessDenied("Individual private fields require the HR administrator role.")
        records, assignments, staff, observations = (
            self._company(query.department) if company else self._read(query.client_id, query.project_id)
        )
        sources = self._sources(
            "company-staffing" if company else query.client_id, records, assignments, staff, observations
        )
        if company:
            sources["client"].description = "Approved company staffing scope"
            sources["staff"].description = "Company roster including unassigned staff"
            if query.department:
                sources["staff"].description = f"Simulated department {query.department} by reporting line"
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
        roster = {e["id"] for e in staff}
        if (
            not staff
            or any(not hours(r["data"].get("capacity_hours_week")) for r in staff)
            or any(
                not hours(r["data"].get("hours_week")) or r["data"].get("employee_id") not in roster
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
        capacity_period(self.as_of, metric)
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
            "holiday_workdays_next_7",
            sum(day["holiday_people"] for day in daily)
            if calendar_known and self.operations_evidence
            else None,
            "person-days on weekday holidays",
            "calendar",
            "staff",
        )
        metric(
            "approved_leave_workdays_next_7",
            len(absence) if calendar_known else None,
            "person-days",
            "calendar",
        )
        # Availability varies day by day. Summing these counts would double-count people.
        working = [day["available_people"] for day in daily or [] if day["working_day"]]
        for bound, reducer in (("min", min), ("max", max)):
            metric(
                f"{bound}_available_people_next_7",
                reducer(working) if working else None,
                "people per working day in the next seven calendar days, after recorded leave and holidays",
                "staff",
                "calendar",
                "assignments",
            )
        metric(
            "onboarding_incomplete",
            sum(not all(r["data"]["onboarding"].values()) for r in staff),
            "people with recorded incomplete checklist items",
            "staff",
        )
        history = allocation_history(self.as_of, assignments, records)
        if self.operations_evidence and len(history) != 4:
            alerts.append(
                Finding(
                    code="incomplete_allocation_history",
                    message="Some weeks were excluded. Check approval, coverage and billed hours against each allocation before using the total.",
                    sources=["records", "assignments"],
                )
            )
        rows.extend(history)
        allocated = sum(r.fields["allocated_hours"] for r in history)
        billable = sum(r.fields["billable_hours"] for r in history)
        metric(
            "billable_share",
            round(100 * billable / allocated, 2)
            if allocated and all(r.fields["billable_hours"] <= r.fields["allocated_hours"] for r in history)
            else None,
            "% of allocated hours in complete approved weeks of the last four",
            "records",
            "assignments",
        )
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
        yesterday = (self.as_of - timedelta(days=1)).isoformat()
        previous = [r for r in attendance if r["data"].get("date") == yesterday]
        if previous:
            sources["previous_day"] = Source(
                record_ids=sorted(r["id"] for r in previous),
                description=f"Attendance records for the scoped roster on {yesterday}",
            )
        metric(
            "attendance_hours_yesterday",
            sum(r["data"]["hours"] for r in previous)
            if matches_ids([r["data"].get("employee_id") for r in previous], staff)
            and all(attendance_hours(r["data"]) for r in previous)
            else None,
            f"hours of recorded attendance on {yesterday}",
            "staff",
            "previous_day" if previous else "calendar",
        )
        expected = {
            (p["id"], (self.as_of - timedelta(days=i)).isoformat()) for p in staff for i in range(1, 31)
        }
        observed = {
            (r["data"].get("employee_id"), r["data"]["date"])
            for r in attendance
            if valid_day(r["data"].get("date"))
        }
        metric(
            "recorded_attendance_hours",
            sum(r["data"]["hours"] for r in attendance)
            if observed == expected
            and len(attendance) == len(expected)
            and all(attendance_hours(r["data"]) for r in attendance)
            else None,
            "hours of recorded attendance over the previous 30 days",
            "calendar",
        )
        if metrics["recorded_attendance_hours"].value is None:
            alerts.append(
                Finding(
                    code="invalid_attendance",
                    message="Attendance is incomplete. Each person needs one entry of 0 to 24 hours per day.",
                    sources=["calendar", "staff"],
                )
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
            duties = skill_coverage(project["data"], staff)
            rows.extend(duties or [])
            required = project["data"].get("required_skills")
            matched = (
                sum(set(required) <= set(r["data"]["skills"]) for r in staff)
                if duties
                and isinstance(required, list)
                and required
                and all(isinstance(s, str) for s in required)
                else None
            )
            metric(
                "all_required_skills_match_count",
                matched,
                "people in current roster; not an assignment approval",
                "staff",
                "records",
            )
            gaps = [row.fields["duty"] for row in duties or [] if row.fields["gap"]]
            metric(
                "uncovered_duties",
                len(gaps) if duties else None,
                "required duties missing from the team roster",
                "staff",
                "records",
            )
            limits.append(
                "Skill coverage uses recorded roster skills. Proficiency and simultaneous availability are unverified."
            )
            if gaps:
                recommendations.append(
                    Finding(
                        code="review_skill_coverage",
                        message="Review team coverage for "
                        + ", ".join(gaps)
                        + ". Verify proficiency and availability before assignment.",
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
