"""Reproduce the frozen Phase 4 sales forecast comparison on fresh worlds."""

from datetime import date, timedelta
from itertools import groupby
from statistics import mean

from app.data_gen.generate import Config, World
from app.specialists.forecast import promotion_forecast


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
    for seed in (7129, 18181, 94207):
        count, base, promo = evaluate(seed)
        print(f"seed={seed} windows={count} baseline WAPE={base:.3%} promotion WAPE={promo:.3%}")
