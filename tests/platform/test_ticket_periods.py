"""Check ticket periods against the dated records, including evidence shown on a cache hit."""

import sqlite3
from datetime import date

from app.api.schemas import Role
from app.specialists.merge import requested_metrics
from app.specialists.supervisor_contracts import Question
from app.specialists.ticket_periods import ticket_opening_metrics, ticket_period, ticket_period_follow_up
from tests.platform.test_inventory_specialist import candidate as candidate
from tests.platform.test_supervisor import ctx, question, run
from tests.platform.test_supervisor import setup as setup
from tests.platform.test_supervisor_portfolio import memory as memory


def test_ticket_openings_match_all_scoped_records_and_show_only_requested_period(setup, candidate):
    supervisor, _ = setup
    cases = [
        ("tickets opened in the last 30 days", "opened_last_30_days", "2026-11-01", "2026-11-30", 63),
        ("issues were opened this week", "opened_this_week", "2026-11-30", "2026-11-30", 2),
        ("tickets were created last week", "opened_last_week", "2026-11-23", "2026-11-29", 17),
        ("tickets were opened yesterday", "opened_yesterday", "2026-11-30", "2026-11-30", 2),
        ("tickets opened over the last seven days", "opened_last_7_days", "2026-11-24", "2026-11-30", 16),
    ]
    with sqlite3.connect(candidate[0]) as db:
        for phrase, key, start, end, count in cases:
            answer = run(supervisor, question(f"How many {phrase}?"))
            assert answer.status == "success" and answer.plan == ["clients"]
            expected = db.execute(
                "SELECT count(*) FROM world_records WHERE kind = 'ticket' AND client_id = 'client-1' "
                "AND json_extract(data, '$.project_id') = 'project-1' "
                "AND json_extract(data, '$.created_on') BETWEEN ? AND ?",
                (start, end),
            ).fetchone()[0]
            claim = next(c for c in answer.claims if c.id == f"clients.{key}")
            assert claim.value == expected == count and claim.sources == ["clients/tickets"]
            assert start in claim.text and end in claim.text and claim.text in answer.answer
            assert [
                c.id for c in answer.claims if c.id.startswith("clients.opened_") and c.text in answer.answer
            ] == [claim.id]


def test_period_only_followups_use_scoped_evidence_and_change_visible_count(memory):
    supervisor, _, _ = memory
    first = run(supervisor, question("How many issues opened this week?"))
    assert "opened_this_week: 2 " in first.answer
    for message, measurement in (
        ("What about the last 30 days?", "opened_last_30_days: 63 "),
        ("And yesterday?", "opened_yesterday: 2 "),
        ("Last week?", "opened_last_week: 17 "),
    ):
        answer = run(supervisor, Question(message=message))
        assert answer.follow_up_used and answer.selection == first.selection
        assert answer.steps[0].cached and measurement in answer.answer
        assert "opened_this_week:" not in answer.answer
    unsupported = run(supervisor, Question(message="And the last 90 days?"))
    assert unsupported.status == "clarification" and not unsupported.steps


def test_period_boundaries_across_year_and_observed_zero():
    opened = ["2025-12-04", "2025-12-05", "2025-12-28", "2025-12-29", "2026-01-04"]
    metrics = ticket_opening_metrics(date(2026, 1, 4), opened)
    assert metrics["opened_last_30_days"].value == 3
    assert metrics["opened_last_7_days"].value == 2
    assert metrics["opened_last_week"].value == 1
    assert metrics["opened_this_week"].value == 1
    assert metrics["opened_yesterday"].value == 0
    monday = ticket_opening_metrics(date(2026, 1, 5), opened)
    assert monday["opened_last_week"].value == 2
    assert monday["opened_this_week"].value is None
    assert "no completed days" in monday["opened_this_week"].unit
    assert all(metric.value is None for metric in ticket_opening_metrics(date(2026, 1, 4), []).values())


def test_unsupported_or_ambiguous_periods_clarify_without_tool_calls(setup):
    supervisor, _ = setup
    for phrase in (
        "last month",
        "in the last 14 days",
        "on 2026-11-22",
        "before yesterday",
        "this week and last week",
        "in the last 30 days including today",
        "",
    ):
        answer = run(supervisor, question(f"How many tickets opened {phrase}?"))
        assert answer.status == "clarification" and not answer.steps and not answer.results
        assert "30 days" in answer.answer


def test_period_aliases_and_only_ticket_opening_questions():
    for phrase, key in (
        ("previous day", "opened_yesterday"),
        ("since Monday", "opened_this_week"),
        ("the previous calendar week", "opened_last_week"),
        ("the past 7 completed days", "opened_last_7_days"),
        ("the past thirty days", "opened_last_30_days"),
    ):
        assert ticket_period(f"New issues for {phrase}?") == (key, None)
        assert ticket_period_follow_up(f"What about {phrase}?") == (key, None)
    assert ticket_period_follow_up("What about sales last week?") == (None, None)
    for text in (
        "Tickets overdue yesterday",
        "When was ticket-001 opened?",
        "When was this ticket created?",
        "Open tickets",
        "Issues resolved yesterday",
        "Sales last week",
    ):
        assert ticket_period(text) == (None, None)
        assert not any(key.startswith("clients.opened_") for key in requested_metrics(text))


def test_period_question_respects_missing_data_and_role_boundaries(setup):
    supervisor, _ = setup
    message = "How many tickets opened in the last 30 days?"
    empty = run(supervisor, question(message, project_id="project-4"))
    assert empty.status == "insufficient_data"
    assert "opened_last_30_days: insufficient data" in empty.answer
    denied = run(supervisor, question(message), ctx(Role.HR_ADMIN))
    assert denied.status == "denied" and not denied.results and not denied.sources


def test_ticket_selection_change_never_guesses_a_period(memory):
    supervisor, _, _ = memory
    first = run(supervisor, question("How many tickets opened this week?"))
    assert "opened_this_week: 2 " in first.answer
    reply = run(supervisor, Question(message="project-4"))
    assert reply.status == "clarification" and "period" in reply.answer and not reply.steps
