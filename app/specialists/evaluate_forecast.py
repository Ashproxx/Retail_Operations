"""Reproduce the Phase 4 comparison or run a separate chronological challenger screen."""

import argparse
import json
from collections import defaultdict
from datetime import date, timedelta
from itertools import groupby, pairwise
from math import ceil, isclose
from statistics import mean

from app.data_gen.generate import Config, World, promotion_day
from app.ml.intermittent import Intermittent
from app.specialists.forecast import promotion_forecast

ORIGINS = tuple(date(2026, month, day) for month in range(1, 12) for day in (1, 15))


def empirical_forecast(history, start, scheduled):
    """Estimate a historical sales ratio from prior campaigns and preceding matching weekdays."""
    if len(history) < 28 or any(
        r["day"] != start - timedelta(days=i) for i, r in enumerate(reversed(history), 1)
    ):
        raise ValueError("Need contiguous prior observations ending the day before the forecast.")
    observed = reference = 0
    for i, row in enumerate(history):
        if i < 28 or not row["promotion"] or row["unmet"]:
            continue
        peers = [history[i - lag] for lag in (7, 14, 21, 28)]
        clean = [p["quantity"] for p in peers if not p["promotion"] and not p["unmet"]]
        if clean and sum(clean):
            observed += row["quantity"]
            reference += mean(clean)
    ratio = observed / reference if reference and observed else 1.0
    normal = mean(r["quantity"] / (ratio if r["promotion"] else 1) for r in history[-28:])
    return [normal * (ratio if start + timedelta(days=i) in scheduled else 1) for i in range(14)]


def summarize(rows):
    total = sum(r["units"] for r in rows)
    models = {}
    for name in ("baseline", "seasonal", "sba", "empirical"):
        errors = [r[name][0] for r in rows]
        biases = [r[name][1] for r in rows]
        rates = sorted(r[name][0] / r["units"] for r in rows if r["units"])
        models[name] = {
            "wape": sum(errors) / total if total else None,
            "bias_units": sum(biases),
            "p90_window_wape": rates[ceil(0.9 * len(rates)) - 1] if rates else None,
        }
    changes = [r["empirical"][0] - r["baseline"][0] for r in rows]
    changes = [0 if isclose(x, 0, abs_tol=1e-9) else x for x in changes]
    return {
        "windows": len(rows),
        "zero_sales_windows": sum(r["units"] == 0 for r in rows),
        "wins": sum(x < 0 for x in changes),
        "ties": changes.count(0),
        "losses": sum(x > 0 for x in changes),
        "models": models,
    }


def screen(series, scheduled, origins=ORIGINS):
    """Use fixed non-overlapping origins and calendar information available before outcomes."""
    if not origins or any((b - a).days < 14 for a, b in pairwise(origins)):
        raise ValueError("Choose ordered non-overlapping 14-day origins.")
    groups = defaultdict(list)
    for rows in series:
        for start in origins:
            train = [r for r in rows if r["day"] < start]
            target = [r for r in rows if start <= r["day"] < start + timedelta(days=14)]
            days = [start + timedelta(days=i) for i in range(14)]
            if [r["day"] for r in target] != days:
                raise ValueError("Missing or duplicate holdout dates.")
            actual = [r["quantity"] for r in target]
            values = [r["quantity"] for r in train]
            predictions = {
                "empirical": empirical_forecast(train, start, scheduled),
                "baseline": [mean(values[-28:])] * 14,
                "seasonal": values[-7:] * 2,
                "sba": Intermittent().fit([r["day"] for r in train], values).predict(days),
            }
            scores = {"units": sum(actual)}
            for name, predicted in predictions.items():
                errors = [p - a for p, a in zip(predicted, actual, strict=True)]
                scores[name] = (sum(map(abs, errors)), sum(errors))
            for group in (
                "all",
                "campaign" if scheduled.intersection(days) else "ordinary",
                "constrained" if any(r["unmet"] for r in target) else "unconstrained",
                "intermittent" if values[-28:].count(0) >= 7 else "regular",
                train[-1]["location_id"],
            ):
                groups[group].append(scores)
    summary = {key: summarize(rows) for key, rows in groups.items()}

    # A synthetic screen can reject a model but cannot authorize a production release.
    def gain(key):
        if key not in summary:
            return None
        models = summary[key]["models"]
        if models["baseline"]["wape"] is None:
            return None
        return models["baseline"]["wape"] - models["empirical"]["wape"]

    aggregate, ordinary = gain("all"), gain("ordinary")
    return {
        "origins": list(map(str, origins)),
        "groups": summary,
        "passes_screen": aggregate is not None
        and aggregate > 1e-9
        and ordinary is not None
        and ordinary >= -1e-9
        and gain("campaign") is not None,
        "automatic_release": False,
    }


def evaluate_challenger(seed):
    world = World(Config(date(2026, 12, 1), seed=seed, months=12))
    calendar = (start + timedelta(days=i) for start in ORIGINS for i in range(14))
    scheduled = {day for day in calendar if promotion_day(day)}
    series = (list(group) for _, group in groupby(world.sales(), key=lambda r: r["sku_id"]))
    return screen(series, scheduled)


def evaluate(seed: int):
    world = World(Config(date(2026, 12, 1), seed=seed, months=12))
    sales = baseline_error = adjusted_error = series = 0
    for _, rows in groupby(world.sales(), key=lambda r: r["sku_id"]):
        history = list(rows)
        for month in (1, 6, 11):
            for day in (1, 15):
                start = date(2026, month, day)
                train = [r for r in history if start - timedelta(days=28) <= r["day"] < start]
                actual = [r["quantity"] for r in history if start <= r["day"] < start + timedelta(days=14)]
                if len(train) != 28 or len(actual) != 14:
                    raise ValueError("Incomplete evaluation window.")
                baseline = mean(r["quantity"] for r in train)
                adjusted = promotion_forecast(train, start)
                sales += sum(actual)
                baseline_error += sum(abs(q - baseline) for q in actual)
                adjusted_error += sum(abs(q - p) for q, p in zip(actual, adjusted, strict=True))
                series += 1
    return series, baseline_error / sales, adjusted_error / sales


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--challenger",
        action="store_true",
        help="Screen prior-campaign estimates on ordinary and promotion windows.",
    )
    options = parser.parse_args()
    for seed in (7129, 18181, 94207):
        if options.challenger:
            print(json.dumps({"seed": seed, **evaluate_challenger(seed)}))
            continue
        count, base, promo = evaluate(seed)
        print(f"seed={seed} windows={count} baseline WAPE={base:.3%} promotion WAPE={promo:.3%}")
