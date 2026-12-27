"""Read-only coverage checks against the apparel v1 contract and a trusted generation config."""

import json
import sqlite3
from collections.abc import Iterable, Iterator
from datetime import date, timedelta
from pathlib import Path

from app.data_gen.generate import VERSION, Config
from app.data_gen.ledger import read_only

# Keep this contract independent of generated records, their counts and the observed sales range.
# Every variant has three stock snapshots, but only its assigned store has a daily sales series.
_SKUS = tuple(f"sku-{number:03}" for number in range(1, 193))
_STOCK_PAIRS = {(sku, location) for sku in _SKUS for location in ("location-1", "location-2", "location-3")}
_SALES_PAIRS = {(sku, "location-2" if i % 2 == 0 else "location-3") for i, sku in enumerate(_SKUS)}


def _inventory(db: sqlite3.Connection) -> Iterator[tuple]:
    for identity, raw in db.execute("SELECT id,data FROM world_records WHERE kind='stock'"):
        stock = json.loads(raw)
        sku, location = stock.get("sku_id"), stock.get("location_id")
        if identity != f"stock-{sku}-{location}":
            sku = None  # Inconsistent record and payload keys cannot satisfy a snapshot.
        yield sku, location, stock.get("as_of"), stock.get("on_hand")


def _coverage(rows: Iterable[tuple], pairs: set[tuple[str, str]], calendar: set[str]) -> dict:
    first, last = min(calendar), max(calendar)
    remaining = {pair: calendar.copy() for pair in pairs}
    observed = zeros = unexpected = outdated = invalid = 0
    latest = None
    for sku, location, day, units in rows:
        observed += 1
        if not all(isinstance(key, str) for key in (sku, location, day)) or (sku, location) not in pairs:
            unexpected += 1
            continue
        if day < first:
            try:
                if date.fromisoformat(day).isoformat() == day:
                    outdated += 1
                    continue
            except ValueError:
                pass
        pending = remaining[sku, location]
        if day not in pending:  # Includes duplicates and out-of-calendar keys.
            unexpected += 1
            continue
        pending.remove(day)
        if type(units) is not int or units < 0:
            invalid += 1
        elif units == 0:
            zeros += 1
        if latest is None or day > latest:
            latest = day

    missing = sum(map(len, remaining.values()))
    if not observed:
        status = "empty"
    elif unexpected:
        status = "wrong_keys"
    elif invalid:
        status = "invalid_values"
    elif outdated or latest != last:
        status = "outdated"
    elif missing:
        status = "partial"
    else:
        status = "complete"
    return {
        "status": status,
        "expected_pairs": len(pairs),
        "expected_rows": len(pairs) * len(calendar),
        "observed_rows": observed,
        "missing_rows": missing,
        "unexpected_rows": unexpected + outdated,
        "invalid_rows": invalid,
        "zero_rows": zeros,
    }


def coverage_manifest(world: Path, config: Config) -> dict:
    """Compare both facts in one read snapshot. The caller supplies the intended calendar."""
    start, cutoff = config.start, config.as_of
    calendar = {(start + timedelta(days=i)).isoformat() for i in range((cutoff - start).days)}
    with read_only(world) as db:
        db.execute("BEGIN")
        return {
            "version": VERSION,
            "as_of": cutoff.isoformat(),
            "sales_start": start.isoformat(),
            "days": len(calendar),
            "inventory": _coverage(_inventory(db), _STOCK_PAIRS, {cutoff.isoformat()}),
            "sales": _coverage(
                db.execute("SELECT sku_id,location_id,day,quantity FROM world_sales"), _SALES_PAIRS, calendar
            ),
        }


def validate_coverage(world: Path, config: Config) -> dict:
    """Reject incomplete generations before publication, preserving explicit zero observations."""
    report = coverage_manifest(world, config)
    failures = [
        f"{name} {report[name]['status']}"
        for name in ("inventory", "sales")
        if report[name]["status"] != "complete"
    ]
    if failures:
        raise ValueError("Apparel coverage failed for " + ", ".join(failures) + ".")
    return report
