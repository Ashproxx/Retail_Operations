"""An existing independent demo can switch without overwriting accounts or old ledgers."""

import json
import sqlite3
from contextlib import closing
from datetime import UTC, date, datetime, timedelta

import pytest

from app import local_workspace as workspace
from app.data_gen import ledger, reconciliation
from app.data_gen.completeness import coverage_manifest
from app.data_gen.generate import Config
from app.data_gen.seed import seed
from app.live_demo import store
from app.live_demo.config import load
from app.live_demo.worker import run_once


def test_verified_transition_extension_and_failure_preserve_history(tmp_path, monkeypatch):
    current = datetime(2026, 12, 17, 12, tzinfo=UTC)
    monkeypatch.setattr(store, "now_utc", lambda: current)
    data, private = tmp_path / "data", tmp_path / "private"
    data.mkdir()
    private.mkdir()
    anchor = date(2026, 12, 14)
    path = data / "apparel.db"
    key = b"s" * 32
    seed(path, Config(anchor, months=12), key)
    (private / "snapshot.sha256").write_text(workspace.file_hash(path))
    (private / "world.key").write_text(key.hex())
    (data / "knowledge").mkdir()
    (data / "knowledge/chroma.sqlite3").touch()
    for name in ("auth.db", "inbox.db", "planning.db"):
        (data / name).write_bytes(b"original")
    scenario = load().model_copy(
        update={
            "scenario": "local-workspace",
            "products_per_store": 96,
            "start_date": anchor - timedelta(days=7),
        }
    )
    store.initialize(data / "daily.db", config=scenario, synthetic_catalog=workspace.apparel_catalog(path))
    original = {p: workspace.file_hash(p) for p in [*data.glob("*.db"), *private.iterdir()]}
    assert not ledger.is_aligned(data / "daily.db")
    result = workspace.catch_up(data, private)
    assert result["status"] == "transitioned" and result["checked_rows"] == 192 * 10
    selected, _ = workspace.active_dataset(data, private)
    assert selected != data and ledger.is_aligned(selected / "daily.db")
    assert workspace.catch_up(data, private)["status"] == "current"
    with pytest.raises(ValueError, match="catch-up"):
        run_once(selected / "daily.db", now=current)
    with store.connect(selected / "daily.db", write=True) as db, pytest.raises(ValueError, match="catch-up"):
        store.new_run(db, "import", "fixture", current)
    with workspace.launcher_lock(private), pytest.raises(RuntimeError, match="Stop"):
        workspace.catch_up(data, private)
    current += timedelta(days=5)
    result = workspace.catch_up(data, private)
    assert result["status"] == "extended" and result["checked_rows"] == 192 * 15
    active, digest = workspace.active_dataset(data, private)
    history = (active / reconciliation.HISTORY).read_bytes()
    assert history.startswith((selected / reconciliation.HISTORY).read_bytes())
    assert len(history.splitlines()) == 3
    observations = [json.loads(row) for row in history.splitlines()]
    assert observations[0]["records"] == observations[-1]["records"]
    assert observations[0]["as_of"] < observations[-1]["as_of"]
    assert result["coverage"]["sales"]["zero_rows"] > 0
    assert result["coverage"]["inventory"]["missing_rows"] == 0
    assert json.loads((active / "coverage.json").read_text()) == result["coverage"]
    with closing(sqlite3.connect(tmp_path / "fixture.db")) as db:
        with ledger.read_only(active / "apparel.db") as source:
            source.backup(db)
        copy = tmp_path / "fixture.db"
        cfg = reconciliation.configuration(copy)
        for kind, field in [("ticket", "status"), ("leave", "start")]:
            db.execute(
                "UPDATE world_records SET data=json_set(data, ?, 'changed') WHERE kind=?",
                ("$." + field, kind),
            )
            db.commit()
            with pytest.raises(ValueError, match="Ticket status"):
                reconciliation.observation(copy, cfg)
            with ledger.read_only(active / "apparel.db") as source:
                source.backup(db)
        assert (
            coverage_manifest(
                copy, Config(cfg.as_of + timedelta(days=1), cfg.seed, cfg.months, sales_anchor=anchor)
            )["sales"]["status"]
            == "outdated"
        )
        db.execute("DELETE FROM world_sales WHERE sku_id='sku-001'")
        db.commit()
        assert coverage_manifest(copy, cfg)["sales"]["status"] == "partial"
        db.execute("DELETE FROM world_sales")
        db.commit()
        assert coverage_manifest(copy, cfg)["sales"]["status"] == "empty"
    assert active != selected
    ledger.check_history(selected / "apparel.db", active / "apparel.db")
    assert ledger.reconcile(selected / "apparel.db", selected / "daily.db")["days"] == 10
    assert ledger.reconcile(active / "apparel.db", active / "daily.db")["days"] == 15
    current += timedelta(days=1)

    def fail(*args, **kwargs):
        raise ValueError("Staging failed")

    monkeypatch.setattr(workspace, "_dataset", fail)
    with pytest.raises(ValueError, match="Staging failed"):
        workspace.catch_up(data, private)
    assert workspace.active_dataset(data, private) == (active, digest)
    assert {p: workspace.file_hash(p) for p in original} == original
    with store.connect(active / "daily.db", write=True) as db:
        db.execute(
            "DELETE FROM sales_transactions WHERE txn_id=(SELECT txn_id FROM sales_transactions LIMIT 1)"
        )
    with pytest.raises(ValueError, match="projection differs"):
        ledger.reconcile(active / "apparel.db", active / "daily.db")
