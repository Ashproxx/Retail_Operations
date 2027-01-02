"""Reproduce retail scope and forecast failures on an isolated workbook."""

from datetime import date, timedelta
from types import SimpleNamespace

import pytest

from app.api.schemas import RequestContext
from app.conversation.locations import resolve_locations
from app.enterprise import imports
from app.enterprise.contracts import WorkspaceTurn
from app.enterprise.retail import RetailService
from app.integration.repository import Repository
from app.security.audit import AuditChain
from app.services.database_service import Database
from tests.phase3.test_imports import small_sales


@pytest.fixture
def retail(tmp_path, monkeypatch):
    data = small_sales()
    template = data["Sales_Transactions"][0]
    data["Sales_Transactions"] = []
    data["Store_Master"] = []
    for i, city in enumerate(("Hill", "Lake", "River"), 1):
        sid = f"S{i}"
        data["Store_Master"].append(dict(store_id=sid, city=city, store_area_sqft=1000))
        for j in range(18):
            identity = f"{sid}-{j}"
            data["Sales_Transactions"].append(
                dict(
                    template,
                    txn_id=identity,
                    order_id=identity,
                    store_id=sid,
                    city=city,
                    store_location=city,
                    quantity=10,
                    unit_price_inr=100,
                    net_amount_inr=1000,
                    discount_pct=0,
                    fulfillment_type={2: "Home Delivery", 3: "Store Pickup"}.get(j),
                    sale_date=str(date(2025, 1, 1) + timedelta(days=j)),
                )
            )
    data["Competitor_Sales"][0]["city"] = "Hill"
    path = tmp_path / "scope.xlsx"
    path.write_bytes(b"scope fixture")
    monkeypatch.setattr(imports, "sheets", lambda *args: data)
    db = Database("sqlite:///" + str(tmp_path / "sales.db"))
    imports.import_sales(db, path)
    svc = RetailService(SimpleNamespace(repository=Repository(db), audit=AuditChain(tmp_path / "audit")))
    ctx = RequestContext(
        principal_id="manager", session_id="retail-review", role="STORE_MANAGER", store_ids=["S1", "S2", "S3"]
    )

    def ask(message="", **kwargs):
        return svc.run(WorkspaceTurn(session_id=ctx.session_id, message=message, **kwargs), ctx)

    try:
        yield ask, svc
    finally:
        db.close()


def test_named_subset_and_ambiguous_change(retail, monkeypatch):
    ask, svc = retail
    answer = ask("Compare sales at Hill and Lake on 2025-01-02")
    assert answer["metrics"]["Units"] == 20
    assert {r["group"]: r["units"] for r in answer["table"]} == {"Hill": 10, "Lake": 10}
    assert ask("Sales at Hill")["metrics"]["Units"] == 10
    assert ask("Delivery delays")["status"] == "unavailable"
    svc.live_demo_path = "unused"
    monkeypatch.setattr(
        "app.live_demo.routes.inventory", lambda path, ctx, state: {"store": state.get("store_id")}
    )
    assert ask("Stock in Lake")["store"] == "S2"
    assert ask("Stock at Hill and Central")["status"] == "needs_clarification"
    assert resolve_locations("Compare sales at Hill and Central and Lake", {"A": "Hill", "B": "Lake"}) is None
    assert resolve_locations("Sales at Hill", {"A": "Hill", "B": "Hill"}) is None
    summary = ask("Latest sales at River")
    assert "Orders" not in summary["metrics"] and "orders" not in summary["table"][0]


def test_missing_delays_have_no_implied_zero(retail):
    ask, _ = retail
    delivery = ask("Delivery delays at Hill on 2025-01-03")
    assert delivery["table"][0]["home_delivery_orders"] == 1
    assert delivery["table"][0]["delayed_or_overdue_orders"] is None
    pickup = ask("Delivery delays at Hill on 2025-01-04")
    assert pickup["status"] == "success" and "0 home-delivery orders" in pickup["summary"]


def test_forecast_horizon_across_clarification_and_chart(retail):
    ask, _ = retail
    assert ask("14-day forecast")["status"] == "needs_clarification"
    assert ask(action="select", value="S1")["status"] == "needs_clarification"
    forecast = ask(action="select", value="latest")
    assert len(forecast["table"]) == 14
    graph = ask("Show a line graph")["visualization"]
    assert graph["labels"] == [row["date"] for row in forecast["table"]]
    assert graph["datasets"][0]["values"] == [row["forecast_units"] for row in forecast["table"]]
    assert ask("Switch to table")["table"] == forecast["table"]
