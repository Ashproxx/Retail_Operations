"""Read-only, scoped projections shared by workspace charts and report downloads."""

from datetime import date
from typing import Literal

from fastapi import HTTPException
from pydantic import Field, StrictBool, model_validator
from sqlalchemy import select

from app.security.policy import AccessDenied
from app.specialists.contracts import CompanyWorkforceQuery, InventoryQuery, Strict
from app.specialists.portfolio import inventory_cells
from app.specialists.project_answers import project_row
from app.specialists.sales import sales_series


class DashboardQuery(Strict):
    section: Literal["sales", "inventory", "workforce", "projects", "clients"]
    client_id: str | None = Field(None, pattern=r"^client-[1-3]$")
    start: date | None = None
    end: date | None = None
    location_id: str | None = Field(None, pattern=r"^location-[1-3]$")
    sku_id: str | None = Field(None, pattern=r"^sku-\d{3}$")
    project_id: str | None = Field(None, pattern=r"^project-\d+$")
    company: StrictBool = False
    department: Literal["1", "2", "3", "4"] | None = None

    @model_validator(mode="after")
    def scope(self):
        if self.company == bool(self.client_id) or (self.company and self.section != "workforce"):
            raise ValueError("Select one client or a company workforce summary.")
        if self.department and not self.company:
            raise ValueError("Reporting lines require company scope.")
        if (self.sku_id or self.location_id) and self.section not in ("sales", "inventory"):
            raise ValueError("Choose a stock or sales report.")
        if self.project_id and (self.section in ("sales", "inventory") or self.company):
            raise ValueError("Invalid project scope.")
        if self.section == "sales":
            if not self.start or not self.end or not 0 <= (self.end - self.start).days < 60:
                raise ValueError("Select between one and sixty days.")
        elif self.start or self.end:
            raise ValueError("Only sales has recorded historical series.")
        return self


def metric(label, value, unit="", **extra):
    return dict(label=label, value=value, unit=unit, **extra)


def total(rows, key):
    if rows and all(r[key] is not None for r in rows):
        return sum(r[key] for r in rows)
    return None


def sales(owner, ctx, query, scope):
    if query.end >= owner.as_of or (owner.as_of - query.start).days > 365:
        raise HTTPException(422, "Use completed days within the last year of the snapshot.")
    length = (query.end - query.start).days + 1
    series, _ = sales_series(
        owner, ctx, scope, days=(owner.as_of - query.start).days + length, sku_filter=query.sku_id
    )
    current, previous = series[length : 2 * length], series[:length]
    columns = {
        "day": "Day",
        "revenue_paise": "Net sales (paise)",
        "units": "Net units",
        "returns": "Returned",
        "prior_day": "Prior day",
        "prior_revenue_paise": "Prior sales (paise)",
        "prior_units": "Prior units",
        "prior_returns": "Prior returns",
    }
    rows = [
        {**row, **{"prior_" + k: v for k, v in prior.items()}}
        for row, prior in zip(current, previous, strict=True)
    ]
    metrics = [
        metric(label, total(current, k), unit, previous=total(previous, k))
        for k, label, unit in (
            ("revenue_paise", "Net sales", "paise"),
            ("units", "Net units", "units"),
            ("returns", "Returns", "units"),
        )
    ]
    metrics.append(
        metric(
            "Days recorded",
            sum(r["units"] is not None for r in current),
            "days",
            previous=sum(r["units"] is not None for r in previous),
        )
    )
    return (
        "Sales",
        "Sales after returns at each product's home store. Each prior day is aligned to the preceding equal period. Incomplete totals are unavailable.",
        columns,
        rows,
        metrics,
    )


def inventory(owner, ctx, query, scope):
    skus, locations, observed, stocks = inventory_cells(owner, ctx, scope)
    invalid = len(stocks) != len(observed)
    columns = {
        "sku": "SKU",
        "product": "Product",
        "variant": "Variant",
        "location": "Location",
        "on_hand": "On hand",
    }
    rows = []
    for sku in sorted(skus, key=lambda s: s["id"]):
        if query.sku_id and sku["id"] != query.sku_id:
            continue
        product = sku["data"]
        for loc in sorted(locations, key=lambda s: s["id"]):
            cell = observed.get((sku["id"], loc["id"]))
            rows.append(
                dict(
                    sku=sku["id"],
                    product=product["name"],
                    variant=f"{product['color']} / {product['size']}",
                    location=loc["data"]["name"],
                    on_hand=cell["data"]["on_hand"] if cell else None,
                )
            )
    units = total(rows, "on_hand") if not invalid else None
    metrics = [
        metric("Units on hand", units, "units"),
        metric("Catalog SKUs", len({r["sku"] for r in rows})),
        metric(
            "Out of stock", sum(r["on_hand"] == 0 for r in rows) if units is not None else None, "positions"
        ),
        metric("Missing counts", sum(r["on_hand"] is None for r in rows), "positions"),
    ]
    return (
        "Inventory",
        "Opening stock by product and location. Each position represents one SKU at one location. Missing counts are excluded from charts and prevent a complete stock total.",
        columns,
        rows,
        metrics,
    )


def projected(result, kind, columns):
    # Only these scalar fields ever reach a dashboard or an export.
    return [{key: row.fields[key] for key in columns} for row in result.rows if row.kind == kind]


def metrics_from(result, specs):
    return [
        metric(label, result.metrics[key].value if key in result.metrics else None, unit)
        for key, label, unit in specs
    ]


def workforce(registry, ctx, query, scope):
    if query.company:
        result = registry._owners["employees"].run(
            ctx, CompanyWorkforceQuery(mode="company", department=query.department)
        )
    else:
        result = registry.invoke("employees", ctx, scope)
    columns = {
        "date": "Date",
        "available_people": "Available people",
        "holiday_people": "On holiday",
        "capacity_hours": "Capacity (h)",
        "assigned_capacity_hours": "Assigned (h)",
    }
    rows = projected(result, "capacity_day", columns)
    metrics = metrics_from(
        result,
        [
            ("roster_count", "Roster", "people"),
            ("next_7_day_capacity", "Capacity", "h"),
            ("next_7_day_assigned_capacity", "Assigned", "h"),
            ("approved_leave_workdays_next_7", "Approved leave", "days"),
        ],
    )
    note = (
        "Simulated departments follow reporting lines, including each manager."
        if query.company
        else "Only commitments in the selected scope are included."
    )
    return (
        "Workforce",
        "Next seven days of planned capacity after approved leave and holidays. " + note,
        columns,
        rows,
        metrics,
    )


def projects(registry, ctx, query, scope):
    result = registry.invoke(
        "projects", ctx, dict(scope, mode="project" if query.project_id else "portfolio")
    )
    columns = {
        "project_id": "Project ID",
        "name": "Project",
        "rag": "Health",
        "task_count": "Tasks",
        "blocked_count": "Blocked",
        "velocity": "Velocity",
        "next_7_day_assigned_capacity": "Assigned (h)",
        "required_weekly_hours": "Required (h)",
    }
    rows = (
        [{k: v for k, v in project_row(result, portfolio=False).fields.items() if k in columns}]
        if query.project_id
        else projected(result, "portfolio_project", columns)
    )
    if not rows and result.metrics["project_count"].value:
        raise HTTPException(503, "Full project coverage could not be verified.")
    metrics = [
        metric("Projects", len(rows)),
        metric("Tasks", total(rows, "task_count")),
        metric("Blocked tasks", total(rows, "blocked_count")),
        metric("Assigned", total(rows, "next_7_day_assigned_capacity"), "h"),
    ]
    return (
        "Projects",
        "Health uses the project's recorded risk rules. Compare assigned hours over the next seven days with weekly requirements. Velocity is team-specific.",
        columns,
        rows,
        metrics,
    )


def clients(registry, ctx, scope):
    columns = {
        "id": "Ticket",
        "status": "Status",
        "recorded_priority": "Priority",
        "sla_due": "SLA deadline",
        "days_until_sla": "Days to deadline",
    }
    result = registry.invoke("clients", ctx, dict(scope, mode="overview", limit=100))
    rows = projected(result, "ticket", columns)
    while len(rows) < result.metrics["ticket_count"].value:
        page = registry.invoke("clients", ctx, dict(scope, mode="overview", limit=100, offset=len(rows)))
        batch = projected(page, "ticket", columns)
        if not batch:
            raise HTTPException(503, "Ticket coverage could not be verified.")
        rows.extend(batch)
    metrics = metrics_from(
        result,
        [
            ("ticket_count", "Tickets", ""),
            ("open_tickets", "Open", ""),
            ("overdue_tickets", "Overdue", ""),
            ("due_on_snapshot_date", "Due today", ""),
        ],
    )
    return (
        "Client relations",
        "Deadlines are relative to the snapshot. Overdue counts include open tickets only. Ticket text and contact details are withheld.",
        columns,
        rows,
        metrics,
    )


def build_report(registry, ctx, query):
    if query.section in ("sales", "inventory"):
        scope = InventoryQuery(client_id=query.client_id, mode="portfolio", location_id=query.location_id)
        handler = sales if query.section == "sales" else inventory
        owner = registry._owners["inventory"]
        if query.sku_id:
            # Loading the optional world models at app import would register tables
            # on the independent seasonal ledger's shared SQLAlchemy metadata.
            from app.data_gen.models import WorldRecord

            owner._authorize(ctx, scope)
            owner._verify_file()
            sku = WorldRecord.__table__.c
            with owner.engine.connect() as db:
                if not db.scalar(
                    select(sku.id).where(
                        sku.kind == "sku", sku.id == query.sku_id, sku.client_id == query.client_id
                    )
                ):
                    raise AccessDenied("Candidate scope is not permitted.")
        report = handler(owner, ctx, query, scope)
    else:
        scope = dict(client_id=query.client_id, project_id=query.project_id)
        if query.section == "workforce":
            report = workforce(registry, ctx, query, scope)
        elif query.section == "projects":
            report = projects(registry, ctx, query, scope)
        else:
            report = clients(registry, ctx, scope)
    title, note, columns, rows, metrics = report
    return dict(
        title=title,
        note=note,
        columns=columns,
        rows=rows,
        metrics=metrics,
        source="SYNTHETIC",
        as_of=registry.inventory_as_of.isoformat(),
        filters=query.model_dump(mode="json", exclude_none=True, exclude_defaults=True),
    )
