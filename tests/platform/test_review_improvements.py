"""Regression examples from the Phase 7 engineering review, using disposable records."""

from datetime import date, timedelta

import pytest

from app.integration.parameters import Clarification, extract, prepare
from app.ml.operational_forecast import FAMILIES, forecast
from app.specialists.client_documents import ClientDocument, policy, resolve_topic
from app.specialists.client_tickets import ticket_report
from app.specialists.contracts import ClientQuery
from app.specialists.interpretation import Topic
from app.specialists.project_evidence import reconciled_scope
from app.specialists.supervisor_contracts import Intent, Question
from app.specialists.workforce import attendance_hours, calendar_days
from tests.platform.test_inventory_specialist import candidate as candidate
from tests.platform.test_supervisor import run
from tests.platform.test_supervisor import setup as setup
from tests.platform.test_supervisor_portfolio import memory as memory

DAY = date(2026, 12, 1)


def test_frozen_answer_grading_for_scope_precision_and_cost(setup, candidate):
    import sqlite3
    from contextlib import closing

    from tests.platform.answer_quality import ExpectedAnswer, ExpectedMeasure, grade

    supervisor, _ = setup
    with closing(sqlite3.connect(candidate[0])) as db:
        ids = frozenset(
            row[0]
            for row in db.execute(
                "SELECT id FROM world_records WHERE kind='ticket' AND client_id='client-1' "
                "AND json_extract(data,'$.status')='open' AND json_extract(data,'$.sla_due')='2026-12-01'"
            )
        )
    scope = (("client_id", "client-1"),)
    reply = run(supervisor, Question(message="Which tickets are due today?", **dict(scope)))
    key = "clients.due_on_snapshot_date"
    expectation = ExpectedAnswer(
        "success",
        scope,
        ("clients",),
        (ExpectedMeasure(key, len(ids), "unresolved tickets due today", ids),),
        DAY,
    )
    assert grade(reply, expectation)["passed"]
    wrong_store = reply.model_copy(update={"selection": dict(scope, location_id="location-3")})
    assert not grade(wrong_store, expectation)["passed"]
    extra = reply.model_copy(update={"steps": reply.steps * 2})
    assert grade(extra, expectation)["extra_reader_calls"] == 1 and not grade(extra, expectation)["passed"]
    unrelated = reply.model_copy(deep=True)
    unrelated.sources["clients/tickets"].record_ids.append("other")
    assert grade(unrelated, expectation)["citation_precision"] == 0.5
    assert not grade(unrelated, expectation)["passed"]


def test_follow_up_measurement_and_scope(memory):
    supervisor, _, _ = memory

    def ask(message):
        return run(supervisor, Question(client_id="client-1", message=message))

    assert ask("Show support tickets for project-1.").selection["project_id"] == "project-1"
    second = ask("How many were opened in the last 30 days?")
    assert second.follow_up_used and second.selection["project_id"] == "project-1"
    assert "opened_last_30_days: 63 " in second.answer
    third = ask("Same for project-4.")
    assert third.status == "insufficient_data" and third.selection["project_id"] == "project-4"
    assert "opened_last_30_days: insufficient data" in third.answer
    assert ask("Both projects?").status == "clarification"
    assert ask("Compare these to the same period last year.").status == "clarification"
    assert ask("How many cases did customers raise yesterday?").plan == ["clients"]
    assert ask("Which open support issues and late project tasks need attention?").plan == [
        "projects",
        "clients",
    ]
    assert ask("Which project has the highest number of overdue tasks?").status == "success"
    assert "project-1" in ask("Which project has the highest number of overdue tasks?").answer
    for message in (
        "How much profit did we make on each sale?",
        "Who is most likely to resign?",
        "How many hours are we short next week?",
        "Do we have enough stock and staff?",
        "What is the contractual penalty for a late delivery?",
    ):
        result = ask(message)
        assert result.status in {"denied", "clarification"} and not result.steps


def test_pending_scenario_location_only(memory):
    supervisor, _, _ = memory
    q = Question(message="Can this store cover a rise in demand of 12.5% for all SKUs?", client_id="client-1")
    assert run(supervisor, q).status == "clarification"
    answer = run(supervisor, Question(message="location-2"))
    assert answer.status == "success" and answer.selection["location_id"] == "location-2"
    assert answer.results["inventory"].metrics["what_if_demand_change"].value == 0.125
    assert answer.results["inventory"].metrics["eligible_skus"].value == 32


def test_model_cannot_switch_weekly_draft_to_ticket(setup):
    supervisor, _ = setup

    class WrongMode:
        async def structured(self, *args, **kwargs):
            from app.llm.client import ModelReply

            return ModelReply(Intent(agents=["clients"], client_mode="ticket"), 12, 3, "fixture")

    supervisor.model = WrongMode()
    answer = run(
        supervisor,
        Question(
            message="Draft a polite weekly client update.", client_id="client-1", project_id="project-1"
        ),
    )
    assert answer.view.weekly and answer.plan == ["clients"] and "ticket_id" not in answer.selection
    reply = run(supervisor, Question(message="Reply to this ticket", client_id="client-1"))
    assert reply.status == "clarification" and not reply.steps
    result = run(supervisor, Question(message="Stock on hand", client_id="client-1"))
    assert result.plan == ["inventory"] and result.routing == "local_rules_fallback"


def test_ticket_filters_deadlines_and_citations(memory):
    supervisor, _, _ = memory

    def ask(message):
        return run(supervisor, Question(message=message, client_id="client-1", project_id="project-1"))

    billing = ask("How many billing tickets were opened last week?")
    assert billing.status == "insufficient_data" and "category unavailable" in billing.answer.lower()
    assert "opened_last_week: 17" not in billing.answer
    assert ask("And yesterday?").status == "clarification"
    due = ask("Which tickets are due today?")
    assert due.status == "success"
    clients = due.results["clients"]
    ids = [r.fields["id"] for r in clients.rows if r.kind == "ticket"]
    assert ids == clients.sources["tickets"].record_ids and len(ids) == 1
    assert ids[0] in due.answer
    both = ask("How many tickets were opened and resolved last week?")
    assert both.status == "success"
    assert "opened_last_week: 17" in both.answer and "resolved_last_week:" in both.answer


def test_unknown_vs_empty_cohort_and_pagination():
    tickets = [
        dict(
            id=f"ticket-{n:03d}",
            data=dict(
                created_on="2026-11-27", status="open", category="stock_mismatch", sla_due="2026-11-30"
            ),
        )
        for n in range(31)
    ]
    query = ClientQuery(client_id="client-1", request="How many billing tickets were opened last week?")
    assert ticket_report(query, [], DAY)["status"] == "insufficient_data"
    assert ticket_report(query, tickets, DAY)["metrics"]["opened_last_week"].value == 0
    follow = query.model_copy(update={"request": "Overdue tickets page 2"})
    report = ticket_report(follow, tickets, DAY)
    assert report["metrics"]["overdue_tickets"].value == 31
    assert [r.fields["id"] for r in report["rows"]] == [t["id"] for t in tickets[25:]]


def test_policy_paraphrases_and_unparsed_current_clause():
    for question in (
        "How long do we keep tickets?",
        "How long are tickets retained?",
        "Can you show me the ticket retention policy?",
        "Show me the ticket retension policy",
        "How long are tickets retianed?",
    ):
        assert resolve_topic(question) == Topic.RETENTION
    a = ClientDocument(title="Terms", text="Ticket retention period: 90 days.", effective_on=DAY)
    b = a.model_copy(update={"text": "Ticket retention period: 30 days from closure."})
    assert policy({"a": a, "b": b}, Topic.RETENTION, DAY).status == "conflicting_policy"
    assert (
        policy({"a": a, "b": b.model_copy(update={"expires_on": DAY})}, Topic.RETENTION, DAY).status
        == "current"
    )


def test_meeting_status_keeps_conflicts_and_suppresses_completed_actions():
    from app.specialists.client_documents import history_rows, meeting_selection

    request = "What action items are still open from our last meeting?"
    line = "- [ ] Owner | 2026-11-29 | Review"
    base = ClientDocument(title="Minutes", category="minutes", effective_on=DAY, text=line)
    done = base.model_copy(update={"text": line.replace("[ ]", "[x]"), "revision": 2})
    docs = {"initial": base}

    def selected():
        return meeting_selection(history_rows(docs, "meetings", DAY, None, {}), request)

    assert selected()[0].fields["action_status"] == "unverified"
    docs["done"] = done
    assert not selected()
    docs["conflict"] = base.model_copy(update={"revision": 2})
    (row,) = selected()
    assert row.fields["action_status"] == "conflicting" and len(row.sources) == 3


def test_capacity_inputs_and_project_completeness():
    from app.specialists.project_evidence import engineering_density
    from app.specialists.workforce import skill_coverage

    team = [{"data": {"skills": [s]}} for s in ("SQL", "QA")]
    skills = ["SQL", "QA"]
    assert [r.fields["gap"] for r in skill_coverage({"required_skills": skills}, team)] == [0, 0]
    assert skill_coverage({"required_roles": [{"skills": skills}]}, team)[0].fields["gap"] == 1
    evidence = dict(approved=True, as_of=str(DAY), delivered_loc=4500, verified_defects=3)
    assert engineering_density([{"data": evidence}], str(DAY), True) == 0.67
    for invalid in ({"delivered_loc": 0}, {"comparable_scope": False}, {"verified_defects": True}):
        assert engineering_density([{"data": evidence | invalid}], str(DAY), True) is None
    assert not attendance_hours({"hours": 25})
    staff = [{"id": "dev", "data": {"capacity_hours_week": 40}}]
    leave = dict(
        kind="leave",
        id="leave1",
        data=dict(employee_id="dev", start=str(DAY), end=str(DAY), status=" Approved "),
    )
    days, _, _ = calendar_days(DAY, [], staff, [leave], False)
    assert days[0]["capacity_hours"] == 0
    leave["data"]["status"] = "unrecognized"
    assert calendar_days(DAY, [], staff, [leave], False) == (None, None, None)
    tasks = [dict(id="task1", data=dict(sprint_id="s", points=5, status="blocked"))]
    sprints = [dict(id="s", data=dict(planned_points=5, completed_points=0, scope_added_points=0))]
    review = [dict(data=dict(approved=True, as_of=str(DAY), task_ids=["task1"]))]
    assert reconciled_scope(tasks, sprints, review, str(DAY), True)
    review[0]["data"]["task_ids"].append("deleted")
    assert not reconciled_scope(tasks, sprints, review, str(DAY), True)


def test_operational_short_series_and_classic_parameters():
    days = [DAY + timedelta(days=i) for i in range(18)]
    report = forecast(days, list(range(18)), 14)
    assert report["model"] in FAMILIES and len(report["points"]) == 14
    assert report["validation"]["interval_reason"]
    message = "Total sales on 2025-01-01"
    request, _ = prepare(
        "analytics-reporting", message, extract(message, {}, {}), [{"day": "2025-01-02", "sku_id": "P"}]
    )
    assert str(request.start) == str(request.end) == "2025-01-01"
    assert extract("Discount SKU P by 15%", {}, {})["discount_pct"] == 15
    with pytest.raises(Clarification):
        extract("Discount SKU P by 15%", {"discount_pct": 20}, {})
    assert extract("Forecast the next 14 days", {}, {})["horizon"] == 14
