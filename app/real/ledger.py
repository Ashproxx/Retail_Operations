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
from zoneinfo import ZoneInfo

from pydantic import Field, StrictInt, TypeAdapter
from sqlalchemy import URL, create_engine

from app.api.schemas import Contract, Role
from app.business.store import now
from app.conversation.ingest import read_rows
from app.realtime.data import SalesEvent
from app.security.policy import AccessDenied, Grant, authorize

Identifier = Annotated[str, Field(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9._-]{0,127}$")]
ID = TypeAdapter(Identifier)
MAX_UNITS = 1_000_000_000


class RealGrant(Grant):
    client_ids: list[Identifier] = Field(default_factory=list)


class Entry(Contract):
    txn_id: Identifier
    client_id: Identifier
    location_id: Identifier
    sku_id: Identifier
    kind: Literal["sale", "return", "restock"]
    quantity: StrictInt = Field(ge=1, le=MAX_UNITS)


SCHEMA = """
CREATE TABLE real_ledger(purpose TEXT PRIMARY KEY, opened TEXT NOT NULL);
CREATE TABLE stores(id TEXT PRIMARY KEY, client TEXT NOT NULL, name TEXT NOT NULL);
CREATE TABLE products(client TEXT, id TEXT, name TEXT NOT NULL, PRIMARY KEY(client,id));
CREATE TABLE positions(store TEXT REFERENCES stores(id), sku TEXT, opening INTEGER,
 quantity INTEGER CHECK(quantity BETWEEN 0 AND 1000000000), sold INTEGER NOT NULL DEFAULT 0,
 returned INTEGER NOT NULL DEFAULT 0, updated TEXT NOT NULL, PRIMARY KEY(store,sku));
CREATE TABLE movements(txn TEXT PRIMARY KEY, store TEXT, sku TEXT, kind TEXT, units INTEGER,
 stamp TEXT, actor TEXT, digest TEXT, FOREIGN KEY(store,sku) REFERENCES positions(store,sku));
CREATE INDEX movement_store ON movements(store,stamp);
"""


def csv_rows(path, columns):
    if path.suffix.lower() != ".csv":
        raise ValueError("A CSV file is required.")
    headers, rows = read_rows(path)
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
                    if not 1 <= len(row[-1]) <= 200:
                        raise ValueError("A store or product name is missing or too long.")
                    db.execute(f"INSERT INTO {table} VALUES(?,?,?)", row)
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
            occurred = occurred.replace(tzinfo=ZoneInfo("Asia/Kolkata"))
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
        raw = json.dumps(payload or entry.model_dump(), sort_keys=True, allow_nan=False)
        digest = hashlib.sha256(raw.encode()).hexdigest()
        with self.connect(write=True) as db:
            self.scope(db, ctx, entry.client_id, store, "analytics.read")
            if occurred is not None:
                opened = db.execute("SELECT opened FROM real_ledger").fetchone()[0]
                if datetime.fromisoformat(occurred) < datetime.fromisoformat(opened):
                    raise ValueError("Sale predates the opening snapshot.")
            previous = db.execute(
                "SELECT rowid,digest,stamp FROM movements WHERE txn=?", (entry.txn_id,)
            ).fetchone()
            if previous:
                if previous["digest"] != digest:
                    raise ValueError("Transaction ID conflicts with another entry.")
                return {"status": "duplicate", "id": previous["rowid"], "as_of": previous["stamp"]}
            stamp = now()
            delta = -units if entry.kind == "sale" else units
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
                (entry.txn_id, store, sku, entry.kind, units, stamp, ctx.principal_id, digest),
            )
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
