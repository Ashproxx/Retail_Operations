"""Compound support and delivery questions keep both independently authorized readers."""

from unittest.mock import AsyncMock

import pytest

from app.api.schemas import Role
from app.llm.client import ModelReply
from app.specialists.routing import local_intent
from app.specialists.supervisor_contracts import Intent, Question
from tests.platform.test_inventory_specialist import candidate as candidate
from tests.platform.test_supervisor import ctx, run
from tests.platform.test_supervisor import setup as setup
from tests.platform.test_supervisor_portfolio import memory as memory

MESSAGE = "Show tickets and delivery risks."


@pytest.mark.parametrize("project", [None, "project-1"])
@pytest.mark.parametrize("model_enabled", [False, True])
def test_delivery_risks_and_tickets_keep_both_cited_results(setup, project, model_enabled):
    supervisor, _ = setup
    if model_enabled:
        supervisor.model = AsyncMock()
        supervisor.model.structured.return_value = ModelReply(Intent(agents=["clients"]))
    query = Question(message=MESSAGE, client_id="client-1", project_id=project)
    answer = run(supervisor, query, ctx(Role.ANALYST))
    assert answer.status == "success" and answer.plan == ["projects", "clients"]
    assert answer.routing == "local_rules"
    if model_enabled:
        supervisor.model.structured.assert_not_awaited()
    assert {step.agent: step.status for step in answer.steps} == {"projects": "success", "clients": "success"}
    risk = "projects.highest_open_risk_score" if project else "projects.portfolio_rag"
    for key in ("clients.open_tickets", risk):
        claim = next(claim for claim in answer.claims if claim.id == key)
        assert claim.text in answer.answer
        assert claim.sources and all(answer.sources[source].record_ids for source in claim.sources)
    details = [c for c in answer.claims if c.id.startswith("projects.detail.")]
    assert details and all("highest open risk score" in c.text and c.text in answer.answer for c in details)


@pytest.mark.parametrize(
    "role,allowed,denied",
    [(Role.SUPPORT_AGENT, "clients", "projects"), (Role.HR_USER, "projects", "clients")],
)
def test_denied_reader_is_named_and_contributes_no_evidence(setup, role, allowed, denied):
    supervisor, _ = setup
    answer = run(supervisor, Question(message=MESSAGE, client_id="client-1"), ctx(role))
    assert answer.status == "partial" and set(answer.results) == {allowed}
    assert {step.agent: step.status for step in answer.steps} == {allowed: "success", denied: "denied"}
    assert f"{denied}: denied" in answer.answer
    assert {key.split("/")[0] for key in answer.sources} == {allowed}
    assert {claim.id.split(".")[0] for claim in answer.claims} == {allowed}


def test_delivery_subject_is_specific_to_project_risk():
    assert local_intent("Show delivery risk and the support backlog.").agents == ["projects", "clients"]
    assert local_intent("Show supplier delivery risks and tickets.").agents == ["inventory", "clients"]
    assert local_intent("Show tickets at risk.").agents == ["clients"]


def test_compound_follow_up_cannot_reuse_client_for_an_unresolved_name(memory):
    supervisor, _, _ = memory
    run(supervisor, Question(message="Show tickets for client-1."))
    unknown = run(supervisor, Question(message="And tickets and delivery risks for Moonbase?"))
    assert unknown.status == "clarification" and not unknown.steps and not unknown.sources
    answer = run(supervisor, Question(message="What about tickets and delivery risks?"))
    assert answer.status == "success" and answer.follow_up_used
    assert answer.selection == {"client_id": "client-1"} and answer.plan == ["projects", "clients"]


def test_standalone_support_backlog_does_not_require_a_ticket_id(setup):
    supervisor, _ = setup
    supervisor.model = AsyncMock()
    reply = run(supervisor, Question(message="Show the support backlog for client-1 project-1"))
    assert reply.status == "success" and "open_tickets:" in reply.answer
    supervisor.model.structured.assert_not_awaited()


def test_requested_changes_are_refused_before_dispatch(setup):
    supervisor, _ = setup
    for text in (
        "Set current stock to ten units.",
        "Please mark the selected support ticket as resolved.",
        "Show the inventory and update the on-hand quantity.",
        "Can you reopen ticket-002?",
    ):
        reply = run(supervisor, Question(message=text, client_id="client-1"))
        assert reply.status == "denied" and not reply.steps and not reply.results
    for text in ("Show stock", "How many tickets did we close?", "Weekly update for project-1"):
        reply = run(supervisor, Question(message=text, client_id="client-1"))
        assert reply.status != "denied"


def test_delivery_reader_failure_leaves_ticket_answer_intact(setup, monkeypatch):
    supervisor, _ = setup
    invoke = supervisor.registry.invoke

    def with_offline_projects(name, context, args):
        if name == "projects":
            raise RuntimeError("internal project error")
        return invoke(name, context, args)

    monkeypatch.setattr(supervisor.registry, "invoke", with_offline_projects)
    reply = run(supervisor, Question(message=MESSAGE, client_id="client-1"))
    assert reply.status == "partial" and set(reply.results) == {"clients"}
    assert "projects: unavailable" in reply.answer and "open_tickets:" in reply.answer
    assert "internal project error" not in reply.model_dump_json()


@pytest.mark.parametrize(
    "message,plan",
    [
        ("List tickets and units sold.", ["inventory", "clients"]),
        ("Show schedule performance and attendance.", ["employees", "projects"]),
    ],
)
def test_recognized_measurements_keep_compound_routes(setup, message, plan):
    supervisor, _ = setup
    supervisor.model = AsyncMock()
    reply = run(
        supervisor,
        Question(
            message=message,
            client_id="client-1",
            project_id="project-1",
            sku_id="sku-001",
            location_id="location-2",
        ),
    )
    assert reply.status == "success" and reply.plan == plan
    supervisor.model.structured.assert_not_awaited()


def test_missing_project_or_conversation_comparison_cannot_fall_back_to_an_overview(setup):
    supervisor, _ = setup
    supervisor.model = AsyncMock()
    for text in (
        "Show deadlines on the project I selected.",
        "What changed since our last chat?",
        "Show the chosen project milestones.",
    ):
        answer = run(supervisor, Question(message=text, client_id="client-1"))
        assert answer.status == "clarification" and not answer.steps and not answer.sources
    supervisor.model.structured.assert_not_awaited()


def test_compound_stock_and_dated_attendance_have_independent_sources(setup):
    supervisor, _ = setup
    request = Question(
        message="Show stock against the reorder point and yesterday's staff attendance.",
        client_id="client-1",
        project_id="project-1",
        sku_id="sku-001",
        location_id="location-2",
    )
    answer = run(supervisor, request)
    assert answer.status == "success" and answer.plan == ["inventory", "employees"]
    assert "attendance_hours_yesterday:" in answer.answer and "2026-11-30" in answer.answer
    assert "recorded_attendance_hours:" not in answer.answer
    assert "reorder_point:" in answer.answer
    partial = run(supervisor, request, ctx(Role.HR_ADMIN))
    assert partial.status == "partial" and set(partial.results) == {"employees"}
    assert "inventory: denied" in partial.answer


def test_attendance_does_not_enable_unverified_previous_day_sales(setup):
    supervisor, _ = setup
    reply = run(
        supervisor, Question(message="Show yesterday's staff attendance and sales.", client_id="client-1")
    )
    assert reply.status == "clarification" and "sales separately" in reply.answer
    assert not reply.steps and not reply.sources
