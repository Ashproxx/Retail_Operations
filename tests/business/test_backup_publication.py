from contextlib import contextmanager
from pathlib import Path
import sqlite3
import subprocess
import sys
import pytest
import app.business.store as storage
from tests.business.test_workflows import store, setup_project


def test_missing_source_does_not_publish_empty_backup(tmp_path):
    destination = tmp_path / 'backup.db'
    with pytest.raises(sqlite3.OperationalError):
        storage.backup(tmp_path / 'missing.db', destination)
    assert not destination.exists()
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize('corrupt', [False, True])
def test_failed_or_invalid_copy_is_not_published(tmp_path, monkeypatch, corrupt):
    class BrokenSource:
        def backup(self, target):
            if not corrupt:
                target.execute('CREATE TABLE incomplete(id INTEGER)')
                raise OSError('simulated interrupted copy')
            target.executescript('CREATE TABLE parent(id INTEGER PRIMARY KEY);'
                                'CREATE TABLE child(parent_id INTEGER REFERENCES parent(id));'
                                'INSERT INTO child VALUES(999);')
    @contextmanager
    def broken_connect(path):
        yield BrokenSource()
    monkeypatch.setattr(storage, 'connect', broken_connect)
    destination = tmp_path / 'backup.db'
    with pytest.raises(ValueError if corrupt else OSError):
        storage.backup(tmp_path / 'source.db', destination)
    assert not destination.exists()
    assert list(tmp_path.iterdir()) == []


def test_destination_race_preserves_existing_recovery_point(store, tmp_path, monkeypatch):
    setup_project(store)
    destination = tmp_path / 'backup.db'
    original_link = storage.os.link
    def competing_link(source, target):
        Path(target).write_bytes(b'existing recovery point')
        original_link(source, target)
    monkeypatch.setattr(storage.os, 'link', competing_link)
    with pytest.raises(FileExistsError):
        storage.backup(store[0].path, destination)
    assert destination.read_bytes() == b'existing recovery point'
    assert not list(tmp_path.glob('.planning-backup-*'))
    with storage.connect(store[0].path) as db:
        assert db.execute('PRAGMA integrity_check').fetchone()[0] == 'ok'


@pytest.mark.parametrize('stage', ['before', 'after'])
def test_process_exit_at_publication_boundary(store, tmp_path, stage):
    setup_project(store)
    destination = tmp_path / 'backup.db'
    script = '''
import os, sys
import app.business.store as storage
original = storage.os.link
def interrupted_link(source, destination):
    if sys.argv[3] == 'after':
        original(source, destination)
    os._exit(73)
storage.os.link = interrupted_link
storage.backup(sys.argv[1], sys.argv[2])
'''
    child = subprocess.run([sys.executable, '-c', script, str(store[0].path), str(destination), stage],
                           capture_output=True, timeout=30)
    assert child.returncode == 73, child.stderr.decode()
    assert destination.exists() == (stage == 'after')
    if destination.exists():
        with storage.connect(destination) as db:
            assert db.execute('PRAGMA integrity_check').fetchone()[0] == 'ok'
            assert not db.execute('PRAGMA foreign_key_check').fetchall()
            assert db.execute('SELECT COUNT(*) FROM business_records').fetchone()[0] == 4
    # The killed process cannot clean staging; only the final name is a recovery point.
    assert list(tmp_path.glob('.planning-backup-*/pending.db'))
