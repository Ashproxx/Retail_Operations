"""Client-wide arithmetic, ambiguous identity, persisted scope and conversation races."""

import asyncio
import hashlib
import json
import sqlite3
from datetime import UTC, datetime, timedelta
from threading import Event

import pytest
from sqlalchemy import select, update

from app.api.schemas import Role
from app.core.exceptions import ComponentUnavailableError
from app.integration.repository import Repository, StateRow, owner
from app.services.database_service import Database
from app.specialists.contracts import InventoryQuery, ProjectQuery
from app.specialists.conversation import Conversation
from app.specialists.inventory import Inventory
from app.specialists.operations import Operations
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
            Registry(inventory, operations, lambda _: None),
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
