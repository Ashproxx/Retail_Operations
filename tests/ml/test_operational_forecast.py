from datetime import date, timedelta
import pytest
from app.ml.operational_forecast import forecast


def series(n):
    return [date(2025,1,1)+timedelta(days=i) for i in range(n)], [float(i%7) for i in range(n)]


@pytest.mark.parametrize('horizon',[7,14,30])
def test_temporal_windows_and_future_points(horizon):
    days,values=series(14+5*horizon)
    result=forecast(days,values,horizon);v=result['validation']
    assert v['status']=='horizon_evaluated'
    assert len(result['points'])==horizon
    assert result['points'][0]['date']==str(days[-1]+timedelta(days=1))
    selection_end=max(f['targets'][-1] for r in v['selection'] for f in r['folds'])
    assert selection_end < v['calibration'][0]['targets'][0]
    assert v['calibration'][-1]['targets'][-1] < v['holdout']['targets'][0]
    for f in v['calibration']+[v['holdout']]:
        assert f['training_end'] < f['targets'][0] and len(f['targets'])==horizon
    assert v['intervals']['n']==horizon
    assert {r['model'] for r in v['selection']} >= {'naive','seasonal_naive_7','sba'}


def test_later_labels_cannot_change_selection_or_calibration():
    days,values=series(100)
    before=forecast(days,values,7)
    changed=values[:-7]+[900.]*7
    after=forecast(days,changed,7)
    assert before['model']==after['model']
    assert before['validation']['selection']==after['validation']['selection']
    assert before['validation']['calibration']==after['validation']['calibration']
    assert before['validation']['holdout']['predictions']==after['validation']['holdout']['predictions']
    assert before['series_sha256']!=after['series_sha256']


def test_zero_denominator_short_history_and_gaps():
    days,values=series(100)
    result=forecast(days,[0.]*100,7)
    assert result['validation']['holdout']['metrics']['wape'] is None
    assert all(p['prediction']==0 for p in result['points'])
    short=forecast(days[:14],values[:14],30)
    assert short['validation']['holdout'] is None
    assert all(p['lower'] is None for p in short['points'])
    with pytest.raises(ValueError):
        forecast(days[:20]+days[21:],values[:20]+values[21:],7)
