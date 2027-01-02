"""Calendar and weekly allocations from the selected roster only."""

from collections import defaultdict
from datetime import date, timedelta
from math import isfinite

from app.specialists.contracts import EvidenceRow


def valid_day(value):
    try:
        return date.fromisoformat(value).isoformat() == value
    except (TypeError, ValueError):
        return False


def matches_ids(ids, rows):
    return (
        isinstance(ids, list)
        and all(isinstance(v, str) for v in ids)
        and sorted(ids) == sorted(row["id"] for row in rows)
    )


def hours(value):
    return type(value) in (int, float) and isfinite(value) and value >= 0


def attendance_hours(record):
    value = record.get("hours")
    return hours(value) and value <= 24


def capacity_period(today, metric):
    metric("capacity_start", today.isoformat(), "first day included", "calendar")
    metric("capacity_end", (today + timedelta(days=6)).isoformat(), "last day included", "calendar")


def skill_coverage(project, staff):
    """A skill set is required on a single person only for an explicit combined role."""
    duties = project.get("required_roles")
    if duties is None:
        required = project.get("required_skills")
        if not isinstance(required, list):
            return None
        duties = [{"skills": [skill]} for skill in required]
    if not isinstance(duties, list) or not duties:
        return None
    rows = []
    for duty in duties:
        if not isinstance(duty, dict):
            return None
        skills = duty.get("skills")
        needed = duty.get("people", 1)
        if (
            not isinstance(skills, list)
            or not skills
            or not all(isinstance(s, str) and s.strip() for s in skills)
            or type(needed) is not int
            or needed < 1
        ):
            return None
        covered = sum(set(skills).issubset(person["data"]["skills"]) for person in staff)
        rows.append(
            EvidenceRow(
                kind="skill_duty",
                fields=dict(
                    duty=" + ".join(skills), required=needed, listed=covered, gap=max(0, needed - covered)
                ),
                sources=["staff", "records"],
            )
        )
    return rows


def calendar_days(today, assignments, staff, observations, require_calendar):
    unknown = None, None, None
    week = [(today + timedelta(days=i)).isoformat() for i in range(7)]
    weekdays = {d for d in week if date.fromisoformat(d).weekday() < 5}
    capacity = {r["id"]: r["data"].get("capacity_hours_week") for r in staff}
    if not all(map(hours, capacity.values())):
        return unknown
    planned = defaultdict(float)
    for row in assignments:
        data = row["data"]
        if data.get("employee_id") not in capacity or not hours(data.get("hours_week")):
            return unknown
        planned[data["employee_id"]] += data["hours_week"]
    observed = defaultdict(list)
    for row in observations:
        observed[row["data"].get("employee_id")].append(row)
    absence = set()
    holiday = set()
    for person in capacity:
        records = observed[person]
        calendars = [r["data"] for r in records if r["kind"] == "work_calendar"]
        leaves = [r for r in records if r["kind"] == "leave"]
        if not records:
            return unknown
        if require_calendar or calendars:
            if len(calendars) != 1:
                return unknown
            c = calendars[0]
            if not (
                valid_day(c.get("start"))
                and valid_day(c.get("end"))
                and c["start"] <= week[0]
                and c["end"] >= week[-1]
                and isinstance(c.get("holidays"), list)
                and all(map(valid_day, c["holidays"]))
                and matches_ids(c.get("leave_ids"), leaves)
            ):
                return unknown
            holiday.update((person, d) for d in weekdays.intersection(c["holidays"]))
        for row in leaves:
            leave = row["data"]
            status = leave.get("status")
            if not isinstance(status, str):
                return unknown
            status = status.strip().casefold()
            if status in {"pending", "rejected", "cancelled", "canceled", "denied", "withdrawn"}:
                continue
            if status != "approved":
                return unknown
            if (
                not valid_day(leave.get("start"))
                or not valid_day(leave.get("end"))
                or leave["end"] < leave["start"]
            ):
                return unknown
            absence.update((person, d) for d in weekdays if leave["start"] <= d <= leave["end"])
    absence -= holiday
    daily = []
    for day in week:
        closed = sum((p, day) in holiday for p in capacity)
        available = [
            p for p in capacity if day in weekdays and (p, day) not in absence and (p, day) not in holiday
        ]
        daily.append(
            dict(
                date=day,
                working_day=day in weekdays and closed < len(capacity),
                holiday_people=closed,
                available_people=len(available),
                # Cap each person's hours first. Prorate once to avoid summing fractional days.
                capacity_hours=sum(capacity[p] for p in available) / 5,
                assigned_capacity_hours=sum(min(capacity[p], planned[p]) for p in available) / 5,
            )
        )
    return daily, planned, absence


def allocation_history(today, assignments, records):
    linked = {r["id"]: r["data"] for r in assignments}
    weeks = defaultdict(list)
    for row in records:
        if row["kind"] == "work_week" and valid_day(row["data"].get("start")):
            weeks[row["data"].get("start")].append(row["data"])
    result = []
    for i in range(4, 0, -1):
        first = today - timedelta(weeks=i)
        end = (first + timedelta(days=6)).isoformat()
        entries = weeks[first.isoformat()]
        if not entries or not matches_ids([e.get("assignment_id") for e in entries], assignments):
            continue
        if not all(
            e.get("approved") is True
            and e.get("end") == end
            and all(e.get(k) == linked[e["assignment_id"]][k] for k in ("employee_id", "project_id"))
            and hours(e.get("allocated_hours"))
            and hours(e.get("billable_hours"))
            and e["billable_hours"] <= e["allocated_hours"] <= 7 * 24
            for e in entries
        ):
            continue
        result.append(
            EvidenceRow(
                kind="allocation_week",
                fields=dict(
                    start=first.isoformat(),
                    end=end,
                    allocated_hours=sum(e["allocated_hours"] for e in entries),
                    billable_hours=sum(e["billable_hours"] for e in entries),
                ),
                sources=["records", "assignments"],
            )
        )
    return result
