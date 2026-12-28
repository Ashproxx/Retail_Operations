"""Shared read-only snapshot boundary for allow-listed specialist tools."""

import hashlib
import re
import sqlite3
from contextlib import nullcontext
from datetime import date
from pathlib import Path

from sqlalchemy import create_engine, select
from sqlalchemy.engine import Connection
from sqlalchemy.pool import NullPool

from app.data_gen.generate import VERSION
from app.data_gen.models import WorldRun
from app.db.migrate import require_current
from app.specialists.contracts import SpecialistResult
from app.specialists.errors import CandidateChanged


class PostgresSnapshot:
    """Borrow one verified, transaction-pinned snapshot for sequential portability checks."""

    def __init__(self, connection: Connection, digest: str):
        if connection.dialect.name != "postgresql" or connection.exec_driver_sql(
            "SELECT current_setting('transaction_read_only'), current_setting('transaction_isolation')"
        ).one() != ("on", "repeatable read"):
            raise CandidateChanged("A read-only repeatable-read snapshot is required.")
        self.connection = connection
        self.transaction = connection.get_transaction()
        self.digest = digest

    def connect(self):
        if self.transaction is None or not self.transaction.is_active:
            raise CandidateChanged("The verified transaction ended.")
        return nullcontext(self.connection)

    def dispose(self):
        """The portability check owns and closes the shared transaction."""


class Candidate:
    def __init__(self, path: Path | PostgresSnapshot, sha256: str, client_grants: dict[str, list[str]]):
        self.path = path if isinstance(path, PostgresSnapshot) else path.resolve()
        self.sha256 = sha256
        self.grants = {principal: frozenset(clients) for principal, clients in client_grants.items()}
        if not re.fullmatch(r"[a-f0-9]{64}", sha256):
            raise ValueError("Supply the verified candidate file SHA-256.")
        self._verify_file()

        def connect():
            db = sqlite3.connect(self.path.as_uri() + "?mode=ro", uri=True)
            db.execute("PRAGMA query_only=ON")
            return db

        self.engine = (
            path
            if isinstance(path, PostgresSnapshot)
            else create_engine(
                "sqlite+pysqlite://", creator=connect, poolclass=NullPool, hide_parameters=True
            )
        )
        try:
            require_current(self.engine)
            with self.engine.connect() as connection:
                run = connection.execute(select(WorldRun.__table__)).mappings().one()
                if run["id"] != VERSION or run["config"]["source"] != "SYNTHETIC":
                    raise ValueError("Unsupported candidate provenance.")
                self.as_of = date.fromisoformat(run["config"]["as_of"])
                self.operations_evidence = run["config"].get("operations_evidence", False)
                self.fingerprint = run["digest"]
                if isinstance(path, PostgresSnapshot) and self.fingerprint != sha256:
                    raise CandidateChanged("Unexpected PostgreSQL candidate fingerprint.")
        except Exception:
            self.engine.dispose()
            raise

    def _verify_file(self) -> None:
        if isinstance(self.path, PostgresSnapshot):
            if self.path.digest != self.sha256:
                raise CandidateChanged("Unexpected PostgreSQL snapshot.")
            self.path.connect()
            return
        if not self.path.is_file():
            raise CandidateChanged("Candidate is missing; no database is created.")
        with self.path.open("rb") as stream:
            current = hashlib.file_digest(stream, "sha256").hexdigest()
        if current != self.sha256:
            raise CandidateChanged("Candidate changed; validate and configure a new snapshot explicitly.")

    def close(self) -> None:
        self.engine.dispose()

    def result(self, **values) -> SpecialistResult:
        return SpecialistResult(as_of=self.as_of, snapshot_fingerprint=self.fingerprint, **values)
