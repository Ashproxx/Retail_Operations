"""Offline guards for the isolated local launcher and demo catalog."""

from datetime import date

import pytest

from app.live_demo import store
from app.live_demo.config import Config
from app.local_workspace import catch_up, initialize, settings


@pytest.mark.parametrize("existing", ["private", "data"])
def test_init_does_not_replace_an_existing_workspace(tmp_path, existing):
    folder = tmp_path / existing
    folder.mkdir()
    sentinel = folder / "previous"
    sentinel.write_text("original")
    with pytest.raises(FileExistsError, match="already exists"):
        initialize(tmp_path / "data", tmp_path / "private")
    assert sentinel.read_text() == "original"
    assert list(tmp_path.iterdir()) == [folder]


def test_changed_snapshot_is_rejected_before_loading_keys(tmp_path):
    data, private = tmp_path / "data", tmp_path / "private"
    private.mkdir()
    (private / "snapshot.sha256").write_text("0" * 64)
    (data / "knowledge").mkdir(parents=True)
    for name in ("apparel.db", "auth.db", "daily.db", "inbox.db", "planning.db", "knowledge/chroma.sqlite3"):
        (data / name).touch()
    with pytest.raises(ValueError, match="snapshot changed"):
        settings(data, private, 8005)


def test_synthetic_store_scope_and_manual_catch_up_guard(tmp_path):
    ledger = tmp_path / "example.db"
    catalog = {
        "location-2": ("South", {"sku-001": ({"category": "shirts"}, 19900)}),
        "location-3": ("North", {"sku-002": ({"category": "trousers"}, 29900)}),
    }
    with pytest.raises(ValueError, match="separate"):
        store.initialize(ledger, source=tmp_path / "assessment.db", synthetic_catalog=catalog)
    assert not ledger.exists()
    store.initialize(ledger, config=Config(start_date=date(2026, 12, 1)), synthetic_catalog=catalog)
    with store.connect(ledger) as db:
        items = store.state(db, "catalog")
    assert [(i["store"], i["sku"], i["unit"]) for i in items] == [
        ("location-2", "sku-001", 19900),
        ("location-3", "sku-002", 29900),
    ]
    with pytest.raises(ValueError, match="Unexpected daily simulation"):
        catch_up(ledger)
