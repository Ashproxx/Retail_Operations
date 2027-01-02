"""Read-only candidate inventory tools; no model-generated SQL or stock mutations."""

import math
from datetime import timedelta
from statistics import mean, pstdev

from sqlalchemy import and_, func, select

from app.api.schemas import RequestContext, Role
from app.data_gen.models import WorldRecord, WorldSale
from app.security.policy import PERMISSIONS, AccessDenied
from app.specialists.candidate import Candidate
from app.specialists.contracts import Finding, InventoryQuery, Metric, Source, SpecialistResult
from app.specialists.errors import CandidateChanged as CandidateChanged
from app.specialists.forecast import contiguous_sales, inventory_days, sales_comparison, valid_delivery
from app.specialists.sales import previous_day
from app.specialists.stockout import assumption, projection


class InventoryAgent(Candidate):
    def valid_stock(self, row) -> bool:
        data = row["data"]
        return (
            row["id"] == f"stock-{data.get('sku_id')}-{data.get('location_id')}"
            and data.get("as_of") == self.as_of.isoformat()
            and type(data.get("on_hand")) is int
            and data["on_hand"] >= 0
        )

    def _authorize(self, context: RequestContext, query: InventoryQuery) -> None:
        actions = PERMISSIONS.get(context.role, frozenset())
        if not {"inventory.read", "forecast.read", "supply.read"} <= actions:
            raise AccessDenied("Inventory specialist is not permitted.")
        if context.role != Role.ADMIN and (
            query.client_id not in self.grants.get(context.principal_id, frozenset())
            or (query.location_id is not None and query.location_id not in context.store_ids)
            or (
                query.location_id is None
                and not set(context.store_ids) & {"location-1", "location-2", "location-3"}
            )
        ):
            raise AccessDenied("Candidate scope is not permitted.")

    def run(self, context: RequestContext, query: InventoryQuery) -> SpecialistResult:
        self._authorize(context, query)
        self._verify_file()
        if query.mode in {"portfolio", "stockout"}:
            from app.specialists.portfolio import inventory_portfolio

            return inventory_portfolio(self, context, query)
        records = WorldRecord.__table__
        sales = WorldSale.__table__
        with self.engine.connect() as connection:
            sku = (
                connection.execute(
                    select(records).where(
                        records.c.id == query.sku_id,
                        records.c.kind == "sku",
                        records.c.client_id == query.client_id,
                    )
                )
                .mappings()
                .one_or_none()
            )
            if not sku:
                raise AccessDenied("Candidate scope is not permitted.")
            stocks = (
                connection.execute(
                    select(records).where(
                        records.c.kind == "stock",
                        records.c.client_id == query.client_id,
                        records.c.data["sku_id"].as_string() == query.sku_id,
                        records.c.data["location_id"].as_string() == query.location_id,
                    )
                )
                .mappings()
                .all()
            )
            if not stocks:
                raise AccessDenied("Candidate scope is not permitted.")
            stock = stocks[0]
            if len(stocks) != 1 or not self.valid_stock(stock):
                return self.result(
                    agent="inventory",
                    status="insufficient_data",
                    summary="A unique valid stock snapshot is required for item analysis.",
                    summary_sources=["stock"],
                    metrics={},
                    alerts=[],
                    recommendations=[],
                    sources={
                        "stock": Source(
                            record_ids=[row["id"] for row in stocks],
                            description="Rejected stock observations",
                        )
                    },
                    limitations=["The dated stock evidence is ambiguous or invalid."],
                )
            history = [
                dict(row)
                for row in connection.execute(
                    select(sales)
                    .where(
                        sales.c.sku_id == query.sku_id,
                        sales.c.location_id == query.location_id,
                        sales.c.day >= self.as_of - timedelta(days=120),
                        sales.c.day < self.as_of,
                    )
                    .order_by(sales.c.day)
                ).mappings()
            ]
            supplier = sku["data"]["supplier_id"]
            deliveries = [
                dict(row)
                for row in connection.execute(
                    select(records).where(
                        records.c.kind == "delivery", records.c.data["supplier_id"].as_string() == supplier
                    )
                ).mappings()
            ]
            values = (
                connection.execute(
                    select(
                        records.c.id.label("sku_id"),
                        func.sum(sales.c.revenue_cents).label("value"),
                        func.count(sales.c.day).label("days"),
                    )
                    .select_from(
                        records.outerjoin(
                            sales,
                            and_(
                                records.c.id == sales.c.sku_id,
                                sales.c.location_id == query.location_id,
                                sales.c.day >= self.as_of - timedelta(days=90),
                                sales.c.day < self.as_of,
                            ),
                        )
                    )
                    .where(
                        records.c.kind == "sku",
                        records.c.client_id == query.client_id,
                        records.c.data["home_location"].as_string() == query.location_id,
                    )
                    .group_by(records.c.id)
                    .order_by(func.sum(sales.c.revenue_cents).desc(), records.c.id)
                )
                .mappings()
                .all()
            )
        sources = {
            "stock": Source(record_ids=[stock["id"]], description="Current candidate location stock"),
            "sku": Source(record_ids=[query.sku_id], description="Client-owned SKU and quoted lead time"),
        }
        metrics = {}
        alerts = []
        recommendations = []

        def metric(name, value, unit, *refs):
            metrics[name] = Metric(value=value, unit=unit, sources=list(refs))

        on_hand = stock["data"]["on_hand"]
        metric("on_hand", on_hand, "units", "stock")
        if on_hand == 0:
            alerts.append(
                Finding(
                    code="out_of_stock",
                    message="No units are on hand in the dated stock snapshot.",
                    sources=["stock"],
                )
            )
        metric("as_of", self.as_of.isoformat(), "date", "stock")
        metric("quoted_lead_days", sku["data"]["quoted_lead_days"], "days quoted by supplier", "sku")
        metric("history_days", len(history), "days", "stock")
        previous_day(self, context, query, metrics, sources)
        limits = [
            "SYNTHETIC sales and stock at the indicated snapshot date.",
            "Deterministic calculations, not an LLM decision or calibrated confidence.",
            "Forecast targets fulfilled sales; stockouts may censor demand.",
            "No purchase orders, transfers or stock changes are executed.",
            "Safety stock assumes independent daily variability and stable lead time; no service-level guarantee.",
        ]
        if not history:
            return self.result(
                agent="inventory",
                status="insufficient_data",
                summary="Stock snapshot available; this location has no daily sales history.",
                summary_sources=["stock"],
                metrics=metrics,
                alerts=alerts,
                recommendations=[],
                sources=sources,
                limitations=limits,
            )
        sources["sales"] = Source(
            record_ids=[f"sale:{r['sku_id']}:{r['location_id']}:{r['day'].isoformat()}" for r in history],
            description="Exact daily sales composite keys, oldest first",
        )
        metrics["history_days"].sources = ["sales"]
        history = contiguous_sales(history, self.as_of)
        metric("contiguous_sales_days", len(history), "complete days through yesterday, up to 120", "sales")
        if len(history) < 120:
            missing = self.as_of - timedelta(days=len(history) + 1)
            withheld = [
                name
                for days, name in (
                    (14, "7-day comparison"),
                    (28, "forecast and reorder point"),
                    (42, "holdout errors"),
                    (56, "28-day comparison"),
                    (112, "56-day comparison"),
                    (120, "dead-stock check"),
                )
                if len(history) < days
            ]
            limits.append(
                f"Missing or invalid sales on {missing}. Unavailable calculations include "
                + ", ".join(withheld)
                + "."
            )
        promotional = sales_comparison(history, self.as_of, metric)
        if promotional is None:
            return self.result(
                agent="inventory",
                status="insufficient_data",
                summary="The forecast and reorder point require 28 complete days of recorded sales.",
                summary_sources=["sales"],
                metrics=metrics,
                alerts=alerts,
                recommendations=[],
                sources=sources,
                limitations=limits,
            )
        last28 = history[-28:]
        quantities = [r["quantity"] for r in last28]
        average = mean(quantities)
        deviation = pstdev(quantities)
        lead = sku["data"]["quoted_lead_days"]
        rows = inventory_days(self.as_of, history, on_hand, promotional, query.demand_change, metric)
        limits.append(
            "Daily projections round cumulative sales up to whole units and assume no receipts, transfers or returns."
        )
        limits.append(
            "Promotion projections use the synthetic Jan/Jun/Nov 10-12 calendar and a fixed 1.8x multiplier. Reorder and what-if metrics retain the unadjusted baseline."
        )
        verified = [r for r in deliveries if valid_delivery(r["data"], self.as_of)]
        if len(verified) != len(deliveries):
            sources["rejected_deliveries"] = Source(
                record_ids=sorted(r["id"] for r in deliveries if r not in verified),
                description="Unverified supplier records",
            )
            alerts.append(
                Finding(
                    code="invalid_delivery",
                    message="Excluded inconsistent or incomplete supplier observations.",
                    sources=["rejected_deliveries"],
                )
            )
        deliveries = verified
        if deliveries:
            deliveries.sort(key=lambda r: (r["data"]["ordered_on"], r["id"]))
            data = [r["data"] for r in deliveries]
            recent = data[-4:]
            sources["supplier"] = Source(
                record_ids=[supplier] + [r["id"] for r in deliveries],
                description="Shared supplier observations linked to this SKU; not client-specific performance",
            )
            lead = mean(r["actual_lead_days"] for r in recent)
            metric("supplier_verified_deliveries", len(data), "deliveries", "supplier")
            metric(
                "supplier_p90_lead_days",
                sorted(r["actual_lead_days"] for r in data)[math.ceil(0.9 * len(data)) - 1],
                "days; nearest rank",
                "supplier",
            )
            metric(
                "supplier_on_time_defect_free",
                sum(r["received_on"] <= r["due_on"] and r["defect_units"] == 0 for r in data) / len(data),
                "fraction of verified deliveries",
                "supplier",
            )
            metric(
                "supplier_on_time",
                sum(r["received_on"] <= r["due_on"] for r in data) / len(data),
                "fraction",
                "supplier",
            )
            metric(
                "supplier_defect_rate",
                sum(r["defect_units"] for r in data) / sum(r["units"] for r in data),
                "fraction",
                "supplier",
            )
            metric(
                "supplier_lead_variance",
                pstdev([r["actual_lead_days"] for r in data]) ** 2,
                "days squared",
                "supplier",
            )
            baseline = mean(r["actual_lead_days"] for r in data[:-4]) if len(data) > 4 else None
            metric(
                "supplier_lead_ratio",
                lead / baseline if baseline else None,
                "recent / earlier mean",
                "supplier",
            )
            if baseline and lead > 1.5 * baseline:
                alerts.append(
                    Finding(
                        code="supplier_delay",
                        message="Recent observed supplier lead time exceeds 1.5 times its earlier mean.",
                        sources=["supplier"],
                    )
                )
        lead_source = "supplier" if deliveries else "sku"
        safety = math.ceil(1.65 * deviation * math.sqrt(lead))
        reorder = math.ceil(average * lead + safety)
        metric("daily_sales_mean", round(average, 4), "units/day", "sales")
        metric("lead_time_used", round(lead, 4), "days", lead_source)
        metric("safety_stock", safety, "units", "sales", lead_source)
        metric("reorder_point", reorder, "units", "sales", lead_source)
        metric(
            "reorder_gap_units",
            max(0, reorder - on_hand),
            "units below reorder point",
            "sales",
            "stock",
            lead_source,
        )
        metric(
            "days_cover",
            round(on_hand / average, 2) if average else None,
            "days before receipts",
            "sales",
            "stock",
        )
        metric("forecast_14_days", round(average * 14, 4), "fulfilled units before returns", "sales")
        sources["assumption"] = assumption(context, query.demand_change)
        scenario = (
            projection(sum(quantities), on_hand, query.demand_change)
            if query.demand_change is not None
            else None
        )
        metric(
            "what_if_14_days",
            scenario["forecast_units"] if scenario else None,
            "units",
            "sales",
            "assumption",
        )
        metric("what_if_demand_change", query.demand_change, "fraction (user assumption)", "assumption")
        metric(
            "what_if_days_cover",
            scenario["days_cover"] if scenario else None,
            "days; excludes future receipts",
            "stock",
            "sales",
            "assumption",
        )
        metric(
            "xyz_class",
            None
            if average == 0
            else ("X" if deviation / average <= 0.5 else "Y" if deviation / average <= 1 else "Z"),
            "28-day sales CV thresholds 0.5/1.0",
            "sales",
        )
        train = [r["quantity"] for r in history[-42:-14]]
        holdout = [r["quantity"] for r in history[-14:]]
        prediction = mean(train) if len(train) == 28 else None
        positive = [v for v in holdout if v > 0]
        metric(
            "holdout_wape",
            sum(abs(v - prediction) for v in holdout) / sum(holdout)
            if prediction is not None and sum(holdout)
            else None,
            "fraction; last 14 days, preceding 28-day mean",
            "sales",
        )
        metric(
            "holdout_mape_nonzero",
            mean([abs(v - prediction) / v for v in positive])
            if prediction is not None and positive
            else None,
            "fraction; zero-actual days excluded",
            "sales",
        )
        metric("holdout_nonzero_days", len(positive), "of 14 days", "sales")
        limits.append(
            "The fixed backtest is on synthetic history, not independent accuracy; no hyperparameter tuning or model promotion occurs."
        )
        # The composite primary key guarantees distinct dates for each SKU and store.
        complete = bool(values) and all(v["days"] == 90 for v in values)
        if not complete:
            limits.append(
                "ABC classification needs 90 complete days of revenue for every SKU at this home store."
            )
        total = sum(v["value"] for v in values) if complete else 0
        cumulative = 0
        classification = None
        if total > 0:
            for value in values:
                if value["sku_id"] == query.sku_id:
                    classification = (
                        "A" if cumulative / total < 0.8 else "B" if cumulative / total < 0.95 else "C"
                    )
                    break
                cumulative += value["value"]
        sources["abc"] = Source(
            record_ids=[v["sku_id"] for v in values] or [query.sku_id],
            description=f"90-day net revenue ranked within {query.client_id}/{query.location_id}; {self.as_of - timedelta(days=90)} through {self.as_of - timedelta(days=1)}",
        )
        metric("abc_class", classification, "scoped cumulative net revenue thresholds 80%/95%", "abc")
        if on_hand <= reorder:
            alerts.append(
                Finding(
                    code="reorder_review",
                    message=f"Stock is {reorder - on_hand} units below the reorder point."
                    if on_hand < reorder
                    else "Stock is at the reorder point.",
                    sources=["stock", "sales", lead_source],
                )
            )
            recommendations.append(
                Finding(
                    code="review_replenishment",
                    message="Review inbound stock, reservations, supplier capacity, minimum orders, pack sizes and service targets before choosing a purchase quantity.",
                    sources=["stock", "sales", lead_source],
                )
            )
        if any(r["unmet"] > 0 for r in last28):
            alerts.append(
                Finding(
                    code="censored_sales",
                    message="Simulator records show unmet demand; a sales-only baseline can understate demand.",
                    sources=["sales"],
                )
            )
        if len(history) == 120 and on_hand > 0 and sum(r["quantity"] for r in history) == 0:
            alerts.append(
                Finding(
                    code="dead_stock",
                    message="Positive stock with no recorded sales in the complete 120-day window.",
                    sources=["stock", "sales"],
                )
            )
        summary = "Computed inventory evidence and review recommendations; no changes executed."
        refs = ["stock", "sales"]
        if on_hand < reorder:
            summary = f"Stock is {reorder - on_hand} units below the reorder point. The order quantity is unknown without confirmed inbound stock and purchasing constraints."
            refs.append(lead_source)
        if scenario:
            refs.append("assumption")
            metric(
                "what_if_shortfall", scenario["shortfall"], "units over 14 days, excluding receipts", *refs
            )
            summary = (
                f"With a {query.demand_change * 100:+g}% change in demand, "
                f"{query.sku_id} at {query.location_id} would need {scenario['forecast_units']} units "
                f"over 14 days versus {on_hand} on hand. Projected shortfall is {scenario['shortfall']} "
                "units assuming no receipts."
            )
            if scenario["days_cover"] is not None:
                summary += f" Stock would cover {scenario['days_cover']} days at that rate."
            else:
                summary += " Days of cover are unknown because the recorded sales rate is zero."
        return self.result(
            agent="inventory",
            status="success",
            summary=summary,
            summary_sources=refs,
            rows=rows,
            metrics=metrics,
            alerts=alerts,
            recommendations=recommendations,
            sources=sources,
            limitations=limits,
        )


# Keep the existing Python import working for earlier clients.
Inventory = InventoryAgent
