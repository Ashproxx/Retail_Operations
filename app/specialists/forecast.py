"""Four-week sales baseline and explicit synthetic promotion scenario."""

from datetime import date, timedelta
from statistics import mean

from app.data_gen.generate import promotion_day


def promotion_forecast(history, start):
    # Remove the simulator's scheduled uplift before applying future dates.
    normal = mean(r["quantity"] / (1.8 if r["promotion"] else 1) for r in history[-28:])
    return [normal * (1.8 if promotion_day(start + timedelta(days=i)) else 1) for i in range(14)]


def sales_comparison(history, today, metric):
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
    projected = promotion_forecast(history[:-14], today - timedelta(days=14))
    actual = [r["quantity"] for r in history[-14:]]
    error = sum(abs(p - a) for p, a in zip(projected, actual, strict=True))
    metric(
        "promotion_holdout_wape",
        error / sum(actual) if sum(actual) else None,
        "fraction; preceding 28 days vs last 14",
        "sales",
    )
    for window in (7, 28, 56):
        if len(history) < 2 * window:
            continue
        current = history[-window:]
        previous = history[-2 * window : -window]
        for key, unit in (("quantity", "units"), ("revenue_cents", "INR paise")):
            total = sum(r[key] for r in current)
            prior = sum(r[key] for r in previous)
            metric(f"{key}_change_{window}d", total - prior, f"{unit} vs preceding {window} days", "sales")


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
