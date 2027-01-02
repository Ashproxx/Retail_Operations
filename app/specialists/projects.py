"""Project agent for delivery, team allocation, risk and earned value."""

from collections import defaultdict
from datetime import date, timedelta
from statistics import mean

from app.api.schemas import RequestContext, Role
from app.specialists.contracts import EvidenceRow, Finding, Metric, ProjectQuery, Source, SpecialistResult
from app.specialists.planning import suggest_method
from app.specialists.project_evidence import (
    engineering_density,
    project_values,
    reconciled_scope,
    task_history,
)
from app.specialists.staffing import StaffingSnapshot
from app.specialists.workforce import capacity_period, hours, valid_day


class ProjectAgent(StaffingSnapshot):
    roles = frozenset({Role.ADMIN, Role.MANAGEMENT, Role.HR_ADMIN, Role.HR_USER, Role.ANALYST})
    record_kinds = ("project", "assignment", "sprint", "task", "milestone", "risk", "project_review")

    def run(self, context: RequestContext, query: ProjectQuery) -> SpecialistResult:
        self.authorize(context, query.client_id)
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
        scope_known = reconciled_scope(
            tasks, sprints, by_kind["project_review"], self.as_of.isoformat(), self.operations_evidence
        )
        if not scope_known:
            alerts.append(
                Finding(
                    code="project_scope_incomplete",
                    message="Insufficient evidence for a rating. Reconcile the approved task list, points and sprint totals before assessing progress.",
                    sources=["project", "records"],
                )
            )
            sprints = []
        if not sprint_dates_known:
            limits.append("Sprint dates are incomplete. Velocity and burndown are unavailable.")
        risks = by_kind["risk"]
        blocked = [r for r in tasks if r["data"].get("status") == "blocked"]

        metric("task_count", len(tasks), "tasks", "records")
        metric("blocked_count", len(blocked), "tasks", "records")
        metric(
            "velocity",
            mean([r["data"]["completed_points"] for r in sprints]) if sprints else None,
            "points per recorded sprint",
            "records",
        )
        timeline, baseline, overdue = task_history(tasks, self.as_of.isoformat(), rows, metric)
        if not scope_known:
            overdue = None
            for key in ("overdue_open_tasks", "max_delay_days"):
                metrics[key].value = None
        oldest = (
            min(
                (
                    r["data"]["baseline_due"]
                    for r in tasks
                    if r["data"].get("status") != "done"
                    and r["data"]["baseline_due"] < self.as_of.isoformat()
                ),
                default=None,
            )
            if overdue
            else None
        )
        metric("oldest_overdue_due_date", oldest, "oldest missed baseline date among open tasks", "records")
        project_values(
            project,
            by_kind["project_review"],
            tasks,
            self.as_of.isoformat(),
            scope_known and timeline and baseline,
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
        metric(
            "cocomo_ii",
            None,
            "estimation disabled pending local calibration and approved drivers",
            "project",
            "records",
        )
        density = engineering_density(by_kind["project_review"], self.as_of.isoformat(), scope_known)
        metric(
            "defect_density",
            density,
            "verified defects per 1,000 delivered lines in the approved project review",
            "project",
            "records",
        )
        if density is not None:
            review = by_kind["project_review"][0]
            rows.append(
                EvidenceRow(
                    kind="defect_review",
                    fields={
                        "review_id": review["id"],
                        "date": review["data"]["as_of"],
                        "delivered_loc": review["data"]["delivered_loc"],
                        "verified_defects": review["data"]["verified_defects"],
                    },
                    sources=["records"],
                )
            )
            limits.append(
                "Defect density excludes unverified defects and undelivered lines. It is not a measure of individual performance."
            )
        allocated = [a["data"].get("hours_week") for a in assignments]
        roster = {person["id"] for person in staff}
        valid_team = (
            bool(assignments)
            and all(hours(h) for h in allocated)
            and all(a["data"].get("employee_id") in roster for a in assignments)
        )
        metric("team_size", len(roster) if valid_team else None, "assigned people", "staff", "assignments")
        metric(
            "team_allocated_hours",
            sum(allocated) if valid_team else None,
            "planned hours/week before absences",
            "assignments",
        )
        daily, _, _ = self._calendar(assignments, staff, observations)
        capacity_period(self.as_of, metric)
        available = sum(d["assigned_capacity_hours"] for d in daily) if staff and daily is not None else None
        required = project.get("required_hours_week")
        if not hours(required):
            required = None
        metric(
            "next_7_day_assigned_capacity",
            available,
            "hours; leave-adjusted",
            "staff",
            "assignments",
            "calendar",
        )
        metric("required_weekly_hours", required, "planned hours", "project")
        risks_known = bool(risks) and all(
            r["data"].get("status") == "closed"
            or (
                r["data"].get("status") == "open"
                and hours(r["data"].get("probability"))
                and r["data"]["probability"] <= 1
                and hours(r["data"].get("impact"))
            )
            for r in risks
        )
        risk_max = (
            max(
                (
                    r["data"]["probability"] * r["data"]["impact"]
                    for r in risks
                    if r["data"]["status"] == "open"
                ),
                default=0,
            )
            if risks_known
            else None
        )
        metric("highest_open_risk_score", risk_max, "recorded probability × impact", "records")
        milestones = by_kind["milestone"]
        late_milestones = None
        if milestones and all(
            valid_day(m["data"].get("due"))
            and m["data"].get("status") in {"planned", "at_risk", "done", "completed"}
            for m in milestones
        ):
            late_milestones = sum(
                m["data"]["due"] < self.as_of.isoformat() and m["data"]["status"] in {"planned", "at_risk"}
                for m in milestones
            )
        metric("overdue_milestones", late_milestones, "unfinished milestones past their due date", "records")
        if late_milestones:
            alerts.append(
                Finding(
                    code="milestone_delay",
                    message=f"{late_milestones} unfinished milestones are past due.",
                    sources=["records"],
                )
            )
        short = available is not None and required is not None and available < required
        complete = bool(
            tasks
            and timeline
            and (baseline or not self.operations_evidence)
            and sprints
            and risks_known
            and (not milestones or late_milestones is not None)
            and staff
            and assignments
            and required is not None
            and available is not None
        )
        rag = None
        if complete:
            rag = (
                "red"
                if risk_max >= 3
                else "amber"
                if risk_max >= 1.5 or short or overdue or late_milestones
                else "green"
            )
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
            len(blocked) / len(tasks) if scope_known else None,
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
            sum(t["data"]["points"] for t in tasks if t["data"].get("status") != "done")
            if scope_known and timeline
            else None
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
                        "points": r["data"].get("points") if hours(r["data"].get("points")) else None,
                        "sprint_id": r["data"].get("sprint_id"),
                        "dependency": r["data"].get("dependency_id")
                        if r["data"].get("dependency_id") in {t["id"] for t in tasks}
                        else None,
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
                    if t["opened_on"] <= day
                    and (not t.get("closed_on") or t["closed_on"] > day)
                    and not (t.get("first_closed_on") and t["first_closed_on"] <= day < t["reopened_on"])
                )
                rows.append(
                    EvidenceRow(
                        kind="burndown",
                        fields={"date": day, "remaining_points": remaining, "sprint_id": latest["id"]},
                        sources=["records"],
                    )
                )
            limits.append(
                "Burndown uses recorded openings, closures and reopenings. Cycle time runs from first start to final closure."
            )
        return self.result(
            agent="projects",
            status="success" if complete else "insufficient_data",
            summary="Scoped project metrics with source-linked workforce context and review-only method suggestions."
            if complete
            else "Insufficient evidence for a project health rating. Independently verified measurements remain available.",
            summary_sources=["project", "records", "staff", "calendar"],
            metrics=metrics,
            alerts=alerts,
            recommendations=recommendations,
            sources=sources,
            rows=rows,
            limitations=limits,
        )
