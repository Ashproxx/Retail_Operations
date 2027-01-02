"""Independent formula coverage and no-leakage checks for the inventory review."""

import hashlib
import shutil
import sqlite3
from contextlib import closing
from datetime import date, timedelta

import pytest

from app.ml.operational_forecast import forecast
from app.specialists.evaluate_forecast import empirical_forecast, screen
from app.specialists.forecast import contiguous_sales
from app.specialists.inventory import Inventory
from tests.platform.test_inventory_specialist import candidate as candidate
from tests.platform.test_inventory_specialist import context, query

DAY = date(2026, 12, 1)


@pytest.mark.parametrize("gap", [91, 35, 20, 1])
def test_daily_coverage_per_formula_and_portfolio_agreement(candidate, tmp_path, gap):
    path = tmp_path / "gap.db"
    shutil.copyfile(candidate[0], path)
    missing = DAY - timedelta(days=gap)
    with closing(sqlite3.connect(path)) as db, db:
        assert (
            db.execute("DELETE FROM world_sales WHERE sku_id='sku-001' AND day=?", (str(missing),)).rowcount
            == 1
        )
    with closing(
        Inventory(path, hashlib.sha256(path.read_bytes()).hexdigest(), {"manager": ["client-1"]})
    ) as reader:
        item = reader.run(context(), query())
        scenario = reader.run(context(), query(mode="stockout", sku_id=None, demand_change=0))
    row = next(r.fields for r in scenario.rows if r.fields["sku_id"] == "sku-001")
    values = {k: v.value for k, v in item.metrics.items()}
    assert values["contiguous_sales_days"] == gap - 1
    assert any(str(missing) in line for line in item.limitations)
    assert ("quantity_change_7d" in values) == (gap > 14)
    assert "quantity_change_56d" not in values
    if gap <= 28:
        assert item.status == "insufficient_data" and "forecast_14_days" not in values
        assert str(missing) in row["unavailable"] and "forecast_units" not in row
        return
    assert item.status == "success"
    assert values["forecast_14_days"] == row["forecast_units"] == values["sold_units_28"] / 2
    assert values["demand_sensitivity_14_days"] == (values["sold_units_28"] + values["unmet_units_28"]) / 2
    assert f"{values['reorder_gap_units']} units below the reorder point" in item.summary
    assert "order quantity is unknown" in item.summary
    assert (values["abc_class"] is not None) == (gap > 90)
    assert (values["holdout_wape"] is not None) == (gap > 42)
    assert (values["promotion_holdout_wape"] is not None) == (gap > 42)


def test_abc_cannot_ignore_an_entire_missing_peer(candidate, tmp_path):
    path = tmp_path / "peer.db"
    shutil.copyfile(candidate[0], path)
    with closing(sqlite3.connect(path)) as db, db:
        (peer,) = db.execute("""SELECT sku_id FROM world_sales s JOIN world_records r ON r.id=s.sku_id
            WHERE r.client_id='client-1' AND s.location_id='location-2' AND sku_id!='sku-001' LIMIT 1""").fetchone()
        db.execute("DELETE FROM world_sales WHERE sku_id=?", (peer,))
    with closing(
        Inventory(path, hashlib.sha256(path.read_bytes()).hexdigest(), {"manager": ["client-1"]})
    ) as reader:
        item = reader.run(context(), query())
    assert item.metrics["abc_class"].value is None
    assert item.metrics["forecast_14_days"].value is not None


def test_duplicate_invalid_and_observed_zero():
    yesterday = {"day": DAY - timedelta(days=1), "quantity": 0}
    assert contiguous_sales([yesterday], DAY) == [yesterday]
    assert contiguous_sales([yesterday, yesterday], DAY) == []
    for bad in [-1, False, 3.5, None]:
        assert contiguous_sales([{**yesterday, "quantity": bad}], DAY) == []


@pytest.mark.parametrize("horizon", [1, 3])
def test_short_horizon_calibration_is_strictly_before_holdout(horizon):
    days = [DAY + timedelta(days=i) for i in range(180)]
    units = [i % 8 for i in range(180)]
    baseline = forecast(days, units, horizon)
    report = baseline["validation"]
    changed = forecast(days, units[:-horizon] + [500] * horizon, horizon)["validation"]
    assert report["calibration"] == changed["calibration"]
    assert report["calibration_count"] >= 9 and report["interval_reason"] is None
    assert report["calibration"][-1]["targets"][-1] < report["holdout"]["targets"][0]
    assert report["intervals"]["n"] == horizon
    assert 0 <= report["intervals"]["coverage"] <= 1
    assert report["intervals"]["mean_width"] >= 0
    assert len(report["intervals"]["steps"]) == horizon
    assert (
        sum(step["covered"] for step in report["intervals"]["steps"]) / horizon
        == report["intervals"]["coverage"]
    )
    assert all(0 <= p["lower"] <= p["prediction"] <= p["upper"] for p in baseline["points"])
    limited = forecast(days[:19], units[:19], 1)["validation"]
    assert limited["intervals"] is None and "2 of 9" in limited["interval_reason"]


def test_challenger_uses_prior_campaign_and_blocks_ordinary_degradation():
    dates = [date(2025, 2, 1) + timedelta(days=i) for i in range(88)]
    scheduled = {dates[48], dates[66]}
    rows = [
        dict(
            day=day,
            quantity=15 if day in scheduled else 10,
            unmet=0,
            location_id="location-2",
            promotion=day in scheduled,
        )
        for day in dates
    ]
    origins = (dates[60], dates[74])
    prediction = empirical_forecast(rows[:60], dates[60], scheduled)
    assert prediction[6] == 15 and sum(prediction) == 145
    assert empirical_forecast(rows[:48], dates[48], scheduled)[0] == 10
    assert screen([rows], scheduled, origins)["passes_screen"]
    # A later level change can improve pooled sales error yet damage ordinary periods.
    for row in rows[74:]:
        row["quantity"] = 12
    report = screen([rows], scheduled, origins)
    overall = report["groups"]["all"]
    assert overall["models"]["empirical"]["wape"] < overall["models"]["baseline"]["wape"]
    assert overall["wins"] == overall["losses"] == 1
    assert report["groups"]["ordinary"]["losses"] == 1
    assert not report["passes_screen"] and not report["automatic_release"]
    with pytest.raises(ValueError, match="overlapping"):
        screen([rows], scheduled, (dates[60], dates[65]))
    with pytest.raises(ValueError, match="holdout"):
        screen([rows[:-1]], scheduled, origins)
    with pytest.raises(ValueError, match="contiguous"):
        empirical_forecast(rows[:61], dates[60], scheduled)
    zero = screen([[dict(r, quantity=0) for r in rows]], scheduled, origins)
    assert not zero["passes_screen"]
    assert zero["groups"]["all"]["models"]["baseline"]["wape"] is None
    assert zero["groups"]["all"]["ties"] == zero["groups"]["all"]["zero_sales_windows"] == 2
