"""Isolated schema lifecycle, dialect and fail-closed startup acceptance."""

import hashlib
import os
import subprocess
import sys
from pathlib import Path

import pytest
from alembic import command
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, inspect, select, text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import IntegrityError

from app.api.schemas import RequestContext, Role
from app.db.migrate import check, configuration, sql, upgrade, validated_url
from app.db.schema import metadata
from app.integration.config import RuntimeSettings
from app.integration.repository import Repository, StoreRow
from app.main import create_app
from app.services.database_service import Database

ROOT = Path(__file__).resolve().parents[2]


def local_url(tmp_path: Path) -> str:
    return "sqlite+pysqlite:///" + (tmp_path / "platform.db").as_posix()


def assert_persistence_and_scope(url: str) -> None:
    upgrade(url)
    check(url)
    database = Database(url, schema_mode="migrated")
    try:
        repository = Repository(database)
        with database.session() as session:
            session.add_all([StoreRow(id="S1", name="Fixture one"), StoreRow(id="S2", name="Fixture two")])
        with pytest.raises(IntegrityError), database.session() as session:
            session.add(StoreRow(id="S3", name="Must roll back"))
            session.flush()
            session.add(StoreRow(id="S4", name="Fixture one"))
        with pytest.raises(IntegrityError), database.session() as session:
            session.execute(text("INSERT INTO poc_stores (store_id, payload) VALUES ('missing', '{}')"))
        context = RequestContext(
            principal_id="fixture-manager", session_id="fixture", role=Role.STORE_MANAGER, store_ids=["S1"]
        )
        assert repository.stores(context) == {"S1": "Fixture one"}
        with database.session() as session:
            assert session.scalars(select(StoreRow.id).order_by(StoreRow.id)).all() == ["S1", "S2"]
        upgrade(url)
        assert repository.stores(context) == {"S1": "Fixture one"}
    finally:
        database.close()


def test_sqlite_upgrade_idempotence_constraints_scope_and_rollback(tmp_path: Path) -> None:
    url = local_url(tmp_path)
    upgrade(url)
    engine = create_engine(url)
    try:
        assert set(inspect(engine).get_table_names()) == set(metadata().tables) | {"alembic_version"}
        with engine.connect() as connection:
            for table in metadata().sorted_tables:
                rows = connection.execute(select(table)).all()
                if table.name == "auth_state":
                    assert rows == [(1, 0, "0" * 64, None)]
                else:
                    assert rows == []
    finally:
        engine.dispose()
    assert_persistence_and_scope(url)
    result = subprocess.run(
        [sys.executable, "-m", "app.db", "check"],
        cwd=ROOT,
        env={**os.environ, "RETAILOPS_DATABASE_URL": url},
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode == 0, result.stderr
    assert "schema is current" in result.stdout


def test_existing_unversioned_database_refused_without_changes(tmp_path: Path) -> None:
    url = local_url(tmp_path)
    engine = create_engine(url)
    with engine.begin() as connection:
        connection.execute(text("CREATE TABLE original_data (id INTEGER PRIMARY KEY, value TEXT)"))
        connection.execute(text("INSERT INTO original_data VALUES (1, 'preserve fixture')"))
    engine.dispose()
    path = tmp_path / "platform.db"
    before = hashlib.sha256(path.read_bytes()).hexdigest()
    with pytest.raises(ValueError, match="unmanaged"):
        upgrade(url)
    assert hashlib.sha256(path.read_bytes()).hexdigest() == before


def test_startup_requires_migration_and_never_creates_tables(tmp_path: Path) -> None:
    url = local_url(tmp_path)
    config = RuntimeSettings(
        _env_file=None,
        database_url=url,
        state_dir=tmp_path / "state",
        schema_mode="migrated",
        llm_provider="deterministic",
    )
    with pytest.raises(RuntimeError, match="migration required"), TestClient(create_app(config)):
        pass
    engine = create_engine(url)
    assert inspect(engine).get_table_names() == []
    engine.dispose()
    upgrade(url)
    statements = []

    def record(c, cu, statement, p, ctx, many):
        statements.append(statement)

    event.listen(Engine, "before_cursor_execute", record)
    try:
        with TestClient(create_app(config)) as client:
            assert client.get("/health").status_code == 200
            assert client.get("/api/retail/options").status_code == 401
            # Catalog requests use this same path; a completed schema check does no DDL.
            client.app.state.database.prepare_schema()
    finally:
        event.remove(Engine, "before_cursor_execute", record)
    assert not any(s.lstrip().upper().startswith(("CREATE", "ALTER", "DROP")) for s in statements)


@pytest.mark.parametrize("damage", ["revision", "table", "column", "index", "extra_table"])
def test_schema_mismatch_fails_closed(tmp_path: Path, damage: str) -> None:
    url = local_url(tmp_path)
    upgrade(url)
    engine = create_engine(url)
    statement = {
        "revision": "UPDATE alembic_version SET version_num = 'unknown-future-version'",
        "table": "DROP TABLE weather_hourly",
        "column": "ALTER TABLE stores RENAME COLUMN name TO renamed",
        "index": "DROP INDEX ix_domain_records_agent",
        "extra_table": "CREATE TABLE unexpected_table (id INTEGER)",
    }[damage]
    with engine.begin() as connection:
        connection.execute(text(statement))
    engine.dispose()
    with pytest.raises(RuntimeError, match="migration required|schema differs"):
        check(url)


def test_baseline_downgrade_refuses_data_loss(tmp_path: Path) -> None:
    url = local_url(tmp_path)
    upgrade(url)
    engine = create_engine(url)
    try:
        with engine.begin() as connection:
            connection.execute(text("INSERT INTO stores VALUES ('S1','Retained fixture')"))
        with pytest.raises(RuntimeError, match="downgrade is disabled"), engine.begin() as connection:
            config = configuration()
            config.attributes["connection"] = connection
            command.downgrade(config, "base")
        check(url)
        with engine.connect() as connection:
            assert connection.execute(text("SELECT name FROM stores")).scalar_one() == "Retained fixture"
    finally:
        engine.dispose()


def test_postgres_offline_sql_is_frozen_and_does_not_include_credentials() -> None:
    result = sql("postgresql+psycopg://fixture:private%25password@127.0.0.1/offline_test")
    assert "CREATE TABLE employees" in result
    assert "FOREIGN KEY(store_id) REFERENCES stores (id)" in result
    assert "SERIAL" in result
    assert "20261201_0001" in result
    assert "private" not in result
    assert "offline_test" not in result
    assert "20261201_0002" in result
    assert "20261201_0003" in result
    assert "20261201_0004" in result
    assert "CREATE TABLE world_sales" in result
    assert "CONSTRAINT world_stock_balance" in result
    assert "CREATE TRIGGER auth_events_immutable" in result
    assert "CREATE TRIGGER auth_events_no_truncate" in result
    assert result.count("CREATE TABLE") == 27


@pytest.mark.parametrize(
    "url", ["", "sqlite:///:memory:", "sqlite+pysqlite:///:memory:", "mysql://host/test"]
)
def test_unsafe_or_implicit_migration_target_refused(url: str) -> None:
    with pytest.raises(ValueError):
        validated_url(url)


def test_cli_missing_url_and_failures_are_sanitized(tmp_path: Path) -> None:
    env = {k: v for k, v in os.environ.items() if k != "RETAILOPS_DATABASE_URL"}
    env["PYTHONPATH"] = str(ROOT)
    for url, code in [(None, 2), ("unsupported://fixture:secret-value@private-host/db", 1)]:
        if url:
            env["RETAILOPS_DATABASE_URL"] = url
        result = subprocess.run(
            [sys.executable, "-m", "app.db", "upgrade"],
            cwd=tmp_path,
            env=env,
            capture_output=True,
            text=True,
            timeout=30,
        )
        assert result.returncode == code
        assert "secret-value" not in result.stderr + result.stdout
        assert "private-host" not in result.stderr + result.stdout
        assert "Traceback" not in result.stderr
    assert not (tmp_path / "retailops.db").exists()


@pytest.mark.parametrize(
    "url",
    [
        "sqlite+pysqlite:///sandbox_test",
        "postgresql+psycopg://outside.invalid/sandbox_test",
        "postgresql+psycopg://localhost/production",
        "postgresql+psycopg://127.0.0.1/sandbox_test?host=outside.invalid",
    ],
)
def test_postgres_fixture_refuses_unsafe_targets(request, monkeypatch, url: str) -> None:
    monkeypatch.setenv("RETAILOPS_TEST_POSTGRES_URL", url)
    with pytest.raises(ValueError, match="Use a local"):
        request.getfixturevalue("postgres_url")


@pytest.mark.parametrize("override", ["PGHOSTADDR", "PGSERVICE"])
def test_postgres_fixture_refuses_inherited_routing(request, monkeypatch, override: str) -> None:
    monkeypatch.setenv("RETAILOPS_TEST_POSTGRES_URL", "postgresql+psycopg://127.0.0.1/sandbox_test")
    monkeypatch.setenv(override, "invalid")
    with pytest.raises(pytest.fail.Exception, match=override):
        request.getfixturevalue("postgres_url")


def test_postgres_required_mode_cannot_silently_skip(request, monkeypatch) -> None:
    monkeypatch.delenv("RETAILOPS_TEST_POSTGRES_URL", raising=False)
    monkeypatch.setenv("RETAILOPS_REQUIRE_POSTGRES_TESTS", "1")
    with pytest.raises(pytest.fail.Exception, match="require RETAILOPS_TEST_POSTGRES_URL"):
        request.getfixturevalue("postgres_url")


def test_postgres_migration_scoped_reads_and_rollback(postgres_url: str) -> None:
    assert_persistence_and_scope(postgres_url)


def test_postgres_restart_and_schema_drift(postgres_url: str, tmp_path: Path) -> None:
    config = RuntimeSettings(
        _env_file=None,
        database_url=postgres_url,
        state_dir=tmp_path / "state",
        schema_mode="migrated",
        llm_provider="deterministic",
    )
    upgrade(postgres_url)
    with TestClient(create_app(config)) as client:
        assert client.get("/health").status_code == 200
        with client.app.state.database.session() as session:
            session.add(StoreRow(id="S1", name="Restart fixture"))
    with TestClient(create_app(config)) as client:
        assert client.get("/api/retail/options").status_code == 401
        with client.app.state.database.session() as session:
            assert session.get(StoreRow, "S1").name == "Restart fixture"
    engine = create_engine(postgres_url)
    try:
        with engine.begin() as connection:
            connection.execute(text("ALTER TABLE world_sales RENAME COLUMN closing TO damaged"))
    finally:
        engine.dispose()
    with pytest.raises(RuntimeError, match="schema differs"), TestClient(create_app(config)):
        pass
