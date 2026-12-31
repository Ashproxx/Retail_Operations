"""SQLAlchemy lifecycle and transactional unit of work."""
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Literal
from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool


class Database:
    def __init__(self, url: str, *, schema_mode: Literal['legacy', 'migrated'] = 'legacy'):
        if schema_mode not in {'legacy', 'migrated'}:
            raise ValueError('Invalid schema mode')
        self.schema_mode = schema_mode
        self._schema_checked = False
        options = {}
        if url.startswith("sqlite"):
            options["connect_args"] = {"check_same_thread": False}
            if ":memory:" in url:
                options["poolclass"] = StaticPool
        self.engine = create_engine(url, pool_pre_ping=True, hide_parameters=True, **options)
        if url.startswith('sqlite'):
            event.listen(self.engine, 'connect', self._reject_real_ledger)
        if url.startswith('sqlite') and schema_mode == 'migrated':
            event.listen(self.engine, 'connect', self._enable_foreign_keys)
        self._sessions = sessionmaker(bind=self.engine, expire_on_commit=False)

    @staticmethod
    def _reject_real_ledger(connection, record) -> None:
        # The demo and legacy services have their own grants and may create fixture tables.
        if connection.execute("SELECT 1 FROM sqlite_master WHERE name='real_ledger'").fetchone():
            raise ValueError("This database can only be opened by the real store workspace.")

    @staticmethod
    def _enable_foreign_keys(connection, record) -> None:
        cursor = connection.cursor()
        try:
            cursor.execute('PRAGMA foreign_keys=ON')
        finally:
            cursor.close()

    def prepare_schema(self) -> None:
        if self.schema_mode == 'migrated':
            if not self._schema_checked:
                from app.db.migrate import require_current
                require_current(self.engine)
                self._schema_checked = True
        else:
            from app.models.database import Base
            Base.metadata.create_all(self.engine)

    @contextmanager
    def session(self) -> Iterator[Session]:
        """Commit on success, rollback on failure, always close."""
        with self._sessions() as session:
            with session.begin():
                yield session

    def ping(self) -> bool:
        with self.engine.connect() as connection:
            return connection.execute(text("SELECT 1")).scalar_one() == 1

    def close(self) -> None:
        self.engine.dispose()
