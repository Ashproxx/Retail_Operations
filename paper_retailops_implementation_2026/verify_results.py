"""Verify archived prediction arithmetic without refitting or opening new labels."""
import hashlib
import json
import math
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = Path(__file__).resolve().parent / 'evidence'
paths = ['validation-output/ml/forecast-benchmark-final/test.json',
         'docs/ml/FORECAST_RESULTS.json', 'docs/ml/DATA_AUDIT.json',
         'app/ml/operational_forecast.py', 'scripts/benchmark_forecasting.py']
raw = json.loads((ROOT / paths[0]).read_text(encoding='utf-8'))
summary = json.loads((ROOT / paths[1]).read_text(encoding='utf-8'))
checked = 0
for row in raw['results']:
    if 'error' in row:
        continue
    actual, predicted = row['actual'], row['predicted']
    assert actual and len(actual) == len(predicted)
    errors = [p-a for a, p in zip(actual, predicted)]
    values = {'mae': sum(map(abs, errors))/len(errors),
              'rmse': math.sqrt(sum(e*e for e in errors)/len(errors)),
              'bias': sum(errors)/len(errors),
              'wape': sum(map(abs, errors))/sum(actual) if sum(actual) else None}
    for key, value in values.items():
        recorded = row['metrics'][key]
        assert (value is None and recorded is None) or math.isclose(value, recorded, rel_tol=1e-9, abs_tol=1e-9), (row['series'], key)
    checked += 1
for row in summary['leaderboard']:
    if row['level'] != 'chain':
        continue
    match = [r for r in raw['results'] if r['series']==['chain','chain'] and r['model']==row['model'] and r['horizon']==row['horizon'] and 'error' not in r]
    assert len(match) == 1
    for key in ('mae','rmse','wape'):
        assert math.isclose(row[key], match[0]['metrics'][key], rel_tol=1e-9)
report = {'verification': 'Saved prediction arithmetic only; no refitting or new holdout evaluation',
          'successful_records_checked': checked,
          'error_records': sum('error' in r for r in raw['results']),
          'archived_code_commit': raw['code_commit'],
          'archived_implementation_hash': raw['implementation_hash'],
          'sha256': {p: hashlib.sha256((ROOT/p).read_bytes()).hexdigest() for p in paths},
          'chain_decisions': [r for r in summary['decisions'] if r['series']==['chain','chain']]}
OUT.mkdir(exist_ok=True)
(OUT/'verified-results.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
print(f'Verified {checked} successful records and all chain leaderboard metrics.')
