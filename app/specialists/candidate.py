"""Shared read-only snapshot boundary for allow-listed specialist tools."""

import hashlib
import re
import sqlite3
from datetime import date
from pathlib import Path

from sqlalchemy import create_engine, select
from sqlalchemy.pool import NullPool

from app.data_gen.generate import VERSION
from app.data_gen.models import WorldRun
from app.db.migrate import require_current
from app.specialists.contracts import SpecialistResult
from app.specialists.errors import CandidateChanged


class Candidate:
    def __init__(self, path: Path, sha256: str, client_grants: dict[str, list[str]]):
        self.path = path.resolve()
        self.sha256 = sha256
        self.grants = {principal: frozenset(clients) for principal, clients in client_grants.items()}
        if not re.fullmatch(r"[a-f0-9]{64}", sha256):
            raise ValueError("Supply the verified candidate file SHA-256.")
        self._verify_file()

        def connect():
            db = sqlite3.connect(self.path.as_uri() + "?mode=ro", uri=True)
            db.execute("PRAGMA query_only=ON")
            return db

        self.engine = create_engine(
            "sqlite+pysqlite://", creator=connect, poolclass=NullPool, hide_parameters=True
        )
        try:
            require_current(self.engine)
            with self.engine.connect() as connection:
                run = connection.execute(select(WorldRun.__table__)).mappings().one()
                if run["id"] != VERSION or run["config"]["source"] != "SYNTHETIC":
                    raise ValueError("Unsupported candidate provenance.")
                self.as_of = date.fromisoformat(run["config"]["as_of"])
                self.fingerprint = run["digest"]
        except Exception:
            self.engine.dispose()
            raise

    def _verify_file(self) -> None:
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
