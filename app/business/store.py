"""Explicit additive migrations; atomic snapshots with immutable revision history."""
from contextlib import closing, contextmanager
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory

SCHEMA = '''
CREATE TABLE IF NOT EXISTS business_schema(version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS business_records(
 id TEXT PRIMARY KEY, kind TEXT NOT NULL, store_id TEXT NOT NULL, source TEXT NOT NULL,
 version INTEGER NOT NULL CHECK(version>0), data TEXT NOT NULL CHECK(json_valid(data)),
 created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS business_scope ON business_records(store_id,kind);
CREATE TABLE IF NOT EXISTS business_links(
 child TEXT NOT NULL REFERENCES business_records(id), parent TEXT NOT NULL REFERENCES business_records(id),
 relation TEXT NOT NULL, PRIMARY KEY(child,parent,relation));
CREATE TABLE IF NOT EXISTS business_history(
 sequence INTEGER PRIMARY KEY, id TEXT NOT NULL REFERENCES business_records(id),
 version INTEGER NOT NULL, actor TEXT NOT NULL, reason TEXT NOT NULL, at TEXT NOT NULL,
 snapshot TEXT NOT NULL CHECK(json_valid(snapshot)), UNIQUE(id,version));
CREATE TABLE IF NOT EXISTS business_receipts(
 actor TEXT NOT NULL, operation TEXT NOT NULL, digest TEXT NOT NULL,
 response TEXT NOT NULL, PRIMARY KEY(actor,operation));
CREATE TRIGGER IF NOT EXISTS business_history_no_update BEFORE UPDATE ON business_history
 BEGIN SELECT RAISE(ABORT,'History is immutable'); END;
CREATE TRIGGER IF NOT EXISTS business_history_no_delete BEFORE DELETE ON business_history
 BEGIN SELECT RAISE(ABORT,'History is immutable'); END;
CREATE TRIGGER IF NOT EXISTS business_records_no_delete BEFORE DELETE ON business_records
 BEGIN SELECT RAISE(ABORT,'Archive with a revision instead'); END;
'''

CASE_SCHEMA = '''
CREATE TABLE IF NOT EXISTS case_reports(
 id TEXT PRIMARY KEY, actor TEXT NOT NULL, kind TEXT NOT NULL,
 created_at TEXT NOT NULL, result TEXT NOT NULL CHECK(json_valid(result)),
 declarations TEXT NOT NULL CHECK(json_valid(declarations)));
CREATE INDEX IF NOT EXISTS case_report_owner ON case_reports(actor,created_at,id);
CREATE TRIGGER IF NOT EXISTS case_reports_no_update BEFORE UPDATE ON case_reports
 BEGIN SELECT RAISE(ABORT,'Case reports are immutable'); END;
CREATE TRIGGER IF NOT EXISTS case_reports_no_delete BEFORE DELETE ON case_reports
 BEGIN SELECT RAISE(ABORT,'Case reports are immutable'); END;
'''


def now():
    return datetime.now(timezone.utc).isoformat()


def migrate(path):
    path = Path(path).resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path)) as db:
        names = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if names and 'business_schema' not in names:
            raise ValueError('Use a separate empty planning database')
        if 'business_schema' in names and db.execute('SELECT COALESCE(MAX(version),0) FROM business_schema').fetchone()[0] > 2:
            raise ValueError('Newer schema requires newer code')
        db.executescript('BEGIN IMMEDIATE;\n' + SCHEMA + CASE_SCHEMA)
        db.execute('INSERT OR IGNORE INTO business_schema VALUES(1,?)', (now(),))
        db.execute('INSERT OR IGNORE INTO business_schema VALUES(2,?)', (now(),))
        db.commit()


@contextmanager
def connect(path, write=False):
    # mode=rw is deliberate: a typo must not create an empty database on startup.
    db = sqlite3.connect(Path(path).resolve().as_uri() + '?mode=rw', uri=True, timeout=10)
    db.row_factory = sqlite3.Row
    db.execute('PRAGMA foreign_keys=ON')
    try:
        if db.execute('SELECT MAX(version) FROM business_schema').fetchone()[0] not in (1, 2):
            raise ValueError('Initialize the supported planning schema explicitly')
        db.execute('BEGIN IMMEDIATE' if write else 'BEGIN')
        yield db
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def record(row):
    if row is None:
        return None
    result = dict(row)
    result['data'] = json.loads(result['data'])
    return result


def backup(path, destination):
    destination = Path(destination)
    if destination.exists():
        raise FileExistsError(destination)
    # Publish only a verified, closed copy; hard linking refuses a concurrent destination.
    with TemporaryDirectory(prefix='.planning-backup-', dir=destination.parent) as staging:
        pending = Path(staging) / 'pending.db'
        with connect(path) as source:
            target = sqlite3.connect(pending)
            try:
                source.backup(target)
                if target.execute('PRAGMA integrity_check').fetchone()[0] != 'ok' or target.execute('PRAGMA foreign_key_check').fetchall():
                    raise ValueError('Backup integrity validation failed')
            finally:
                target.close()
        os.link(pending, destination)
