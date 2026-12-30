"""Type-preserving evidence, closed empty replies and verified-only cache publication."""

import pytest
from pydantic import ValidationError

from app.api.schemas import Role
from app.specialists.merge import merge
from app.specialists.notices import VERIFICATION_FAILURE
from app.specialists.supervisor_contracts import Answer, Question
from tests.platform.test_inventory_specialist import candidate as candidate
from tests.platform.test_supervisor import ctx, question, run
from tests.platform.test_supervisor import setup as setup
from tests.platform.test_supervisor_portfolio import memory as memory


def test_rejected_reader_draft_is_reread_then_cached(memory, monkeypatch):
    supervisor, events, _ = memory
    invoke = supervisor.registry.invoke
    calls = []

    def corrupt_once(name, context, args):
        result = invoke(name, context, args)
        calls.append(name)
        if len(calls) == 1:
            draft = next(row for row in result.rows if row.kind == "draft")
            draft.fields["body"] += " Unsupported delivery guarantee."
        return result

    monkeypatch.setattr(supervisor.registry, "invoke", corrupt_once)
    request = question("Weekly report")
    rejected = run(supervisor, request)
    assert rejected.status == "unavailable" and rejected.answer == VERIFICATION_FAILURE
    assert rejected.steps[0].status == "invalid" and not rejected.steps[0].cached
    assert not rejected.results and not rejected.claims and not rejected.sources
    assert "delivery guarantee" not in rejected.model_dump_json()
    assert not supervisor.cache and supervisor.conversation.read(ctx()) is None
    assert events[-1].final_status == "unavailable" and not events[-1].subject_ids
    check_empty_reply(rejected)

    clean = run(supervisor, request)
    cached = run(supervisor, request)
    assert clean.status == cached.status == "success"
    assert not clean.steps[0].cached and cached.steps[0].cached
    assert "NOT SENT" in clean.answer and clean.answer == cached.answer
    assert calls == ["clients", "clients"]


def test_invalid_cache_hit_is_evicted_even_if_report_assembly_fails(setup):
    supervisor, _ = setup
    request = question("Weekly report")
    initial = run(supervisor, request)
    assert initial.status == "success"
    _, cached = next(iter(supervisor.cache.values()))
    draft = next(row for row in cached.rows if row.kind == "draft")
    del draft.fields["body"]

    rejected = run(supervisor, request)
    assert rejected.status == "unavailable" and rejected.answer == VERIFICATION_FAILURE
    assert rejected.steps[0].status == "invalid" and not supervisor.cache
    clean = run(supervisor, request)
    assert clean.answer == initial.answer and not clean.steps[0].cached


@pytest.mark.parametrize("change", ["int_to_float", "float_to_int", "bool_to_int"])
def test_equal_valued_substitutions_in_reader_and_matching_claims_are_withheld(setup, monkeypatch, change):
    supervisor, events = setup

    def altered_merge(results, selected):
        reader = results["inventory"]
        if change == "int_to_float":
            metric = reader.metrics["on_hand"]
            assert type(metric.value) is int
            metric.value = float(metric.value)
        elif change == "float_to_int":
            metric = reader.metrics["what_if_demand_change"]
            assert type(metric.value) is float and metric.value == 0.0
            metric.value = 0
        else:
            row = next(row for row in reader.rows if row.kind == "sales_day")
            assert type(row.fields["promotion"]) is bool
            row.fields["promotion"] = int(row.fields["promotion"])
        # Rebuild matching claims and text from the altered working copy.
        return merge(results, selected)

    monkeypatch.setattr("app.specialists.supervisor.merge", altered_merge)
    response = run(supervisor, question("What if demand +0%?"))
    assert response.status == "unavailable" and response.answer == VERIFICATION_FAILURE
    assert response.steps[0].status == "invalid" and not response.results
    assert not supervisor.cache and not events[-1].subject_ids


def test_serialized_boolean_cannot_substitute_for_integer_zero(setup):
    supervisor, _ = setup
    answer = run(supervisor, question("Inventory"))
    raw = Answer.model_validate_json(answer.model_dump_json()).model_dump()
    metric = raw["results"]["inventory"]["metrics"]["promotion_days_14"]
    assert type(metric["value"]) is int and metric["value"] == 0
    metric["value"] = False
    with pytest.raises(ValidationError):
        Answer.model_validate(raw)


def check_empty_reply(answer):
    assert not answer.results and not answer.claims and not answer.sources
    raw = Answer.model_validate_json(answer.model_dump_json()).model_dump()
    for text in (
        answer.answer + "\nSales increased by 15%.",
        "Select client_id. Sales increased by 15%. No record was chosen on your behalf.",
        "",
    ):
        with pytest.raises(ValidationError):
            Answer.model_validate(dict(raw, answer=text))
    with pytest.raises(ValidationError):
        Answer.model_validate(dict(raw, status="success"))


@pytest.mark.parametrize(
    ("request_body", "role", "status", "dispatched"),
    [
        (question("Lead time?"), Role.ADMIN, "clarification", False),
        (Question(message="Supplier lead time"), Role.ADMIN, "clarification", False),
        (question("Show inventory for client-2"), Role.ADMIN, "clarification", False),
        (question("Send the weekly report"), Role.ADMIN, "denied", False),
        (question("Inventory"), Role.HR_ADMIN, "denied", True),
    ],
)
def test_empty_reply_text_is_limited_to_the_expected_notice(setup, request_body, role, status, dispatched):
    supervisor, _ = setup
    answer = run(supervisor, request_body, ctx(role))
    assert answer.status == status and bool(answer.steps) is dispatched
    check_empty_reply(answer)


def test_unavailable_reply_must_match_the_failed_steps(setup, monkeypatch):
    supervisor, _ = setup

    def unavailable(*args):
        raise RuntimeError("untrusted reader exception")

    monkeypatch.setattr(supervisor.registry, "invoke", unavailable)
    reply = run(supervisor, question("Inventory"))
    assert reply.status == "unavailable" and reply.steps[0].status == "unavailable"
    assert "untrusted reader exception" not in reply.answer
    check_empty_reply(reply)
    for change in ({"status": "timeout"}, {"status": "success"}, {"cached": True}):
        raw = reply.model_dump()
        raw["steps"][0].update(change)
        with pytest.raises(ValidationError):
            Answer.model_validate(raw)


def test_unverified_clarification_is_withheld_before_publication(setup, monkeypatch):
    supervisor, events = setup
    monkeypatch.setattr(
        "app.specialists.supervisor.selection",
        lambda _: ({}, "Select client_id. Stock is zero. No record was chosen on your behalf."),
    )
    reply = run(supervisor, question("Inventory"))
    assert reply.status == "unavailable" and reply.answer == VERIFICATION_FAILURE
    assert not reply.steps and events[-1].final_status == "unavailable"
    assert "Stock is zero" not in reply.model_dump_json()
