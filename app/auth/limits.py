"""Optional rolling password limits in a dedicated database, outside application metadata."""

import time
from contextlib import contextmanager
from pathlib import Path

from sqlalchemy import create_engine, inspect, text
from sqlalchemy.engine import make_url

from app.db.migrate import validated_url

WINDOW = 60
PER_ADDRESS = 30
GLOBAL = 120


class SharedLimits:
    def __init__(self, config):
        try:
            self.engine = self._engine(config)
            with self._locked() as connection:
                if set(inspect(connection).get_table_names()) - {"password_attempts"}:
                    raise ValueError("Use an isolated database.")
                connection.exec_driver_sql(
                    "CREATE TABLE IF NOT EXISTS password_attempts "
                    "(address_digest VARCHAR(64) NOT NULL, accepted_at DOUBLE PRECISION NOT NULL)"
                )
        except Exception:
            if hasattr(self, "engine"):
                self.engine.dispose()
            raise ValueError("Configure a dedicated, available password rate limit database.") from None

    @staticmethod
    def _engine(config):
        target = make_url(validated_url(config.auth_rate_limit_url.get_secret_value()))
        sqlite = target.get_backend_name() == "sqlite"
        if sqlite and (target.query or target.database.startswith("file:")):
            raise ValueError("Use a plain SQLite file path.")
        for other in (config.database_url, config.auth_database_url):
            url = make_url(other.get_secret_value())
            if url.get_backend_name() != target.get_backend_name():
                continue
            if sqlite:
                if (
                    url.database
                    and url.database != ":memory:"
                    and (Path(url.database).resolve() == Path(target.database).resolve())
                ):
                    raise ValueError("Database already in use.")
            elif (url.host, url.port or 5432, url.database) == (
                target.host,
                target.port or 5432,
                target.database,
            ):
                raise ValueError("Database already in use.")
        if sqlite:
            return create_engine(target, hide_parameters=True, connect_args={"timeout": 3})
        return create_engine(
            target,
            hide_parameters=True,
            connect_args={"connect_timeout": 3},
            isolation_level="READ COMMITTED",
        )

    @contextmanager
    def _locked(self):
        with self.engine.begin() as connection:
            if connection.dialect.name == "sqlite":
                connection.exec_driver_sql("BEGIN IMMEDIATE")
            else:
                # Serialize startup and admission even when the table is empty.
                connection.exec_driver_sql("SET LOCAL statement_timeout = '3s'")
                connection.exec_driver_sql("SELECT pg_advisory_xact_lock(620124701)")
            yield connection

    def allow(self, digest: str) -> bool:
        with self._locked() as connection:
            now = (
                time.time()
                if connection.dialect.name == "sqlite"
                else float(connection.scalar(text("SELECT EXTRACT(EPOCH FROM clock_timestamp())")))
            )
            connection.execute(
                text("DELETE FROM password_attempts WHERE accepted_at <= :cutoff"), {"cutoff": now - WINDOW}
            )
            total, matches = connection.execute(
                text(
                    "SELECT COUNT(*), COUNT(CASE WHEN address_digest = :digest THEN 1 END) "
                    "FROM password_attempts"
                ),
                {"digest": digest},
            ).one()
            if total >= GLOBAL or matches >= PER_ADDRESS:
                return False
            connection.execute(
                text("INSERT INTO password_attempts (address_digest, accepted_at) VALUES (:digest, :now)"),
                {"digest": digest, "now": now},
            )
            return True
