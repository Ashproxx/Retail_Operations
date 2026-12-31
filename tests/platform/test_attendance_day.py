"""Check dated attendance against the scoped roster and its underlying records."""

import sqlite3
from contextlib import closing
from datetime import UTC, datetime

import pytest

from app.specialists.employees import EmployeeAgent
from app.specialists.merge import requested_metrics
from tests.platform.test_inventory_specialist import candidate as candidate
from tests.platform.test_operations_specialists import GRANTS, context, copy_candidate, workforce
from tests.platform.test_supervisor import question, run
from tests.platform.test_supervisor import setup as setup


def test_previous_day_attendance_matches_project_records_on_cache_hit(setup, candidate, monkeypatch):
    supervisor, _ = setup
    monkeypatch.setattr("app.specialists.supervisor.now_utc", lambda: datetime(2026, 12, 1, tzinfo=UTC))
    generic = run(supervisor, question("Show staff attendance."))
    assert "recorded_attendance_hours:" in generic.answer
    assert "attendance_hours_yesterday:" not in generic.answer
    with closing(sqlite3.connect(candidate[0])) as db:
        records = db.execute("""
            SELECT id, json_extract(data, '$.hours') FROM world_records
            WHERE kind='attendance' AND json_extract(data, '$.date')='2026-11-30'
              AND json_extract(data, '$.employee_id') IN (
                  SELECT json_extract(data, '$.employee_id') FROM world_records
                  WHERE kind='assignment' AND client_id='client-1'
                    AND json_extract(data, '$.project_id')='project-1')
            ORDER BY id
        """).fetchall()
    for message in (
        "Summarize yesterday’s staff attendance.",
        "What was the previous-day attendance?",
        "Show attendance hours for the previous day.",
    ):
        reply = run(supervisor, question(message))
        assert reply.plan == ["employees"] and reply.status == "success" and reply.steps[0].cached
        claim = next(c for c in reply.claims if c.id == "employees.attendance_hours_yesterday")
        assert records and claim.value == sum(value for _, value in records)
        assert "2026-11-30" in claim.text and claim.text in reply.answer
        assert "recorded_attendance_hours:" not in reply.answer
        assert "employees/previous_day" in claim.sources
        assert reply.sources["employees/previous_day"].record_ids == [key for key, _ in records]


def test_day_attaches_to_attendance_in_compound_questions():
    daily = "Compare the latest stock count with the reorder point and summarize yesterday's staff attendance"
    assert "employees.attendance_hours_yesterday" in requested_metrics(daily)
    assert "employees.recorded_attendance_hours" in requested_metrics(
        "Yesterday's sales and staff attendance"
    )


@pytest.mark.parametrize(
    "change, expected",
    [
        ("kind='archived' WHERE id='attendance-005-29'", None),
        ("kind='archived' WHERE kind='attendance'", None),
        ("data=json_set(data,'$.employee_id','employee-006') WHERE id='attendance-005-29'", None),
        ("data=json_set(data,'$.hours',NULL) WHERE id='attendance-005-29'", None),
        ("data=json_set(data,'$.hours',-1) WHERE id='attendance-005-29'", None),
        ("data=json_set(data,'$.hours',0) WHERE kind='attendance'", 0),
    ],
)
def test_previous_day_requires_one_valid_record_per_person(candidate, tmp_path, change, expected):
    altered = copy_candidate(candidate, tmp_path, lambda db: db.execute("UPDATE world_records SET " + change))
    with closing(EmployeeAgent(*altered, GRANTS)) as employees:
        result = employees.run(context(), workforce())
    assert result.metrics["attendance_hours_yesterday"].value == expected


def test_older_missing_attendance_does_not_invalidate_a_complete_day(candidate, tmp_path):
    with closing(EmployeeAgent(*candidate, GRANTS)) as employees:
        baseline = employees.run(context(), workforce()).metrics["attendance_hours_yesterday"]
    assert baseline.value is not None
    altered = copy_candidate(
        candidate,
        tmp_path,
        lambda db: db.execute("UPDATE world_records SET kind='archived' WHERE id='attendance-005-00'"),
    )
    with closing(EmployeeAgent(*altered, GRANTS)) as employees:
        result = employees.run(context(), workforce())
    assert result.metrics["attendance_hours_yesterday"] == baseline
    assert result.metrics["recorded_attendance_hours"].value is None
