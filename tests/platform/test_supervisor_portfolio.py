"""Client-wide arithmetic, ambiguous identity, persisted scope and conversation races."""

import asyncio
import hashlib
import json
import sqlite3
from datetime import UTC, datetime, timedelta
from math import ceil
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event

import pytest
from sqlalchemy import select, update

from app.api.schemas import Role
from app.core.exceptions import ComponentUnavailableError
from app.integration.repository import Repository, StateRow, owner
from app.services.database_service import Database
from app.specialists.contracts import InventoryQuery, ProjectQuery
from app.specialists.conversation import Conversation
from app.specialists.interpretation import Topic
from app.specialists.inventory import Inventory
from app.specialists.merge import project_velocities
from app.specialists.operations import Operations
from app.specialists.project_answers import project_details
from app.specialists.supervisor_contracts import Question
from tests.platform.test_inventory_specialist import candidate as candidate
from tests.platform.test_operations_specialists import copy_candidate
from tests.platform.test_supervisor import GRANTS, ctx, run
from tests.platform.test_supervisor import setup as setup


@pytest.fixture
def memory(setup, tmp_path):
    supervisor, events = setup
    database = Database("sqlite+pysqlite:///" + (tmp_path / "sessions.db").as_posix())
    repo = Repository(database)
    supervisor.conversation = Conversation(repo, supervisor.registry)
    yield supervisor, events, repo
    database.close()


def stock_total(path, location=None):
    with sqlite3.connect(path) as db:
        return db.execute(
            "SELECT COUNT(*), SUM(json_extract(data, '$.on_hand')) FROM world_records "
            "WHERE kind='stock' AND client_id='client-1' "
            "AND (? IS NULL OR json_extract(data, '$.location_id')=?)",
            (location, location),
        ).fetchone()


def test_client_only_executive_report_covers_whole_client_with_citations(setup, candidate):
    supervisor, events = setup
    result = run(supervisor, Question(message="Overall status for client-1"))
    assert result.status == "success" and len(result.results) == 4
    assert result.report_scope == "client_portfolio" and result.selection == {"client_id": "client-1"}
    inventory = result.results["inventory"]
    cells, units = stock_total(candidate[0])
    assert inventory.metrics["catalog_skus"].value == 64
    assert inventory.metrics["included_locations"].value == 3
    assert inventory.metrics["observed_stock_cells"].value == cells == 192
    assert inventory.metrics["on_hand"].value == units
    assert inventory.metrics["missing_stock_cells"].value == 0
    projects = result.results["projects"]
    assert projects.metrics["project_count"].value == 3
    assert {r.fields["project_id"] for r in projects.rows} == {"project-1", "project-4", "project-7"}
    assert "velocity" not in projects.metrics and "next_7_day_assigned_capacity" not in projects.metrics
    assert not any(c.id == "cross.capacity_gap" for c in result.claims)
    assert all(c.sources and all(s in result.sources for s in c.sources) for c in result.claims)
    assert len(events) == 5 and events[-1].final_status == "success"
    assert hashlib.sha256(candidate[0].read_bytes()).hexdigest() == candidate[1]


def test_portfolio_location_and_client_scope_apply_to_sums_and_sources(setup, candidate):
    supervisor, _ = setup
    result = run(supervisor, Question(message="inventory client-1"), ctx(Role.STORE_MANAGER))
    stock = result.results["inventory"]
    cells, units = stock_total(candidate[0], "location-2")
    assert stock.metrics["included_locations"].value == 1
    assert stock.metrics["observed_stock_cells"].value == cells == 64
    assert stock.metrics["on_hand"].value == units
    assert [r.fields["location_id"] for r in stock.rows] == ["location-2"]
    with sqlite3.connect(candidate[0]) as db:
        allowed = {r[0] for r in db.execute("SELECT id FROM world_records WHERE client_id='client-1'")}
    assert set(stock.sources["stock"].record_ids) <= allowed
    denied = run(supervisor, Question(message="inventory client-2"), ctx(Role.STORE_MANAGER))
    assert denied.status == "denied" and not denied.sources
    denied = run(supervisor, Question(message="inventory client-1 location-3"), ctx(Role.STORE_MANAGER))
    assert denied.status == "denied" and not denied.sources
    no_stores = ctx(Role.STORE_MANAGER).model_copy(update={"store_ids": []})
    assert run(supervisor, Question(message="inventory client-1"), no_stores).status == "denied"


@pytest.mark.parametrize("damage", ["missing", "stale", "null", "negative", "duplicate"])
def test_incomplete_stock_never_becomes_complete_total(candidate, tmp_path, damage):
    def mutate(db):
        row_id, raw = db.execute(
            "SELECT id,data FROM world_records WHERE kind='stock' AND "
            "client_id='client-1' AND json_extract(data,'$.location_id')='location-2' "
            "ORDER BY id LIMIT 1"
        ).fetchone()
        if damage == "missing":
            db.execute("DELETE FROM world_records WHERE id=?", (row_id,))
        elif damage == "duplicate":
            db.execute(
                "INSERT INTO world_records SELECT id || '-copy',run_id,kind,client_id,source,data "
                "FROM world_records WHERE id=?",
                (row_id,),
            )
        else:
            data = json.loads(raw)
            if damage == "stale":
                data["as_of"] = "2026-11-30"
            else:
                data["on_hand"] = None if damage == "null" else -1
            db.execute("UPDATE world_records SET data=? WHERE id=?", (json.dumps(data), row_id))

    altered = copy_candidate(candidate, tmp_path, mutate)
    tool = Inventory(*altered, GRANTS)
    try:
        result = tool.run(ctx(Role.STORE_MANAGER), InventoryQuery(client_id="client-1", mode="portfolio"))
        assert result.status == "insufficient_data" and result.metrics["on_hand"].value is None
        assert result.metrics["missing_stock_cells"].value == 1
        assert result.metrics["observed_stock_cells"].value == 63
        assert result.metrics["invalid_stock_records"].value == (
            0 if damage == "missing" else 2 if damage == "duplicate" else 1
        )
        assert result.metrics["observed_on_hand"].value is not None
    finally:
        tool.close()


@pytest.mark.parametrize("empty", [False, True])
def test_zero_is_observation_but_absence_is_unknown(candidate, tmp_path, empty):
    def mutate(db):
        if empty:
            db.execute("DELETE FROM world_records WHERE kind='stock' AND client_id='client-1'")
        else:
            db.execute(
                "UPDATE world_records SET data=json_set(data,'$.on_hand',0) WHERE "
                "kind='stock' AND client_id='client-1'"
            )

    tool = Inventory(*copy_candidate(candidate, tmp_path, mutate), GRANTS)
    try:
        result = tool.run(ctx(), InventoryQuery(client_id="client-1", mode="portfolio"))
        assert result.metrics["on_hand"].value == (None if empty else 0)
        assert result.metrics["zero_stock_cells"].value == (None if empty else 192)
        assert result.status == ("insufficient_data" if empty else "success")
    finally:
        tool.close()


def test_velocity_is_cited_per_project_and_does_not_leak_from_cache(setup, candidate):
    supervisor, _ = setup
    answer = run(supervisor, Question(message="What is our sprint velocity?", client_id="client-1"))
    with sqlite3.connect(candidate[0]) as db:
        expected = dict(
            db.execute(
                "SELECT json_extract(data,'$.project_id'), AVG(json_extract(data,'$.completed_points')) "
                "FROM world_records WHERE kind='sprint' AND client_id='client-1' GROUP BY 1"
            )
        )
    claims = {
        c.id.removeprefix("projects.velocity."): c
        for c in answer.claims
        if c.id.startswith("projects.velocity.")
    }
    assert len(expected) == 3 and set(claims) == set(expected)
    for pid, claim in claims.items():
        assert claim.value == expected[pid] and claim.text in answer.answer
        assert all(key.startswith(f"projects/{pid}/") and key in answer.sources for key in claim.sources)
    other = run(supervisor, Question(message="Show project risks", client_id="client-1"))
    assert not any(c.id.startswith("projects.velocity.") for c in other.claims)
    single = run(
        supervisor, Question(message="Sprint velocity", client_id="client-1", project_id="project-1")
    )
    assert next(c.value for c in single.claims if c.id == "projects.velocity") == expected["project-1"]
    assert not any(c.id.startswith("projects.velocity.") for c in single.claims)


def test_missing_sprints_keep_project_velocity_unknown(candidate, tmp_path):
    altered = copy_candidate(
        candidate,
        tmp_path,
        lambda db: db.execute(
            "DELETE FROM world_records WHERE kind='sprint' AND json_extract(data,'$.project_id')='project-1'"
        ),
    )
    tool = Operations(*altered, GRANTS)
    try:
        projects = tool.projects(ctx(), ProjectQuery(client_id="client-1", mode="portfolio"))
        missing = next(c for c in project_velocities(projects) if c.id == "projects.velocity.project-1")
        assert missing.value is None and "insufficient sprint data" in missing.text
    finally:
        tool.close()


def test_project_questions_keep_the_subject_but_reload_evidence(memory, candidate):
    supervisor, _, repo = memory
    first = run(supervisor, Question(message="What is our sprint velocity?", client_id="client-1"))
    assert "projects.velocity.project-1" in {c.id for c in first.claims}
    next_client = run(supervisor, Question(message="What about Juniper Wardrobe?"))
    assert next_client.follow_up_used and next_client.selection == {"client_id": "client-2"}
    assert {c.id for c in next_client.claims if c.id.startswith("projects.velocity.")} == {
        "projects.velocity.project-2",
        "projects.velocity.project-5",
        "projects.velocity.project-8",
    }
    named = run(supervisor, Question(message="And Aster Thread POS rollout?"))
    assert named.follow_up_used and named.selection == {"client_id": "client-1", "project_id": "project-1"}
    assert "28.75" in named.answer
    why = run(supervisor, Question(message="Why is it red?", client_id="client-1"))
    assert why.follow_up_used and why.plan == ["projects"]
    detail = next(c for c in why.claims if c.id == "projects.detail.project-1")
    assert "rating is amber" in detail.text and "risk score is 2.8" in detail.text
    assert "64" in detail.text and "rating is red" not in detail.text
    assert all(
        "projects/" + key in detail.sources
        for key in ("project", "staff", "calendar", "assignments", "records")
    )
    capacity = run(supervisor, Question(message="How many hours are we short?"))
    assert capacity.steps[0].cached and "capacity shortfall is 64" in capacity.answer
    assert "risk score" not in next(c.text for c in capacity.claims if c.id == detail.id)
    blockers = run(supervisor, Question(message="Which tasks are blocked?"))
    assert blockers.follow_up_used and blockers.selection == named.selection
    with sqlite3.connect(candidate[0]) as db:
        rows = db.execute(
            "SELECT id,json_extract(data,'$.status') FROM world_records WHERE kind='task' "
            "AND json_extract(data,'$.project_id')='project-1'"
        ).fetchall()
    blocked = [key for key, status in rows if status == "blocked"]
    assert f"{len(blocked)} of {len(rows)} recorded tasks are blocked" in blockers.answer
    assert all(key in blockers.answer for key in blocked[:5])
    switch = run(supervisor, Question(message="What about project-4?"))
    assert switch.selection["project_id"] == "project-4"
    assert "projects.detail.project-4" in {c.id for c in switch.claims}
    assert "recorded tasks are blocked" in switch.answer
    stored = repo.memory(supervisor.conversation._context(ctx()))
    assert stored["topic"] == Topic.PROJECT_BLOCKERS
    assert set(stored) == {"selection", "scope_signature", "intent", "topic"}
    assert not any(k in json.dumps(stored) for k in ["28.75", "task-", "POS rollout", "What about"])


def test_project_portfolio_scope_and_conflicting_selector(memory):
    supervisor, _, _ = memory
    run(supervisor, Question(message="Project status for client-1 project-1"))
    answer = run(supervisor, Question(message="Which projects have capacity gaps?"))
    assert answer.selection == {"client_id": "client-1"} and answer.follow_up_used
    details = [c for c in answer.claims if c.id.startswith("projects.detail.")]
    assert len(details) == 3
    for detail in details:
        pid = detail.id.split(".")[-1]
        assert all(key.startswith(f"projects/{pid}/") for key in detail.sources)
    conflict = run(
        supervisor,
        Question(message="Which projects are at risk?", client_id="client-1", project_id="project-4"),
    )
    assert conflict.status == "clarification" and "Whole client" in conflict.answer and not conflict.steps
    repeated = run(supervisor, Question(message="And project-7?"))
    assert "assigned hours" in repeated.answer and repeated.selection["project_id"] == "project-7"
    portfolio = run(supervisor, Question(message="Same for all projects?"))
    assert portfolio.follow_up_used and portfolio.selection == {"client_id": "client-1"}
    assert [c.text for c in portfolio.claims if c.id.startswith("projects.detail.")] == [
        d.text for d in details
    ]


def test_project_followups_require_known_selection_and_current_access(memory):
    supervisor, _, _ = memory
    manager = ctx(Role.MANAGEMENT)
    start = run(supervisor, Question(message="Project status for client-1 project-1"), manager)
    assert start.status == "success"
    unknown = run(
        supervisor, Question(message="What about the Moonbase project?", client_id="client-1"), manager
    )
    assert unknown.status == "clarification" and not unknown.steps
    denied = run(supervisor, Question(message="What about client-2?"), manager)
    assert denied.status == "denied" and not denied.sources
    assert run(supervisor, Question(message="Why is it amber?"), manager).steps[0].cached
    supervisor.registry._owners["projects"].grants["manager"] = frozenset()
    revoked = run(supervisor, Question(message="Why is it amber?"), manager)
    assert revoked.status == "clarification" and not revoked.sources and not revoked.steps


def test_unknown_project_prevents_misleading_portfolio_rag(candidate, tmp_path):
    altered = copy_candidate(
        candidate,
        tmp_path,
        lambda db: db.execute(
            "DELETE FROM world_records WHERE kind='task' AND json_extract(data,'$.project_id')='project-1'"
        ),
    )
    tool = Operations(*altered, GRANTS)
    try:
        result = tool.projects(ctx(), ProjectQuery(client_id="client-1", mode="portfolio"))
        assert result.metrics["projects_unknown"].value == 1
        assert result.metrics["portfolio_rag"].value is None and result.status == "insufficient_data"
        assert result.metrics["project_count"].value == 3
        assert any(r.fields["project_id"] == "project-1" and r.fields["rag"] is None for r in result.rows)
        status = project_details(result, Topic.PROJECT_STATUS)
        assert "no rating can be inferred" in next(c.text for c in status if c.id.endswith(".project-1"))
        blockers = project_details(result, Topic.PROJECT_BLOCKERS)
        assert "blocked tasks is unknown" in next(c.text for c in blockers if c.id.endswith(".project-1"))
    finally:
        tool.close()


def test_exact_names_resolve_and_project_name_is_not_inventory_intent(setup):
    supervisor, _ = setup
    result = run(supervisor, Question(message="Overall status for aster thread"))
    assert result.status == "success" and result.selection == {"client_id": "client-1"}
    result = run(supervisor, Question(message="Inventory migration for Juniper Wardrobe"))
    assert result.plan == ["projects"] and result.selection == {
        "client_id": "client-2",
        "project_id": "project-2",
    }
    assert result.status == "success"
    conflict = run(supervisor, Question(message="overall Juniper Wardrobe", client_id="client-1"))
    assert conflict.status == "clarification" and not conflict.steps
    denied_name = run(supervisor, Question(message="overall Juniper Wardrobe"), ctx(Role.MANAGEMENT))
    assert denied_name.status == "clarification" and not denied_name.results
    assert "Juniper" not in denied_name.answer


def test_followups_persist_only_scoped_selections_and_resolve_project_names(memory):
    supervisor, _, repo = memory
    repo.remember(ctx(), {"legacy": "preserve"})
    first = run(supervisor, Question(message="Overall status for Aster Thread"))
    answer = run(supervisor, Question(message="And POS rollout?"))
    assert first.status == answer.status == "success"
    assert answer.follow_up_used and answer.plan == ["projects"]
    assert answer.selection == {"client_id": "client-1", "project_id": "project-1"}
    assert repo.memory(ctx()) == {"legacy": "preserve"}
    raw = repo.memory(supervisor.conversation._context(ctx()))
    assert set(raw) == {"scope_signature", "intent", "selection"}
    assert all(
        term not in json.dumps(raw) for term in ("Aster", "Overall", "salary", "POS rollout", "metrics")
    )
    supervisor.conversation = Conversation(repo, supervisor.registry)
    again = run(supervisor, Question(message="Why?"))
    assert again.follow_up_used and again.selection == answer.selection


def test_changed_client_clears_dependent_records(memory):
    supervisor, _, _ = memory
    first = Question(
        message="overall",
        client_id="client-1",
        project_id="project-1",
        sku_id="sku-001",
        location_id="location-2",
    )
    assert run(supervisor, first).status == "success"
    second = run(supervisor, Question(message="What about Juniper Wardrobe?"))
    assert second.status == "success" and second.follow_up_used
    assert second.selection == {"client_id": "client-2"} and second.report_scope == "client_portfolio"
    assert {r.fields["project_id"] for r in second.results["projects"].rows} == {
        "project-2",
        "project-5",
        "project-8",
    }


@pytest.mark.parametrize(
    "message",
    [
        "What about Juniper Wardrobe?",
        "And inventory for Juniper Wardrobe?",
        "And a mystery project?",
        "What about nothingness?",
    ],
)
def test_unrecognized_or_inaccessible_name_never_reuses_previous_client(memory, message):
    supervisor, _, _ = memory
    context = ctx(Role.MANAGEMENT)
    assert run(supervisor, Question(message="overall client-1"), context).status == "partial"
    before = supervisor.conversation.read(context)
    answer = run(supervisor, Question(message=message), context)
    assert answer.status == "clarification" and not answer.steps and not answer.results
    assert supervisor.conversation.read(context) == before


def test_clarification_can_be_completed_but_conflicts_do_not_poison_memory(memory):
    supervisor, _, _ = memory
    assert run(supervisor, Question(message="Overall status")).status == "clarification"
    filled = run(supervisor, Question(message="client-1"))
    assert filled.status == "success" and filled.follow_up_used and len(filled.results) == 4
    prior = supervisor.conversation.read(ctx())
    bad = run(supervisor, Question(message="overall client-2", client_id="client-1"))
    assert bad.status == "clarification" and not bad.steps
    assert supervisor.conversation.read(ctx()) == prior


@pytest.mark.parametrize(
    "change", ["principal", "session", "role", "location", "grant", "snapshot", "expiry"]
)
def test_followup_does_not_cross_owner_session_or_changed_scope(memory, change):
    supervisor, _, repo = memory
    context = ctx(Role.MANAGEMENT)
    run(supervisor, Question(message="projects client-1"), context)
    if change in {"principal", "session", "role", "location"}:
        values = {
            "principal": {"principal_id": "other"},
            "session": {"session_id": "other"},
            "role": {"role": Role.ANALYST},
            "location": {"store_ids": []},
        }[change]
        context = context.model_copy(update=values)
    elif change == "grant":
        for tool in supervisor.registry._owners.values():
            tool.grants["manager"] = frozenset()
    elif change == "snapshot":
        supervisor.registry._owners["projects"].fingerprint = "f" * 64
    else:
        with repo.database.session() as session:
            session.execute(update(StateRow).values(updated_at=datetime.now(UTC) - timedelta(hours=25)))
    answer = run(supervisor, Question(message="And projects?", follow_up=True), context)
    assert answer.status == "clarification" and not answer.steps and not answer.results


def test_failed_audit_does_not_store_selection(memory):
    supervisor, _, repo = memory

    def fail(_):
        raise OSError("private audit details")

    supervisor.audit = fail
    with pytest.raises(ComponentUnavailableError, match="no unaudited answer"):
        run(supervisor, Question(message="projects client-1"))
    assert repo.memory(supervisor.conversation._context(ctx())) is None


def test_same_conversation_rejects_racing_turn_and_releases_after_failure(memory):
    supervisor, _, _ = memory
    entered, release = Event(), Event()
    schema, handler = supervisor.registry._handlers["projects"]

    def slow(context, query):
        entered.set()
        assert release.wait(4)
        return handler(context, query)

    supervisor.registry._handlers["projects"] = schema, slow

    async def exercise():
        task = asyncio.create_task(supervisor.run(Question(message="projects client-1"), ctx()))
        try:
            assert await asyncio.to_thread(entered.wait, 4)
            with pytest.raises(ComponentUnavailableError, match="still running"):
                await supervisor.run(Question(message="projects client-1"), ctx())
            other = await supervisor.run(Question(message="client support client-1"), ctx(principal="other"))
            assert other.status == "success"
        finally:
            release.set()
            await task

    asyncio.run(exercise())
    assert not supervisor.active_sessions
    assert run(supervisor, Question(message="And projects?")).status == "success"


def test_faq_followup_does_not_invent_previous_question(memory):
    supervisor, _, repo = memory
    # No FAQ index is needed to verify that missing raw question text cannot be reconstructed.
    from app.specialists.supervisor_contracts import Intent

    supervisor.conversation.remember(
        ctx(), Intent(agents=["clients"], client_mode="faq"), {"client_id": "client-1"}
    )
    answer = run(supervisor, Question(message="Why?"))
    assert answer.status == "clarification" and not answer.steps
    assert "Restate the policy question" in answer.answer
    with repo.database.session() as session:
        assert session.scalar(
            select(StateRow).where(StateRow.key == owner(supervisor.conversation._context(ctx())))
        )


def test_named_project_ambiguity_needs_id(candidate, tmp_path):
    from app.specialists.entities import resolve
    from app.specialists.registry import Registry

    altered = copy_candidate(
        candidate,
        tmp_path,
        lambda db: db.execute(
            "UPDATE world_records SET data=json_set(data,'$.name','POS rollout') WHERE id='project-4'"
        ),
    )
    inventory, operations = Inventory(*altered, GRANTS), Operations(*altered, GRANTS)
    try:
        result = resolve(
            Registry(inventory, operations.employee_agent, operations.project_agent, lambda _: None),
            ctx(),
            "projects POS rollout for Aster Thread",
            {},
        )
        assert result.problem and "ambiguous" in result.problem
        assert "project_id" not in result.selected
    finally:
        inventory.close()
        operations.close()


def test_missing_project_portfolio_does_not_infer_green(candidate, tmp_path):
    altered = copy_candidate(
        candidate,
        tmp_path,
        lambda db: db.execute("DELETE FROM world_records WHERE kind='project' AND client_id='client-1'"),
    )
    operations = Operations(*altered, GRANTS)
    try:
        result = operations.projects(ctx(), ProjectQuery(client_id="client-1", mode="portfolio"))
        assert result.status == "insufficient_data" and not result.rows
        assert "portfolio_rag" not in result.metrics and result.metrics["project_count"].value == 0
    finally:
        operations.close()


def test_malformed_memory_is_not_a_selection(memory):
    supervisor, _, repo = memory
    run(supervisor, Question(message="projects client-1"))
    context = supervisor.conversation._context(ctx())
    bad = repo.memory(context)
    bad["selection"] = {"client_id": "client-2", "role": "ADMIN"}
    repo.remember(context, bad)
    answer = run(supervisor, Question(message="And projects?"))
    assert answer.status == "clarification" and not answer.results


def test_store_followup_names_cannot_widen_location_scope(memory):
    supervisor, _, _ = memory
    context = ctx(Role.STORE_MANAGER)
    initial = run(supervisor, Question(message="inventory client-1"), context)
    assert initial.status == "success"
    denied = run(supervisor, Question(message="And inventory for South multibrand store?"), context)
    assert denied.status == "clarification" and not denied.steps
    allowed = run(supervisor, Question(message="And inventory for North multibrand store?"), context)
    assert allowed.status == "success" and allowed.selection["location_id"] == "location-2"
    assert allowed.results["inventory"].metrics["included_locations"].value == 1


def test_cache_hit_is_reauthorized_for_client_portfolio(memory):
    supervisor, _, _ = memory
    context = ctx(Role.STORE_MANAGER)
    first = run(supervisor, Question(message="inventory client-1"), context)
    assert first.status == "success"
    repeated = run(supervisor, Question(message="And inventory?"), context)
    assert repeated.status == "success" and repeated.steps[0].cached
    supervisor.registry._owners["inventory"].grants["manager"] = frozenset()
    refused = run(supervisor, Question(message="inventory client-1"), context)
    assert refused.status == "denied" and not refused.results


@pytest.mark.parametrize(
    "message,change",
    [
        ("What if demand rises by 20%?", 0.2),
        ("Demand +100%", 1.0),
        ("What if demand falls by 12.5 percent?", -0.125),
        ("Assume a 50% drop in demand", -0.5),
        ("Demand 0%", 0.0),
        ("What if demand goes down 10%?", -0.1),
        ("What if demand is up 9.25%?", 0.0925),
        ("Forecast with 20% higher demand", 0.2),
        ("How many days of stock if demand is 12% lower?", -0.12),
        ("Forecast with a +10% demand change", 0.1),
    ],
)
def test_demand_change_reaches_the_scoped_inventory_reader(setup, message, change):
    supervisor, _ = setup
    query = Question(message=message, client_id="client-1", sku_id="sku-001", location_id="location-2")
    answer = run(supervisor, query)
    assert answer.status == "success" and answer.plan == ["inventory"]
    metrics = answer.results["inventory"].metrics
    assert metrics["what_if_demand_change"].value == change
    forecast = metrics["forecast_14_days"].value * (1 + change)
    assert metrics["what_if_14_days"].value == pytest.approx(forecast, abs=0.0001)
    assert metrics["what_if_shortfall"].value == max(0, ceil(forecast) - 2)
    assert "inventory/assumption" in answer.claims[0].sources
    assert "Projected shortfall" in answer.answer and not answer.operational_write_performed


@pytest.mark.parametrize(
    "message",
    [
        "What if demand increases?",
        "What if demand increases by 20 units?",
        "What if demand rises by -10%?",
        "Demand 10%",
        "Demand goes up 101%",
        "Demand falls by 50.1%",
        "What if demand grows by 10% or 20%?",
        "What if demand rises by 10% for 30 days?",
        "What if demand rises by 20% for client-9?",
        "What if demand falls by 10% at an unknown shop?",
        "What if demand rises 10% for location-3 and location-2?",
        "What if demand goes up 20% for all SKUs?",
        "What if we discount prices by 20%?",
    ],
)
def test_ambiguous_scenario_does_not_execute_or_replace_a_selection(memory, message):
    supervisor, _, _ = memory
    run(supervisor, Question(message="projects client-1"))
    previous = supervisor.conversation.read(ctx())
    query = Question(message=message, client_id="client-1", sku_id="sku-001", location_id="location-2")
    result = run(supervisor, query)
    assert result.status == "clarification" and not result.steps
    assert supervisor.conversation.read(ctx()) == previous


def test_scenario_followup_request_evidence_and_revocation(memory):
    supervisor, events, repo = memory
    first = Question(message="Stock for Aster Thread sku-001 at North multibrand store")
    assert run(supervisor, first, ctx(Role.STORE_MANAGER)).status == "success"
    change = Question(message="What if demand rises by 20%?")
    original = run(supervisor, change, ctx(Role.STORE_MANAGER))
    second = run(supervisor, change, ctx(Role.STORE_MANAGER))
    assert original.follow_up_used and second.steps[0].cached
    assert second.sources["inventory/assumption"].record_ids == [f"request:{second.request_id}"]
    assert f"request:{second.request_id}" in events[-2].subject_ids
    assert f"request:{original.request_id}" not in events[-1].subject_ids
    state = repo.memory(supervisor.conversation._context(ctx(Role.STORE_MANAGER)))
    assert "20%" not in json.dumps(state) and "0.2" not in json.dumps(state)
    assert (
        run(supervisor, Question(message="And location-3?"), ctx(Role.STORE_MANAGER)).status
        == "clarification"
    )
    changed = run(supervisor, Question(message="And demand -10%?"), ctx(Role.STORE_MANAGER))
    assert not changed.steps[0].cached
    assert changed.results["inventory"].metrics["what_if_demand_change"].value == -0.1
    plain = run(supervisor, Question(message="And stock?"), ctx(Role.STORE_MANAGER))
    assert plain.results["inventory"].metrics["what_if_14_days"].value is None
    supervisor.registry._owners["inventory"].grants["manager"] = frozenset()
    assert run(supervisor, change, ctx(Role.STORE_MANAGER)).status == "clarification"


def test_exact_inventory_labels_and_explicit_scenarios_control_the_route(setup):
    supervisor, _ = setup

    class MisroutingModel:
        async def structured(self, *args, **kwargs):
            pytest.fail("The model must not reinterpret a deterministic demand scenario")

    supervisor.model = MisroutingModel()
    message = "If demand rises 10% for Tees style 1 · S · Black at North multibrand store for Aster Thread, will we run out?"
    answer = run(supervisor, Question(message=message))
    assert answer.status == "success" and answer.routing == "local_rules"
    assert answer.selection == {"client_id": "client-1", "sku_id": "sku-001", "location_id": "location-2"}
    for ambiguous in [
        Question(message=message, sku_id="sku-004"),
        Question(message=message.replace(" · S · Black", "")),
        Question(message=message.replace("Black", "Silver")),
    ]:
        answer = run(supervisor, ambiguous)
        assert answer.status == "clarification" and not answer.steps


def test_scope_and_denials_take_priority_over_demand_arithmetic(memory):
    supervisor, _, _ = memory
    first = Question(message="Stock client-1 sku-001 location-2")
    assert run(supervisor, first).status == "success"
    for message in ["Buy stock if demand rises 10%", "Show salary if demand rises 20%"]:
        result = run(supervisor, Question(message=message))
        assert result.status == "denied" and not result.steps
    changed = run(supervisor, Question(message="And what if demand rises 10% for Juniper Wardrobe?"))
    assert changed.status == "clarification" and "sku_id" not in changed.selection
    assert supervisor.conversation.read(ctx())["selection"]["client_id"] == "client-1"
    all_items = run(supervisor, Question(message="Which products will run short if demand rises by 20%?"))
    assert all_items.status == "success" and "sku_id" not in all_items.selection
    assert all_items.results["inventory"].metrics["eligible_skus"].value == 32
    repeat = run(supervisor, Question(message="What about -5%?", client_id="client-1"))
    assert repeat.follow_up_used and repeat.status == "success"
    assert repeat.results["inventory"].metrics["eligible_skus"].value == 32
    assert repeat.results["inventory"].metrics["what_if_demand_change"].value == -0.05
    assert run(supervisor, Question(message="And 15%?")).status == "clarification"


def test_cross_sku_scenario_totals_match_independent_sales_query_and_scope(setup, candidate):
    supervisor, _ = setup
    q = Question(message="Which SKUs will run out if demand increases by 20% for Aster Thread?")
    answer = run(supervisor, q, ctx(Role.STORE_MANAGER))
    assert answer.status == "success" and answer.plan == ["inventory"]
    result = answer.results["inventory"]
    with sqlite3.connect(candidate[0]) as db:
        expected = {
            sku: max(0, ceil(sold * 3 / 5) - stock)
            for sku, sold, stock in db.execute(
                """SELECT w.sku_id, SUM(w.quantity), json_extract(s.data, '$.on_hand')
                   FROM world_sales w JOIN world_records s ON s.id='stock-'||w.sku_id||'-'||w.location_id
                   WHERE s.client_id='client-1' AND w.location_id='location-2'
                   AND w.day BETWEEN '2026-11-03' AND '2026-11-30' GROUP BY w.sku_id"""
            )
        }
    assert len(expected) == result.metrics["evaluated_skus"].value == 32
    assert result.metrics["at_risk_skus"].value == sum(gap > 0 for gap in expected.values())
    assert {r.fields["sku_id"]: r.fields["shortfall"] for r in result.rows} == expected
    assert "location-3" not in result.model_dump_json()
    assert all(r.sources[0] in result.sources and "assumption" in r.sources for r in result.rows)
    assert run(supervisor, q, ctx(Role.HR_ADMIN)).status == "denied"
    assert (
        run(supervisor, q.model_copy(update={"location_id": "location-3"}), ctx(Role.STORE_MANAGER)).status
        == "denied"
    )
    assert run(supervisor, q).results["inventory"].metrics["eligible_skus"].value == 64
    assert hashlib.sha256(candidate[0].read_bytes()).hexdigest() == candidate[1]


def test_scenario_incomplete_data_and_zero_history_are_distinct(candidate, tmp_path):
    def mutate(db):
        db.execute("DELETE FROM world_sales WHERE sku_id='sku-001' AND day='2026-11-30'")
        db.execute("DELETE FROM world_records WHERE id='stock-sku-004-location-3'")

    tool = Inventory(*copy_candidate(candidate, tmp_path, mutate), GRANTS)
    try:
        query = InventoryQuery(mode="stockout", client_id="client-1", demand_change=0)
        result = tool.run(ctx(), query)
        assert result.status == "insufficient_data"
        assert result.metrics["evaluated_skus"].value == 62 and result.metrics["at_risk_skus"].value is None
        assert {r.fields["sku_id"] for r in result.rows if "unavailable" in r.fields} == {
            "sku-001",
            "sku-004",
        }
        warehouse = tool.run(ctx(), query.model_copy(update={"location_id": "location-1"}))
        assert warehouse.status == "insufficient_data" and warehouse.metrics["at_risk_skus"].value is None
        third = tool.run(ctx(), query.model_copy(update={"client_id": "client-3"}))
        dead = next(row.fields for row in third.rows if row.fields["sku_id"] == "sku-003")
        assert dead["forecast_units"] == dead["shortfall"] == 0 and dead["days_cover"] is None
    finally:
        tool.close()


def test_faq_releases_its_index_before_server_shutdown(setup, tmp_path):
    supervisor, _ = setup
    clients = supervisor.registry._owners["clients"]
    with TemporaryDirectory(dir=tmp_path) as directory:
        clients.knowledge_path = Path(directory) / "knowledge"
        clients.index_documents(clients.knowledge_path)
        answer = run(supervisor, Question(message="Do outbound updates require approval for Aster Thread?"))
        assert answer.status == "success" and "human approval" in answer.answer
    assert not Path(directory).exists()


def test_weekly_report_followups_use_all_pages_and_fresh_scoped_evidence(memory, candidate):
    supervisor, events, repo = memory
    first = run(supervisor, Question(message="Draft a weekly report for Aster Thread POS rollout"))
    assert first.status == "success" and "DRAFT" in first.answer and "NOT SENT" in first.answer
    assert first.selection == {"client_id": "client-1", "project_id": "project-1"}
    daily = run(supervisor, Question(message="How many tickets were overdue yesterday?"))
    assert daily.status == "clarification" and "Daily briefing" in daily.answer and not daily.steps
    status = run(supervisor, Question(message="Why is it red?"))
    assert status.follow_up_used and status.steps[0].cached
    assert "rating is amber" in status.answer and "2.8" in status.answer
    assert "96" in status.answer and "160" in status.answer and "64" in status.answer
    assert "NOT SENT" not in status.answer and "cause of any delay" in status.answer
    explanation = next(c for c in status.claims if c.id == "clients.weekly_report")
    for name in ("project", "staff", "calendar", "records", "assignments"):
        assert "clients/projects:" + name in explanation.sources
    velocity = run(supervisor, Question(message="What is the sprint velocity in the report?"))
    assert "28.75 points per recorded sprint" in velocity.answer
    assert "weekly throughput" in velocity.answer

    with sqlite3.connect(candidate[0]) as db:
        overdue = db.execute(
            "SELECT id FROM world_records WHERE kind='ticket' AND client_id='client-1' "
            "AND json_extract(data,'$.project_id')='project-1' AND json_extract(data,'$.status')!='resolved' "
            "AND json_extract(data,'$.sla_due')<'2026-12-01' ORDER BY id"
        ).fetchall()
    tickets = run(supervisor, Question(message="Which tickets are overdue?"))
    assert len(overdue) == 28 and "28 overdue" in tickets.answer
    assert tickets.results["clients"].metrics["returned_tickets"].value == 25
    assert tickets.sources["clients/overdue"].record_ids == [row[0] for row in overdue]
    assert "2026-11-24 through 2026-11-30" in tickets.answer
    assert "ticket-003" in tickets.answer and "ticket-002" not in tickets.answer
    assert events[-1].tools_called == ["supervisor.read"] and "ticket-030" in events[-1].subject_ids
    saved = repo.memory(supervisor.conversation._context(ctx()))
    assert saved["topic"] == Topic.REPORT_TICKETS
    assert all(word not in json.dumps(saved) for word in ("ticket-030", "28.75", "overdue", "DRAFT"))
    repeated = run(supervisor, Question(message="Show me the draft"))
    assert repeated.answer == first.answer and not repeated.operational_write_performed


def test_report_clarification_by_project_name_switch_and_missing_ticket_evidence(memory):
    supervisor, _, _ = memory
    missing = run(supervisor, Question(message="Weekly report for Aster Thread"))
    assert missing.status == "clarification" and "project_id" in missing.answer
    first = run(supervisor, Question(message="POS rollout"))
    assert first.status == "success" and first.follow_up_used and "NOT SENT" in first.answer
    empty = run(supervisor, Question(message="And project-4?"))
    assert empty.status == "insufficient_data" and "lacks supporting evidence" in empty.answer
    none = run(supervisor, Question(message="How many tickets are overdue?"))
    assert "backlog is unknown" in none.answer and "0 overdue" not in none.answer
    switch = run(supervisor, Question(message="What about Juniper Wardrobe?"))
    assert switch.status == "clarification" and not switch.steps
    assert switch.selection == {"client_id": "client-2"}
    second = run(supervisor, Question(message="Inventory migration"))
    assert second.selection == {"client_id": "client-2", "project_id": "project-2"}
    assert "0 overdue" in second.answer and "clients/overdue" not in second.sources
    assert "ticket-003" not in second.sources["clients/tickets"].record_ids


def test_report_followups_require_both_permissions_and_never_send(memory):
    supervisor, _, _ = memory
    manager = ctx(Role.MANAGEMENT)
    first = run(supervisor, Question(message="Weekly report for client-1 project-1"), manager)
    assert first.status == "success"
    for message in ("Send the report", "Approve the draft"):
        blocked = run(supervisor, Question(message=message), manager)
        assert blocked.status == "denied" and not blocked.steps and not blocked.operational_write_performed
    assert run(supervisor, Question(message="Why is it amber?"), manager).steps[0].cached
    supervisor.registry._owners["projects"].grants["manager"] = frozenset()
    revoked = run(supervisor, Question(message="Why is it amber?"), manager)
    assert revoked.status == "clarification" and not revoked.results and not revoked.sources
    explicit = run(supervisor, Question(message="Weekly report for client-1 project-1"), manager)
    assert explicit.status == "denied" and not explicit.sources


def test_faq_followups_retrieve_new_client_evidence_without_storing_the_question(memory, tmp_path):
    supervisor, _, repo = memory
    clients = supervisor.registry._owners["clients"]
    clients.knowledge_path = tmp_path / "knowledge"
    clients.index_documents(clients.knowledge_path)
    first = run(
        supervisor,
        Question(message="How quickly should we respond to a high-priority ticket for Aster Thread?"),
    )
    assert first.plan == ["clients"] and "48 hours" in first.answer
    saved = repo.memory(supervisor.conversation._context(ctx()))
    assert saved["topic"] == Topic.SUPPORT_TARGET and "quickly" not in json.dumps(saved)
    second = run(supervisor, Question(message="What about Juniper Wardrobe?"))
    assert second.follow_up_used and "72 hours" in second.answer and "48 hours" not in second.answer
    assert second.selection == {"client_id": "client-2"}
    for question, evidence in [
        ("How should we handle a stock mismatch?", "compare SKU"),
        ("Do outbound updates need approval?", "human approval"),
    ]:
        result = run(supervisor, Question(message=question))
        assert result.plan == ["clients"] and result.status == "success"
        assert any(c.kind == "quotation" and evidence in c.text for c in result.claims)
        assert "client-1" not in result.answer
