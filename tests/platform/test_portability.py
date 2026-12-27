"""Synthetic-only migration, scoped parity and logical PostgreSQL restore."""

import hashlib
import os
import sys
from datetime import date

import pytest
from sqlalchemy import create_engine, update
from sqlalchemy.exc import DBAPIError

from app.data_gen import portability
from app.data_gen.generate import Config
from app.data_gen.models import WorldRecord
from app.data_gen.seed import seed
from app.db.migrate import upgrade
from app.specialists.candidate import CandidateChanged, PostgresSnapshot


@pytest.mark.parametrize(
    "raw",
    [
        "sqlite+pysqlite:///candidate_test",
        "postgresql+psycopg://remote.invalid/data_test",
        "postgresql+psycopg://localhost/production",
        "postgresql+psycopg://localhost/data_test?options=-csearch_path=public",
        "postgresql+psycopg://localhost/data_test?hostaddr=127.0.0.1",
    ],
)
def test_rejects_unsafe_target(raw):
    with pytest.raises(ValueError):
        portability._target(raw)


@pytest.mark.parametrize("override", ["PGHOSTADDR", "PGSERVICE", "PGOPTIONS"])
def test_rejects_inherited_routing(monkeypatch, override):
    monkeypatch.setenv(override, "bad")
    with pytest.raises(ValueError):
        portability._target("postgresql+psycopg://localhost/data_test")


def test_cli_ignores_app_url_and_hides_secrets(monkeypatch, capsys, tmp_path):
    monkeypatch.setenv("RETAILOPS_DATABASE_URL", "postgresql+psycopg://localhost/data_test")
    monkeypatch.setenv(
        "RETAILOPS_TEST_POSTGRES_URL", "postgresql+psycopg://user:hidden@remote.invalid/data_test"
    )
    monkeypatch.setenv("RETAILOPS_WORLD_KEY", "ab" * 32)
    monkeypatch.setattr(
        sys, "argv", ["portability", "--database", str(tmp_path / "missing"), "--sha256", "0" * 64]
    )
    with pytest.raises(SystemExit) as failure:
        portability.main()
    assert failure.value.code == 1
    output = capsys.readouterr()
    assert not output.out and "hidden" not in output.err and "ab" * 32 not in output.err


def test_postgres_round_trip(postgres_url, tmp_path):
    path = tmp_path / "candidate.db"
    key = os.urandom(32)
    report = seed(path, Config(date(2026, 12, 1), months=12, operations_evidence=True), key)
    pin = hashlib.sha256(path.read_bytes()).hexdigest()
    target = os.environ["RETAILOPS_TEST_POSTGRES_URL"]
    with pytest.raises(CandidateChanged):
        portability.rehearse(path, "0" * 64, key, target)
    result = portability.rehearse(path, pin, key, target)
    assert result["restore_verified"] and result["fingerprint"] == report["fingerprint"]
    assert result["specialists"] == ["clients", "employees", "inventory", "projects"]
    assert set(result["tables"]) == {"world_runs", "world_records", "world_links", "world_sales"}
    assert result["tables"]["world_sales"]["rows"] == 192 * 365
    assert result["tables"]["world_records"]["rows"] == sum(report["counts"].values())
    assert hashlib.sha256(path.read_bytes()).hexdigest() == pin


def test_postgres_snapshot_refuses_writes_and_expired_transaction(postgres_url):
    upgrade(postgres_url)
    engine = create_engine(postgres_url, hide_parameters=True)
    try:
        with engine.begin() as connection, pytest.raises(CandidateChanged):
            PostgresSnapshot(connection, "0" * 64)
        with engine.connect() as connection:
            connection.exec_driver_sql("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
            snapshot = PostgresSnapshot(connection, "0" * 64)
            with snapshot.connect() as reader, pytest.raises(DBAPIError):
                reader.execute(update(WorldRecord).values(data={}))
        with pytest.raises(CandidateChanged):
            snapshot.connect()
    finally:
        engine.dispose()
