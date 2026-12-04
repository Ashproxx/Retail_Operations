from datetime import timedelta
import json
import subprocess
import sys

import pytest

from app.live_demo.config import TZ
from app.live_demo.quality import quality_report
from app.live_demo.store import connect, set_state
from app.live_demo.worker import run_once
from tests.live_demo.test_live_demo import demo, NOW, event_rows


def test_quality_tracks_incomplete_days_without_zero_imputation(demo):
    run_once(demo, now=NOW, max_slots=10)
    before = event_rows(demo)
    result = quality_report(demo, NOW, days=3)
    assert result['readiness'] == 'incomplete'
    assert result['expected_slots'] == 30 and result['committed_slots'] == 10
    assert result['slot_coverage_fraction'] == 1/3
    assert result['daily'][0]['status'] == 'complete'
    assert all(row['recorded_sale_units'] is None for row in result['daily'][1:])
    assert len(result['daily'][1]['missing_slots']) == 10
    assert event_rows(demo) == before
    run_once(demo, now=NOW)
    complete = quality_report(demo, NOW, days=3)
    assert complete['readiness'] == 'complete_simulation_window'
    assert complete['slot_coverage_fraction'] == 1
    assert all(row['recorded_sale_units'] is not None for row in complete['daily'])
    assert complete == quality_report(demo, NOW.astimezone(TZ), days=3)
    assert complete['pairs_with_opening_stock'] == 1
    assert complete['generated_catalog_pairs'] == 1
    assert complete['categories_using_neutral_monthly_factors'] == ['Unknown']


def test_copied_and_future_known_checkpoints_do_not_claim_observed_coverage(demo):
    run_once(demo, now=NOW)
    earlier = quality_report(demo, NOW-timedelta(minutes=1), days=3)
    assert earlier['committed_slots'] == 0
    assert all(row['recorded_sale_units'] is None for row in earlier['daily'])
    with connect(demo, write=True) as db:
        set_state(db, 'imported_range', ['2026-01-01','2026-01-03'])
    report = quality_report(demo, NOW, days=4)
    assert report['readiness'] == 'no_generated_window'
    assert report['slot_coverage_fraction'] is None
    assert report['daily'][0]['status'] == 'outside_simulation_window'
    assert all(row['status'] == 'copied_unverified' for row in report['daily'][1:])
    assert all(row['recorded_sale_lines'] is None for row in report['daily'])


@pytest.mark.parametrize('days', [0,366,True,1.5])
def test_quality_refuses_unbounded_or_noninteger_windows(demo,days):
    with pytest.raises(ValueError): quality_report(demo,NOW,days)


def test_quality_cli_reads_without_modifying_events(demo):
    before = event_rows(demo)
    result = subprocess.run([sys.executable,'-m','app.live_demo','quality','--database',str(demo)],capture_output=True,text=True,check=True)
    report = json.loads(result.stdout)
    assert report['version'] == 'simulation-quality-1'
    assert len(report['daily']) == 30
    assert event_rows(demo) == before
    with pytest.raises(ValueError): quality_report(demo,NOW.replace(tzinfo=None))
