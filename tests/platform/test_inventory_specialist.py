"""Real candidate SQL, scoped direct calls and integrated API acceptance."""

import hashlib
import shutil
from datetime import date
from statistics import mean

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr, ValidationError
from sqlalchemy import select, update
from sqlalchemy.exc import OperationalError

from app.api.schemas import RequestContext, Role
from app.data_gen.generate import Config
from app.data_gen.models import WorldRecord, WorldSale
from app.data_gen.seed import seed
from app.integration.config import RuntimeSettings
from app.main import create_app
from app.security.policy import AccessDenied, Grant, TokenAuthenticator
from app.specialists.contracts import InventoryQuery, SpecialistResult
from app.specialists.inventory import CandidateChanged, Inventory


@pytest.fixture(scope="module")
def candidate(tmp_path_factory):
    path = tmp_path_factory.mktemp("specialist") / "world.db"
    seed(path, Config(date(2026, 12, 1), 2026, 12), b"t" * 32)
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    return path, digest


@pytest.fixture
def inventory(candidate):
    path, digest = candidate
    tool = Inventory(path, digest, {"manager": ["client-1"]})
    yield tool
    tool.close()


def context(role=Role.STORE_MANAGER, stores=None, principal="manager"):
    return RequestContext(
        principal_id=principal,
        session_id="test",
        role=role,
        store_ids=["location-2"] if stores is None else stores,
    )


def query(**kwargs):
    return InventoryQuery(
        **{"client_id": "client-1", "sku_id": "sku-001", "location_id": "location-2", **kwargs}
    )


def test_metrics_backtest_citations_and_read_only_database(inventory, candidate):
    result = inventory.run(context(), query())
    assert result.status == "success" and result.confidence is None
    assert result.metrics["on_hand"].value == 2
    assert result.metrics["stockout_days_28"].value > 0
    assert result.metrics["unmet_units_28"].value > 0
    assert result.metrics["lead_time_used"].value == 18
    assert result.metrics["supplier_lead_ratio"].value > 1.5
    assert result.metrics["reorder_gap_units"].value == result.metrics["reorder_point"].value - 2
    assert result.metrics["previous_day_date"].value == "2026-11-30"
    assert {"supplier_delay", "reorder_review", "censored_sales"} <= {a.code for a in result.alerts}
    with inventory.engine.connect() as connection:
        previous = connection.execute(
            select(WorldSale.quantity, WorldSale.returns, WorldSale.revenue_cents).where(
                WorldSale.sku_id == "sku-001", WorldSale.day == date(2026, 11, 30)
            )
        ).one()
        assert result.metrics["previous_day_sold_units"].value == previous.quantity - previous.returns
        assert result.metrics["previous_day_revenue_cents"].value == previous.revenue_cents
        values = (
            connection.execute(
                select(WorldSale.quantity)
                .where(WorldSale.sku_id == "sku-001")
                .order_by(WorldSale.day.desc())
                .limit(42)
            )
            .scalars()
            .all()[::-1]
        )
        with pytest.raises(OperationalError):
            connection.execute(
                update(WorldRecord).where(WorldRecord.id == "sku-001").values(source="changed")
            )
    predicted = mean(values[:-14])
    actual = values[-14:]
    expected = sum(abs(v - predicted) for v in actual) / sum(actual)
    assert result.metrics["holdout_wape"].value == pytest.approx(expected)
    assert result.metrics["forecast_14_days"].value == pytest.approx(round(mean(values[-28:]) * 14, 4))
    assert len(result.sources["sales"].record_ids) == 120
    assert (
        "private_cipher" not in result.model_dump_json() and "@example.test" not in result.model_dump_json()
    )
    assert hashlib.sha256(candidate[0].read_bytes()).hexdigest() == candidate[1]
    broken = result.model_dump()
    broken["metrics"]["on_hand"]["sources"] = ["invented"]
    with pytest.raises(ValidationError):
        SpecialistResult.model_validate(broken)


@pytest.mark.parametrize(
    "principal,selection",
    [
        (context(Role.HR_ADMIN), query()),
        (context(stores=["S1"]), query()),
        (context(principal="unknown"), query()),
        (context(), query(client_id="client-2", sku_id="sku-002")),
        (context(), query(sku_id="sku-002")),
        (context(), query(location_id="location-3")),
    ],
)
def test_denies_role_client_sku_and_location_scope(inventory, principal, selection):
    with pytest.raises(AccessDenied):
        inventory.run(principal, selection)


def test_missing_history_zero_sales_and_what_if_are_explicit(inventory):
    admin = context(Role.ADMIN)
    absent = inventory.run(admin, query(location_id="location-1"))
    assert absent.status == "insufficient_data" and "forecast_14_days" not in absent.metrics
    dead = inventory.run(admin, query(client_id="client-3", sku_id="sku-003"))
    assert "dead_stock" in [a.code for a in dead.alerts]
    assert dead.metrics["holdout_wape"].value is None
    assert dead.metrics["holdout_mape_nonzero"].value is None
    assert dead.metrics["what_if_days_cover"].value is None
    base = inventory.run(admin, query(demand_change=0))
    stressed = inventory.run(admin, query(demand_change=0.2))
    assert stressed.metrics["what_if_14_days"].value == pytest.approx(
        base.metrics["what_if_14_days"].value * 1.2, abs=0.0002
    )
    unspecified = inventory.run(admin, query())
    assert unspecified.metrics["forecast_14_days"].value == base.metrics["forecast_14_days"].value
    for key in ("what_if_14_days", "what_if_demand_change", "what_if_days_cover"):
        assert unspecified.metrics[key].value is None
    assert "No relative demand change was supplied" in unspecified.sources["assumption"].description
    assert "User-supplied relative demand change: 0.2" in stressed.sources["assumption"].description


def test_portfolio_does_not_silently_discard_a_demand_scenario():
    with pytest.raises(ValidationError, match="portfolio scenarios are unavailable"):
        InventoryQuery(client_id="client-1", mode="portfolio", demand_change=0.2)
    with pytest.raises(ValidationError):
        InventoryQuery(client_id="client-1", mode="stockout")
    with pytest.raises(ValidationError):
        InventoryQuery(client_id="client-1", mode="stockout", sku_id="sku-001", demand_change=0.2)


def test_whole_unit_shortfall_uses_the_unrounded_projection():
    from app.specialists.stockout import projection

    assert projection(200, 110, 0.1)["shortfall"] == 0
    assert projection(200, 110, 0.100001)["shortfall"] == 1
    assert projection(0, 0, 0)["days_cover"] is None


def test_candidate_changes_missing_file_and_unknown_arguments_fail_closed(candidate, tmp_path):
    path = tmp_path / "copy.db"
    shutil.copyfile(candidate[0], path)
    tool = Inventory(path, candidate[1], {})
    try:
        with path.open("ab") as stream:
            stream.write(b"changed")
        with pytest.raises(CandidateChanged):
            tool.run(context(Role.ADMIN), query())
    finally:
        tool.close()
    with pytest.raises(CandidateChanged):
        Inventory(path, candidate[1], {})
    with pytest.raises(CandidateChanged):
        Inventory(tmp_path / "missing.db", candidate[1], {})
    assert not (tmp_path / "missing.db").exists()
    with pytest.raises(ValidationError):
        InventoryQuery(**query().model_dump(), sql="SELECT salary FROM employees")
    with pytest.raises(ValidationError):
        query(demand_change=2)


def test_http_existing_auth_scope_audit_and_no_store(candidate, tmp_path):
    token = "fixture-inventory-specialist-token-only"
    cfg = RuntimeSettings(
        _env_file=None,
        candidate_database=candidate[0],
        candidate_sha256=candidate[1],
        candidate_client_grants={"manager": ["client-1"]},
        database_url=SecretStr("sqlite:///" + str(tmp_path / "app.db")),
        state_dir=tmp_path / "state",
    )
    with TestClient(create_app(cfg)) as client:
        client.app.state.runtime.auth = TokenAuthenticator(
            [
                Grant(
                    token_sha256=hashlib.sha256(token.encode()).hexdigest(),
                    principal_id="manager",
                    role=Role.STORE_MANAGER,
                    store_ids=["location-2"],
                )
            ]
        )
        calls = []
        client.app.state.runtime.audit.append = lambda event: calls.append(event)
        assert client.post("/api/specialists/inventory", json=query().model_dump()).status_code == 401
        headers = {"Authorization": "Bearer " + token}
        response = client.post("/api/specialists/inventory", json=query().model_dump(), headers=headers)
        assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
        assert response.json()["metrics"]["on_hand"]["value"] == 2
        assert calls[-1].tools_called == ["specialist.inventory"]
        assert (
            client.post(
                "/api/specialists/inventory", json={**query().model_dump(), "role": "ADMIN"}, headers=headers
            ).status_code
            == 422
        )
        assert (
            client.post(
                "/api/specialists/inventory", json=query(client_id="client-2").model_dump(), headers=headers
            ).status_code
            == 403
        )
        assert calls[-1].final_status == "denied" and calls[-1].documents_retrieved == []

        def fail(_):
            raise OSError("fixture audit failure")

        client.app.state.runtime.audit.append = fail
        assert (
            client.post("/api/specialists/inventory", json=query().model_dump(), headers=headers).status_code
            == 500
        )
