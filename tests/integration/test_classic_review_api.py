"""Exercise the classic request adapters through the authenticated API."""

import pytest

from app.integration.parameters import Clarification, extract
from tests.integration.conftest import headers


@pytest.fixture
def query(client):
    def post(agent, message="", **params):
        response = client.post(
            "/api/query",
            headers=headers(),
            json={
                "session_id": "review",
                "agent": agent,
                "message": message,
                "parameters": {"store_id": "BANDRA", **params},
            },
        )
        assert response.status_code == 200
        return response.json()

    return post


def test_scoped_sales_and_forecast_parameters(client, query):
    response = query("analytics-reporting", "Sales on 2026-09-09")
    assert response["data"]["results"]["analytics-reporting"]["data"]["summary"]["units_sold"] == 1
    forecasts = []
    for message, params in (("14-day forecast", {}), ("forecast", {"horizon": 14})):
        resp = client.post(
            "/api/forecast",
            headers=headers(),
            json={
                "session_id": "classic-forecast",
                "message": message,
                "parameters": {"store_id": "BANDRA", "sku_id": "SHIRT-1", "as_of": "2026-09-22", **params},
            },
        )
        forecast = resp.json()["data"]["results"]["demand-forecasting"]["data"]["forecast"]
        assert len(forecast) == 14
        forecasts.append(forecast)
    assert forecasts[0] == forecasts[1]
    with pytest.raises(Clarification):
        extract("Sales on 2026-09-09", {"end": "2026-09-11"}, {})
    with pytest.raises(Clarification):
        extract("Discount SKU P by 15%", {"discount_pct": None}, {})


def test_scenario_and_vendor_checks(client, query):
    repo = client.app.state.runtime.repository
    repo.add_records(
        "pricing-promotions",
        [
            dict(
                store_id="BANDRA",
                sku_id="P",
                observed_on="2026-09-22",
                current_price="1000",
                unit_cost="500",
                stock_units=1,
                source="synthetic",
                fixture=True,
            )
        ],
    )
    pricing = query("pricing-promotions", "Discount SKU P by 15%", as_of="2026-09-22")
    result = pricing["data"]["results"]["pricing-promotions"]["data"]
    assert result["discount_scenario"]["price_before_charges_inr"] == "850.00"
    assert "850.00" in pricing["answer"] and not pricing["data"]["operational_write_performed"]
    assert result["observed"]["current_price"] == "1000"
    repo.add_records(
        "supply-chain",
        [
            dict(
                store_id="BANDRA",
                sku_id="SHIRT-1",
                vendor_id=name,
                observed_on="2026-09-22",
                capacity=units,
                promised_lead_days=1,
                unit_cost="10",
                source="synthetic",
                fixture=True,
            )
            for name, units in (("zero", 0), ("partial", 5))
        ],
    )

    def supply(**kwargs):
        return query("supply-chain", sku_id="SHIRT-1", as_of="2026-09-22", **kwargs)["data"]["results"][
            "supply-chain"
        ]["data"]

    unknown = supply()
    assert unknown["recommended_vendor"] is None and unknown["required_quantity"] is None
    quote = supply(daily_demand=2, stock_units=0)
    assert quote["recommended_vendor"] == "V1"
    assert {v["vendor_id"]: v["capacity_status"] for v in quote["vendors"]} == {
        "zero": "unavailable",
        "partial": "partial",
        "V1": "sufficient",
    }


def test_identity_review_and_policy_provenance(client, query):
    order = query("order-fulfillment", order_id="O1", as_of="2026-09-22T12:00:00Z")
    assert "O1" in order["answer"] and "Recorded delivery unknown" in order["answer"]
    client.app.state.runtime.repository.add_records(
        "returns-refunds",
        [
            dict(
                store_id="BANDRA",
                order_id="O2",
                observed_on="2026-09-22",
                delivered_on="2026-09-21",
                purchased_units=1,
                paid_total="100",
                source="synthetic",
                fixture=True,
                policy=dict(
                    window_days=14,
                    allowed_reasons=["defect"],
                    receipt_required=True,
                    allow_opened=False,
                    source="synthetic",
                ),
            )
        ],
    )
    review = query(
        "returns-refunds",
        order_id="O2",
        as_of="2026-09-22",
        mode="eligibility",
        serial_mismatch=True,
        reason="defect",
        has_receipt=True,
        opened=False,
        units_requested=1,
    )
    assert review["data"]["results"]["returns-refunds"]["data"]["eligible"]
    assert review["data"]["requires_human"] and review["data"]["status"] == "escalated"
    support = query("customer-service", as_of="2026-09-22", question="Customer service FAQ opening hours")
    evidence = support["data"]["results"]["customer-service"]["data"]
    assert evidence["corpus"] == "store_support_policies"
    assert evidence["sources"][0]["store_id"] == "BANDRA"
    assert evidence["sources"][0]["valid_from"] == "2026-09-01"
    future = query("customer-service", as_of="2026-08-01", question="Customer service FAQ opening hours")
    assert future["data"]["requires_human"] and "nine to five" not in future["answer"]


def test_conversation_switches_orders_and_keeps_discount(client):
    client.app.state.runtime.repository.add_records(
        "order-fulfillment",
        [
            dict(
                store_id="BANDRA",
                sku_id="SHIRT-1",
                order_id="O2",
                quantity=1,
                state="packed",
                placed_at="2026-09-20T00:00:00Z",
                updated_at="2026-09-21T00:00:00Z",
                promised_at="2026-09-23T00:00:00Z",
                source="synthetic",
                fixture=True,
            )
        ],
    )

    def ask(message):
        response = client.post(
            "/api/conversation",
            headers=headers(),
            json={"session_id": "classic-followup", "message": message},
        )
        assert response.status_code == 200
        return response.json()

    assert "O1" in ask("Check order O1 in Bandra")["summary"]
    second = ask("Check order O2")
    assert "O2" in second["summary"] and "O1" not in second["summary"]
    assert ask("What about ZZZ?")["status"] == "needs_clarification"
    assert "O1" in ask("Check order O1")["summary"]
    assert ask("Check order ZZZ")["status"] == "needs_clarification"
    pricing = ask("Discount SKU SHIRT-1 by 15% in Bandra")
    assert "85.00" in pricing["summary"]
