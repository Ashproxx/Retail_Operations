"""Client-wide snapshot summaries with explicit coverage and reused project calculations."""

from collections import Counter
from typing import TYPE_CHECKING

from sqlalchemy import select

from app.api.schemas import RequestContext, Role
from app.security.policy import AccessDenied
from app.specialists.contracts import (
    EvidenceRow,
    Finding,
    InventoryQuery,
    Metric,
    ProjectQuery,
    Source,
    SpecialistResult,
)
from app.specialists.project_answers import project_row
from app.specialists.sales import previous_day

if TYPE_CHECKING:
    from app.specialists.inventory import Inventory
    from app.specialists.projects import ProjectAgent


def inventory_cells(owner: "Inventory", context: RequestContext, query: InventoryQuery):
    from app.data_gen.models import WorldRecord

    owner._authorize(context, query)
    owner._verify_file()
    table = WorldRecord.__table__
    with owner.engine.connect() as db:
        client = db.execute(
            select(table.c.id).where(table.c.kind == "client", table.c.id == query.client_id)
        ).first()
        if client is None:
            raise AccessDenied("Candidate scope is not permitted.")
        locations = [dict(r) for r in db.execute(select(table).where(table.c.kind == "location")).mappings()]
        locations = [
            r
            for r in locations
            if (context.role == Role.ADMIN or r["id"] in context.store_ids)
            and (query.location_id is None or r["id"] == query.location_id)
            and (not query.stores_only or r["data"].get("type") == "store")
        ]
        if not locations:
            raise AccessDenied("Candidate scope is not permitted.")
        skus = [
            dict(r)
            for r in db.execute(
                select(table).where(table.c.kind == "sku", table.c.client_id == query.client_id)
            ).mappings()
        ]
        stocks = [
            dict(r)
            for r in db.execute(
                select(table).where(
                    table.c.kind == "stock",
                    table.c.client_id == query.client_id,
                    table.c.data["location_id"].as_string().in_([r["id"] for r in locations]),
                )
            ).mappings()
        ]
    sku_ids = {r["id"] for r in skus}
    expected = {(sku, location["id"]) for sku in sku_ids for location in locations}
    observed = {}
    counts = Counter((r["data"].get("sku_id"), r["data"].get("location_id")) for r in stocks)
    for row in stocks:
        data = row["data"]
        cell = (data.get("sku_id"), data.get("location_id"))
        if cell in expected and counts[cell] == 1 and owner.valid_stock(row):
            observed[cell] = row
    return skus, locations, observed, stocks


def inventory_portfolio(
    owner: "Inventory", context: RequestContext, query: InventoryQuery
) -> SpecialistResult:
    skus, locations, observed, stocks = inventory_cells(owner, context, query)
    invalid = len(stocks) != len(observed)
    sku_ids = {r["id"] for r in skus}
    expected = {(sku, location["id"]) for sku in sku_ids for location in locations}
    if query.mode == "stockout":
        from app.specialists.stockout import simulate

        return simulate(owner, context, query, skus, locations, observed)
    complete = bool(expected) and set(observed) == expected and not invalid
    units = sum(r["data"]["on_hand"] for r in observed.values())
    sources = {
        "catalog": Source(
            record_ids=sorted(sku_ids) or [query.client_id],
            description="Client SKU catalog; product count is not stock quantity",
        ),
        "locations": Source(
            record_ids=sorted(r["id"] for r in locations),
            description="Authorized locations included in this request; not necessarily every location",
        ),
        "stock": Source(
            record_ids=sorted(r["id"] for r in stocks) or [query.client_id],
            description="Recorded dated stock snapshots, including opening-only warehouse snapshots; not a transaction ledger",
        ),
    }
    metrics = {
        "catalog_skus": Metric(
            value=len(sku_ids), unit="catalog products, not units in stock", sources=["catalog"]
        ),
        "included_locations": Metric(
            value=len(locations), unit="authorized locations", sources=["locations"]
        ),
        "expected_stock_cells": Metric(
            value=len(expected), unit="SKU/location pairs", sources=["catalog", "locations"]
        ),
        "observed_stock_cells": Metric(
            value=len(observed), unit="valid dated SKU/location observations", sources=["stock"]
        ),
        "missing_stock_cells": Metric(
            value=len(expected - observed.keys()),
            unit="unobserved or invalid pairs",
            sources=["catalog", "locations", "stock"],
        ),
        "invalid_stock_records": Metric(
            value=len(stocks) - len(observed), unit="rejected or ambiguous stock records", sources=["stock"]
        ),
        "on_hand": Metric(
            value=units if complete else None,
            unit="units across the complete selected stock scope",
            sources=["catalog", "locations", "stock"],
        ),
        "observed_on_hand": Metric(
            value=units if observed else None,
            unit="units in valid observed snapshots only; may be partial",
            sources=["stock"],
        ),
        "zero_stock_cells": Metric(
            value=sum(r["data"]["on_hand"] == 0 for r in observed.values()) if observed else None,
            unit="observed zero-stock pairs; not proof of lost sales or stockout events",
            sources=["stock"],
        ),
    }
    rows = []
    for location in sorted(locations, key=lambda r: r["id"]):
        selected = [r for (sku, loc), r in observed.items() if loc == location["id"]]
        ref = "stock/" + location["id"]
        sources[ref] = Source(
            record_ids=sorted(r["id"] for r in selected) or [location["id"]],
            description="Valid stock observations at this authorized location",
        )
        rows.append(
            EvidenceRow(
                kind="inventory_location",
                fields={
                    "location_id": location["id"],
                    "observed_cells": len(selected),
                    "expected_cells": len(skus),
                    "observed_units": sum(r["data"]["on_hand"] for r in selected) if selected else None,
                },
                sources=[ref, "catalog"],
            )
        )
    previous_day(owner, context, query, metrics, sources)
    return owner.result(
        agent="inventory",
        status="success" if complete else "insufficient_data",
        summary="Client inventory snapshot across authorized locations; catalog counts and on-hand units are separate.",
        summary_sources=["catalog", "locations", "stock"],
        metrics=metrics,
        alerts=[]
        if complete
        else [
            Finding(
                code="incomplete_stock",
                message="Stock coverage is incomplete or invalid; a total was not inferred.",
                sources=["catalog", "locations", "stock"],
            )
        ],
        recommendations=[],
        sources=sources,
        rows=rows,
        limitations=[
            "SYNTHETIC dated snapshot, not today's active ledger. Only authorized locations are included.",
            "Warehouse and non-home locations can be opening-only snapshots without sales or historical movements.",
            "Zero stock is not proof of unmet demand. Forecast/reorder/supplier analysis requires an explicit SKU/location drill-down.",
            "An empty catalog or absent snapshot does not establish zero stock. No operational changes are executed.",
        ],
    )


def project_portfolio(
    owner: "ProjectAgent", context: RequestContext, query: ProjectQuery
) -> SpecialistResult:
    records, _, _, _ = owner._read(query.client_id, None)
    projects = sorted((r for r in records if r["kind"] == "project"), key=lambda r: r["id"])
    sources = {
        "portfolio": Source(
            record_ids=[r["id"] for r in projects] or [query.client_id],
            description="All project records in the selected client snapshot",
        )
    }
    metrics = {
        "project_count": Metric(value=len(projects), unit="recorded client projects", sources=["portfolio"])
    }
    limits = [
        "SYNTHETIC client-scoped project portfolio; absence of records is not proof of no real projects.",
        "Velocity/story points and staffing capacity are not summed across projects or treated as company utilisation.",
        "Per-project method/RAG evidence reuses the existing Project specialist. Suggestions require human review.",
    ]
    if not projects or len(projects) > 50:
        return owner.result(
            agent="projects",
            status="insufficient_data",
            summary="Portfolio needs project records within the 50-project processing bound; no partial total is reported.",
            summary_sources=["portfolio"],
            metrics=metrics,
            alerts=[],
            recommendations=[],
            sources=sources,
            rows=[],
            limitations=limits,
        )
    rows, alerts, recommendations, states = [], [], [], []
    for project in projects:
        pid = project["id"]
        result = owner.run(context, ProjectQuery(client_id=query.client_id, project_id=pid))

        def refs(keys: list[str], prefix: str = pid) -> list[str]:
            return [prefix + "/" + key for key in keys]

        sources.update({pid + "/" + key: source for key, source in result.sources.items()})
        states.append(result.metrics["rag"].value)
        rows.append(project_row(result, portfolio=True))
        for collection, target in ((result.alerts, alerts), (result.recommendations, recommendations)):
            target.extend(
                Finding(code=pid + "/" + f.code, message=pid + ": " + f.message, sources=refs(f.sources))
                for f in collection
            )
    rag_refs = [r for row in rows for r in row.sources]
    for state in ("green", "amber", "red"):
        metrics["projects_" + state] = Metric(
            value=states.count(state), unit="projects with known " + state + " RAG", sources=rag_refs
        )
    unknown = sum(s not in {"green", "amber", "red"} for s in states)
    metrics["projects_unknown"] = Metric(
        value=unknown, unit="projects without enough RAG evidence", sources=rag_refs
    )
    metrics["portfolio_rag"] = Metric(
        value=None if unknown else "red" if "red" in states else "amber" if "amber" in states else "green",
        unit="worst known project status, only if every project has evidence",
        sources=rag_refs,
    )
    return owner.result(
        agent="projects",
        status="insufficient_data" if unknown else "success",
        summary="Client project portfolio using each project's own evidence and method rules; no cross-team velocity average.",
        summary_sources=["portfolio"],
        metrics=metrics,
        alerts=alerts,
        recommendations=recommendations,
        sources=sources,
        rows=rows,
        limitations=limits,
    )
