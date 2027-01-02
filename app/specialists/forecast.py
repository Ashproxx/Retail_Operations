"""Four-week sales baseline and explicit synthetic promotion scenario."""

from datetime import date, timedelta
from decimal import Decimal
from math import ceil
from statistics import mean

from app.data_gen.generate import promotion_day
from app.specialists.contracts import EvidenceRow


def contiguous_sales(rows, as_of):
    """Select a unique, complete suffix of ascending daily observations, ending yesterday."""
    for offset, row in enumerate(reversed(rows), 1):
        day = as_of - timedelta(days=offset)
        if (
            row["day"] != day
            or (offset < len(rows) and rows[-offset - 1]["day"] == day)
            or type(row["quantity"]) is not int
            or row["quantity"] < 0
        ):
            return rows[len(rows) - offset + 1 :]
    return rows


def promotion_forecast(history, start):
    # Remove the simulator's scheduled uplift before applying future dates.
    normal = mean(r["quantity"] / (1.8 if r["promotion"] else 1) for r in history[-28:])
    return [normal * (1.8 if promotion_day(start + timedelta(days=i)) else 1) for i in range(14)]


def sales_comparison(history, today, metric):
    compare_periods(history, metric)
    if len(history) < 28:
        return None
    forecast = promotion_forecast(history, today)
    metric(
        "promotion_forecast_14_days",
        round(sum(forecast), 4),
        "units assuming scheduled synthetic promotions",
        "sales",
    )
    metric(
        "promotion_days_14",
        sum(promotion_day(today + timedelta(days=i)) for i in range(14)),
        "scheduled days",
        "sales",
    )
    wape = None
    if len(history) >= 42:
        projected = promotion_forecast(history[:-14], today - timedelta(days=14))
        actual = [r["quantity"] for r in history[-14:]]
        error = sum(abs(p - a) for p, a in zip(projected, actual, strict=True))
        wape = error / sum(actual) if sum(actual) else None
    metric(
        "promotion_holdout_wape",
        wape,
        "fraction; preceding 28 days vs last 14",
        "sales",
    )
    return forecast


def compare_periods(history, metric):
    for window in (7, 28, 56):
        if len(history) < 2 * window:
            continue
        current = history[-window:]
        previous = history[-2 * window : -window]
        for key, unit in (("quantity", "units"), ("revenue_cents", "INR paise")):
            total = sum(r[key] for r in current)
            prior = sum(r[key] for r in previous)
            metric(f"{key}_change_{window}d", total - prior, f"{unit} vs preceding {window} days", "sales")
            metric(
                f"{key}_change_pct_{window}d",
                round(100 * (total - prior) / prior, 2) if prior else None,
                f"% vs preceding {window} days, undefined for a zero baseline",
                "sales",
            )
            if window == 7:
                metric(f"{key}_last_7d", total, f"{unit} in last seven complete days", "sales")


def inventory_days(today, history, stock, promotion, change, metric):
    """No receipts. Accumulate demand before rounding to whole units."""
    recent = history[-28:]
    metric(
        "stockout_days_28", sum(r["unmet"] > 0 for r in recent), "days with observed unmet demand", "sales"
    )
    metric("unmet_units_28", sum(r["unmet"] for r in recent), "units of observed unmet demand", "sales")
    rows = [
        EvidenceRow(
            kind="sales_day",
            fields={
                "date": r["day"].isoformat(),
                "quantity": r["quantity"],
                "returns": r["returns"],
                "revenue_cents": r["revenue_cents"],
                "unmet": r["unmet"],
                "closing": r["closing"],
                "promotion": r["promotion"],
            },
            sources=["sales"],
        )
        for r in recent
    ]
    sold = sum(r["quantity"] for r in recent)
    metric("sold_units_28", sold, "fulfilled units before returns", "sales")
    metric(
        "demand_sensitivity_14_days",
        (sold + sum(r["unmet"] for r in recent)) / 2,
        "units if fulfilled sales and documented synthetic unmet demand both repeat at their 28-day rates",
        "sales",
    )
    promotion_total = 0
    for i, expected in enumerate(promotion, 1):
        day = today + timedelta(days=i - 1)
        promotion_total += expected
        # Compute expected whole units for each horizon, avoiding 1.000...02 rounding up.
        baseline = ceil(Decimal(sold * i) / 28)
        promoted = ceil(round(promotion_total, 10))
        fields = {
            "date": day.isoformat(),
            "promotion": promotion_day(day),
            "baseline_closing": max(stock - baseline, 0),
            "baseline_shortfall": max(baseline - stock, 0),
            "promotion_closing": max(stock - promoted, 0),
            "promotion_shortfall": max(promoted - stock, 0),
        }
        refs = ["sales", "stock"]
        if change is not None:
            scenario = ceil(Decimal(sold * i) * (1 + Decimal(str(change))) / 28)
            fields.update(
                scenario_closing=max(stock - scenario, 0), scenario_shortfall=max(scenario - stock, 0)
            )
            refs.append("assumption")
        rows.append(EvidenceRow(kind="stock_projection", fields=fields, sources=refs))
    for name in ("baseline", "promotion"):
        metric(
            name + "_shortfall_14_days",
            rows[-1].fields[name + "_shortfall"],
            "units short without receipts",
            "sales",
            "stock",
        )
    return rows


def valid_delivery(data, today):
    try:
        ordered, due, received = (
            date.fromisoformat(data[k]) for k in ("ordered_on", "due_on", "received_on")
        )
        return (
            ordered <= due
            and ordered <= received <= today
            and (received - ordered).days == data["actual_lead_days"]
            and type(data["units"]) is int
            and data["units"] > 0
            and type(data["defect_units"]) is int
            and 0 <= data["defect_units"] <= data["units"]
        )
    except (ValueError, KeyError, TypeError):
        return False
