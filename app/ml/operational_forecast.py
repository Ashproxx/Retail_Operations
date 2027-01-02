"""Local horizon-matched baseline selection, calibration and later evaluation."""
from datetime import datetime, timedelta, timezone
from math import ceil
from app.conversation.forecast import backtest
from app.ml.models import Baseline
from app.ml.intermittent import Intermittent
from app.ml.features import validate_series
from app.ml.evaluation import metrics
from app.ml.intervals import intervals, interval_metrics
from app.ml.registry import fingerprint


VERSION = 'operational-baseline-3'
FAMILIES = ('naive', 'seasonal_naive_7', 'moving_average_7', 'sba')


def model_factory(name):
    if name not in FAMILIES:
        raise ValueError('Unsupported forecast family')
    return Intermittent('sba') if name == 'sba' else Baseline(name)


def forecast(days, values, horizon, *, model_name=None):
    validate_series(days, values, contiguous=True)
    if any(int(v) != v for v in values):
        raise ValueError('Transaction-unit forecasts require observed nonnegative integer counts')
    if not 1 <= horizon <= 90 or len(days) < 14:
        raise ValueError('Need 14 contiguous days and a horizon from 1 to 90 days')
    targets = [days[-1] + timedelta(days=i) for i in range(1, horizon+1)]
    if model_name is not None and model_name not in FAMILIES:
        raise ValueError('Unsupported approved forecast family')
    provenance = {'version': VERSION, 'cutoff': str(days[-1]), 'horizon': horizon,
                  'selection_policy': 'approved_fixed_family' if model_name else 'chronological_selection',
                  'generated_at': datetime.now(timezone.utc).isoformat(),
                  'series_sha256': fingerprint({'days': list(map(str, days)), 'values': values})}
    # Keep short histories usable without pretending they support horizon validation.
    if len(days) < 14 + 5*horizon:
        selected = next(row for row in backtest(days, values) if row['model'] in FAMILIES)
        chosen = model_name or selected['model']
        predictions = model_factory(chosen).fit(days, values).predict(targets)
        return provenance | {'model': chosen, 'points': [dict(date=str(d), prediction=p, lower=None, upper=None) for d,p in zip(targets,predictions)],
            'validation': {'status':'insufficient_horizon_history', 'required_days':14+5*horizon,
                           'one_step_selection':selected, 'holdout':None, 'intervals':None,
                           'nominal_coverage':.9,'calibration_count':0,
                           'interval_reason':'Need separate selection, calibration and evaluation windows.'},
            'limitations':['Short-history fallback; one-step selection scores are not horizon accuracy.',
                           'Intervals are unavailable until separate calibration and evaluation periods exist.']}
    # Keep windows disjoint and reserve the final horizon for evaluation only.
    calibration_windows = min(max(2, ceil(9/horizon)), (len(days)-14)//horizon-3)
    start = len(days)-(3+calibration_windows)*horizon
    factories = {name: (lambda name=name: model_factory(name)) for name in FAMILIES}
    def fold(factory, offset):
        model = factory().fit(days[:offset], values[:offset])
        forecast_values = model.predict(days[offset:offset+horizon])
        return {'training_end': str(days[offset-1]), 'targets': list(map(str,days[offset:offset+horizon])),
                'predictions': forecast_values, 'actual': values[offset:offset+horizon]}
    selection = []
    for name, factory in factories.items():
        folds = [fold(factory, start+i*horizon) for i in range(2)]
        score = metrics([a for f in folds for a in f['actual']], [p for f in folds for p in f['predictions']], values[:start])
        selection.append({'model': name, 'metrics': score, 'folds': folds})
    selection.sort(key=lambda r:(r['metrics']['mae'],r['model']))
    chosen = model_name or selection[0]['model']; selected_factory = factories[chosen]
    calibration = [fold(selected_factory,start+i*horizon) for i in range(2,2+calibration_windows)]
    residuals = [a-p for f in calibration for a,p in zip(f['actual'], f['predictions'])]
    heldout = fold(selected_factory, len(days)-horizon)
    coverage = .9
    interval_reason = None
    if len(residuals)>=9:
        heldout_bands = intervals(heldout['predictions'], residuals, coverage)
        interval_score = interval_metrics(heldout['actual'], heldout_bands)
        # A single held-out observation per lead is a diagnostic, not a coverage estimate.
        interval_score['steps'] = [
            {'lead': lead, 'covered': band['lower'] <= actual <= band['upper'],
             'width': band['upper'] - band['lower']}
            for lead, (actual, band) in enumerate(zip(heldout['actual'], heldout_bands, strict=True), 1)
        ]
    else:
        interval_reason=f'90% interval unavailable. Only {len(residuals)} of 9 required calibration errors.'
        interval_score = None
    predictions = selected_factory().fit(days,values).predict(targets)
    bands = intervals(predictions,residuals,coverage) if interval_score is not None else [dict(prediction=p,lower=None,upper=None) for p in predictions]
    return provenance | {'model':chosen, 'points':[dict(date=str(d),**band) for d,band in zip(targets,bands)],
        'validation':{'status':'horizon_evaluated', 'selection':selection, 'calibration':calibration,
                      'holdout':heldout | {'metrics':metrics(heldout['actual'],heldout['predictions'],values[:-horizon])},
                      'calibration_count':len(residuals), 'interval_reason':interval_reason,
                      'intervals':interval_score, 'nominal_coverage':coverage},
        'limitations':['Predicts recorded sales, not unconstrained demand; no purchases are executed.',
                       f'Two selection windows precede {calibration_windows} calibration windows and one evaluation window. Models refit only on earlier observations.',
                       'Intervals pool calibration errors across forecast leads. Temporal dependence and drift mean coverage is not guaranteed.',
                       'This local evaluation is not an independent external benchmark. No final research test labels are used.',
                       'Promotion/calendar effects beyond weekly baselines are not fitted causal effects.'] + ([interval_reason] if interval_reason else [])}
