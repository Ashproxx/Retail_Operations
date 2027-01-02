"""Scoped LangGraph coordination over existing read tools, with bounded local workers."""

import asyncio
import json
import re
from collections import OrderedDict
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from threading import BoundedSemaphore, Lock
from time import monotonic, perf_counter
from typing import TYPE_CHECKING, TypedDict

from langgraph.graph import END, START, StateGraph
from langsmith import tracing_context
from pydantic import ValidationError

from app.api.schemas import AuditEvent, RequestContext
from app.core.exceptions import ComponentUnavailableError
from app.live_demo.config import TZ
from app.live_demo.store import now_utc
from app.llm.client import Client
from app.security.policy import AccessDenied
from app.specialists.contracts import SpecialistResult
from app.specialists.evidence import details, render, report_view
from app.specialists.interpretation import (
    Topic,
    across_stores,
    client_history_topic,
    faq_topic,
    lead_topic,
    missing_subject,
    parse_demand,
    project_topic,
    repeat_for_portfolio,
    report_topic,
    requires_item,
    requires_store,
    scenario_scope,
)
from app.specialists.merge import merge, previous_attendance
from app.specialists.notices import VERIFICATION_FAILURE, Clarification, Refusal
from app.specialists.registry import Registry, audited
from app.specialists.requirements import compatible, missing_evidence, requirements
from app.specialists.routing import (
    DELIVERY_RISK,
    ROUTING_PROMPT,
    arguments,
    boundary,
    continuation_only,
    explicit_scope,
    local_intent,
    scoped_continuation,
    selection,
)
from app.specialists.supervisor_contracts import Agent, Answer, Intent, Question, Step
from app.specialists.ticket_periods import (
    ticket_filter_needed,
    ticket_metric_names,
    ticket_period,
    ticket_period_follow_up,
)

if TYPE_CHECKING:
    from app.specialists.conversation import SessionMemory


class State(TypedDict, total=False):
    question: Question
    context: RequestContext
    started: float
    selected: dict
    intent: Intent
    topic: Topic | None
    arguments: dict
    clarification: str
    refusal: bool
    routing: str
    routing_model: str | None
    routing_ms: float
    input_tokens: int | None
    output_tokens: int | None
    warnings: list[str]
    executions: list
    cache_keys: dict[Agent, tuple]
    response: Answer
    follow_up_used: bool
    remember_selection: bool
    ticket_metric: str | None
    pending_change: float | None
    staffing: bool


class Supervisor:
    def __init__(
        self,
        registry: Registry,
        audit: Callable[[AuditEvent], object],
        *,
        model: Client | None = None,
        tool_timeout: float = 15,
        model_timeout: float = 20,
        workers: int = 4,
        cache_seconds: float = 30,
        cache_size: int = 32,
        repository: "SessionMemory | None" = None,
    ) -> None:
        if not (
            0 < tool_timeout <= 120
            and 0 < model_timeout <= 120
            and 1 <= workers <= 4
            and 0 <= cache_seconds <= 300
            and 0 <= cache_size <= 128
        ):
            raise ValueError("Invalid supervisor bounds.")
        self.registry, self.audit, self.model = registry, audit, model
        self.tool_timeout, self.model_timeout = tool_timeout, model_timeout
        self.pool = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="retail-specialist")
        self.slots = BoundedSemaphore(workers)
        self.cache: OrderedDict[tuple, tuple[float, SpecialistResult]] = OrderedDict()
        self.cache_lock = Lock()
        self.cache_seconds, self.cache_size = cache_seconds, cache_size
        self.turns = BoundedSemaphore(8)
        self.active_sessions: set[tuple[str, str]] = set()
        self.conversation = None
        if repository is not None:
            from app.specialists.conversation import Conversation

            self.conversation = Conversation(repository, registry)
        graph = StateGraph(State)
        graph.add_node("route", self.route)
        graph.add_node("execute", self.execute)
        graph.add_node("merge", self.finish)
        graph.add_edge(START, "route")
        graph.add_conditional_edges("route", lambda s: "merge" if s.get("clarification") else "execute")
        graph.add_edge("execute", "merge")
        graph.add_edge("merge", END)
        self.graph = graph.compile()

    def close(self) -> None:
        self.pool.shutdown(wait=True, cancel_futures=True)
        with self.cache_lock:
            self.cache.clear()

    async def route(self, state: State) -> dict:
        started = perf_counter()
        question = state["question"]
        chosen, problem = selection(question)
        refusal = boundary(question.message)
        requested = requirements(question.message)
        if isinstance(requested.issue, Refusal):
            refusal = refusal or requested.issue
        else:
            problem = problem or requested.issue
        prior = None
        if not problem and not refusal and self.conversation:
            prior = self.conversation.read(state["context"])
        text = question.message.casefold().strip(" .?!")
        ticket_text = question.message
        continuing_tickets = (
            prior and prior["intent"].agents == ["clients"] and prior["intent"].client_mode == "overview"
        )
        period_reply = False
        both = False
        if continuing_tickets and re.match(
            r"^(?:and )?(?:how many|how much|which) (?:of them |of those )?(?:were |did we )?(?:open|creat|rais|resolv|clos)",
            text,
        ):
            ticket_text = "tickets " + question.message
            period_reply = True
        ticket_metric, period_problem = ticket_period(ticket_text)
        events = ticket_metric_names(ticket_text)
        if events and not ticket_metric:
            ticket_metric = events[0]
        if not ticket_metric and not period_problem and prior and prior["topic"] == Topic.TICKET_OPENINGS:
            ticket_metric, period_problem = ticket_period_follow_up(question.message)
            period_reply = bool(ticket_metric)
            if (
                prior.get("opening")
                and re.fullmatch(
                    r"(?:same (?:for )?)?(?:project[- ]?\d+|both(?: projects)?|all projects)", text
                )
                and not text.startswith("project")
            ):
                ticket_metric, period_reply = prior["opening"], True
                both = "both" in text or "all projects" in text
                if both:
                    from app.specialists.entities import has_project_pair

                    prior_client = prior["selection"].get("client_id")
                    if (
                        "project_id" in chosen
                        or chosen.get("client_id", prior_client) != prior_client
                        or (
                            "both" in text
                            and not has_project_pair(self.registry, state["context"], prior_client)
                        )
                    ):
                        problem = Clarification.PROJECT_PAIR
        if period_reply and prior and prior.get("filtered"):
            problem = Clarification.TICKET_FILTER
        problem = problem or period_problem
        dated_attendance = previous_attendance(question.message)
        if (
            dated_attendance
            and not (problem or refusal)
            and re.search(r"\b(?:sales|revenue|units sold)\b", question.message, re.I)
        ):
            # A dated attendance question cannot bypass the current sales snapshot guard.
            problem = Clarification.DAILY_ONLY
        daily = not (ticket_metric or dated_attendance) and bool(
            re.search(r"\b(?:yesterday|previous[ -]day)\b", question.message, re.I)
        )
        if daily and not problem and not refusal:
            if not re.search(r"\b(?:sales|revenue|units sold|stock|inventory)\b", question.message, re.I) or (
                getattr(self.registry, "inventory_as_of", None) != now_utc().astimezone(TZ).date()
            ):
                problem = Clarification.DAILY
        continuing_lead = prior is not None and prior["topic"] in {
            Topic.LEAD_CHOICE,
            Topic.SUPPLIER_LEAD,
            Topic.PROJECT_LEAD,
        }
        continuing_scenario = prior is not None and prior["topic"] == Topic.DEMAND
        continuing_report = prior is not None and prior["intent"].client_mode == "weekly_report"
        continuing_project = prior is not None and (
            prior["intent"].agents == ["projects"]
            or prior["topic"] == Topic.PROJECT_CAPACITY
            and "projects" in prior["intent"].agents
        )
        change, message = None, question.message
        if not problem and not refusal:
            try:
                change, message = parse_demand(message, continuing_scenario=continuing_scenario)
            except ValueError as exc:
                problem = str(exc)
        follow_up = (
            period_reply
            or question.follow_up
            or bool(re.match(r"\s*(what about|how about|and\b|same\b|why\b|more\b)", question.message, re.I))
        )
        intent_text = message
        named = set()
        if not problem and not refusal:
            from app.specialists.entities import resolve

            resolution = resolve(
                self.registry,
                state["context"],
                message,
                chosen,
                default_client=prior["selection"].get("client_id")
                if (
                    follow_up
                    or change is not None
                    or continuing_report
                    or continuing_project
                    or continuing_lead
                )
                and prior
                else None,
            )
            chosen, problem = resolution.selected, resolution.problem
            intent_text = re.sub(r"\bstore ?([23])\b", r"location \1", resolution.text)
            named = resolution.named
        warnings = []
        intent = local_intent(intent_text)
        one_store = requires_store(intent_text)
        one_item = requires_item(intent_text)
        multi_store = across_stores(intent_text)
        if "inventory" in intent.agents and not problem and not refusal:
            if multi_store and (one_store or "location_id" in chosen):
                problem = Clarification.STORE_SCOPE
            elif (one_store or multi_store or one_item) and prior and "inventory" in prior["intent"].agents:
                previous_scope = prior["selection"]
                if chosen.get("client_id", previous_scope.get("client_id")) == previous_scope.get(
                    "client_id"
                ):
                    follow_up = True
        if not problem and not refusal and re.search(r"\bstock (?:market|exchange|prices?)\b", intent_text):
            intent = Intent(agents=[])
            problem = Clarification.MARKET
        if daily and not problem and not refusal:
            if set(intent.agents) - {"inventory"}:
                problem = Clarification.DAILY_ONLY
            else:
                intent = Intent(agents=["inventory"])
        if not problem and not refusal:
            if re.search(
                r"\bsince (?:our |the |my )?(?:last |previous |earlier )?(?:conversation|chat|discussion)\b",
                intent_text,
            ):
                problem = Clarification.COMPARE
            if (
                "projects" in intent.agents
                and re.search(
                    r"\b(?:(?:this|that|selected|chosen|same|current) project|project (?:i|we) (?:picked|selected|chose))\b",
                    intent_text,
                )
                and "project_id" not in chosen
            ):
                last = prior["selection"] if prior else {}
                if last.get("project_id") and chosen.get("client_id", last.get("client_id")) == last.get(
                    "client_id"
                ):
                    chosen = {**{k: v for k, v in last.items() if k in {"client_id", "project_id"}}, **chosen}
                    follow_up = True
                else:
                    problem = Clarification.PROJECT_SELECTION
        topic = None
        focus = None
        all_projects = False
        all_skus = False
        if not problem and not refusal:
            same_client = prior and chosen.get("client_id", prior["selection"].get("client_id")) == prior[
                "selection"
            ].get("client_id")
            try:
                lead = lead_topic(
                    intent_text,
                    prior["intent"].agents if same_client else [],
                    chosen,
                    previous_topic=prior["topic"]
                    if prior and (same_client or "client_id" not in prior["selection"])
                    else None,
                )
            except ValueError as exc:
                lead, problem = None, str(exc)
            if requested.staffing and (
                "project_id" in chosen or (same_client and prior["selection"].get("project_id"))
            ):
                intent = Intent(
                    agents=["projects", "employees"] if continuing_project else ["employees", "projects"]
                )
                topic = Topic.PROJECT_CAPACITY
                follow_up = bool(same_client and "project_id" not in chosen)
            elif requested.staffing:
                problem = Clarification.PROJECT_SELECTION
            elif requested.combined_support and not ticket_metric and "inventory" not in intent.agents:
                intent = Intent(agents=["projects", "clients"])
                topic = Topic.PROJECT_STATUS
            elif requested.rank_projects:
                intent = Intent(agents=["projects"])
                topic = Topic.PROJECT_STATUS
                all_projects = True
            elif ticket_metric:
                if (
                    "ticket_id" in chosen
                    or intent.client_mode != "overview"
                    or set(intent.agents) - {"clients"}
                ):
                    problem = Clarification.TICKET_SCOPE
                else:
                    topic = Topic.TICKET_OPENINGS
                    intent = Intent(agents=["clients"])
                    if same_client and (continuing_report or period_reply):
                        follow_up = True
            elif (
                continuing_scenario
                and same_client
                and prior.get("pending_change") is not None
                and "location_id" in chosen
                and continuation_only(intent_text)
            ):
                topic = Topic.DEMAND
                intent = Intent(agents=["inventory"])
                change = prior["pending_change"]
                all_skus = one_store = follow_up = True
            elif lead == Topic.LEAD_CHOICE:
                topic, intent = lead, Intent(agents=[])
                problem = Clarification.LEAD_CHOICE
                if same_client:
                    chosen = {**prior["selection"], **chosen}
            elif lead:
                topic = lead
                intent = Intent(agents=["inventory" if lead == Topic.SUPPLIER_LEAD else "projects"])
                follow_up = bool(same_client or (continuing_lead and "client_id" not in prior["selection"]))
            elif change is not None:
                topic = Topic.DEMAND
                try:
                    all_skus = scenario_scope(intent_text)
                except ValueError as exc:
                    problem = str(exc)
                if all_skus and "sku_id" in chosen:
                    problem = Clarification.DEMAND_SKU
                intent = Intent(agents=["inventory"])
            else:
                topic = report_topic(
                    re.sub(r"\b(?:polite|friendly|formal|professional) ", "", intent_text),
                    continuing=continuing_report,
                )
                if topic:
                    intent = Intent(agents=["clients"], client_mode="weekly_report")
                    if continuing_report:
                        follow_up = True
                else:
                    topic = faq_topic(intent_text) or client_history_topic(intent_text)
                    if topic:
                        mode = {
                            Topic.MEETINGS: "meetings",
                            Topic.AGREEMENTS: "agreement_history",
                            Topic.TICKET_HISTORY: "ticket_history",
                        }.get(topic, "faq")
                        intent = Intent(agents=["clients"], client_mode=mode)
            if not topic and continuing_project and repeat_for_portfolio(intent_text):
                all_projects = follow_up = True
                intent, topic = prior["intent"], prior["topic"]
            elif not topic:
                focus = project_topic(intent_text, scoped=continuing_project or "project_id" in chosen)
                if focus:
                    intent = Intent(agents=["projects"])
                    all_projects = bool(re.search(r"\bprojects\b|\bby project\b", intent_text))
                    if continuing_project and (not all_projects or "client_id" not in chosen):
                        follow_up = True
                    # Standalone velocity and blocker questions still use the configured classifier.
                    if follow_up or focus in {Topic.PROJECT_STATUS, Topic.PROJECT_CAPACITY}:
                        topic = focus
            if all_projects and "project_id" in chosen:
                problem = Clarification.PROJECT_SCOPE
            if topic and prior and "client_id" not in chosen:
                follow_up = True
        if (
            (continuing_report or continuing_project)
            and "project_id" in chosen
            and continuation_only(intent_text)
        ):
            follow_up = True
        elif not intent.agents and "project_id" in named:
            intent = Intent(agents=["projects"])
        if not intent.agents and "sku_id" in named:
            intent = Intent(agents=["inventory"])
        # A selector-only reply can answer a prior clarification without a special UI flag.
        follow_up = follow_up or bool(chosen and not intent.agents and continuation_only(intent_text))
        follow_up_used = False
        if follow_up and not problem and not refusal:
            if prior is None:
                if question.follow_up or not chosen.get("client_id") or not intent.agents:
                    problem = Clarification.NO_SELECTION
            else:
                previous = prior["selection"].copy()
                inheriting_project = (
                    continuing_project and "project_id" in previous and "project_id" not in chosen
                )
                if (
                    ("client_id" not in chosen or inheriting_project)
                    and not all_projects
                    and (not topic or requested.combined_support)
                    and not scoped_continuation(intent_text)
                ):
                    problem = Clarification.FOLLOW_UP_CLIENT
                if (
                    "client_id" in previous
                    and chosen.get("client_id", previous["client_id"]) != previous["client_id"]
                ):
                    previous = {}
                elif chosen.get("project_id", previous.get("project_id")) != previous.get("project_id"):
                    previous = {k: v for k, v in previous.items() if k != "ticket_id"}
                if ticket_metric:
                    previous.pop("ticket_id", None)
                if all_projects or both:
                    previous.pop("project_id", None)
                    previous.pop("ticket_id", None)
                if multi_store:
                    previous.pop("location_id", None)
                    previous.pop("sku_id", None)
                if all_skus:
                    previous.pop("sku_id", None)
                elif (
                    continuing_scenario
                    and change is not None
                    and "sku_id" not in previous
                    and "client_id" in previous
                    and chosen.items() <= previous.items()
                ):
                    all_skus = True
                chosen = {**previous, **chosen}
                follow_up_used = True
                if not intent.agents:
                    if not continuation_only(intent_text):
                        problem = Clarification.FOLLOW_UP
                    elif prior["topic"] == Topic.TICKET_OPENINGS:
                        problem = Clarification.TICKET_RESTATE
                    elif prior["topic"] == Topic.DEMAND:
                        problem = Clarification.DEMAND_RESTATE
                    elif prior["intent"].client_mode == "faq" and not prior["topic"]:
                        problem = Clarification.POLICY
                    else:
                        intent = prior["intent"]
                        topic = prior["topic"]
        routing = "local_rules"
        tokens = {}
        record_selected = any(k in chosen for k in ("project_id", "sku_id", "ticket_id"))
        if (
            not problem
            and not refusal
            and not topic
            and not intent.agents
            and not record_selected
            and missing_subject(intent_text)
        ):
            problem = Clarification.SUBJECT
        if (
            not daily
            and not dated_attendance
            and not problem
            and not refusal
            and not follow_up_used
            and not topic
            and not ((one_store or multi_store) and "inventory" in intent.agents)
            and not explicit_scope(intent_text, intent)
            and self.model is not None
        ):
            try:
                reply = await asyncio.wait_for(
                    self.model.structured(
                        Intent,
                        system=ROUTING_PROMPT,
                        message=json.dumps({"question": question.message}, ensure_ascii=False),
                    ),
                    self.model_timeout,
                )
                proposal = Intent.model_validate(reply.value.model_dump())
                if not compatible(intent, proposal):
                    raise ValueError("Conflicting model route")
                intent = proposal
                routing = "local_model"
                tokens = {
                    "input_tokens": reply.input_tokens,
                    "output_tokens": reply.output_tokens,
                    "routing_model": reply.model_name,
                }
            except TimeoutError:
                routing = "local_rules_fallback"
                warnings.append("Local model timed out. Used the labelled rules fallback.")
            except Exception:
                routing = "local_rules_fallback"
                warnings.append(
                    "Local model unavailable or invalid; used the labelled rules fallback. No external fallback."
                )
        # Keep the exact subject for selector-only follow-ups, without saving question text.
        if focus and intent.agents == ["projects"]:
            topic = focus
        elif "projects" in intent.agents and DELIVERY_RISK.search(intent_text):
            # Keep every requested reader while showing the underlying project risks.
            topic = Topic.PROJECT_STATUS
        if (
            one_store
            and "inventory" in intent.agents
            and not problem
            and chosen.get("location_id") == "location-1"
            and re.search(r"\bstore\b", intent_text, re.I)
        ):
            # The synthetic catalogue reserves location-1 for the shared warehouse.
            problem = Clarification.STORE
        queries = {}
        pending_change = None
        remember_selection = topic == Topic.LEAD_CHOICE
        if not problem and not refusal:
            if not intent.agents:
                problem = Clarification.UNSUPPORTED
            else:
                queries, problem = arguments(
                    intent,
                    chosen,
                    topic.value if topic else question.message,
                    demand_change=change,
                    all_skus=all_skus,
                    store_required=one_store,
                    item_required=one_item,
                    stores_only=multi_store and bool(re.search(r"\bstores?\b", intent_text, re.I)),
                    request=ticket_text
                    if intent.client_mode == "meetings" or ticket_filter_needed(ticket_text)
                    else None,
                )
                remember_selection = not (problem and change is not None)
                if (
                    problem
                    and change is not None
                    and one_store
                    and all_skus
                    and "client_id" in chosen
                    and "location_id" not in chosen
                ):
                    pending_change = change
                    remember_selection = True
                if problem and "client_id" in chosen:
                    # No tool is executed during clarification, so its normal authorization
                    # would come too late. Never solicit more IDs for an inaccessible reader.
                    from app.specialists.entities import authorized_clients

                    allowed = authorized_clients(self.registry, state["context"]).get(chosen["client_id"], [])
                    needed = set(intent.agents)
                    if "clients" in needed and intent.client_mode == "weekly_report":
                        needed.add("projects")
                    if not needed.issubset(allowed):
                        refusal = Refusal.SCOPE
                        remember_selection = False
        return {
            "selected": chosen,
            "intent": intent,
            "topic": topic,
            "arguments": queries,
            "clarification": refusal or problem or "",
            "refusal": bool(refusal),
            "routing": routing,
            "routing_ms": (perf_counter() - started) * 1000,
            "warnings": warnings,
            "follow_up_used": follow_up_used,
            "remember_selection": remember_selection,
            "ticket_metric": ticket_metric,
            "pending_change": pending_change,
            "staffing": requested.staffing,
            **tokens,
        }

    def _invoke(
        self, name: Agent, context: RequestContext, args: dict
    ) -> tuple[SpecialistResult, bool, tuple]:
        query, identity = self.registry.prepare(name, context, args)
        key = (
            context.principal_id,
            context.role.value,
            context.session_id,
            tuple(sorted(context.store_ids)),
            name,
            identity,
            json.dumps(query.model_dump(mode="json"), sort_keys=True),
        )
        with self.cache_lock:
            entry = self.cache.get(key)
            if entry and monotonic() - entry[0] <= self.cache_seconds:
                result = entry[1].model_copy(deep=True)
                self.cache.move_to_end(key)
            else:
                self.cache.pop(key, None)
                result = None
        if result is not None:
            # The calculation can be reused, but the assumption belongs to this authenticated turn.
            if name == "inventory" and "assumption" in result.sources:
                result.sources["assumption"].record_ids = [f"request:{context.request_id}"]
            result, cached = audited(context, name, lambda: result, self.audit), True
        else:
            result, cached = self.registry.invoke(name, context, args), False
        try:
            result = SpecialistResult.model_validate(result.model_dump())
            if (
                result.agent != name
                or (result.snapshot_fingerprint, result.as_of.isoformat()) != identity[1:]
            ):
                raise ValueError("Unexpected result identity or snapshot.")
            if any(row.kind == "private_employee" for row in result.rows):
                raise ValueError("Private results are outside the supervisor contract.")
        except (ValueError, TypeError, AttributeError):
            if cached:
                with self.cache_lock:
                    if self.cache.get(key) is entry:
                        self.cache.pop(key)
            raise
        return result, cached, key

    def _remember(self, key: tuple, result: SpecialistResult) -> None:
        # Only completed, validated results enter the cache; late timeout results cannot publish.
        if not self.cache_seconds or not self.cache_size:
            return
        with self.cache_lock:
            self.cache[key] = (monotonic(), result.model_copy(deep=True))
            self.cache.move_to_end(key)
            while len(self.cache) > self.cache_size:
                self.cache.popitem(last=False)

    async def _one(
        self, name: Agent, context: RequestContext, args: dict
    ) -> tuple[Step, SpecialistResult | None, tuple | None]:
        started = perf_counter()
        result, cached, key = None, False, None
        status = "busy"
        if self.slots.acquire(blocking=False):
            try:
                future = self.pool.submit(self._invoke, name, context, args)
            except Exception:
                self.slots.release()
                raise
            future.add_done_callback(lambda _: self.slots.release())
            wrapped = asyncio.wrap_future(future)
            # Late exceptions must be consumed without logging their potentially private payload.
            wrapped.add_done_callback(lambda done: None if done.cancelled() else done.exception())
            try:
                result, cached, key = await asyncio.wait_for(asyncio.shield(wrapped), self.tool_timeout)
                status = result.status
            except TimeoutError:
                result, status = None, "timeout"
            except AccessDenied:
                result, status = None, "denied"
            except ValidationError:
                result, status = None, "invalid"
            except Exception:
                result, status = None, "unavailable"
        return (
            Step(
                agent=name,
                status=status,
                elapsed_ms=(perf_counter() - started) * 1000,
                cached=cached if result is not None else False,
            ),
            result,
            key,
        )

    async def execute(self, state: State) -> dict:
        completed = await asyncio.gather(
            *[self._one(name, state["context"], args) for name, args in state["arguments"].items()]
        )
        return {
            "executions": [(step, result) for step, result, _ in completed],
            "cache_keys": {step.agent: key for step, _, key in completed if key is not None},
        }

    async def finish(self, state: State) -> dict[str, Answer]:
        context = state["context"]
        executions = state.get("executions", [])
        results = {step.agent: result for step, result in executions if result is not None}
        warnings = list(state["warnings"])
        identities = {(r.as_of, r.snapshot_fingerprint) for r in results.values()}
        if len(identities) > 1:
            results = {}
            executions = [
                (step.model_copy(update={"status": "unavailable", "cached": False}), None)
                for step, _ in executions
            ]
            warnings.append("Specialists returned different snapshots; all combined evidence was withheld.")
        # Keep the scoped reader outputs separate from the mutable report builder.
        authorized = results
        results = {name: result.model_copy(deep=True) for name, result in authorized.items()}
        view = report_view(state["topic"], state["intent"].client_mode, state["question"].message)
        if state.get("ticket_metric"):
            keys = ticket_metric_names(state["question"].message) or [state["ticket_metric"]]
            view.extra_metrics = ["clients." + key for key in keys]
        warnings.extend(
            [
                "Model output selects intents only. Answers are composed from validated tool evidence; no free-form model claim is treated as fact.",
                "An unconfigured local model uses deterministic rules, not learned routing. Cost is unknown; token counts are reported only when supplied by the local provider.",
                "Timeouts withhold late results; running read-only calls retain their worker slot until completion.",
            ]
        )
        fields = dict(
            request_id=context.request_id,
            routing=state["routing"],
            routing_model=state.get("routing_model"),
            plan=state["intent"].agents,
            selection=state["selected"],
            follow_up_used=state.get("follow_up_used", False),
            report_scope="selected_records"
            if any(k in state["selected"] for k in ("project_id", "sku_id", "ticket_id"))
            else "client_portfolio",
            view=view,
            steps=[step for step, _ in executions],
            routing_ms=state["routing_ms"],
            elapsed_ms=(perf_counter() - state["started"]) * 1000,
            input_tokens=state.get("input_tokens"),
            output_tokens=state.get("output_tokens"),
            warnings=warnings,
        )
        try:
            claims, sources = merge(results, state["selected"].copy())
            claims.extend(details(results, state["selected"], view))
            if state.get("clarification"):
                status = "denied" if state.get("refusal") else "clarification"
                answer = state["clarification"]
            else:
                steps = [step for step, _ in executions]
                status = "success" if steps and all(s.status == "success" for s in steps) else "partial"
                if steps and all(s.status == "insufficient_data" for s in steps):
                    status = "insufficient_data"
                elif not results:
                    status = "denied" if steps and all(s.status == "denied" for s in steps) else "unavailable"
                required = list(view.extra_metrics) if state.get("ticket_metric") else []
                if state.get("staffing") and state["selected"].get("project_id"):
                    required.append("cross.capacity_gap")
                if status == "success" and missing_evidence(
                    state["arguments"], state["selected"], results, claims, required
                ):
                    status = "insufficient_data"
                    warnings.append(
                        "The requested measure could not be verified for the selected records and dates."
                    )
                answer = render(results, state["selected"], claims, steps, view)
            fields.update(
                status=status,
                answer=answer,
                results=results,
                claims=claims,
                sources=sources,
                elapsed_ms=(perf_counter() - state["started"]) * 1000,
            )
            response = Answer.model_validate(fields, context={"authorized": authorized})
        except (ValueError, KeyError, TypeError, IndexError, AttributeError):
            # Nothing from a rejected report, including its nested drafts, may reach the caller.
            fields.update(
                status="unavailable",
                answer=VERIFICATION_FAILURE,
                claims=[],
                sources={},
                results={},
                steps=[
                    step.model_copy(update={"status": "invalid", "cached": False}) if result else step
                    for step, result in executions
                ],
                warnings=[*warnings, "Report fields did not match the authorized snapshot."],
            )
            response = Answer(**fields)
            sources, results, status = {}, {}, "unavailable"
        subjects = sorted({record for source in sources.values() for record in source.record_ids})
        self.audit(
            AuditEvent(
                request_id=context.request_id,
                session_id=context.session_id,
                user_role=context.role,
                actor_id=context.principal_id,
                router_decision=response.plan,
                agents_called=[s.agent for s in response.steps],
                tools_called=["supervisor.read"],
                subject_ids=subjects,
                documents_retrieved=subjects,
                confidence=0,
                latency_ms=response.elapsed_ms,
                final_status=response.status,
            )
        )
        # A valid reader envelope alone says nothing about a nested draft or visible
        # claims. Publish only after verification and audit, without extending hit TTLs.
        for name, key in state.get("cache_keys", {}).items():
            if name not in results:
                with self.cache_lock:
                    self.cache.pop(key, None)
            elif not any(step.agent == name and step.cached for step, _ in executions):
                self._remember(key, authorized[name])
        if (
            self.conversation
            and state.get("remember_selection")
            and (state["intent"].agents or state["topic"] == Topic.LEAD_CHOICE)
            and (results or status == "clarification")
        ):
            metric = state.get("ticket_metric") or ""
            self.conversation.remember(
                context,
                state["intent"],
                state["selected"],
                state["topic"],
                opening=metric if metric.startswith("opened_") else None,
                filtered=bool(state["arguments"].get("clients", {}).get("request"))
                and state["intent"].client_mode == "overview",
                pending_change=state.get("pending_change"),
            )
        return {"response": response}

    async def run(self, question: Question, context: RequestContext) -> Answer:
        if not self.turns.acquire(blocking=False):
            raise ComponentUnavailableError("Supervisor is busy; retry later.")
        session_key = (context.principal_id, context.session_id)
        with self.cache_lock:
            if session_key in self.active_sessions:
                self.turns.release()
                raise ComponentUnavailableError(
                    "A question in this conversation is still running; retry afterward."
                )
            self.active_sessions.add(session_key)
        try:
            with tracing_context(enabled=False):
                result = await self.graph.ainvoke(
                    {"question": question, "context": context, "started": perf_counter()},
                    config={"callbacks": [], "recursion_limit": 6},
                )
            return result["response"]
        except Exception:
            raise ComponentUnavailableError(
                "Supervisor unavailable; no unaudited answer was returned."
            ) from None
        finally:
            with self.cache_lock:
                self.active_sessions.discard(session_key)
            self.turns.release()
