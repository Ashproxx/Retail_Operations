"""Compare visible HTTP answers and citations with synthetic SQLite rows across three clients."""

import argparse
import json
import sqlite3
from collections import Counter
from contextlib import closing
from datetime import date, timedelta
from statistics import mean

from tests.platform.phase6_lab import lab

DAY = date(2026, 12, 1)


def expected_fields(db, client, project):
    """Compute expectations directly without importing any specialist or report calculations."""
    records = {}
    for key, kind, data in db.execute(
        "SELECT id,kind,data FROM world_records WHERE client_id=? "
        "AND json_extract(data, '$.project_id')=? AND kind IN ('ticket','task','assignment')",
        (client, project),
    ):
        records.setdefault(kind, {})[key] = json.loads(data)
    people = {r["employee_id"] for r in records["assignment"].values()}
    working = {
        (DAY + timedelta(days=i)).isoformat() for i in range(7) if (DAY + timedelta(days=i)).weekday() < 5
    }
    holidays, leave = set(), set()
    for kind, data in db.execute(
        "SELECT kind,data FROM world_records WHERE kind IN ('work_calendar','leave')"
    ):
        row = json.loads(data)
        person = row["employee_id"]
        if person not in people:
            continue
        if kind == "work_calendar":
            holidays.update((person, day) for day in row["holidays"])
        elif row["status"] == "approved":
            leave.update((person, day) for day in working if row["start"] <= day <= row["end"])
    daily = [
        sum((person, day) not in holidays | leave for person in people)
        for day in working
        if any((person, day) not in holidays for person in people)
    ]
    tasks = records["task"]
    completed = [
        (date.fromisoformat(t["closed_on"]) - date.fromisoformat(t["opened_on"])).days
        for t in tasks.values()
        if t["status"] == "done"
    ]
    tickets = records["ticket"]
    unresolved = [t for t in tickets.values() if t["status"] != "resolved"]
    yield (
        "employees",
        "How many staff are available after approved leave?",
        {
            "roster_count": len(people),
            "approved_leave_workdays_next_7": len(leave - holidays),
            "min_available_people_next_7": min(daily, default=None),
            "max_available_people_next_7": max(daily, default=None),
        },
        {"staff": people},
    )
    yield (
        "projects",
        "Show project lead time",
        {
            "mean_lead_days": mean(completed) if completed else None,
            "overdue_open_tasks": sum(
                t["status"] != "done" and t["baseline_due"] < DAY.isoformat() for t in tasks.values()
            ),
        },
        {"records": set(tasks)},
    )
    yield (
        "clients",
        "How many support tickets have passed their SLA due date?",
        {
            "open_tickets": len(unresolved),
            "overdue_tickets": sum(t["sla_due"] < DAY.isoformat() for t in unresolved if t.get("sla_due")),
        },
        {"tickets": set(tickets)},
    )


def sales(db, client, sku, location):
    stock_id, on_hand = db.execute(
        "SELECT id,json_extract(data,'$.on_hand') FROM world_records WHERE client_id=? AND kind='stock' "
        "AND json_extract(data,'$.sku_id')=? AND json_extract(data,'$.location_id')=?",
        (client, sku, location),
    ).fetchone()
    rows = db.execute(
        "SELECT day,quantity,revenue_cents FROM world_sales WHERE sku_id=? AND location_id=? "
        "AND day>=? AND day<? ORDER BY day",
        (sku, location, (DAY - timedelta(days=14)).isoformat(), DAY.isoformat()),
    ).fetchall()
    if len({row[0] for row in rows}) != 14:
        raise ValueError("Expected two complete weeks of synthetic sales.")
    values = {"on_hand": on_hand}
    for index, measure in enumerate(("quantity", "revenue_cents"), start=1):
        prior = sum(r[index] for r in rows[:7])
        current = sum(r[index] for r in rows[7:])
        values[measure + "_last_7d"] = current
        values[measure + "_change_7d"] = current - prior
        values[measure + "_change_pct_7d"] = round(100 * (current - prior) / prior, 2) if prior else None
    citations = {"stock": {stock_id}, "sales": {f"sale:{sku}:{location}:{row[0]}" for row in rows}}
    return "inventory", "Compare sales over the last seven days.", values, citations


def evaluate(*, ollama=False):
    routes, failures, totals = Counter(), [], Counter()
    with (
        lab(ollama=ollama) as (ask, snapshot),
        closing(sqlite3.connect(snapshot.as_uri() + "?mode=ro", uri=True)) as db,
    ):

        def check(scope, name, message, expected, citations):
            result = ask(dict(scope, message=message, session_id=f"answers-{totals['answers']}"))
            routes[result.routing] += 1
            totals["answers"] += 1
            issues = []
            if result.status != "success" or list(result.results) != [name] or result.selection != scope:
                issues.append("status, specialist or selection")
            if "SYNTHETIC" not in result.answer or DAY.isoformat() not in result.answer:
                issues.append("date or disclosure")
            claims = {c.id: c for c in result.claims}
            for key, value in expected.items():
                totals["fields"] += 1
                claim = claims.get(f"{name}.{key}")
                if (
                    not claim
                    or claim.value != value
                    or claim.text + " [" + ", ".join(claim.sources) + "]" not in result.answer
                    or f"{key}: {value if value is not None else 'insufficient data'} (" not in claim.text
                ):
                    issues.append(key)
            for key, ids in citations.items():
                totals["citation_groups"] += 1
                source = result.sources.get(f"{name}/{key}")
                if not source or not ids.issubset(source.record_ids):
                    issues.append(key + " citation")
            if issues:
                failures.append([totals["answers"], name, issues])

        for n in range(1, 4):
            client, project = f"client-{n}", f"project-{n}"
            for case in expected_fields(db, client, project):
                check(dict(client_id=client, project_id=project), *case)
            for index in (n, n + 3):
                sku, location = f"sku-{index:03}", f"location-{2 + (index - 1) % 2}"
                check(
                    dict(client_id=client, sku_id=sku, location_id=location),
                    *sales(db, client, sku, location),
                )
    return {
        "scope": "Developer-authored synthetic HTTP checks against raw records, without human quality grades",
        "checked": totals,
        "routing": routes,
        "failures": failures,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ollama", action="store_true")
    args = parser.parse_args()
    report = evaluate(ollama=args.ollama)
    print(json.dumps(report, indent=2))
    if (
        report["failures"]
        or report["routing"]["local_rules_fallback"]
        or (args.ollama and not report["routing"]["local_model"])
    ):
        raise SystemExit(1)
