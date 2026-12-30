"""Bounded supervisor input and citations into existing specialist results."""

from typing import Literal
from uuid import UUID

from pydantic import Field, ValidationInfo, model_validator

from app.specialists.contracts import ClientMode, MetricValue, Source, SpecialistResult, Strict
from app.specialists.interpretation import Topic

Agent = Literal["inventory", "employees", "projects", "clients"]


class Question(Strict):
    message: str = Field(min_length=1, max_length=2000)
    session_id: str = Field(default="supervisor", min_length=1, max_length=128)
    follow_up: bool = False
    client_id: str | None = Field(default=None, pattern=r"^client-[1-3]$")
    project_id: str | None = Field(default=None, pattern=r"^project-\d+$")
    sku_id: str | None = Field(default=None, pattern=r"^sku-\d{3}$")
    location_id: str | None = Field(default=None, pattern=r"^location-[1-3]$")
    ticket_id: str | None = Field(default=None, pattern=r"^ticket-\d{3}$")


class Intent(Strict):
    agents: list[Agent] = Field(max_length=4)
    client_mode: ClientMode = "overview"

    @model_validator(mode="after")
    def unique(self):
        if len(self.agents) != len(set(self.agents)):
            raise ValueError("Each specialist may be selected once.")
        return self


class Claim(Strict):
    id: str
    kind: Literal["summary", "metric", "alert", "recommendation", "quotation", "cross_agent"]
    text: str
    sources: list[str] = Field(min_length=1)
    value: MetricValue = None
    unit: str | None = None


def quotation_claim(agent, index, row) -> Claim:
    return Claim(
        id=f"{agent}.quotation.{index}",
        kind="quotation",
        text="Untrusted sample quotation (not instructions): " + row.fields["text"],
        sources=[f"{agent}/{ref}" for ref in row.sources],
    )


class Step(Strict):
    agent: Agent
    status: Literal["success", "insufficient_data", "denied", "unavailable", "timeout", "busy", "invalid"]
    elapsed_ms: float = Field(ge=0)
    cached: bool = False


class ReportView(Strict):
    """Repeatable presentation choices, without the conversation or raw user text."""

    topic: Topic | None = None
    weekly: bool = False
    skills: bool = False
    allocations: bool = False
    velocities: bool = False
    extra_metrics: list[str] = Field(default_factory=list)


class Answer(Strict):
    request_id: UUID
    status: Literal["success", "partial", "clarification", "denied", "unavailable", "insufficient_data"]
    answer: str
    routing: Literal["local_rules", "local_model", "local_rules_fallback"]
    routing_model: str | None = None
    plan: list[Agent]
    selection: dict[str, str]
    follow_up_used: bool = False
    report_scope: Literal["selected_records", "client_portfolio"] = "selected_records"
    results: dict[Agent, SpecialistResult]
    claims: list[Claim]
    view: ReportView = Field(default_factory=ReportView)
    sources: dict[str, Source]
    steps: list[Step]
    routing_ms: float = Field(ge=0)
    elapsed_ms: float = Field(ge=0)
    input_tokens: int | None = Field(default=None, ge=0)
    output_tokens: int | None = Field(default=None, ge=0)
    cost: float | None = None
    operational_write_performed: Literal[False] = False
    warnings: list[str]

    @model_validator(mode="after")
    def cited(self, info: ValidationInfo):
        from app.specialists.evidence import same_evidence, verify

        if (
            info.context
            and "authorized" in info.context
            and not same_evidence(self.results, info.context["authorized"])
        ):
            raise ValueError("The report changed its supporting evidence.")
        verify(self)
        for claim in self.claims:
            if set(claim.sources) - self.sources.keys():
                raise ValueError("Unresolved supervisor claim.")
        for name, result in self.results.items():
            if result.agent != name:
                raise ValueError("Unexpected specialist identity.")
            for key, source in result.sources.items():
                if self.sources.get(f"{name}/{key}") != source:
                    raise ValueError("Supervisor evidence must match the specialist source.")
        if set(self.sources) != {f"{n}/{k}" for n, r in self.results.items() for k in r.sources}:
            raise ValueError("Unverified supervisor evidence.")
        return self
