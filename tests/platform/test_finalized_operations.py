"""Prove that business dates retain the same observations as a snapshot advances."""

import json
import secrets
import sqlite3
from contextlib import closing
from datetime import UTC, date, datetime, timedelta

import pytest

from app import local_workspace as workspace
from app.data_gen import reconciliation
from app.data_gen.generate import Config, World
from app.data_gen.reconciliation import check_finalized, finalized

ANCHOR = date(2026, 12, 20)


def snapshot(path, days, extended):
    world = World(
        Config(ANCHOR + timedelta(days=days), operations_evidence=extended, operations_anchor=ANCHOR)
    )
    with sqlite3.connect(path) as db:
        db.execute("CREATE TABLE world_records(id TEXT PRIMARY KEY, kind TEXT, data TEXT)")
        db.executemany(
            "INSERT INTO world_records VALUES (?,?,?)",
            [(r["id"], r["kind"], json.dumps(r["data"])) for r in world.records],
        )
    return path


@pytest.mark.parametrize("extended", [False, True])
def test_same_assignments_attendance_and_deliveries_at_refresh(tmp_path, extended):
    original = snapshot(tmp_path / "initial.db", 0, extended)
    old = finalized(original)
    for delta in (1, 7, 11, 14, 31):
        new = snapshot(tmp_path / f"{delta}.db", delta, extended)
        check_finalized(original, new)
        latest = finalized(new)
        overlap = old.keys() & latest.keys()
        assert sum(k[0] == "delivery" for k in overlap) == 144
        assert sum(k[0] == "attendance" for k in overlap) == 48 * max(0, 30 - delta)
        if extended and delta == 7:
            assert sum(k[0] == "work_week" for k in overlap) == 117
        assert all(old[k] == latest[k] for k in overlap)
    with sqlite3.connect(new) as db:
        db.execute("UPDATE world_records SET data=json_set(data,'$.units',900) WHERE id='delivery-1-00'")
    with pytest.raises(ValueError, match="Finalized"):
        check_finalized(original, new)
    with closing(sqlite3.connect(new)) as db:
        db.execute("DELETE FROM world_records WHERE id='delivery-1-00'")
        db.commit()
    with pytest.raises(ValueError, match="observations are missing"):
        check_finalized(original, new)


def test_legacy_catch_up_preserves_latest_finalized_generation(tmp_path, monkeypatch):
    """The previous release moved staff and deliveries even when tickets were already pinned."""

    class LegacyConfig(Config):
        def manifest(self):
            metadata = super().manifest()
            metadata.pop("finalized_anchor")
            return metadata

    current = datetime(2026, 12, 20, 12, tzinfo=UTC)
    monkeypatch.setattr(workspace.store, "now_utc", lambda: current)
    data, private = tmp_path / "data", tmp_path / "private"
    data.mkdir()
    private.mkdir()
    key = secrets.token_bytes(32)
    ticket_origin = ANCHOR - timedelta(days=7)
    legacy = LegacyConfig(
        ANCHOR,
        months=12,
        operations_evidence=True,
        sales_anchor=ticket_origin,
        operations_anchor=ticket_origin,
        finalized_anchor=ANCHOR,
    )
    original, _ = workspace._dataset(data, legacy, key)
    (private / "snapshot.sha256").write_text(original)
    (private / "world.key").write_text(key.hex())
    (private / "history.sha256").write_text(workspace.file_hash(data / reconciliation.HISTORY))
    before = finalized(data / "apparel.db")
    current += timedelta(days=7)
    assert workspace.catch_up(data, private)["status"] == "extended"
    active, digest = workspace.active_dataset(data, private)
    config = reconciliation.configuration(active / "apparel.db")
    assert config.finalized_origin == ANCHOR and config.operations_anchor == ticket_origin
    after = finalized(active / "apparel.db")
    overlap = before.keys() & after.keys()
    assert len(overlap) == 144 + 48 * 23 + 117
    assert all(before[key] == after[key] for key in overlap)
    assert workspace.file_hash(data / "apparel.db") == original
    assert workspace.catch_up(data, private)["status"] == "current"

    seed = workspace.seed

    def damaged_stage(path, config, key):
        seed(path, config, key)
        with closing(sqlite3.connect(path)) as db:
            db.execute("UPDATE world_records SET data=json_set(data,'$.units',901) WHERE id='delivery-1-00'")
            db.commit()

    current += timedelta(days=1)
    monkeypatch.setattr(workspace, "seed", damaged_stage)
    with pytest.raises(ValueError, match="Finalized"):
        workspace.catch_up(data, private)
    assert workspace.active_dataset(data, private) == (active, digest)
