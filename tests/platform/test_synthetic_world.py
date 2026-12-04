"""Scenario evidence, deterministic seeding and preservation of existing files."""

import hashlib
from datetime import date, timedelta

import pytest
from sqlalchemy import create_engine, update
from sqlalchemy.exc import IntegrityError

from app.data_gen.generate import Config, World
from app.data_gen.models import WorldRecord, WorldSale
from app.data_gen.seed import seed, url, validate

KEY = b"s" * 32


def test_generator_repeatability_links_seasonality_and_balances():
    config = Config(date(2026, 12, 1), 2026, 12)
    first = World(config)
    second = World(config)
    assert first.digest() == second.digest()
    assert first.digest() != World(Config(config.as_of, 2027, 12)).digest()
    keys = {r["id"] for r in first.records}
    assert len(keys) == len(first.records)
    assert all(link["from_id"] in keys and link["to_id"] in keys for link in first.links)
    winter = []
    summer = []
    sold = {}
    previous = {}
    for row in first.sales():
        key = row["sku_id"]
        assert row["opening"] + row["received"] + row["returns"] - row["quantity"] == row["closing"]
        assert row["demand"] == row["quantity"] + row["unmet"]
        if key in previous:
            assert row["opening"] == previous[key]["closing"]
            assert row["day"] == previous[key]["day"] + timedelta(days=1)
        previous[key] = row
        sold[key] = sold.get(key, 0) + 1
        if 97 <= int(key[-3:]) <= 144:
            if row["day"].month in (12, 1, 2):
                winter.append(row["demand"])
            if row["day"].month in (6, 7, 8):
                summer.append(row["demand"])
    assert all(count == 365 for count in sold.values())
    assert sum(winter) / len(winter) > sum(summer) / len(summer)
    assert previous["sku-001"]["closing"] == previous["sku-002"]["closing"] == 2


def test_seed_encrypted_private_fields_validation_and_refuse_overwrite(tmp_path):
    target = tmp_path / "candidate.db"
    config = Config(date(2026, 12, 1), 2026, 12)
    report = seed(target, config, KEY)
    assert report == validate(target, KEY)
    assert report["counts"]["sku"] == 192 and report["counts"]["employee"] == 48
    assert report["sales_rows"] == 192 * 365
    assert report["scenarios"]["project_1_available_hours_week"] == 80
    assert report["scenarios"]["project_1_completed_points"] == [40, 35, 25, 15]
    assert report["scenarios"]["client_1_open_tickets"] == 30
    raw = target.read_bytes()
    assert b"consultant001@example.test" not in raw
    before = hashlib.sha256(raw).hexdigest()
    with pytest.raises(FileExistsError):
        seed(target, config, KEY)
    assert hashlib.sha256(target.read_bytes()).hexdigest() == before
    with pytest.raises(ValueError):
        validate(target, b"x" * 32)
    engine = create_engine(url(target))
    try:
        with engine.begin() as connection:
            with pytest.raises(IntegrityError):
                connection.execute(update(WorldSale).where(WorldSale.sku_id == "sku-001").values(closing=-1))
        with engine.begin() as connection:
            connection.execute(
                update(WorldRecord).where(WorldRecord.id == "project-1").values(data={"tampered": True})
            )
        with pytest.raises(ValueError, match="fingerprint"):
            validate(target, KEY)
    finally:
        engine.dispose()


def test_fingerprint_ignores_random_encryption_nonces(tmp_path):
    config = Config(date(2024, 3, 1), 7, 12)
    a = seed(tmp_path / "a.db", config, KEY)
    b = seed(tmp_path / "b.db", config, KEY)
    assert a["fingerprint"] == b["fingerprint"] and a["days_per_sku"] == 366
    assert (tmp_path / "a.db").read_bytes() != (tmp_path / "b.db").read_bytes()


def test_invalid_config_and_original_data_are_preserved(tmp_path):
    for months in (0, 11, 25):
        with pytest.raises(ValueError):
            Config(date(2026, 1, 1), months=months)
    original = tmp_path / "original.db"
    original.write_bytes(b"original private dataset")
    with pytest.raises(FileExistsError):
        seed(original, Config(date(2026, 12, 1)), KEY)
    assert original.read_bytes() == b"original private dataset"
    with pytest.raises(ValueError):
        seed(tmp_path / "invalid.db", Config(date(2026, 12, 1)), b"short")
    assert not (tmp_path / "invalid.db").exists()
