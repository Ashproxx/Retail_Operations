"""Process-death acceptance on isolated planning fixtures, never the live database."""
import json
import subprocess
import sys
import pytest
from app.business.store import backup, connect
from tests.business.test_workflows import store, setup_project, put, task


CRASH_WRITER = '''
import os, sys
from contextlib import contextmanager
import app.business.service as service
from app.api.schemas import RequestContext
from app.business.contracts import Mutation
from tests.business.test_workflows import task

path, stage = sys.argv[1:]
original_connect = service.connect
class InterruptedConnection:
    def __init__(self, db): self.db = db
    def __getattr__(self, name): return getattr(self.db, name)
    def execute(self, sql, *args):
        result = self.db.execute(sql, *args)
        if sql.startswith('INSERT INTO business_' + stage):
            os._exit(73)
        return result
@contextmanager
def interrupted_connect(*args, **kwargs):
    with original_connect(*args, **kwargs) as db:
        yield InterruptedConnection(db)
service.connect = interrupted_connect
ctx = RequestContext(session_id='test', principal_id='admin', role='ADMIN')
body = Mutation(operation_id='crash-write', expected_version=1, store_id='S1',
                source='simulated', reason='Reviewed fixture', data=task(status='in_progress'))
service.Service(path).save(ctx, 'task', 'crash-task', body)
os._exit(74)
'''


@pytest.mark.parametrize('stage', ['history', 'receipts', 'committed'])
def test_process_death_recovery_and_lost_acknowledgement(store, tmp_path, stage):
    setup_project(store)
    initial = put(store, 'task', 'crash-task', task())
    before = store[0].list(store[1])
    child = subprocess.run([sys.executable, '-c', CRASH_WRITER, str(store[0].path), stage],
                           capture_output=True, timeout=30)
    assert child.returncode == (74 if stage == 'committed' else 73), child.stderr.decode()
    if stage != 'committed':
        assert store[0].list(store[1]) == before
        assert len(store[0].history(store[1], 'crash-task')) == 1
    recovered = put(store, 'task', 'crash-task', task(status='in_progress'),
                    version=1, operation='crash-write')
    assert recovered['version'] == initial['version'] + 1
    assert put(store, 'task', 'crash-task', task(status='in_progress'),
               version=1, operation='crash-write') == recovered
    destination = tmp_path / 'recovered-backup.db'
    backup(store[0].path, destination)
    for path in [store[0].path, destination]:
        with connect(path) as db:
            assert db.execute('PRAGMA integrity_check').fetchone()[0] == 'ok'
            assert not db.execute('PRAGMA foreign_key_check').fetchall()
            row = db.execute("SELECT * FROM business_records WHERE id='crash-task'").fetchone()
            assert row['version'] == 2 and json.loads(row['data'])['status'] == 'in_progress'
            history = db.execute("SELECT snapshot FROM business_history WHERE id='crash-task' ORDER BY version").fetchall()
            assert len(history) == 2 and json.loads(history[-1]['snapshot']) == recovered
            receipt = db.execute("SELECT response FROM business_receipts WHERE operation='crash-write'").fetchall()
            assert len(receipt) == 1 and json.loads(receipt[0]['response']) == recovered
            assert db.execute("SELECT parent FROM business_links WHERE child='crash-task' AND relation='project_id'").fetchone()[0] == 'p'
