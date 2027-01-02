"""Structured evidence contracts; confidence is unknown unless actually calibrated."""

from datetime import date
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictFloat, StrictInt, model_validator


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class InventoryQuery(Strict):
    client_id: str = Field(pattern=r"^client-[1-3]$")
    mode: Literal["item", "portfolio", "stockout"] = "item"
    sku_id: str | None = Field(default=None, pattern=r"^sku-\d{3}$")
    location_id: str | None = Field(default=None, pattern=r"^location-[1-3]$")
    demand_change: float | None = Field(default=None, ge=-0.5, le=1.0)
    stores_only: StrictBool = False

    @model_validator(mode="after")
    def scope_selection(self):
        if self.stores_only and (self.location_id or self.mode == "item"):
            raise ValueError("A store portfolio cannot select a single location.")
        if self.mode == "item" and (self.sku_id is None or self.location_id is None):
            raise ValueError("Item analysis requires a SKU and location.")
        if self.mode != "item" and self.sku_id is not None:
            raise ValueError("Portfolio analysis cannot silently select one SKU.")
        if self.mode == "stockout" and self.demand_change is None:
            raise ValueError("Stockout simulation requires an explicit relative demand change.")
        if self.mode == "portfolio" and self.demand_change is not None:
            raise ValueError(
                "Ordinary portfolio scenarios are unavailable. Use stockout mode for a multi-SKU scenario."
            )
        return self


class WorkforceScope(Strict):
    client_id: str = Field(pattern=r"^client-[1-3]$")
    project_id: str | None = Field(default=None, pattern=r"^project-\d+$")


class AggregateWorkforceQuery(WorkforceScope):
    mode: Literal["aggregate"] = "aggregate"


class CompanyWorkforceQuery(Strict):
    mode: Literal["company"]
    department: Literal["1", "2", "3", "4"] | None = None


class WorkforceQuery(WorkforceScope):
    mode: Literal["aggregate", "private"] = "aggregate"
    employee_id: str | None = Field(default=None, pattern=r"^employee-\d{3}$")

    @model_validator(mode="after")
    def private_selection(self):
        if (self.mode == "private") != (self.employee_id is not None):
            raise ValueError("Individual selection is available only in explicit private mode.")
        return self


class PrivateEmployee(Strict):
    display_name: str = Field(strict=True, min_length=1)
    email: str = Field(strict=True, min_length=1)
    salary_cents_month: int = Field(strict=True, ge=0)


class ProjectQuery(Strict):
    client_id: str = Field(pattern=r"^client-[1-3]$")
    mode: Literal["project", "portfolio"] = "project"
    project_id: str | None = Field(default=None, pattern=r"^project-\d+$")

    @model_validator(mode="after")
    def scope_selection(self):
        if (self.mode == "project") != (self.project_id is not None):
            raise ValueError("Select a project or explicitly request the client portfolio.")
        return self


ClientMode = Literal[
    "overview", "ticket", "faq", "weekly_report", "meetings", "agreement_history", "ticket_history"
]


class ClientQuery(WorkforceScope):
    mode: ClientMode = "overview"
    request: str | None = Field(default=None, min_length=1, max_length=2000)
    ticket_id: str | None = Field(default=None, pattern=r"^ticket-\d{3}$")
    question: str | None = Field(default=None, min_length=1, max_length=2000)
    tone: Literal["neutral", "warm", "formal"] = "neutral"
    offset: int = Field(default=0, ge=0, le=100000)
    limit: int = Field(default=25, ge=1, le=100)

    @model_validator(mode="after")
    def selection(self):
        if self.request is not None and (
            self.mode not in {"overview", "meetings"} or not self.request.strip()
        ):
            raise ValueError("Ticket and meeting filters require a nonempty request.")
        if (self.mode in {"ticket", "ticket_history"}) != (self.ticket_id is not None):
            raise ValueError("Ticket mode requires one ticket selection.")
        if (self.mode == "faq") != (self.question is not None):
            raise ValueError("FAQ mode requires one question.")
        if self.question is not None and not self.question.strip():
            raise ValueError("Supply a nonempty question.")
        if self.mode == "weekly_report" and not self.project_id:
            raise ValueError("A weekly report requires an explicit project.")
        return self


class Source(Strict):
    record_ids: list[str] = Field(min_length=1)
    source: Literal["SYNTHETIC"] = "SYNTHETIC"
    description: str


# Keep numbers in their original JSON types. In particular, a boolean is never a count.
MetricValue = StrictInt | StrictFloat | str | None


class Metric(Strict):
    value: MetricValue
    unit: str
    sources: list[str] = Field(min_length=1)


class Finding(Strict):
    code: str
    message: str
    sources: list[str] = Field(min_length=1)


class EvidenceRow(Strict):
    kind: str
    fields: dict[str, MetricValue | StrictBool | list[str]]
    sources: list[str] = Field(min_length=1)


class SpecialistResult(Strict):
    agent: Literal["inventory", "employees", "projects", "clients"]
    source: Literal["SYNTHETIC"] = "SYNTHETIC"
    as_of: date
    snapshot_fingerprint: str = Field(pattern=r"^[a-f0-9]{64}$")
    status: Literal["success", "insufficient_data"]
    summary: str
    summary_sources: list[str] = Field(min_length=1)
    metrics: dict[str, Metric]
    alerts: list[Finding]
    recommendations: list[Finding]
    sources: dict[str, Source]
    confidence: float | None = Field(default=None, ge=0, le=1)
    limitations: list[str]
    rows: list[EvidenceRow] = Field(default_factory=list)

    @model_validator(mode="after")
    def citations_resolve(self):
        refs = list(self.summary_sources)
        for item in [*self.metrics.values(), *self.alerts, *self.recommendations, *self.rows]:
            refs.extend(item.sources)
        if set(refs) - self.sources.keys():
            raise ValueError("Every reported claim must resolve to supplied evidence.")
        return self
