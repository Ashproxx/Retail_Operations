from datetime import timedelta

from tests.live_demo.test_live_demo import client, demo, NOW


def test_schedule_completion_is_separate_from_worker_and_event_freshness(client, monkeypatch):
    api, headers = client
    # Overnight, a lack of recent sales is expected even if no new slots are due.
    before_open = NOW + timedelta(hours=10)
    monkeypatch.setattr('app.live_demo.routes.now_utc', lambda: before_open)
    data = api.get('/api/demo/summary', headers=headers('ADMIN')).json()
    assert data['generation_state'] == 'caught_up'
    assert data['worker'] == 'worker-stopped'
    assert data['freshness'] == 'stale'
    assert 'No new slot is due until' in data['generation_note']
    # At the next scheduled slot, the exact same data becomes a real backlog.
    monkeypatch.setattr('app.live_demo.routes.now_utc', lambda: NOW + timedelta(hours=14))
    data = api.get('/api/demo/summary', headers=headers('ADMIN')).json()
    assert data['generation_state'] == 'pending_slots'
    assert 'pending' in data['generation_note']
