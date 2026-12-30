"""Ollama response validation and recovery without contacting a live model."""

import asyncio

import httpx
import pytest

from app.core.exceptions import ComponentUnavailableError
from app.llm.client import LocalClient
from app.specialists.supervisor_contracts import Intent
from tests.platform.test_inventory_specialist import candidate as candidate
from tests.platform.test_supervisor import question, run
from tests.platform.test_supervisor import setup as setup


def client(*payloads):
    replies = iter(payloads)
    transport = httpx.MockTransport(lambda _: httpx.Response(200, json=next(replies)))
    return LocalClient("http://localhost:11434", "fixture", transport=transport)


def classify(model):
    return asyncio.run(model.structured(Intent, system="Classify", message="inventory"))


@pytest.mark.parametrize(
    "metadata",
    [{"done": value} for value in (False, "false", "true", 0, 1, None)]
    + [{"done_reason": value} for value in ("length", "error", "unknown", False, None)]
    + [{"error": "private provider detail"}, {"error": {}}]
    + [
        {name: value}
        for name in ("prompt_eval_count", "eval_count")
        for value in (-1, True, False, 1.5, "5", None)
    ],
)
def test_malformed_completion_rejected_even_with_valid_content(metadata):
    payload = {"message": {"content": '{"agents":["inventory"]}'}, "done": True, **metadata}
    model = client(payload, payload)
    with pytest.raises(ComponentUnavailableError, match="^Local structured provider unavailable$"):
        classify(model)
    with pytest.raises(ComponentUnavailableError, match="^Local provider unavailable$"):
        asyncio.run(model.provider.draft("inventory"))


@pytest.mark.parametrize(
    "payload",
    [
        [],
        {"message": None},
        {"message": {"content": ["inventory"]}},
        {"message": {"content": "  "}},
        {"message": {"content": '{"agents":[]}', "role": "user"}},
        {"message": {"content": '{"agents":[]}', "tool_calls": False}},
        {"message": {"content": '{"agents":[]}', "tool_calls": [{"name": "execute"}]}},
    ],
)
def test_malformed_chat_payload_is_unavailable(payload):
    model = client(payload, payload)
    with pytest.raises(ComponentUnavailableError):
        classify(model)
    with pytest.raises(ComponentUnavailableError):
        asyncio.run(model.provider.draft("inventory"))


@pytest.mark.parametrize(
    "metadata",
    [
        {},
        {"done": True},
        {"prompt_eval_count": 0, "eval_count": 0},
        {"done": True, "done_reason": "stop", "prompt_eval_count": 7680, "eval_count": 512},
    ],
)
def test_valid_optional_completion_metadata_preserves_usage(metadata):
    reply = classify(client({"message": {"content": '{"agents":["inventory"]}'}, **metadata}))
    assert reply.value.agents == ["inventory"]
    assert reply.input_tokens == metadata.get("prompt_eval_count")
    assert reply.output_tokens == metadata.get("eval_count")


def test_draft_respects_its_requested_token_limit():
    message = {"role": "assistant", "content": "Draft", "tool_calls": []}
    model = client({"message": message, "eval_count": 257}, {"message": message, "eval_count": 256})
    with pytest.raises(ComponentUnavailableError):
        asyncio.run(model.provider.draft("inventory"))
    assert asyncio.run(model.provider.draft("inventory")) == "Draft"


def test_failed_completion_cannot_reroute_and_next_request_recovers(setup):
    supervisor, events = setup
    supervisor.model = client(
        {
            "message": {"content": '{"agents":["projects"]}'},
            "done": True,
            "error": "private provider detail",
        },
        {
            "message": {"content": '{"agents":["inventory"]}'},
            "done": True,
            "done_reason": "stop",
            "prompt_eval_count": 42,
            "eval_count": 9,
        },
    )
    fallback = run(supervisor, question("inventory"))
    assert fallback.status == "success" and fallback.routing == "local_rules_fallback"
    assert fallback.plan == ["inventory"] and "inventory/stock" in fallback.sources
    assert fallback.input_tokens is fallback.output_tokens is fallback.routing_model is None
    assert "private provider detail" not in fallback.model_dump_json()
    assert all("private provider detail" not in event.model_dump_json() for event in events)

    recovered = run(supervisor, question("inventory"))
    assert recovered.status == "success" and recovered.routing == "local_model"
    assert recovered.routing_model == "fixture"
    assert (recovered.input_tokens, recovered.output_tokens) == (42, 9)
    assert (
        recovered.results["inventory"].metrics["on_hand"] == fallback.results["inventory"].metrics["on_hand"]
    )
