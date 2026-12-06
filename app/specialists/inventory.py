"""Read-only candidate inventory tools; no model-generated SQL or stock mutations."""

import math
from datetime import timedelta
from statistics import mean, pstdev

from sqlalchemy import func, select

from app.api.schemas import RequestContext, Role
from app.data_gen.models import WorldRecord, WorldSale
from app.security.policy import PERMISSIONS, AccessDenied
from app.specialists.candidate import Candidate
from app.specialists.contracts import Finding, InventoryQuery, Metric, Source, SpecialistResult
from app.specialists.errors import CandidateChanged as CandidateChanged


class Inventory(Candidate):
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
        if query.mode == "portfolio":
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
            stock_id = f"stock-{query.sku_id}-{query.location_id}"
            stock = (
                connection.execute(
                    select(records).where(records.c.id == stock_id, records.c.client_id == query.client_id)
                )
                .mappings()
                .one_or_none()
            )
            if not stock:
                raise AccessDenied("Candidate scope is not permitted.")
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
                    select(sales.c.sku_id, func.sum(sales.c.revenue_cents).label("value"))
                    .join(records, records.c.id == sales.c.sku_id)
                    .where(
                        records.c.client_id == query.client_id,
                        sales.c.location_id == query.location_id,
                        sales.c.day >= self.as_of - timedelta(days=90),
                        sales.c.day < self.as_of,
                    )
                    .group_by(sales.c.sku_id)
                    .order_by(func.sum(sales.c.revenue_cents).desc(), sales.c.sku_id)
                )
                .mappings()
                .all()
            )
        sources = {
            "stock": Source(record_ids=[stock_id], description="Current candidate location stock"),
            "sku": Source(record_ids=[query.sku_id], description="Client-owned SKU and quoted lead time"),
        }
        metrics = {}
        alerts = []
        recommendations = []

        def metric(name, value, unit, *refs):
            metrics[name] = Metric(value=value, unit=unit, sources=list(refs))

        on_hand = stock["data"]["on_hand"]
        metric("on_hand", on_hand, "units", "stock")
        metric("as_of", self.as_of.isoformat(), "date", "stock")
        metric("history_days", len(history), "days", "stock")
        limits = [
            "SYNTHETIC candidate; not connected to the active daily ledger.",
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
                alerts=[],
                recommendations=[],
                sources=sources,
                limitations=limits,
            )
        sources["sales"] = Source(
            record_ids=[f"sale:{r['sku_id']}:{r['location_id']}:{r['day'].isoformat()}" for r in history],
            description="Exact daily sales composite keys, oldest first",
        )
        metrics["history_days"].sources = ["sales"]
        contiguous = all(
            r["day"] == self.as_of - timedelta(days=len(history) - i) for i, r in enumerate(history)
        )
        if len(history) < 42 or not contiguous:
            return self.result(
                agent="inventory",
                status="insufficient_data",
                summary="A complete 42-day sales window is required for this forecast and backtest.",
                summary_sources=["sales"],
                metrics=metrics,
                alerts=[],
                recommendations=[],
                sources=sources,
                limitations=limits,
            )
        last28 = history[-28:]
        quantities = [r["quantity"] for r in last28]
        average = mean(quantities)
        deviation = pstdev(quantities)
        lead = sku["data"]["quoted_lead_days"]
        if deliveries:
            deliveries.sort(key=lambda r: r["data"]["ordered_on"])
            data = [r["data"] for r in deliveries]
            recent = data[-4:]
            sources["supplier"] = Source(
                record_ids=[supplier] + [r["id"] for r in deliveries],
                description="Shared supplier observations linked to this SKU; not client-specific performance",
            )
            lead = mean(r["actual_lead_days"] for r in recent)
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
            if len(data) > 4 and lead > 1.5 * mean(r["actual_lead_days"] for r in data[:-4]):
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
        metric("forecast_14_days", round(average * 14, 4), "units", "sales")
        stressed = average * (1 + query.demand_change) if query.demand_change is not None else None
        sources["assumption"] = Source(
            record_ids=[f"request:{context.request_id}"],
            description=(
                f"User-supplied relative demand change: {query.demand_change}; not observed data"
                if query.demand_change is not None
                else "No relative demand change was supplied. What-if values are unavailable."
            ),
        )
        metric(
            "what_if_14_days",
            round(stressed * 14, 4) if stressed is not None else None,
            "units",
            "sales",
            "assumption",
        )
        metric("what_if_demand_change", query.demand_change, "fraction (user assumption)", "assumption")
        metric(
            "what_if_days_cover",
            round(on_hand / stressed, 4) if stressed else None,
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
        prediction = mean(train)
        positive = [v for v in holdout if v > 0]
        metric(
            "holdout_wape",
            sum(abs(v - prediction) for v in holdout) / sum(holdout) if sum(holdout) else None,
            "fraction; last 14 days, preceding 28-day mean",
            "sales",
        )
        metric(
            "holdout_mape_nonzero",
            mean([abs(v - prediction) / v for v in positive]) if positive else None,
            "fraction; zero-actual days excluded",
            "sales",
        )
        metric("holdout_nonzero_days", len(positive), "of 14 days", "sales")
        limits.append(
            "The fixed backtest is on synthetic history, not independent accuracy; no hyperparameter tuning or model promotion occurs."
        )
        total = sum(v["value"] for v in values)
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
                    message="On-hand stock is at or below the calculated reorder point.",
                    sources=["stock", "sales", lead_source],
                )
            )
            recommendations.append(
                Finding(
                    code="review_replenishment",
                    message="Review stock and supplier availability before approving a replenishment decision.",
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
        return self.result(
            agent="inventory",
            status="success",
            summary="Computed inventory evidence and review recommendations; no changes executed.",
            summary_sources=["stock", "sales"],
            metrics=metrics,
            alerts=alerts,
            recommendations=recommendations,
            sources=sources,
            limitations=limits,
        )
