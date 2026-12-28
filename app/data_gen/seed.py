"""Write and verify a new local candidate atomically, without adopting existing data."""

import copy
import hashlib
import json
import os
from collections import Counter
from datetime import date, timedelta
from pathlib import Path
from tempfile import NamedTemporaryFile

from sqlalchemy import create_engine, event, insert, select, update

from app.auth.crypto import Secrets
from app.data_gen.generate import SOURCE, VERSION, Config, World, canonical
from app.data_gen.models import WorldLink, WorldRecord, WorldRun, WorldSale
from app.db.migrate import check, upgrade


def url(path: Path) -> str:
    return "sqlite+pysqlite:///" + path.resolve().as_posix()


def fingerprint(connection, cipher: Secrets) -> str:
    run = connection.execute(select(WorldRun.__table__)).mappings().one()
    digest = hashlib.sha256(canonical(run["config"]))
    for row in connection.execute(select(WorldRecord.__table__).order_by(WorldRecord.id)).mappings():
        value = dict(row)
        data = dict(value["data"])
        if value["kind"] == "employee":
            private = json.loads(cipher.open(value["id"], "world-pii", data.pop("private_cipher")))
            data.update(private)
        value["data"] = data
        digest.update(canonical(value))
    for row in connection.execute(
        select(WorldLink.__table__).order_by(WorldLink.from_id, WorldLink.to_id, WorldLink.relation)
    ).mappings():
        digest.update(canonical(dict(row)))
    for row in connection.execute(
        select(WorldSale.__table__).order_by(WorldSale.sku_id, WorldSale.location_id, WorldSale.day)
    ).mappings():
        digest.update(canonical(dict(row)))
    return digest.hexdigest()


def validate(path: Path, key: bytes) -> dict:
    """Recompute integrity and scenario evidence; never infer correctness from flags."""
    if not path.is_file():
        raise ValueError("Candidate database does not exist.")
    check(url(path))
    engine = create_engine(url(path))
    cipher = Secrets(key)
    try:
        with engine.connect() as connection:
            if (
                connection.exec_driver_sql("PRAGMA integrity_check").scalar() != "ok"
                or connection.exec_driver_sql("PRAGMA foreign_key_check").all()
            ):
                raise ValueError("Candidate database integrity failed.")
            run = connection.execute(select(WorldRun.__table__)).mappings().one()
            if fingerprint(connection, cipher) != run["digest"]:
                raise ValueError("Candidate fingerprint differs from the sealed generation result.")
            records = {r["id"]: dict(r) for r in connection.execute(select(WorldRecord.__table__)).mappings()}
            counts = Counter(r["kind"] for r in records.values())
            required = {
                "client": 3,
                "location": 3,
                "supplier": 6,
                "sku": 192,
                "employee": 48,
                "project": 8,
                "ticket": 150,
            }
            if any(counts[k] != n for k, n in required.items()):
                raise ValueError("Candidate entity coverage failed.")
            for row in records.values():
                if row["source"] != SOURCE or row["run_id"] != VERSION:
                    raise ValueError("Unlabelled or mixed source data.")
                if row["client_id"] and records[row["client_id"]]["kind"] != "client":
                    raise ValueError("Invalid client reference.")
            links = connection.execute(select(WorldLink.__table__)).mappings().all()
            for link in links:
                source, target = records[link["from_id"]], records[link["to_id"]]
                if source["client_id"] and target["client_id"] and source["client_id"] != target["client_id"]:
                    raise ValueError("Cross-client record link.")
            start, as_of = (
                date.fromisoformat(run["config"]["start"]),
                date.fromisoformat(run["config"]["as_of"]),
            )
            days = (as_of - start).days
            anchor = date.fromisoformat(run["config"].get("sales_anchor", as_of.isoformat()))
            stockout = []
            histories, last, sales_count, promo_count = Counter(), {}, 0, 0
            for row in connection.execute(
                select(WorldSale.__table__).order_by(WorldSale.sku_id, WorldSale.day)
            ).mappings():
                sku = records[row["sku_id"]]
                if sku["kind"] != "sku" or row["location_id"] != sku["data"]["home_location"]:
                    raise ValueError("Sale SKU/location mismatch.")
                previous = last.get(row["sku_id"])
                expected = start if previous is None else previous["day"] + timedelta(days=1)
                if row["day"] != expected or (previous is not None and row["opening"] != previous["closing"]):
                    raise ValueError("Daily coverage or stock continuity failed.")
                if (
                    row["opening"] + row["received"] + row["returns"] - row["quantity"] != row["closing"]
                    or row["quantity"] + row["unmet"] != row["demand"]
                ):
                    raise ValueError("Stock or demand arithmetic failed.")
                if (
                    row["sku_id"] == "sku-003"
                    and row["day"] >= as_of - timedelta(days=120)
                    and row["quantity"] != 0
                ):
                    raise ValueError("Dead-stock evidence missing.")
                last[row["sku_id"]] = row
                if (
                    row["sku_id"] in ("sku-001", "sku-002")
                    and row["day"] == anchor - timedelta(days=1)
                    and row["closing"] <= 2
                ):
                    stockout.append(row["sku_id"])
                histories[row["sku_id"]] += 1
                sales_count += 1
                promo_count += int(row["promotion"])
            if set(histories) != {r["id"] for r in records.values() if r["kind"] == "sku"} or any(
                n != days for n in histories.values()
            ):
                raise ValueError("Incomplete daily SKU coverage.")
            for sku, row in last.items():
                stock = records[f"stock-{sku}-{row['location_id']}"]["data"]
                if stock["on_hand"] != row["closing"] or stock["as_of"] != as_of.isoformat():
                    raise ValueError("Current stock disagrees with history.")
            dead_stock = last["sku-003"]["closing"] > 0
            sprints = sorted(
                [
                    r
                    for r in records.values()
                    if r["kind"] == "sprint" and r["data"]["project_id"] == "project-1"
                ],
                key=lambda r: r["data"]["start"],
            )
            velocity = [r["data"]["completed_points"] for r in sprints]
            for sprint in [r for r in records.values() if r["kind"] == "sprint"]:
                tasks = [
                    r["data"]
                    for r in records.values()
                    if r["kind"] == "task" and r["data"]["sprint_id"] == sprint["id"]
                ]
                if (
                    sum(t["points"] for t in tasks if t["status"] == "done")
                    != sprint["data"]["completed_points"]
                ):
                    raise ValueError("Sprint totals disagree with completed task evidence.")

            def leave_on(day):
                return {
                    r["data"]["employee_id"]
                    for r in records.values()
                    if r["kind"] == "leave"
                    and r["data"]["start"] <= day <= r["data"]["end"]
                    and r["data"]["status"] == "approved"
                }

            assignments = [
                r["data"]
                for r in records.values()
                if r["kind"] == "assignment" and r["data"]["project_id"] == "project-1"
            ]

            def capacity(day):
                leave = leave_on(day)
                return sum(a["hours_week"] for a in assignments if a["employee_id"] not in leave)

            available = capacity(as_of.isoformat())
            complaints = [
                r
                for r in records.values()
                if r["kind"] == "ticket" and r["client_id"] == "client-1" and r["data"]["status"] == "open"
            ]
            supplier_deliveries = sorted(
                [
                    r["data"]
                    for r in records.values()
                    if r["kind"] == "delivery" and r["data"]["supplier_id"] == "supplier-1"
                ],
                key=lambda r: r["ordered_on"],
            )
            recent_lead = sum(r["actual_lead_days"] for r in supplier_deliveries[-4:]) / 4
            earlier_lead = sum(r["actual_lead_days"] for r in supplier_deliveries[:-4]) / 20
            overdue = sum(r["data"]["sla_due"] < as_of.isoformat() for r in complaints)
            if (
                len(stockout) != 2
                or not dead_stock
                or capacity(run["config"].get("operations_anchor", as_of.isoformat())) >= 160
                or velocity != sorted(velocity, reverse=True)
                or len(complaints) < 30
                or recent_lead <= earlier_lead * 1.5
                or overdue == 0
            ):
                raise ValueError("Planted scenario evidence failed.")
            return {
                "source": SOURCE,
                "version": VERSION,
                "fingerprint": run["digest"],
                "as_of": as_of.isoformat(),
                "counts": dict(sorted(counts.items())),
                "sales_rows": sales_count,
                "days_per_sku": days,
                "promotion_rows": promo_count,
                "scenarios": {
                    "stockout_skus": stockout,
                    "stockout_as_of": anchor.isoformat(),
                    "dead_stock_units": last["sku-003"]["closing"],
                    "project_1_available_hours_week": available,
                    "project_1_required_hours_week": 160,
                    "project_1_completed_points": velocity,
                    "client_1_open_tickets": len(complaints),
                    "client_1_overdue_tickets": overdue,
                    "supplier_1_recent_lead_days": recent_lead,
                    "supplier_1_earlier_lead_days": earlier_lead,
                    "availability_basis": "Weekly-equivalent allocation; excludes staff on approved leave at the as-of date",
                },
                "limitations": run["config"]["limitations"],
            }
    finally:
        engine.dispose()


def seed(target: Path, config: Config, key: bytes) -> dict:
    target = target.resolve()
    if target.exists():
        raise FileExistsError("Refusing to overwrite an existing database. Use a new candidate path.")
    cipher = Secrets(key)
    world = World(config)
    target.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(
        prefix=".world-seed-", suffix=".db", dir=target.parent, delete=False
    ) as temporary:
        staging = Path(temporary.name)
    engine = None
    try:
        upgrade(url(staging))
        engine = create_engine(url(staging))

        @event.listens_for(engine, "connect")
        def foreign_keys(dbapi_connection, _):
            dbapi_connection.execute("PRAGMA foreign_keys=ON")

        with engine.begin() as connection:
            connection.execute(
                insert(WorldRun), {"id": VERSION, "config": config.manifest(), "digest": "pending"}
            )
            for original in world.records:
                row = copy.deepcopy(original)
                if row["kind"] == "employee":
                    private = {k: row["data"].pop(k) for k in ("display_name", "email", "salary_cents_month")}
                    row["data"]["private_cipher"] = cipher.seal(
                        row["id"], "world-pii", json.dumps(private, sort_keys=True)
                    )
                connection.execute(insert(WorldRecord), row)
            connection.execute(insert(WorldLink), world.links)
            batch = []
            last = {}
            for row in world.sales():
                batch.append(row)
                last[row["sku_id"]] = row
                if len(batch) >= 2000:
                    connection.execute(insert(WorldSale), batch)
                    batch = []
            if batch:
                connection.execute(insert(WorldSale), batch)
            for sku in world.skus:
                row = last[sku["id"]]
                for location in range(1, 4):
                    loc = f"location-{location}"
                    stock = {
                        "id": f"stock-{sku['id']}-{loc}",
                        "run_id": VERSION,
                        "kind": "stock",
                        "client_id": sku["client_id"],
                        "source": SOURCE,
                        "data": {
                            "sku_id": sku["id"],
                            "location_id": loc,
                            "as_of": config.as_of.isoformat(),
                            "on_hand": row["closing"]
                            if loc == row["location_id"]
                            else (400 if location == 1 else 0),
                            "basis": "daily series ending balance"
                            if loc == row["location_id"]
                            else "synthetic opening snapshot; no historical warehouse movements",
                        },
                    }
                    connection.execute(insert(WorldRecord), stock)
                    connection.execute(
                        insert(WorldLink),
                        [
                            {"from_id": stock["id"], "to_id": sku["id"], "relation": "sku"},
                            {"from_id": stock["id"], "to_id": loc, "relation": "location"},
                        ],
                    )
            digest = fingerprint(connection, cipher)
            connection.execute(update(WorldRun).values(digest=digest))
        engine.dispose()
        engine = None
        report = validate(staging, key)
        # Atomic publication cannot replace a competing creator or an existing original.
        os.link(staging, target)
        return report
    finally:
        if engine is not None:
            engine.dispose()
        staging.unlink(missing_ok=True)
