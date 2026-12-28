"""Acceptance for client history, dated policies, citations, real retrieval and the HTTP boundary."""

import hashlib
from contextlib import closing
from datetime import date, timedelta
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr, ValidationError

from app.api.schemas import Role
from app.data_gen.generate import Config, World
from app.data_gen.seed import seed
from app.integration.config import RuntimeSettings
from app.main import create_app
from app.security.policy import AccessDenied, Grant, TokenAuthenticator
from app.specialists.client_documents import ClientDocument, history_rows, policy
from app.specialists.clients import Clients
from app.specialists.evaluate_clients import evaluate
from app.specialists.inbox_contracts import CreateDraft
from app.specialists.interpretation import Topic
from app.specialists.knowledge import Knowledge, documents
from app.specialists.supervisor_contracts import Answer
from tests.platform.test_client_relations import GRANTS, ctx, query

DAY = date(2026, 12, 23)


@pytest.fixture(scope="module")
def tool(tmp_path_factory):
    root = tmp_path_factory.mktemp("phase5")
    world = root / "world.db"
    seed(world, Config(DAY, months=12, operations_evidence=True), b"t" * 32)
    with closing(
        Clients(world, hashlib.sha256(world.read_bytes()).hexdigest(), GRANTS, knowledge_path=root / "index")
    ) as clients:
        assert clients.index_documents(clients.knowledge_path) == 22
        yield clients


def test_expanded_index_and_labeled_questions(tool):
    assert tool.index_documents(tool.knowledge_path) == 22
    assert evaluate(tool) == dict(
        answerable=16, correct=16, unanswerable=17, abstained=17, citations=16, verified=16, failures=[]
    )


def test_source_validation(tool):
    rows = tool.document_records()
    assert len(rows) == 16
    with pytest.raises(ValueError, match="Duplicate"):
        documents(rows + rows[:1], tool.fingerprint)
    with pytest.raises(ValueError, match="owner"):
        documents([{**rows[0], "client_id": None}], tool.fingerprint)
    with pytest.raises(ValidationError):
        ClientDocument(title="Policy", category="policy", text="No date")
    with pytest.raises(ValidationError):
        ClientDocument(title="Policy", text="Out of range", effective_on=DAY, expires_on=DAY)


def test_history_stays_stable_across_daily_catch_up():
    def records(day):
        world = World(Config(day, operations_evidence=True, operations_anchor=DAY))
        return [r for r in world.records if r["kind"] in {"ticket", "document"}]

    assert records(DAY) == records(DAY + timedelta(days=10))


def test_minutes_include_only_scoped_extracts_and_citations(tool):
    result = tool.run(ctx(), query(mode="meetings", project_id="project-1"))
    assert result.status == "success"
    summary, first, second = result.rows
    assert summary.kind == "meeting_summary" and "stock discrepancies" in summary.fields["text"]
    assert first.kind == second.kind == "meeting_action"
    assert first.fields["owner"] == "Support lead" and first.fields["past_due_at_snapshot"]
    assert second.fields["due_on"] == "2026-12-25" and not second.fields["past_due_at_snapshot"]
    minutes = next(r["data"]["text"] for r in tool.document_records() if r["id"] == "review-client-1")
    for row in result.rows:
        assert result.sources[row.sources[0]].record_ids == ["review-client-1"]
        assert row.fields["text"] in minutes.splitlines()[row.fields["line"] - 1]
    assert tool.run(ctx(), query(mode="meetings", offset=1, limit=1)).rows == [first]
    assert tool.run(ctx(), query(mode="meetings", project_id="project-4")).status == "insufficient_data"


def test_invalid_action_dates_undated_prose_and_future_minutes_are_not_tasks():
    doc = ClientDocument(
        title="Review",
        category="minutes",
        effective_on=DAY,
        text="Please send an update.\n- [ ] Agent | 2026-02-31 | Impossible.\n- [x] Pat | 2026-12-03 | Verify sales.",
    )
    assert not history_rows({"id": doc}, "meetings", DAY - timedelta(days=1), None, {})
    rows = history_rows({"id": doc}, "meetings", DAY, None, {})
    assert len(rows) == 1 and rows[0].fields["recorded_done"] and not rows[0].fields["past_due_at_snapshot"]


def test_agreements_and_ticket_history_use_the_date_of_opening(tool):
    history = tool.run(ctx(), query(mode="agreement_history"))
    current, old = history.rows
    assert current.fields["state"] == "active" and old.fields["state"] == "expired"
    assert old.fields["expires_on"] == current.fields["effective_on"]
    assert "96 hours" in old.fields["text"] and "48 hours" in current.fields["text"]
    for number, expected in [
        (21, "document-1"),
        (22, "agreement-v1-client-1"),
        (31, "agreement-v1-client-1"),
    ]:
        result = tool.run(ctx(), query(mode="ticket_history", ticket_id=f"ticket-{number:03d}"))
        events = [r for r in result.rows if r.kind == "ticket_event"]
        assert events == result.rows
        opened = events[0]
        assert opened.fields["agreement_id"] == expected
        assert result.sources[opened.sources[1]].record_ids == [expected]
        assert (
            opened.fields["event"] == "opened"
            and opened.fields["on"] == (DAY - timedelta(days=number)).isoformat()
        )
        if number == 31:
            assert events[1].fields["event"] == "resolved" and events[1].fields["within_sla"]
        else:
            assert len(events) == 1


@pytest.mark.parametrize(
    "client,code,count", [("client-2", "conflicting_policy", 2), ("client-3", "expired_policy", 1)]
)
def test_noncurrent_sources_cannot_answer_even_if_index_is_incomplete(tool, tmp_path, client, code, count):
    with closing(Knowledge(tmp_path, tool.document_records(), tool.fingerprint, initialize=True)) as index:
        index.index()
        removed = [key for key, c in index.expected.items() if "addendum" in c.document_id]
        index.store.collection.delete(ids=removed)
        sources, alerts = {}, []
        assert not index.evidence("Ticket retention period", client, DAY, sources, alerts, [])
        assert alerts[0].code == code and len(alerts[0].sources) == count
        assert all(client in sources[ref].record_ids[0] for ref in alerts[0].sources)


def test_conflict_in_one_source_and_future_revisions():
    doc = ClientDocument(
        title="Agreement",
        text="High priority support target: 24 hours. High priority support target: 72 hours.",
        effective_on=DAY,
    )
    assert policy({"a": doc}, Topic.SUPPORT_TARGET, DAY).status == "conflicting_policy"
    assert policy({"a": doc}, Topic.SUPPORT_TARGET, DAY - timedelta(days=1)).status == "unsupported_policy"


def test_missing_current_citation_never_falls_back_to_old_terms(tool, tmp_path):
    with closing(Knowledge(tmp_path, tool.document_records(), tool.fingerprint, initialize=True)) as index:
        index.index()
        index.store.collection.delete(
            ids=[key for key, c in index.expected.items() if c.document_id == "document-1"]
        )
        sources = {}
        assert not index.evidence("high priority support target", "client-1", DAY, sources, [], [])
        assert not sources


@pytest.mark.parametrize("mode", ["meetings", "agreement_history", "faq"])
def test_document_modes_reject_other_clients_other_projects_and_draft_creation(tool, mode):
    request = query(mode=mode, question="support target" if mode == "faq" else None)
    with pytest.raises(ValidationError):
        CreateDraft(query=request, operation_id=uuid4())
    for change in (dict(client_id="client-2"), dict(project_id="project-2")):
        with pytest.raises(AccessDenied):
            tool.run(ctx(), request.model_copy(update=change))


def test_real_api_and_supervisor(tool, tmp_path):
    cfg = RuntimeSettings(
        _env_file=None,
        candidate_database=tool.path,
        candidate_sha256=tool.sha256,
        candidate_client_grants=GRANTS,
        candidate_knowledge_dir=tool.knowledge_path,
        database_url=SecretStr("sqlite:///" + str(tmp_path / "app.db")),
        state_dir=tmp_path / "state",
        llm_provider="deterministic",
    )
    with TestClient(create_app(cfg)) as api:
        token = "phase-five-long-fixture-token-for-testing"
        api.app.state.runtime.auth = TokenAuthenticator(
            [
                Grant(
                    token_sha256=hashlib.sha256(token.encode()).hexdigest(),
                    principal_id="author",
                    role=Role.MANAGEMENT,
                    store_ids=[],
                )
            ]
        )
        headers = {"Authorization": "Bearer " + token}
        for message, expected in [
            ("Show meeting minutes", "Support lead"),
            ("Show agreement history", "96 hours"),
            ("Show ticket-001 history", "document-1"),
            ("How long do we keep tickets?", "90 days"),
        ]:
            response = api.post(
                "/api/supervisor/chat", headers=headers, json={"message": message, "client_id": "client-1"}
            )
            assert response.status_code == 200
            result = response.json()
            assert (
                result["status"] == "success"
                and result["plan"] == ["clients"]
                and expected in result["answer"]
            )
            assert not result["operational_write_performed"]
            if "history" in message:
                assert all(r["kind"] != "draft" for r in result["results"]["clients"]["rows"])
            if "90 days" in expected:
                quotation = next(c for c in result["claims"] if c["kind"] == "quotation")
                quotation["text"] = "Substituted text with a real source"
                with pytest.raises(ValidationError, match="original specialist rows"):
                    Answer.model_validate(result)
        response = api.post(
            "/api/specialists/clients", headers=headers, json={"mode": "meetings", "client_id": "client-2"}
        )
        assert response.status_code == 403 and "invoice errors" not in response.text


def test_ticket_history_requires_a_scoped_ticket_and_cannot_create_a_draft(tool):
    with pytest.raises(ValidationError):
        query(mode="ticket_history")
    with pytest.raises(ValidationError):
        CreateDraft(query=query(mode="ticket_history", ticket_id="ticket-001"), operation_id=uuid4())
    with pytest.raises(AccessDenied):
        tool.run(ctx(), query(mode="ticket_history", ticket_id="ticket-032"))


def test_paging_past_ticket_does_not_break_evidence(tool):
    result = tool.run(ctx(), query(mode="ticket", ticket_id="ticket-031", offset=1))
    assert result.metrics["returned_tickets"].value == 0
    assert not any(row.kind in {"ticket", "ticket_event"} for row in result.rows)


def test_different_retention_units_do_not_hide_a_conflict():
    docs = {
        key: ClientDocument(
            title="Policy", category="policy", effective_on=DAY, text="Ticket retention period: " + value
        )
        for key, value in [("one", "90 days."), ("two", "1 year.")]
    }
    result = policy(docs, Topic.RETENTION, DAY)
    assert result.status == "conflicting_policy" and set(result.evidence) == set(docs)


@pytest.mark.parametrize(
    "line",
    [
        "# Policy\nTicket retention period: 30 days.",
        "- Ticket retention period: 30 days.",
        "Ticket retention period: 30 days",
    ],
)
def test_retention_conflicts_survive_document_formatting(line):
    docs = {
        key: ClientDocument(title="Retention", category="policy", effective_on=DAY, text=text)
        for key, text in [("current", "Ticket retention period: 90 days."), ("other", line)]
    }
    result = policy(docs, Topic.RETENTION, DAY)
    assert result.status == "conflicting_policy" and set(result.evidence) == set(docs)


def test_consistent_policy_formatting_preserves_exact_quotes(tmp_path):
    records = [
        {
            "id": key,
            "client_id": "client-1",
            "data": {"title": "Policy", "category": "policy", "effective_on": DAY, "text": text},
        }
        for key, text in [
            ("one", "Ticket retention period: 90 days."),
            ("two", "# Policy\n* Ticket retention period: 90 days"),
        ]
    ]
    with closing(Knowledge(tmp_path, records, "a" * 64, initialize=True)) as index:
        index.index()
        sources, alerts = {}, []
        rows = index.evidence("How long do we keep tickets?", "client-1", DAY, sources, alerts, [])
        assert not alerts and {r.fields["document_id"] for r in rows} == {"one", "two"}
        for row in rows:
            f = row.fields
            chunk = index.expected[f["chunk_id"]]
            assert chunk.text[f["start"] : f["end"]] == f["text"]
            assert f["text"] in next(r["data"]["text"] for r in records if r["id"] == f["document_id"])


def test_policy_lookup_survives_vector_omissions_but_requires_exact_index_content(
    tool, tmp_path, monkeypatch
):
    with closing(Knowledge(tmp_path, tool.document_records(), tool.fingerprint, initialize=True)) as index:
        index.index()
        monkeypatch.setattr(index.store, "retrieve", lambda *args: ([], 0))
        question = "high priority support target"
        rows = index.evidence(question, "client-3", DAY, {}, [], [])
        assert len(rows) == 1 and rows[0].fields["text"] == "High priority support target: 72 hours."
        key = rows[0].fields["chunk_id"]
        index.store.collection.update(ids=[key], metadatas=[{"access_tag": "client-1"}])
        assert not index.evidence(question, "client-3", DAY, {}, [], [])
        index.store.collection.update(
            ids=[key],
            metadatas=[{"access_tag": "client-3"}],
            documents=["Incorrect terms."],
            embeddings=index.store.embedder.encode(["Incorrect terms."]),
        )
        assert not index.evidence(question, "client-3", DAY, {}, [], [])
