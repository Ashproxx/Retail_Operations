"""A separate, explicitly provisioned real ledger with one commit per movement."""

import hashlib
import json
import os
import sqlite3
from contextlib import closing, contextmanager
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Annotated, Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import Field, StrictInt, TypeAdapter, model_validator
from sqlalchemy import URL, create_engine

from app.api.schemas import Contract, Role
from app.business.store import now
from app.conversation.ingest import read_rows
from app.realtime.data import SalesEvent
from app.security.policy import AccessDenied, Grant, authorize

Identifier = Annotated[str, Field(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9._-]{0,127}$")]
ID = TypeAdapter(Identifier)
MAX_UNITS = 1_000_000_000
DEFAULT_ZONE = "Asia/Kolkata"


class RealGrant(Grant):
    client_ids: list[Identifier] = Field(default_factory=list)


class ReturnException(Contract):
    reference: Identifier
    reason: str = Field(min_length=8, max_length=300)
    basis: Literal["pre_import", "receipt_missing"]
    condition: Literal["intact", "damaged", "unverified"]
    destination: Literal["sellable", "quarantine"]

    @model_validator(mode="after")
    def validate_destination(self):
        if self.condition != "intact" and self.destination != "quarantine":
            raise ValueError("Only intact goods can enter sellable stock.")
        return self


class Entry(Contract):
    txn_id: Identifier
    sale_txn_id: Identifier | None = None
    exception: ReturnException | None = None
    client_id: Identifier
    location_id: Identifier
    sku_id: Identifier
    kind: Literal["sale", "return", "restock"]
    quantity: StrictInt = Field(ge=1, le=MAX_UNITS)


SCHEMA = """
CREATE TABLE real_ledger(purpose TEXT PRIMARY KEY, opened TEXT NOT NULL);
CREATE TABLE stores(id TEXT PRIMARY KEY, client TEXT NOT NULL, name TEXT NOT NULL);
CREATE TABLE store_zones(store TEXT PRIMARY KEY REFERENCES stores(id), timezone TEXT NOT NULL);
CREATE TABLE products(client TEXT, id TEXT, name TEXT NOT NULL, PRIMARY KEY(client,id));
CREATE TABLE positions(store TEXT REFERENCES stores(id), sku TEXT, opening INTEGER,
 quantity INTEGER CHECK(quantity BETWEEN 0 AND 1000000000), sold INTEGER NOT NULL DEFAULT 0,
 returned INTEGER NOT NULL DEFAULT 0, updated TEXT NOT NULL, PRIMARY KEY(store,sku));
CREATE TABLE movements(txn TEXT PRIMARY KEY, store TEXT, sku TEXT, kind TEXT, units INTEGER,
 stamp TEXT, actor TEXT, digest TEXT, FOREIGN KEY(store,sku) REFERENCES positions(store,sku));
CREATE INDEX movement_store ON movements(store,stamp);
CREATE INDEX movement_scope ON movements(store,sku,kind,stamp);
CREATE INDEX movement_activity ON movements(store,kind,stamp);
CREATE INDEX sales_occurrence ON sales_events(store_id,occurred_at);
"""


# Built after import. Update aggregates in the same transaction as stock and count reviews.
# A structural catalog change invalidates the row, so reading falls back to a scoped scan.
STORE_TOTALS = """
CREATE INDEX position_age ON positions(store,updated);
CREATE TABLE store_totals(store TEXT PRIMARY KEY,n INTEGER,missing INTEGER,known INTEGER,sold INTEGER,returned INTEGER);
INSERT INTO store_totals SELECT store,COUNT(*),COUNT(*)-COUNT(quantity),
    COALESCE(SUM(quantity),0),SUM(sold),SUM(returned) FROM positions GROUP BY store;
CREATE TRIGGER balance_totals AFTER UPDATE ON positions WHEN OLD.store=NEW.store BEGIN
    UPDATE store_totals SET
    missing=missing+(NEW.quantity IS NULL)-(OLD.quantity IS NULL),
    known=known+COALESCE(NEW.quantity,0)-COALESCE(OLD.quantity,0),
    sold=sold+NEW.sold-OLD.sold,returned=returned+NEW.returned-OLD.returned WHERE store=NEW.store;
END;
CREATE TRIGGER reassigned_store AFTER UPDATE ON positions WHEN OLD.store<>NEW.store BEGIN
    DELETE FROM store_totals WHERE store IN (OLD.store,NEW.store);
END;
CREATE TRIGGER added_position AFTER INSERT ON positions BEGIN
    DELETE FROM store_totals WHERE store=NEW.store;
END;
CREATE TRIGGER removed_position AFTER DELETE ON positions BEGIN
    DELETE FROM store_totals WHERE store=OLD.store;
END;
"""


def csv_rows(path, columns):
    if path.suffix.lower() != ".csv":
        raise ValueError("A CSV file is required.")
    headers, rows = read_rows(path)
    if columns == "store_id client_id name" and "timezone" in headers:
        columns += " timezone"
    if set(headers) != set(columns.split()):
        raise ValueError(f"Expected CSV fields {columns}")
    for row in rows:
        yield [ID.validate_python(row[k]) if k.endswith("_id") else row[k].strip() for k in columns.split()]


def initialize(path: Path, folder: Path):
    """Publish only the fully validated import. Never attach to an existing database."""
    path = path.absolute()
    if path.exists() or path.is_symlink():
        raise FileExistsError("Choose a new database for real data.")
    path.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=path.parent) as temp:
        pending = Path(temp) / "ledger.sqlite"
        engine = create_engine(URL.create("sqlite", database=str(pending)))
        try:
            SalesEvent.__table__.create(engine)
        finally:
            engine.dispose()
        with closing(sqlite3.connect(pending)) as db, db:
            db.executescript(SCHEMA)
            stamp = now()
            db.execute("INSERT INTO real_ledger VALUES('real-v1',?)", (stamp,))
            for table, fields in (
                ("stores", "store_id client_id name"),
                ("products", "client_id sku_id name"),
            ):
                for row in csv_rows(folder / f"{table}.csv", fields):
                    if table == "stores" and len(row) == 4:
                        zone = row.pop()
                        try:
                            ZoneInfo(zone)
                        except (ZoneInfoNotFoundError, ValueError):
                            raise ValueError("Use an IANA store timezone.") from None
                    else:
                        zone = DEFAULT_ZONE
                    if not 1 <= len(row[-1]) <= 200:
                        raise ValueError("A store or product name is missing or too long.")
                    db.execute(f"INSERT INTO {table} VALUES(?,?,?)", row)
                    if table == "stores":
                        db.execute("INSERT INTO store_zones VALUES(?,?)", (row[0], zone))
            clients = {r[0] for r in db.execute("SELECT client FROM stores")}
            if not clients or clients != {r[0] for r in db.execute("SELECT client FROM products")}:
                raise ValueError("Every client needs stores and products.")
            count = db.execute("""SELECT SUM(s.n*p.n) FROM
                (SELECT client,COUNT(*) n FROM stores GROUP BY client) s JOIN
                (SELECT client,COUNT(*) n FROM products GROUP BY client) p USING(client)""").fetchone()[0]
            if count > 1_000_000:
                raise ValueError("Opening catalog exceeds one million positions.")
            db.execute(
                """INSERT INTO positions(store,sku,updated)
                SELECT s.id,p.id,? FROM stores s JOIN products p USING(client)""",
                (stamp,),
            )
            seen = set()
            for store, sku, cell in csv_rows(folder / "opening_stock.csv", "store_id sku_id quantity"):
                if (store, sku) in seen or (
                    cell and (not cell.isascii() or not cell.isdecimal() or int(cell) > MAX_UNITS)
                ):
                    raise ValueError("Duplicate opening position or invalid quantity.")
                seen.add((store, sku))
                units = int(cell) if cell else None
                if not db.execute(
                    "UPDATE positions SET opening=?,quantity=? WHERE store=? AND sku=?",
                    (units, units, store, sku),
                ).rowcount:
                    raise ValueError("Opening position is outside the catalog.")
            db.executescript(STORE_TOTALS)
        os.link(pending, path)


class Ledger:
    def __init__(self, path, grants):
        self.path = path.resolve(strict=True)
        self.clients = {g.principal_id: frozenset(g.client_ids) for g in grants}
        if len(self.clients) != len(grants) or not grants:
            raise ValueError("Use one grant per real workspace principal.")
        with self.connect() as db:
            if db.execute("SELECT 1 FROM sales_events WHERE synthetic != 0 LIMIT 1").fetchone():
                raise ValueError("Mixed event provenance is forbidden.")
            self.zones = {}
            if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='store_zones'").fetchone():
                self.zones = {s: ZoneInfo(z) for s, z in db.execute("SELECT store,timezone FROM store_zones")}

    def zone(self, store):
        return self.zones.get(store) or ZoneInfo(DEFAULT_ZONE)

    @staticmethod
    def balance(db, store, sku):
        if (
            sku is None
            and db.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='store_totals'"
            ).fetchone()
        ):
            totals = db.execute(
                """SELECT n,missing,CASE WHEN n>missing THEN known END known,sold,returned,
                (SELECT MAX(updated) FROM positions p WHERE p.store=t.store) stamp,
                (SELECT MIN(updated) FROM positions p WHERE p.store=t.store) oldest
                FROM store_totals t WHERE store=?""",
                (store,),
            ).fetchone()
            if totals:
                return totals
        return db.execute(
            """SELECT COUNT(*) n,COUNT(*)-COUNT(quantity) missing,
               SUM(quantity) known,SUM(sold) sold,SUM(returned) returned,MAX(updated) stamp,MIN(updated) oldest
               FROM positions WHERE store=?"""
            + (" AND sku=?" if sku else ""),
            (store, sku) if sku else (store,),
        ).fetchone()

    @contextmanager
    def connect(self, write=False):
        uri = self.path.as_uri() + ("?mode=rw" if write else "?mode=ro")
        with closing(sqlite3.connect(uri, uri=True, timeout=10)) as db, db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            try:
                marker = db.execute("SELECT purpose FROM real_ledger").fetchall()
            except sqlite3.DatabaseError:
                raise ValueError("A dedicated real ledger is required.") from None
            if [r[0] for r in marker] != ["real-v1"]:
                raise ValueError("A dedicated real ledger is required.")
            yield db

    def allowed(self, ctx, client, store):
        return ctx.role == Role.ADMIN or (
            client in self.clients.get(ctx.principal_id, ()) and store in ctx.store_ids
        )

    def scope(self, db, ctx, client, store, action):
        authorize(ctx, action, store)
        if (
            not self.allowed(ctx, client, store)
            or not db.execute("SELECT 1 FROM stores WHERE id=? AND client=?", (store, client)).fetchone()
        ):
            raise AccessDenied("Store is outside the authorized client scope.")

    def ingest(self, event, ctx):
        """Adapter for the existing HMAC-verified POS route."""
        if event.synthetic:
            raise ValueError("Only real POS events are accepted.")
        p = event.payload
        with self.connect() as db:
            row = db.execute("SELECT client FROM stores WHERE id=?", (p["store_id"],)).fetchone()
        if not row:
            raise AccessDenied("Store is outside the authorized client scope.")
        occurred = datetime.fromisoformat(str(p["sale_date"])[:10] + "T" + str(p["sale_time"]))
        if occurred.tzinfo is None:
            zone = self.zone(p["store_id"])
            occurred = occurred.replace(tzinfo=zone)
            if occurred.utcoffset() != occurred.replace(fold=1).utcoffset():
                raise ValueError("Use an explicit UTC offset for an ambiguous or skipped local hour.")
        if occurred.astimezone(UTC) > datetime.now(UTC):
            raise ValueError("Future sale.")
        entry = Entry(
            txn_id=p["txn_id"],
            client_id=row[0],
            location_id=p["store_id"],
            sku_id=p["sku_id"],
            kind="sale",
            quantity=int(p["quantity"]),
        )
        return self.record(ctx, entry, payload=p, occurred=occurred.astimezone(UTC).isoformat())

    def record(self, ctx, entry, *, payload=None, occurred=None):
        if ctx.role not in (Role.ADMIN, Role.STORE_MANAGER):
            raise AccessDenied("Store manager access required.")
        store, sku, units = entry.location_id, entry.sku_id, entry.quantity
        if entry.sale_txn_id and entry.kind != "return":
            raise ValueError("Only returns can reference a sale.")
        if entry.exception:
            if ctx.role != Role.ADMIN:
                raise AccessDenied("Return exceptions require an administrator.")
            if entry.kind != "return" or entry.sale_txn_id:
                raise ValueError("An exception must be a standalone return.")
        raw = json.dumps(payload or entry.model_dump(exclude_none=True), sort_keys=True, allow_nan=False)
        digest = hashlib.sha256(raw.encode()).hexdigest()
        with self.connect(write=True) as db:
            self.scope(db, ctx, entry.client_id, store, "analytics.read")
            if occurred is not None:
                opened = db.execute("SELECT opened FROM real_ledger").fetchone()[0]
                moment = datetime.fromisoformat(occurred)
                if entry.kind != "sale" or moment.tzinfo is None or moment > datetime.now(UTC):
                    raise ValueError("A POS occurrence must be an offset-aware sale time in the past.")
                if moment < datetime.fromisoformat(opened):
                    raise ValueError("Sale predates the opening snapshot.")
                occurred = moment.astimezone(UTC).isoformat()
            previous = db.execute(
                "SELECT rowid,digest,stamp FROM movements WHERE txn=?", (entry.txn_id,)
            ).fetchone()
            if previous:
                if previous["digest"] != digest:
                    raise ValueError("Transaction ID conflicts with another entry.")
                return {"status": "duplicate", "id": previous["rowid"], "as_of": previous["stamp"]}
            if (
                entry.kind == "sale"
                and db.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='return_exceptions'"
                ).fetchone()
                and db.execute(
                    "SELECT 1 FROM return_exceptions WHERE store=? AND sku=? AND reference=?",
                    (store, sku, entry.txn_id),
                ).fetchone()
            ):
                raise ValueError(
                    "Receipt is already referenced by a return exception. Reconcile before importing."
                )
            stamp = now()
            movement_kind = entry.kind
            delta = -units if entry.kind == "sale" else units
            if entry.exception:
                exception = entry.exception
                db.execute("""CREATE TABLE IF NOT EXISTS return_exceptions(
                    txn TEXT PRIMARY KEY REFERENCES movements(txn), store TEXT, sku TEXT,
                    reference TEXT, reason TEXT, basis TEXT, condition TEXT, destination TEXT,
                    UNIQUE(store,sku,reference))""")
                if (
                    exception.reference == entry.txn_id
                    or db.execute(
                        """SELECT 1 FROM movements WHERE txn=?
                    UNION ALL SELECT 1 FROM return_exceptions WHERE store=? AND sku=? AND reference=?""",
                        (exception.reference, store, sku, exception.reference),
                    ).fetchone()
                ):
                    raise ValueError(
                        "Reference already recorded. Reconcile the existing receipt or exception."
                    )
                movement_kind = "exception_return"
                if exception.destination == "quarantine":
                    movement_kind = "quarantined_return"
                    delta = 0
            elif entry.kind == "return":
                sale = self._return_source(db, entry)
            if occurred is not None:
                from app.real.counts import covered_by_count

                if covered_by_count(db, store, sku, occurred):
                    delta = 0
            # SQLite arithmetic keeps a NULL opening unknown even after a movement.
            updated = db.execute(
                """UPDATE positions SET quantity=quantity+?,sold=sold+?,
              returned=returned+?,updated=? WHERE store=? AND sku=? AND
              (quantity IS NULL OR quantity+? BETWEEN 0 AND ?)""",
                (
                    delta,
                    units if entry.kind == "sale" else 0,
                    units if entry.kind == "return" else 0,
                    stamp,
                    store,
                    sku,
                    delta,
                    MAX_UNITS,
                ),
            )
            if updated.rowcount != 1:
                raise ValueError("Unknown product or quantity outside stock bounds.")
            movement = db.execute(
                "INSERT INTO movements VALUES(?,?,?,?,?,?,?,?)",
                (entry.txn_id, store, sku, movement_kind, units, stamp, ctx.principal_id, digest),
            )
            if entry.exception:
                db.execute(
                    "INSERT INTO return_exceptions VALUES (?,?,?,?,?,?,?,?)",
                    (
                        entry.txn_id,
                        store,
                        sku,
                        exception.reference,
                        exception.reason,
                        exception.basis,
                        exception.condition,
                        exception.destination,
                    ),
                )
            elif entry.kind == "return":
                db.execute("INSERT INTO return_links VALUES (?,?)", (entry.txn_id, sale))
            if entry.kind == "sale":
                db.execute(
                    """INSERT INTO sales_events
                  (txn_id,store_id,occurred_at,received_at,quantity,synthetic,source,digest,payload)
                  VALUES(?,?,?,?,?,0,?,?,?)""",
                    (
                        entry.txn_id,
                        store,
                        occurred or stamp,
                        stamp,
                        units,
                        "pos-webhook" if payload else "workspace",
                        digest,
                        raw,
                    ),
                )
            return {"status": "inserted", "id": movement.lastrowid, "as_of": stamp}

    @staticmethod
    def _return_source(db, entry):
        """Resolve a receipt under the same immediate transaction as the balance update."""
        db.execute("""CREATE TABLE IF NOT EXISTS return_links(
            refund TEXT PRIMARY KEY REFERENCES movements(txn),
            sale TEXT NOT NULL REFERENCES movements(txn))""")
        db.execute("CREATE INDEX IF NOT EXISTS return_sales ON return_links(sale)")
        db.execute("CREATE INDEX IF NOT EXISTS movement_scope ON movements(store,sku,kind)")
        scope = (entry.location_id, entry.sku_id)
        if db.execute(
            """SELECT 1 FROM movements m LEFT JOIN return_links l ON l.refund=m.txn
            WHERE store=? AND sku=? AND kind='return' AND l.sale IS NULL LIMIT 1""",
            scope,
        ).fetchone():
            raise ValueError("Earlier returns need receipt reconciliation before another return.")
        # The original entry screen has no receipt field. Only one possible sale is unambiguous.
        candidates = db.execute(
            """SELECT m.txn, m.units-COALESCE(SUM(r.units),0) remaining
            FROM movements m LEFT JOIN return_links l ON l.sale=m.txn
            LEFT JOIN movements r ON r.txn=l.refund
            WHERE m.store=? AND m.sku=? AND m.kind='sale' AND (? IS NULL OR m.txn=?)
            GROUP BY m.txn HAVING remaining>0 LIMIT 2""",
            (*scope, entry.sale_txn_id, entry.sale_txn_id),
        ).fetchall()
        if len(candidates) != 1:
            raise ValueError(
                "A single original sale with returnable units is required. Supply its receipt ID."
            )
        if entry.quantity > candidates[0]["remaining"]:
            raise ValueError("Return exceeds units remaining on the sale.")
        return candidates[0]["txn"]
