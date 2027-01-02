"""Review physical counts for unknown stock. Preserve original openings and movements."""

from datetime import UTC
from uuid import uuid4

from pydantic import AwareDatetime, Field, StrictInt

from app.api.schemas import Contract, Role
from app.business.store import now
from app.real.ledger import MAX_UNITS, Identifier
from app.security.policy import AccessDenied


class PhysicalCount(Contract):
    client_id: Identifier
    location_id: Identifier
    sku_id: Identifier
    counted_at: AwareDatetime
    quantity: StrictInt = Field(ge=0, le=MAX_UNITS)
    reason: str = Field(min_length=4, max_length=300)


def ensure_schema(db):
    db.execute("""CREATE TABLE IF NOT EXISTS physical_counts (
        id TEXT PRIMARY KEY, client TEXT NOT NULL, store TEXT NOT NULL, sku TEXT NOT NULL,
        counted_at TEXT NOT NULL, counted INTEGER NOT NULL, reason TEXT NOT NULL,
        actor TEXT NOT NULL, requested TEXT NOT NULL, movements INTEGER NOT NULL,
        adjusted INTEGER NOT NULL, reviewer TEXT, approved TEXT,
        FOREIGN KEY(store,sku) REFERENCES positions(store,sku))""")
    db.execute("""CREATE UNIQUE INDEX IF NOT EXISTS resolved_counts ON physical_counts(store,sku)
        WHERE approved IS NOT NULL""")


def covered_by_count(db, store, sku, occurred):
    """Late POS events at or before the physical count already affected that count."""
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='physical_counts'").fetchone():
        return False
    return bool(
        db.execute(
            "SELECT 1 FROM physical_counts WHERE store=? AND sku=? AND approved IS NOT NULL AND counted_at>=?",
            (store, sku, occurred),
        ).fetchone()
    )


def movement_delta(db, store, sku, counted_at):
    version, delta = db.execute(
        """SELECT COUNT(*), COALESCE(SUM(CASE
             WHEN COALESCE(s.occurred_at,m.stamp)<=? THEN 0
             WHEN m.kind='quarantined_return' THEN 0 WHEN m.kind='sale' THEN -m.units ELSE m.units END),0)
           FROM movements m LEFT JOIN sales_events s ON m.txn=s.txn_id
           WHERE m.store=? AND m.sku=?""",
        (counted_at, store, sku),
    ).fetchone()
    return version, delta


def submit(ledger, ctx, body):
    if ctx.role not in (Role.ADMIN, Role.STORE_MANAGER):
        raise AccessDenied("Store manager required.")
    with ledger.connect(write=True) as db:
        store, sku = body.location_id, body.sku_id
        ledger.scope(db, ctx, body.client_id, store, "inventory.read")
        if not db.execute(
            "SELECT 1 FROM positions WHERE store=? AND sku=? AND quantity IS NULL", (store, sku)
        ).fetchone():
            raise ValueError("Select a position with unknown stock.")
        stamp, counted_at = now(), body.counted_at.astimezone(UTC).isoformat()
        opened = db.execute("SELECT opened FROM real_ledger").fetchone()[0]
        if not opened <= counted_at <= stamp:
            raise ValueError("Count time must be between import and now.")
        ensure_schema(db)
        version, delta = movement_delta(db, store, sku, counted_at)
        adjusted = body.quantity + delta
        if not 0 <= adjusted <= MAX_UNITS:
            raise ValueError("Count after later movements is outside stock bounds.")
        identity = uuid4().hex
        db.execute(
            "INSERT INTO physical_counts VALUES(?,?,?,?,?,?,?,?,?,?,?,NULL,NULL)",
            (
                identity,
                body.client_id,
                store,
                sku,
                counted_at,
                body.quantity,
                body.reason,
                ctx.principal_id,
                stamp,
                version,
                adjusted,
            ),
        )
        return {
            "status": "pending",
            "id": identity,
            "counted": body.quantity,
            "later_movements": delta,
            "proposed_stock": adjusted,
        }


def review(ledger, ctx, identity, *, approve):
    if ctx.role not in (Role.ADMIN, Role.STORE_MANAGER):
        raise AccessDenied("Store manager required.")
    with ledger.connect(write=approve) as db:
        if not db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='physical_counts'"
        ).fetchone():
            raise AccessDenied("Count unavailable.")
        row = db.execute("SELECT * FROM physical_counts WHERE id=?", (identity,)).fetchone()
        if not row:
            raise AccessDenied("Count unavailable.")
        store, sku = row["store"], row["sku"]
        ledger.scope(db, ctx, row["client"], store, "inventory.read")
        if not approve:
            return dict(row)
        if ctx.principal_id == row["actor"]:
            raise AccessDenied("A different reviewer must approve this count.")
        if row["approved"]:
            return {"status": "duplicate", "id": identity, "as_of": row["approved"]}
        version, delta = movement_delta(db, store, sku, row["counted_at"])
        if version != row["movements"] or row["counted"] + delta != row["adjusted"]:
            raise ValueError("Activity changed after the preview. Submit the count for review again.")
        stamp = now()
        if not db.execute(
            "UPDATE positions SET quantity=?, updated=? WHERE store=? AND sku=? AND quantity IS NULL",
            (row["adjusted"], stamp, store, sku),
        ).rowcount:
            raise ValueError("Position has already been reconciled.")
        db.execute(
            "UPDATE physical_counts SET reviewer=?, approved=? WHERE id=?",
            (ctx.principal_id, stamp, identity),
        )
        return {"status": "approved", "id": identity, "as_of": stamp, "stock": row["adjusted"]}
