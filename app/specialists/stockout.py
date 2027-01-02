"""Fourteen-day demand scenarios for an item or a client's authorized home-store series."""

from collections import defaultdict
from datetime import timedelta
from decimal import Decimal
from math import ceil
from typing import TYPE_CHECKING

from sqlalchemy import select

from app.api.schemas import RequestContext
from app.data_gen.models import WorldSale
from app.specialists.contracts import EvidenceRow, InventoryQuery, Metric, Source, SpecialistResult
from app.specialists.forecast import contiguous_sales

if TYPE_CHECKING:
    from app.specialists.inventory import Inventory


def assumption(context: RequestContext, change: float | None) -> Source:
    return Source(
        record_ids=[f"request:{context.request_id}"],
        description=(
            f"User-supplied relative demand change: {change}; not observed data"
            if change is not None
            else "No relative demand change was supplied. What-if values are unavailable."
        ),
    )


def projection(sold_28_days: int, stock: int, change: float) -> dict:
    # Compute the whole-unit gap before rounding for display. Binary rounding can add a spurious unit.
    units = Decimal(sold_28_days) * (1 + Decimal(str(change))) / 2
    return {
        "forecast_units": float(round(units, 4)),
        "days_cover": float(round(14 * stock / units, 4)) if units else None,
        "shortfall": max(0, ceil(units) - stock),
    }


def simulate(
    owner: "Inventory",
    context: RequestContext,
    query: InventoryQuery,
    skus: list,
    locations: list,
    observed: dict,
) -> SpecialistResult:
    change = query.demand_change
    if change is None:
        raise ValueError("Supply a demand change for the simulation.")
    # The generator records one sales series per SKU. Never pool warehouse stock with a store.
    allowed = {row["id"] for row in locations}
    pairs = sorted(
        (row["id"], row["data"]["home_location"])
        for row in skus
        if row["data"].get("home_location") in allowed
    )
    sales = WorldSale.__table__.c
    statement = (
        select(sales.sku_id, sales.location_id, sales.day, sales.quantity)
        .where(
            sales.sku_id.in_([sku for sku, _ in pairs]),
            sales.location_id.in_(allowed),
            sales.day >= owner.as_of - timedelta(days=28),
            sales.day < owner.as_of,
        )
        .order_by(sales.day)
    )
    history = defaultdict(list)
    with owner.engine.connect() as connection:
        for sale in connection.execute(statement).mappings():
            history[sale.sku_id, sale.location_id].append(sale)

    sources = {
        "scope": Source(
            record_ids=[query.client_id, *sorted(allowed), *(sku for sku, _ in pairs)],
            description="Selected client and permitted home stores. Opening-only locations are excluded.",
        ),
        "assumption": assumption(context, change),
    }
    rows = []
    unknown = 0
    for sku, location in pairs:
        stock = observed.get((sku, location))
        series = history[sku, location]
        records = [sku, location]
        if stock:
            records.append(stock["id"])
        records.extend(f"sale:{sku}:{location}:{sale.day}" for sale in series)
        sources[sku] = Source(record_ids=records, description="Dated stock and preceding daily sales records")
        fields = {
            "sku_id": sku,
            "location_id": location,
            "on_hand": stock["data"]["on_hand"] if stock else None,
        }
        recent = contiguous_sales(series, owner.as_of)
        if stock is None or len(recent) != 28:
            unknown += 1
            missing = owner.as_of - timedelta(days=len(recent) + 1)
            fields["unavailable"] = (
                "Missing or invalid stock"
                if not stock
                else f"Missing or invalid sales on {missing} in the 28-day window"
            )
        else:
            sold = sum(sale.quantity for sale in recent)
            fields["baseline_units"] = sold / 2
            fields.update(projection(sold, fields["on_hand"], change))
        rows.append(EvidenceRow(kind="stockout_scenario", fields=fields, sources=[sku, "assumption"]))

    rows.sort(key=lambda row: row.fields.get("shortfall", -1), reverse=True)
    risks = [row.fields for row in rows if row.fields.get("shortfall")]
    evaluated = len(pairs) - unknown
    complete = bool(pairs) and not unknown
    refs = list(sources)
    metrics = {
        "what_if_demand_change": Metric(
            value=change, unit="fraction (user assumption)", sources=["assumption"]
        ),
        "eligible_skus": Metric(value=len(pairs), unit="SKUs at authorized home stores", sources=["scope"]),
        "evaluated_skus": Metric(value=evaluated, unit="SKUs with complete evidence", sources=refs),
        "at_risk_skus": Metric(
            value=len(risks) if complete else None, unit="SKUs short within 14 days", sources=refs
        ),
    }
    summary = (
        f"For {query.client_id} at {', '.join(sorted({loc for _, loc in pairs}))}, "
        f"with a {change * 100:+g}% demand change and no receipts over 14 days, "
        f"{len(risks)} of {evaluated} evaluated SKUs would run short."
        if evaluated
        else "No authorized home-store series has enough evidence for this 14-day scenario."
    )
    if risks:
        examples = [f"{row['sku_id']} ({row['shortfall']} units)" for row in risks[:5]]
        summary += " Largest shortfalls include " + ", ".join(examples) + "."
    if unknown:
        summary += f" {unknown} additional SKUs lack valid stock or history. The total is unknown."
    return owner.result(
        agent="inventory",
        status="success" if complete else "insufficient_data",
        summary=summary,
        summary_sources=refs,
        metrics=metrics,
        rows=rows,
        sources=sources,
        alerts=[],
        recommendations=[],
        limitations=[
            "Synthetic snapshot. Each SKU uses its home store's last 28 days of fulfilled sales, which can understate demand.",
            "Shortfall is the whole units required above stock, with no transfers or receipts. Zero sales give unknown days of cover.",
        ],
    )
