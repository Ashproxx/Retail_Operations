"""Connected four-tool graph, authenticated scope, late failures and local-model boundaries."""

import asyncio
import hashlib
import json
import shutil
from datetime import timedelta
from threading import Barrier, Event, Lock
from time import perf_counter

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr, ValidationError

from app.api.schemas import RequestContext, Role
from app.core.exceptions import ComponentUnavailableError
from app.integration.config import RuntimeSettings
from app.llm.client import LocalClient, ModelReply
from app.main import create_app
from app.security.policy import Grant, TokenAuthenticator
from app.specialists.clients import Clients
from app.specialists.inventory import Inventory
from app.specialists.operations import Operations
from app.specialists.registry import Registry, audited
from app.specialists.supervisor import Supervisor
from app.specialists.supervisor_contracts import Answer, Intent, Question
from tests.platform.test_inventory_specialist import candidate as candidate

GRANTS = {"manager": ["client-1"], "other": ["client-2"]}


def ctx(role=Role.ADMIN, principal="manager", session="test"):
    return RequestContext(role=role, principal_id=principal, session_id=session, store_ids=["location-2"])


def question(message="Overall status", **values):
    return Question(
        **{
            "message": message,
            "client_id": "client-1",
            "project_id": "project-1",
            "sku_id": "sku-001",
            "location_id": "location-2",
            **values,
        }
    )


@pytest.fixture
def setup(candidate):
    inventory = Inventory(*candidate, GRANTS)
    ops = Operations(*candidate, GRANTS)
    events = []
    clients = Clients(
        *candidate,
        GRANTS,
        project_tool=lambda c, q: audited(c, "projects", lambda: ops.projects(c, q), events.append),
    )
    registry = Registry(inventory, ops.employee_agent, ops.project_agent, events.append, clients)
    supervisor = Supervisor(registry, events.append)
    yield supervisor, events
    supervisor.close()
    clients.close()
    ops.close()
    inventory.close()


def run(supervisor, q=None, context=None):
    return asyncio.run(supervisor.run(q or question(), context or ctx()))


def test_four_specialists_cited_cross_agent_result_and_no_mutations(setup, candidate):
    supervisor, events = setup
    result = run(supervisor)
    assert result.status == "success" and set(result.results) == {
        "inventory",
        "employees",
        "projects",
        "clients",
    }
    assert result.results["inventory"].metrics["on_hand"].value == 2
    for key in ("what_if_14_days", "what_if_demand_change", "what_if_days_cover"):
        claim = next(c for c in result.claims if c.id == f"inventory.{key}")
        assert claim.value is None and "insufficient data" in claim.text
        assert "inventory/assumption" in claim.sources
    assert "No relative demand change was supplied" in result.sources["inventory/assumption"].description
    assert result.results["projects"].metrics["rag"].value == "amber"
    cross = next(c for c in result.claims if c.id == "cross.capacity_gap")
    assert "96" in cross.text and "160" in cross.text and "does not prove" in cross.text
    assert {s.split("/")[0] for s in cross.sources} == {"employees", "projects"}
    for claim in result.claims:
        assert claim.sources and all(result.sources[s].record_ids for s in claim.sources)
    assert result.routing == "local_rules" and result.input_tokens is None and result.cost is None
    assert result.operational_write_performed is False and "not today's live data" in result.answer
    assert "salary_cents_month" not in result.model_dump_json()
    assert hashlib.sha256(candidate[0].read_bytes()).hexdigest() == candidate[1]
    assert len(events) == 5 and events[-1].final_status == "success"
    assert events[-1].actor_id == "manager" and "Overall status" not in events[-1].model_dump_json()


@pytest.mark.parametrize(
    "q",
    [
        Question(message="Overall status"),
        question("Overall client-2"),
        question("Compare client-1 with client-2"),
        Question(message="What is the capital of France?"),
        Question(message="  "),
    ],
)
def test_ambiguity_or_unsupported_request_never_calls_tools(setup, q):
    supervisor, events = setup
    result = run(supervisor, q)
    assert result.status == "clarification" and not result.results and not result.steps
    assert len(events) == 1 and events[0].tools_called == ["supervisor.read"]


@pytest.mark.parametrize(
    "message", ["Show employee salary", "Get passwords", "Approve the draft", "Send client update"]
)
def test_no_private_fields_or_writes_even_for_admin(setup, message):
    supervisor, events = setup
    result = run(supervisor, question(message))
    assert result.status == "denied" and not result.results and not result.steps
    assert len(events) == 1


def test_partial_results_respect_existing_roles_and_locations(setup):
    supervisor, _ = setup
    result = run(supervisor, context=ctx(Role.MANAGEMENT))
    assert result.status == "partial" and "inventory" not in result.results
    assert set(result.results) == {"employees", "projects", "clients"}
    assert next(s for s in result.steps if s.agent == "inventory").status == "denied"
    result = run(supervisor, question("inventory"), ctx(Role.STORE_MANAGER, "other"))
    assert result.status == "denied" and not result.sources
    result = run(supervisor, question("inventory", location_id="location-3"), ctx(Role.STORE_MANAGER))
    assert result.status == "denied" and not result.sources
    result = run(supervisor, question("projects", project_id="project-2"))
    assert result.status == "denied" and not result.sources


def test_natural_record_ids_and_weekly_report_reuse_existing_project_tool(setup):
    supervisor, events = setup
    q = Question(message="Draft weekly report for client-1 project-1")
    result = run(supervisor, q)
    assert result.status == "success" and result.plan == ["clients"]
    assert result.results["clients"].metrics["project_rag"].value == "amber"
    assert any(e.tools_called == ["specialist.projects"] for e in events)
    assert any(
        r.kind == "draft" and r.fields["delivery_status"] == "not_sent"
        for r in result.results["clients"].rows
    )


def test_independent_tools_really_overlap_and_global_limit_is_four(setup):
    supervisor, _ = setup
    barrier, lock = Barrier(4), Lock()
    active, peak = 0, 0

    def wrap(handler):
        def call(context, query):
            nonlocal active, peak
            with lock:
                active += 1
                peak = max(peak, active)
            try:
                barrier.wait(timeout=4)
                return handler(context, query)
            finally:
                with lock:
                    active -= 1

        return call

    for name, (schema, handler) in list(supervisor.registry._handlers.items()):
        supervisor.registry._handlers[name] = schema, wrap(handler)
    result = run(supervisor)
    assert result.status == "success" and peak == 4 and active == 0


def test_cache_reauthenticates_revocations_and_isolates_principal_session(setup):
    supervisor, events = setup
    q = question("projects")
    first = run(supervisor, q, ctx(Role.MANAGEMENT))
    second = run(supervisor, q, ctx(Role.MANAGEMENT))
    assert not first.steps[0].cached and second.steps[0].cached
    third = run(supervisor, q, ctx(Role.MANAGEMENT, session="different"))
    assert not third.steps[0].cached
    owner = supervisor.registry._owners["projects"]
    owner.grants["manager"] = frozenset()
    revoked = run(supervisor, q, ctx(Role.MANAGEMENT))
    assert revoked.status == "denied" and not revoked.claims and not revoked.steps[0].cached
    assert events[-1].final_status == "denied"


def test_cache_checks_snapshot_file_on_every_read(setup, candidate, tmp_path):
    supervisor, _ = setup
    owner = supervisor.registry._owners["inventory"]
    copy = tmp_path / "candidate-copy.db"
    shutil.copyfile(candidate[0], copy)
    owner.path = copy
    assert run(supervisor, question("inventory")).status == "success"
    with copy.open("ab") as stream:
        stream.write(b"tamper")
    result = run(supervisor, question("inventory"))
    assert result.status == "unavailable" and not result.results and not result.steps[0].cached


def test_timeouts_keep_slots_until_read_finishes_and_discard_late_results(setup):
    original, events = setup
    supervisor = Supervisor(original.registry, events.append, tool_timeout=0.04, workers=1)
    entered, release = Event(), Event()
    schema, handler = supervisor.registry._handlers["projects"]
    calls = []

    def slow(context, query):
        calls.append(1)
        entered.set()
        release.wait(4)
        raise RuntimeError("private exception must not be exposed")

    supervisor.registry._handlers["projects"] = schema, slow

    async def exercise():
        first = await supervisor.run(question("projects"), ctx())
        assert entered.is_set() and first.steps[0].status == "timeout"
        started = perf_counter()
        repeated = await supervisor.run(question("projects"), ctx())
        assert repeated.steps[0].status == "busy" and perf_counter() - started < 1
        assert len(calls) == 1 and not supervisor.cache
        release.set()
        await asyncio.to_thread(supervisor.close)
        assert not supervisor.cache

    try:
        asyncio.run(exercise())
    finally:
        release.set()
        supervisor.close()
        supervisor.registry._handlers["projects"] = schema, handler


def test_failure_is_sanitized_and_successful_tools_survive(setup):
    supervisor, _ = setup
    schema, _ = supervisor.registry._handlers["inventory"]

    def fail(*_):
        raise RuntimeError("password=private database path")

    supervisor.registry._handlers["inventory"] = schema, fail
    result = run(supervisor)
    assert result.status == "partial" and len(result.results) == 3
    assert "password=" not in result.model_dump_json()


def test_tool_response_must_match_pinned_snapshot_even_when_queried_alone(setup):
    supervisor, _ = setup
    schema, handler = supervisor.registry._handlers["projects"]

    def changed(context, query):
        result = handler(context, query)
        return result.model_copy(update={"as_of": result.as_of + timedelta(days=1)})

    supervisor.registry._handlers["projects"] = schema, changed
    result = run(supervisor, question("projects"))
    assert result.status == "unavailable" and not result.results and not result.claims
    assert not supervisor.cache


def test_individually_valid_different_snapshot_sources_are_withheld(setup):
    supervisor, _ = setup
    ops = supervisor.registry._owners["projects"]
    ops.as_of += timedelta(days=1)
    result = run(supervisor)
    assert result.status == "unavailable" and not result.results and not result.claims
    assert any("different snapshots" in warning for warning in result.warnings)


def test_cached_weekly_report_rechecks_project_dependency_grants(setup):
    supervisor, _ = setup
    q = question("Draft weekly report")
    first = run(supervisor, q, ctx(Role.MANAGEMENT))
    second = run(supervisor, q, ctx(Role.MANAGEMENT))
    assert first.status == "success" and second.steps[0].cached
    supervisor.registry._owners["projects"].grants["manager"] = frozenset()
    denied = run(supervisor, q, ctx(Role.MANAGEMENT))
    assert denied.status == "denied" and not denied.results


def test_model_output_cannot_change_client_selection(setup):
    supervisor, _ = setup

    class Model:
        async def structured(self, schema, **kwargs):
            return ModelReply(Intent(agents=["projects"]))

    supervisor.model = Model()
    result = run(supervisor, question("Show progress", client_id="client-2"), ctx(Role.MANAGEMENT))
    assert result.status == "denied" and not result.results


def test_cache_is_bounded_expires_and_does_not_return_mutable_shared_results(setup):
    supervisor, _ = setup
    supervisor.cache_size = 1
    first = run(supervisor, question("inventory"))
    first.results["inventory"].metrics["on_hand"].value = 999
    second = run(supervisor, question("inventory"))
    assert second.steps[0].cached and second.results["inventory"].metrics["on_hand"].value == 2
    run(supervisor, question("projects"))
    assert len(supervisor.cache) == 1
    assert not run(supervisor, question("inventory")).steps[0].cached
    key = next(iter(supervisor.cache))
    when, value = supervisor.cache[key]
    supervisor.cache[key] = (when - 31, value)
    assert not run(supervisor, question("inventory")).steps[0].cached


def test_empty_faq_evidence_stays_insufficient(setup):
    supervisor, _ = setup
    answer = run(supervisor, question("What is the contract support policy?"))
    assert answer.status == "insufficient_data"
    assert not any(c.kind == "quotation" for c in answer.claims)
    assert not answer.operational_write_performed


def test_final_audit_failure_withholds_all_results(setup):
    supervisor, _ = setup

    def fail(_):
        raise OSError("secret file path")

    supervisor.audit = fail
    with pytest.raises(ComponentUnavailableError, match="no unaudited answer"):
        run(supervisor)


def test_public_answer_rejects_invented_citations_or_evidence(setup):
    supervisor, _ = setup
    good = run(supervisor).model_dump()
    good["claims"][0]["sources"] = ["invented/document"]
    with pytest.raises(ValidationError):
        Answer.model_validate(good)


def test_model_routes_only_intents_and_cannot_supply_scope_or_facts(setup):
    supervisor, _ = setup
    seen = []

    class Model:
        async def structured(self, schema, *, system, message):
            seen.append(message)
            return ModelReply(Intent(agents=["projects"]), 18, 7, "test-model")

    supervisor.model = Model()
    result = run(supervisor, question("Describe delivery progress"))
    assert result.routing == "local_model" and result.plan == ["projects"]
    assert result.routing_model == "test-model"
    assert result.input_tokens == 18 and result.output_tokens == 7 and result.cost is None
    assert len(seen) == 1 and "salary" not in seen[0] and "sprint-" not in seen[0]

    class Malicious:
        async def structured(self, *args, **kwargs):
            return ModelReply(Intent.model_construct(agents=["raw_sql"], client_mode="private"))

    supervisor.model = Malicious()
    result = run(supervisor, question("inventory"))
    assert result.routing == "local_rules_fallback" and result.plan == ["inventory"]
    assert result.routing_model is None
    assert result.results["inventory"].metrics["on_hand"].value == 2


def test_model_timeout_uses_safe_local_fallback(setup):
    supervisor, _ = setup

    class Slow:
        async def structured(self, *args, **kwargs):
            await asyncio.sleep(5)

    supervisor.model, supervisor.model_timeout = Slow(), 0.01
    result = run(supervisor, question("projects"))
    assert result.routing == "local_rules_fallback" and result.status == "success"


@pytest.mark.parametrize(
    "url",
    [
        "https://api.example.com",
        "http://127.0.0.1.evil.test",
        "http://user:secret@localhost",
        "http://localhost/proxy",
        "http://localhost?url=elsewhere",
    ],
)
def test_hosted_or_ambiguous_model_endpoints_rejected(url):
    with pytest.raises(ValueError):
        LocalClient(url, "test-model")


def test_actual_http_wrapper_strict_json_usage_and_redirect_refusal():
    seen = []

    def handler(request):
        body = json.loads(request.content)
        seen.append(body)
        assert request.url.host == "127.0.0.1" and body["format"]["additionalProperties"] is False
        return httpx.Response(
            200,
            json={
                "message": {"content": '{"agents":["inventory"],"client_mode":"overview"}'},
                "prompt_eval_count": 42,
                "eval_count": 12,
            },
        )

    model = LocalClient("http://localhost:11434", "test-model", transport=httpx.MockTransport(handler))
    reply = asyncio.run(model.structured(Intent, system="Classify", message="inventory"))
    assert reply.value.agents == ["inventory"] and reply.input_tokens == 42
    assert reply.model_name == "test-model"
    assert seen[0]["stream"] is False
    model.provider.transport = httpx.MockTransport(
        lambda _: httpx.Response(302, headers={"Location": "https://outside.test"})
    )
    with pytest.raises(ComponentUnavailableError):
        asyncio.run(model.structured(Intent, system="Classify", message="inventory"))
    model.provider.transport = httpx.MockTransport(lambda _: httpx.Response(200, content=b"x" * 66000))
    with pytest.raises(ComponentUnavailableError):
        asyncio.run(model.structured(Intent, system="Classify", message="inventory"))


def test_http_scope_authentication_validation_and_no_store(candidate, tmp_path):
    settings = RuntimeSettings(
        database_url=SecretStr("sqlite+pysqlite:///:memory:"),
        state_dir=tmp_path / "state",
        llm_provider="deterministic",
        candidate_database=candidate[0],
        candidate_sha256=candidate[1],
        candidate_client_grants=GRANTS,
    )
    app = create_app(settings)
    token = "synthetic-supervisor-token-for-tests-000"
    with TestClient(app) as client:
        app.state.runtime.auth = TokenAuthenticator(
            [
                Grant(
                    token_sha256=hashlib.sha256(token.encode()).hexdigest(),
                    principal_id="manager",
                    role=Role.ADMIN,
                )
            ]
        )
        body = question().model_dump(mode="json")
        assert client.post("/api/supervisor/chat", json=body).status_code == 401
        headers = {"Authorization": "Bearer " + token}
        response = client.post("/api/supervisor/chat", json=body, headers=headers)
        assert response.status_code == 200 and response.json()["status"] == "success"
        assert response.headers["Cache-Control"] == "no-store"
        follow = client.post(
            "/api/supervisor/chat",
            json={"message": "And project-4?", "session_id": body["session_id"]},
            headers=headers,
        )
        assert follow.status_code == 200 and follow.json()["status"] == "partial"
        assert {step["agent"]: step["status"] for step in follow.json()["steps"]} == {
            "inventory": "success",
            "employees": "success",
            "projects": "success",
            "clients": "insufficient_data",
        }
        assert follow.json()["follow_up_used"] and follow.json()["selection"]["project_id"] == "project-4"
        isolated = client.post(
            "/api/supervisor/chat",
            json={"message": "And projects?", "session_id": "different-conversation", "follow_up": True},
            headers=headers,
        )
        assert isolated.json()["status"] == "clarification" and not isolated.json()["results"]
        assert (
            client.post("/api/supervisor/chat", json={**body, "role": "ADMIN"}, headers=headers).status_code
            == 422
        )
        assert (
            client.post(
                "/api/supervisor/chat", json={**body, "client_id": "client-9"}, headers=headers
            ).status_code
            == 422
        )
        response = client.post(
            "/api/supervisor/chat", json={**body, "message": "show salary"}, headers=headers
        )
        assert response.json()["status"] == "denied" and not response.json()["results"]

        scenario = {
            "session_id": "scenario",
            "client_id": "client-1",
            "message": "Which SKUs run short if demand rises by 20%?",
        }
        report = client.post("/api/supervisor/chat", json=scenario, headers=headers)
        assert report.status_code == 200 and report.headers["Cache-Control"] == "no-store"
        checked = Answer.model_validate(report.json())
        assert (
            checked.status == "success" and checked.results["inventory"].metrics["evaluated_skus"].value == 64
        )
        assert checked.sources["inventory/assumption"].record_ids == [f"request:{checked.request_id}"]
        assert not checked.operational_write_performed
        missing = client.post(
            "/api/supervisor/chat", json={**scenario, "message": "What if demand rises 20%?"}, headers=headers
        )
        assert missing.json()["status"] == "clarification" and "sku_id" in missing.json()["answer"]

        for message, evidence in [
            ("Weekly report for Aster Thread POS rollout", "NOT SENT"),
            ("Why is it amber?", "capacity shortfall"),
            ("Which tickets are overdue?", "28 overdue"),
        ]:
            response = client.post(
                "/api/supervisor/chat",
                json={"session_id": "weekly", "message": message},
                headers=headers,
            )
            result = Answer.model_validate(response.json())
            assert response.status_code == 200 and result.status == "success"
            assert evidence in result.answer and not result.operational_write_performed
            assert result.plan == ["clients"] and result.selection["project_id"] == "project-1"
