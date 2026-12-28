"""Task timeline and approved, reconciled work-package values."""

from datetime import date
from statistics import mean

from app.specialists.contracts import EvidenceRow
from app.specialists.workforce import matches_ids, valid_day


def task_history(tasks, today, rows, metric):
    lead, cycle, delays = [], [], []
    complete = bool(tasks)
    baseline = bool(tasks)
    starts_known = True
    for row in sorted(tasks, key=lambda r: r["id"]):
        t = row["data"]
        opened, started, closed, due = (
            t.get(k) for k in ("opened_on", "started_on", "closed_on", "baseline_due")
        )
        done = t.get("status") == "done"
        if not (
            t.get("status") in {"done", "blocked", "open", "in_progress"}
            and valid_day(opened)
            and opened <= today
            and (valid_day(closed) and opened <= closed <= today if done else closed is None)
        ):
            complete = False
            continue
        events = [("opened", opened)]
        end = closed or today
        if valid_day(started) and opened <= started <= end:
            events.append(("started", started))
            if done:
                cycle.append((date.fromisoformat(end) - date.fromisoformat(started)).days)
        elif done:
            starts_known = False
        if "reopened_on" in t or "first_closed_on" in t:
            first, reopened = t.get("first_closed_on"), t.get("reopened_on")
            if not (valid_day(first) and valid_day(reopened) and events[-1][1] <= first < reopened <= end):
                complete = False
                continue
            events.extend([("closed", first), ("reopened", reopened)])
        if "blocked_on" in t:
            blocked = t["blocked_on"]
            if not (valid_day(blocked) and events[-1][1] <= blocked <= end):
                complete = False
                continue
            events.append(("blocked", blocked))
        if done:
            events.append(("closed", closed))
            lead.append((date.fromisoformat(end) - date.fromisoformat(opened)).days)
        if valid_day(due) and due >= opened:
            if not done:
                delays.append(max(0, (date.fromisoformat(today) - date.fromisoformat(due)).days))
        else:
            baseline = False
        for event, day in events:
            rows.append(
                EvidenceRow(
                    kind="task_event",
                    fields=dict(task_id=row["id"], event=event, date=day),
                    sources=["records"],
                )
            )
    metric(
        "mean_lead_days", mean(lead) if complete and lead else None, "days from opening to closing", "records"
    )
    metric(
        "mean_cycle_days",
        mean(cycle) if complete and starts_known and cycle else None,
        "days from start to closing",
        "records",
    )
    overdue = sum(d > 0 for d in delays) if baseline and complete else None
    metric("overdue_open_tasks", overdue, "unfinished tasks past baseline due date", "records")
    metric(
        "max_delay_days",
        max(delays, default=0) if overdue is not None else None,
        "days past due for unfinished work",
        "records",
    )
    return complete, baseline, overdue


def money(value):
    return type(value) is int and value >= 0


def project_values(project, reviews, tasks, today, baseline, metric, rows):
    review = reviews[0]["data"] if len(reviews) == 1 else {}
    services = review.get("booked_services_cents")
    platform = review.get("booked_platform_cents")
    pv = ev = ac = None
    if (
        review.get("approved") is True
        and review.get("currency") == "INR"
        and review.get("as_of") == today
        and tasks
        and matches_ids(review.get("task_ids"), tasks)
        and money(services)
        and money(platform)
        and money(project.get("actual_cost_cents"))
        and services + platform == project["actual_cost_cents"]
    ):
        ac = services + platform
        rows.append(
            EvidenceRow(
                kind="cost_review",
                fields=dict(
                    review_id=reviews[0]["id"], date=today, services_paise=services, platform_paise=platform
                ),
                sources=["records", "project"],
            )
        )
        packages = [r["data"] for r in tasks]
        if baseline and all(money(t.get("baseline_cost_cents")) for t in packages):
            pv = sum(t["baseline_cost_cents"] for t in packages if t["baseline_due"] <= today)
            ev = sum(t["baseline_cost_cents"] for t in packages if t["status"] == "done")
    for key, value in (("planned_value", pv), ("earned_value", ev), ("actual_cost", ac)):
        metric(key, value, "INR paise", "project", "records")
    metric("spi", ev / pv if pv else None, "EV / PV", "project", "records")
    metric("cpi", ev / ac if ac and ev is not None else None, "EV / AC", "project", "records")
