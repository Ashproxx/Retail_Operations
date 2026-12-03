"""Opt-in sustained contention acceptance; all data lives in pytest's temporary directory."""
from concurrent.futures import ThreadPoolExecutor
import json
import os
from threading import Event
from time import monotonic

import pytest

from app.api.schemas import RequestContext
from app.business.service import Service
from app.business.store import backup, connect
from tests.business.test_workflows import store, setup_project, put


@pytest.mark.skipif(not os.environ.get('RETAILOPS_SOAK_SECONDS'), reason='Opt-in temporary-database soak')
def test_sustained_writes_reads_replays_and_recovery(store, tmp_path):
    seconds = int(os.environ['RETAILOPS_SOAK_SECONDS'])
    assert 10 <= seconds <= 3600, 'Choose 10–3600 seconds'
    setup_project(store)
    for worker in range(4):
        put(store, 'account', f'writer-{worker}', dict(name='Initial', owner='admin'))
    stop = Event()
    started = monotonic()
    deadline = started + seconds

    def running():
        return not stop.is_set() and monotonic() < deadline

    def guarded(fn, *args):
        try:
            return fn(*args)
        except BaseException:
            stop.set()
            raise

    def writer(worker):
        version = 1
        while running():
            data = dict(name=f'Revision {version}', owner='admin')
            result = put(store, 'account', f'writer-{worker}', data, version=version)
            assert put(store, 'account', f'writer-{worker}', data, version=version) == result
            version += 1
            stop.wait(.01)
        return version - 1

    def verify(path):
        with connect(path) as db:
            assert db.execute('PRAGMA integrity_check').fetchone()[0] == 'ok'
            assert not db.execute('PRAGMA foreign_key_check').fetchall()
            records = db.execute('SELECT id,version,data FROM business_records').fetchall()
            revisions = sum(r['version'] for r in records)
            assert db.execute('SELECT COUNT(*) FROM business_history').fetchone()[0] == revisions
            assert db.execute('SELECT COUNT(*) FROM business_receipts').fetchone()[0] == revisions
            for record in records:
                history = db.execute('SELECT version,snapshot FROM business_history WHERE id=? ORDER BY version', (record['id'],)).fetchall()
                assert [h['version'] for h in history] == list(range(1, record['version'] + 1))
                assert json.loads(history[-1]['snapshot'])['data'] == json.loads(record['data'])

    outsider = RequestContext(session_id='soak', principal_id='outsider', role='STORE_MANAGER', store_ids=['S2'])

    def reader():
        count = 0
        observed = {}
        while running():
            rows = store[0].list(store[1])
            for row in rows:
                assert row['version'] >= observed.get(row['id'], 0)
                observed[row['id']] = row['version']
            assert store[0].list(outsider) == []
            count += 1
            stop.wait(.01)
        return count

    def snapshots():
        count = 0
        while running():
            destination = tmp_path / f'soak-recovery-{count}.db'
            backup(store[0].path, destination)
            verify(destination)
            recovered = Service(destination), store[1]
            assert recovered[0].list(outsider) == []
            current = next(r for r in recovered[0].list(store[1]) if r['id'] == 'writer-0')
            result = put(recovered, 'account', 'writer-0', dict(name='Recovery only', owner='admin'),
                         version=current['version'], operation='recovery-write')
            assert result['version'] == current['version'] + 1
            verify(destination)
            count += 1
            stop.wait(.5)
        return count

    with ThreadPoolExecutor(max_workers=6) as pool:
        writers = [pool.submit(guarded, writer, i) for i in range(4)]
        reads = pool.submit(guarded, reader)
        copies = pool.submit(guarded, snapshots)
        counts = [job.result(timeout=seconds + 60) for job in writers]
        read_count, backup_count = reads.result(), copies.result()
    verify(store[0].path)
    assert all(count > 0 for count in counts) and read_count > 0 and backup_count > 0
    for row in store[0].list(store[1]):
        if row['id'].startswith('writer-'):
            worker = int(row['id'].split('-')[1])
            assert row['version'] == counts[worker] + 1
            assert row['data']['name'] == f'Revision {counts[worker]}'
    print(json.dumps({'requested_seconds': seconds, 'elapsed_seconds': round(monotonic()-started, 2),
                      'committed_revisions_by_writer': counts, 'successful_replays': sum(counts),
                      'scoped_read_cycles': read_count, 'verified_restored_backups': backup_count}))
