"""Optional fictional HR calendars, work logs and signed-off project reporting inputs."""

from collections import defaultdict
from datetime import date, timedelta


def add_operations_evidence(world) -> None:
    """Add linked records without consuming any of the retail generator's random stream."""
    today = world.config.as_of
    anchor = world.config.finalized_origin
    year_start = today.replace(month=1, day=1)
    start = min(year_start, today - timedelta(days=30))
    end = today + timedelta(days=6)
    holidays = {
        date(year, month, day).isoformat()
        for year in range(start.year, end.year + 1)
        for month, day in ((1, 1), (5, 1), (12, 25))
        if start <= date(year, month, day) <= end
    }
    kinds = defaultdict(list)
    leaves = defaultdict(list)
    hours = {}
    for row in world.records:
        kinds[row["kind"]].append(row)
        data = row["data"]
        if row["kind"] == "leave":
            leaves[data["employee_id"]].append(row["id"])
        elif row["kind"] == "attendance":
            if data["date"] in holidays:
                data["hours"] = 0
            hours[data["employee_id"], data["date"]] = data["hours"]

    world.add(
        "company-staffing",
        "staffing_plan",
        {
            "as_of": today.isoformat(),
            "employee_ids": [r["id"] for r in kinds["employee"]],
            "assignment_ids": [r["id"] for r in kinds["assignment"]],
            "standard_hourly_cost_cents": 60000,
            "currency": "INR",
        },
    )
    for person in kinds["employee"]:
        employee = person["id"]
        key = f"calendar-{employee}"
        world.add(
            key,
            "work_calendar",
            {
                "employee_id": employee,
                "start": start.isoformat(),
                "end": end.isoformat(),
                "holidays": sorted(holidays),
                "annual_carry_days": 0,
                "leave_ids": leaves[employee],
            },
        )
        world.link(key, employee, "employee")
        for leave in leaves[employee]:
            world.link(key, leave, "leave")
    for row in kinds["assignment"]:
        data = row["data"]
        employee = data["employee_id"]
        for index in range(4):
            first = today - timedelta(days=28 - index * 7)
            # A rolling seven-day span keeps its own identity on every later publication.
            week, weekday = divmod((first - anchor).days + 28, 7)
            recorded = sum(hours[employee, (first + timedelta(days=i)).isoformat()] for i in range(7))
            # A historical planning overload need not imply extra hours actually worked.
            planned = 44 if employee == "employee-007" and week % 4 < 3 else data["hours_week"]
            key = f"week-{row['id']}-{week}" + (f"-day{weekday}" if weekday else "")
            world.add(
                key,
                "work_week",
                {
                    "assignment_id": row["id"],
                    "employee_id": employee,
                    "project_id": data["project_id"],
                    "start": first.isoformat(),
                    "end": (first + timedelta(days=6)).isoformat(),
                    "allocated_hours": planned,
                    "billable_hours": max(0, min(planned, recorded) - 2 - week % 2),
                    "approved": True,
                },
                row["client_id"],
            )
            world.link(key, row["id"], "assignment")

    for index, project in enumerate(kinds["project"], 1):
        pid = project["id"]
        plan = project["data"]
        # Separate synthetic booking and planning inputs, independent of employee salaries.
        plan.update(
            {
                2: {"fixed_scope": True, "fixed_deadline": True},
                3: {"mixed_delivery": True},
                4: {"fixed_scope": True, "fixed_deadline": True, "verification_required": True},
                5: {"delivery_type": "support"},
            }.get(index, {})
        )
        key = f"review-{pid}"
        tasks = [r for r in kinds["task"] if r["data"]["project_id"] == pid]
        for offset, task in enumerate(tasks):
            data = task["data"]
            opened = date.fromisoformat(data["opened_on"])
            data["started_on"] = (opened + timedelta(days=1 + offset % 3)).isoformat()
            # Plant dated transitions in the synthetic source, never infer them from status at read time.
            if data["status"] == "blocked":
                data["blocked_on"] = (opened + timedelta(days=4)).isoformat()
            elif offset % 8 == 1:
                data["first_closed_on"] = (opened + timedelta(days=4)).isoformat()
                data["reopened_on"] = (opened + timedelta(days=5)).isoformat()
            data["baseline_due"] = (opened + timedelta(days=13)).isoformat()
            data["baseline_cost_cents"] = (45000 + 1000 * index) * 100
            world.link(key, task["id"], "work_package")
        plan["actual_cost_cents"] = (1250000 + index * 35000) * 100
        world.add(
            key,
            "project_review",
            {
                "project_id": pid,
                "as_of": today.isoformat(),
                "approved": True,
                "currency": "INR",
                "task_ids": [task["id"] for task in tasks],
                "task_points": {task["id"]: task["data"]["points"] for task in tasks},
                "booked_services_cents": (1200000 + index * 35000) * 100,
                "booked_platform_cents": 50000 * 100,
                "delivered_loc": 4000 + index * 500,
                "verified_defects": (index * 3) % 8,
                "estimate": {
                    "size_kloc": 8 + index,
                    "coefficient": 2.94,
                    "base_exponent": 0.91,
                    "scale_factors": [3.72, 3.04, 4.24, 3.29, 4.68],
                    "effort_multipliers": [1.0] * 17,
                },
            },
            project["client_id"],
        )
        world.link(key, pid, "project")
