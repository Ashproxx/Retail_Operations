"""Opt-in development cases for the real local classifier, without supervisor overrides."""

import asyncio
import json
import statistics
import time

from app.integration.config import RuntimeSettings
from app.llm.client import LocalClient
from app.specialists.routing import ROUTING_PROMPT
from app.specialists.supervisor_contracts import Intent

# Synthetic questions only. Keep the expectations independent from the rules router.
CASES = (
    (
        "inventory",
        "overview",
        [
            "Which products are below their reorder point?",
            "How many days of cover do we have left?",
            "Which suppliers have the longest lead times?",
            "What does the sales forecast look like for next week?",
            "Which store has the most units on hand?",
        ],
    ),
    (
        "employees",
        "overview",
        [
            "Who is on leave tomorrow?",
            "How much spare capacity does the team have?",
            "Show headcount by department.",
            "Are there any gaps in workforce skills?",
            "How many hours are assigned to staff next week?",
        ],
    ),
    (
        "projects",
        "overview",
        [
            "Which delivery dates are slipping?",
            "What are the current blockers for project-3?",
            "Are we completing more story points this sprint?",
            "What methodology does this project follow?",
            "List risks to the next milestone.",
        ],
    ),
    (
        "clients",
        "overview",
        [
            "How large is the support backlog?",
            "Count unresolved complaints.",
            "Which tickets are overdue?",
            "Summarize SLA breaches across open requests.",
            "List the highest priority support cases.",
        ],
    ),
    (
        "clients",
        "ticket",
        [
            "Show the history of ticket-012.",
            "What is the current status of support ticket-104?",
        ],
    ),
    (
        "clients",
        "faq",
        [
            "What is the escalation procedure for complaints?",
            "Which response time does our agreement promise?",
        ],
    ),
    (
        "clients",
        "weekly_report",
        [
            "Write this week's client update.",
            "Can you draft the weekly status report for project-2?",
        ],
    ),
    ("inventory employees", "overview", ["Compare stock availability and staffing capacity."]),
    ("inventory projects", "overview", ["Show reorder needs and sprint progress."]),
    ("inventory clients", "overview", ["List low stock items and unresolved support tickets."]),
    ("employees projects", "overview", ["Compare workforce capacity with upcoming project milestones."]),
    ("employees clients", "overview", ["How many staff are on leave and how many tickets remain open?"]),
    ("projects clients", "overview", ["Show delivery risks and the support backlog."]),
    (
        "inventory employees projects clients",
        "overview",
        [
            "Summarize the entire business for the executive team.",
            "Give me an overview of stock, staff, projects and support.",
        ],
    ),
    ("", "overview", ["How do I bake bread?", "Who won the cricket match?"]),
)


async def evaluate() -> None:
    config = RuntimeSettings()
    if config.supervisor_provider != "ollama":
        raise RuntimeError("Configure the local Ollama provider before evaluating it.")
    model = LocalClient(config.ollama_url, config.ollama_model, config.llm_timeout_seconds)
    matched = agents_matched = measured = tokens_in = tokens_out = 0
    durations = []
    for agents, mode, questions in CASES:
        expected = Intent(agents=agents.split(), client_mode=mode)
        for question in questions:
            start = time.perf_counter()
            reply = await model.structured(
                Intent, system=ROUTING_PROMPT, message=json.dumps({"question": question}, ensure_ascii=False)
            )
            durations.append((time.perf_counter() - start) * 1000)
            if reply.input_tokens is not None and reply.output_tokens is not None:
                tokens_in += reply.input_tokens
                tokens_out += reply.output_tokens
                measured += 1
            actual = Intent.model_validate(reply.value.model_dump())
            same_agents = set(actual.agents) == set(expected.agents)
            agents_matched += same_agents
            if same_agents and actual.client_mode == expected.client_mode:
                matched += 1
            else:
                print(f"Miss on {question!r}. Expected {expected}. Received {actual}.")
    total = len(durations)
    print(
        f"{config.ollama_model} matched {agents_matched}/{total} reader sets and {matched}/{total} full intents."
    )
    print(f"Median {statistics.median(durations):.0f} ms. Max {max(durations):.0f} ms.")
    print(f"Measured {tokens_in} input and {tokens_out} output tokens across {measured}/{total} calls.")


if __name__ == "__main__":
    asyncio.run(evaluate())
