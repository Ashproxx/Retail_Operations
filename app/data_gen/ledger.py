"""Project completed apparel days into a dedicated local ledger and reconcile both views."""

import json
import sqlite3
from contextlib import closing
from datetime import date, datetime, timedelta
from pathlib import Path

from app.live_demo import store
from app.live_demo.config import TZ, Config, instant
from app.live_demo.worker import record_shifts

INITIAL_COVERAGE = timedelta(days=7)
SKU_COUNT = 192


def read_only(path: Path):
    db = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA query_only=ON")
    return closing(db)


def is_aligned(daily_path: Path) -> bool:
    """Identify ledger format only. Launch also verifies the full projection."""
    if not daily_path.is_file():
        return False
    with read_only(daily_path) as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='demo_state'").fetchone():
            return False
        return store.state(db, "config")["version"] == store.APPAREL_LEDGER


def manifest(world: Path) -> dict:
    with read_only(world) as db:
        return json.loads(db.execute("SELECT config FROM world_runs").fetchone()[0])


def check_history(previous: Path, candidate: Path) -> None:
    """Reject drift in any previously published daily measure, including zero-sales days."""
    with read_only(candidate) as db:
        db.execute("ATTACH DATABASE ? AS previous", (previous.resolve().as_uri() + "?mode=ro",))
        if db.execute(
            "SELECT * FROM previous.world_sales EXCEPT SELECT * FROM main.world_sales LIMIT 1"
        ).fetchone():
            raise ValueError("Refresh would change published sales history.")


def _events(db, run, row, day, first, now):
    """One line per movement. Daily facts have no observed timestamps or order baskets."""
    identity = f"{day}:{row['location_id']}:{row['sku_id']}"
    count = 0

    def add(hour, kind, quantity, stock, **fields):
        nonlocal count
        event_id, inserted = store.append(
            db,
            run_id=run,
            source=store.APPAREL_LEDGER,
            identity=f"{identity}:{kind}",
            store=row["location_id"],
            sku=row["sku_id"],
            kind=kind,
            quantity=quantity,
            stock=stock,
            at=instant(day, hour),
            received=now,
            factors={"daily_aggregate": True, "promotion": bool(row["promotion"])},
            **fields,
        )
        count += int(inserted)
        return event_id

    if first:
        add(10, "opening", row["opening"], row["opening"])
    if row["received"]:
        add(11, "delivery", row["received"], row["received"])
    price, sold, returned = row["unit_price_cents"], row["quantity"], row["returns"]
    if sold:
        sale = add(15, "sale", sold, -sold, unit=price, net=price * sold, order=identity)
        if returned:
            add(
                18,
                "return",
                -returned,
                returned,
                unit=price,
                net=-price * returned,
                original=sale,
                order=identity,
            )
    if row["unmet"]:
        add(16, "lost", row["unmet"], 0)
    return count


def project(world: Path, daily: Path, now: datetime) -> dict:
    """Write only to an unpublished ledger, adding every completed day since its last checkpoint."""
    with read_only(world) as source, store.connect(daily, write=True) as db:
        config = Config.model_validate(store.state(db, "config"))
        if config.version != store.APPAREL_LEDGER or config.scenario != "local-workspace":
            raise ValueError("Unexpected daily simulation.")
        raw, fingerprint = source.execute("SELECT config,digest FROM world_runs").fetchone()
        end = date.fromisoformat(json.loads(raw)["as_of"])
        day = datetime.fromisoformat(store.state(db, "next_slot")).astimezone(TZ).date()
        if now.utcoffset() is None or end > now.astimezone(TZ).date() or end < day:
            raise ValueError("Invalid apparel projection dates.")
        if day == end and store.state(db, "apparel_fingerprint") == fingerprint:
            return _reconcile(source, db)
        run = store.new_run(db, store.APPAREL_LEDGER, fingerprint, now)
        accepted = 0
        rows = source.execute(
            "SELECT * FROM world_sales WHERE day >= ? ORDER BY day,sku_id", (day.isoformat(),)
        )
        while day < end:
            for _ in range(SKU_COUNT):
                row = rows.fetchone()
                if row is None or row["day"] != day.isoformat():
                    raise ValueError("Missing apparel day or SKU.")
                accepted += _events(db, run, row, day, day == config.start_date, now)
            record_shifts(db, instant(day, 19), config, now)
            # One completed daily aggregate covers every slot, including hours with no movement.
            db.executemany(
                "INSERT INTO demo_checkpoints VALUES(?,?,?)",
                [(instant(day, hour).isoformat(), run, now.isoformat()) for hour in range(10, 20)],
            )
            day += timedelta(days=1)
        store.set_state(db, "next_slot", instant(end, 10).isoformat())
        store.set_state(db, "last_success", now.isoformat())
        store.set_state(db, "apparel_fingerprint", fingerprint)
        db.execute(
            "UPDATE demo_runs SET ended_at=?,status='success',accepted=? WHERE id=?",
            (now.isoformat(), accepted, run),
        )
        # Roll back the entire batch, including all checkpoints, if a projection check fails.
        return _reconcile(source, db)


def reconcile(world: Path, daily: Path) -> dict:
    """Check all overlapping business dates and both the ledger and retail sales projection."""
    with read_only(world) as source, read_only(daily) as db:
        return _reconcile(source, db)


def _reconcile(source: sqlite3.Connection, db: sqlite3.Connection) -> dict:
    raw, fingerprint = source.execute("SELECT config,digest FROM world_runs").fetchone()
    metadata = json.loads(raw)
    end = date.fromisoformat(metadata["as_of"])
    anchor = date.fromisoformat(metadata.get("sales_anchor", metadata["as_of"]))
    config = Config.model_validate(store.state(db, "config"))
    start = config.start_date
    if (
        start != anchor - INITIAL_COVERAGE
        or start >= end
        or config.seed != metadata["seed"]
        or config.version != store.APPAREL_LEDGER
        or config.scenario != "local-workspace"
        or store.state(db, "apparel_fingerprint") != fingerprint
        or store.state(db, "next_slot") != instant(end, 10).isoformat()
    ):
        raise ValueError("Ledger and apparel snapshot do not match.")
    days = (end - start).days
    expected = {
        instant(start + timedelta(days=offset), hour).isoformat()
        for offset in range(days)
        for hour in range(10, 20)
    }
    if expected != {r[0] for r in db.execute("SELECT slot FROM demo_checkpoints")}:
        raise ValueError("Incomplete apparel ledger checkpoints.")
    if db.execute(
        "SELECT 1 FROM demo_events WHERE source != ? OR synthetic IS NOT 1 "
        "OR kind NOT IN ('opening','delivery','sale','return','lost') LIMIT 1",
        (store.APPAREL_LEDGER,),
    ).fetchone():
        raise ValueError("Unexpected ledger provenance.")
    events = {
        tuple(r[:3]): tuple(r[3:])
        for r in db.execute("""
            SELECT business_date,store_id,sku_id,
                   SUM(CASE WHEN kind='opening' THEN quantity END),
                   SUM(CASE WHEN kind='delivery' THEN quantity ELSE 0 END),
                   SUM(CASE WHEN kind='sale' THEN quantity ELSE 0 END),
                   SUM(CASE WHEN kind='return' THEN -quantity ELSE 0 END),
                   SUM(CASE WHEN kind='lost' THEN quantity ELSE 0 END),
                   SUM(net_paise), SUM(stock_delta)
            FROM demo_events GROUP BY business_date,store_id,sku_id
        """)
    }
    # Match each sale and return individually. Checking net totals alone can hide a missing pair.
    if db.execute("""
        SELECT 1 FROM demo_events e LEFT JOIN sales_transactions s ON s.txn_id=e.id
        WHERE e.kind IN ('sale','return') AND (
            s.txn_id IS NULL OR s.day!=e.business_date OR s.store_id!=e.store_id
            OR s.sku_id!=e.sku_id OR s.quantity!=e.quantity OR s.net_paise!=e.net_paise
        )
        UNION ALL
        SELECT 1 FROM sales_transactions s LEFT JOIN demo_events e ON e.id=s.txn_id
        WHERE e.id IS NULL OR e.kind NOT IN ('sale','return')
        LIMIT 1
    """).fetchone():
        raise ValueError("Retail sales projection differs from the apparel ledger.")
    balances = {}
    checked = 0
    for row in source.execute(
        "SELECT * FROM world_sales WHERE day>=? ORDER BY day,sku_id", (start.isoformat(),)
    ):
        pair = (row["location_id"], row["sku_id"])
        key = (row["day"], *pair)
        opening, received, sold, returned, lost, money, delta = events.pop(key, (None, 0, 0, 0, 0, 0, 0))
        before = balances.get(pair, 0)
        if (
            opening != (row["opening"] if pair not in balances else None)
            or (pair in balances and before != row["opening"])
            or received != row["received"]
            or sold != row["quantity"]
            or returned != row["returns"]
            or lost != row["unmet"]
            or money != row["revenue_cents"]
            or before + delta != row["closing"]
        ):
            raise ValueError(f"Apparel sales or stock mismatch for {key}.")
        balances[pair] = before + delta
        checked += 1
    stocks = {
        (r["location_id"], r["sku_id"]): r["on_hand"]
        for (raw,) in source.execute("SELECT data FROM world_records WHERE kind='stock'")
        if (r := json.loads(raw))["as_of"] == end.isoformat()
    }
    pairs = {(r["store"], r["sku"]) for r in store.state(db, "catalog")}
    if (
        checked != SKU_COUNT * days
        or events
        or pairs != balances.keys()
        or any(stocks.get(pair) != units for pair, units in balances.items())
    ):
        raise ValueError("Incomplete apparel reconciliation or mismatched stock.")
    return {"as_of": str(end), "days": days, "pairs": len(balances), "checked_rows": checked}
