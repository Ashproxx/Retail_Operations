"""Read-only answers from frozen evidence and authorized live observations."""
import math
import re
from fastapi import HTTPException
from app.api.schemas import Role

QUESTIONS = (
    'Which forecasting model is most accurate for this store and by how much?',
    "How does tomorrow's rain forecast change expected sales?",
    'Show sales in the last hour compared with the same hour last week.',
    'Is the weather feed fresh, and when did the last sales event arrive?',
    'Which deliveries are most likely to miss their promised date?',
    "Why is this forecast higher than last week's?",
)


def question_index(message):
    text = message.lower().replace('’', "'")
    if (re.search(r'\b(?:forecast(?:ing|s)?|models?)\b', text)
            and re.search(r'\b(?:wape|accuracy|most accurate|best|benchmark|compar(?:e|ison|ing))\b', text)
            and re.search(r'\b(?:models?|wape|benchmark)\b', text)):
        return 0
    patterns = (r'forecast.*model.*most accurate', r'rain.*forecast.*sales',
                r'last hour.*same hour last week', r'weather.*fresh.*sales event',
                r'deliveries.*miss.*promised', r'why.*forecast.*higher.*last week')
    return next((i for i, pattern in enumerate(patterns) if re.search(pattern, text)), None)


def comparison(api, ctx, message, report):
    from app.conversation.locations import resolve_locations

    decisions = [row for row in report['decisions'] if len(row.get('series', [])) == 2
                 and row['series'][0] == 'store' and type(row.get('horizon')) is int]
    accessible = {row['series'][1] for row in decisions}
    selected = accessible
    if message:
        repository = api.state.runtime.repository
        stores = repository.stores(ctx)
        names = {sid: stores.get(sid, sid) for sid in accessible}
        explicit = resolve_locations(message, names)
        ids = {s.casefold() for s in re.findall(r'\b(?:S\d+|location-\d+)\b', message, re.I)}
        if explicit is None or not ids.issubset({str(s).casefold() for s in accessible}):
            selected = set()
        elif explicit:
            selected = set(explicit)
        elif not re.search(r'\ball (?:stores|locations)\b', message, re.I):
            saved = repository.memory(ctx.model_copy(update={'session_id': 'conversation:' + ctx.session_id}))
            if saved and saved.get('version') == 2:
                state = saved['context']
                prior = state.get('store_subset') or ([state['store_id']] if state.get('store_id') else [])
                if prior:
                    selected = set(prior) if set(prior) <= accessible else set()
    decisions = [row for row in decisions if row['series'][1] in selected]
    available = sorted({row['horizon'] for row in decisions})
    numbers = {'one':1, 'two':2, 'three':3, 'four':4, 'seven':7, 'fourteen':14, 'twenty-eight':28, 'thirty':30}
    durations = re.findall(r'\b(\d{1,4}|twenty-eight|[a-z]+)[ -]+(days?|weeks?)\b', message.casefold())
    durations += re.findall(r'\b(\d{1,4})(days?|weeks?|d)\b', message.casefold())
    horizons = {(int(n) if n.isdigit() else numbers[n]) * (7 if unit.startswith('week') else 1)
                for n, unit in durations if n.isdigit() or n in numbers}
    if re.search(r'\bweekly\b', message, re.I):
        horizons.add(7)
    if (any(not n.isdigit() and n not in numbers for n, _ in durations)
            or re.search(r'\b(?:months?|monthly|years?|quarterly|yearly)\b', message, re.I)):
        horizon = None
    else:
        horizon = next(iter(horizons)) if len(horizons) == 1 else (None if horizons else 28)
    rows = [row for row in decisions if row['horizon'] == horizon]
    origins = sorted({f['origin'] for curve in report['curves'] if curve.get('horizon') == horizon
                      and any(row['series'] == curve.get('series') for row in rows)
                      for f in curve.get('folds', []) if f.get('origin')})
    payload = {'horizon_days': horizon, 'available_horizons': available, 'store_ids': sorted(selected),
               'store_comparisons': rows, 'forecast_origins': origins, 'code_commit': report['code_commit']}
    scope = ', '.join(sorted(selected))
    if not selected:
        summary = 'Choose an authorized store with a recorded benchmark.'
    elif horizon is None:
        summary = f'For {scope}, choose a single forecast horizon in days or weeks.'
    elif not rows:
        choices = ', '.join(f'{n}-day' for n in available)
        summary = f'For {scope}, no {horizon}-day benchmark is available. Recorded horizons include {choices}.'
    elif len(rows) > 1:
        summary = f'For {scope}, select one store to compare the {horizon}-day benchmarks.'
    else:
        summary = f'For {scope}, the recorded {horizon}-day comparison lacks valid paired WAPE scores.'
    return rows, payload, summary


def answer(api, ctx, index, *, message=''):
    # Permission is checked even for an answer that contains only limitations.
    if ctx.role not in {Role.ADMIN, Role.ANALYST, Role.STORE_MANAGER}:
        raise HTTPException(403, 'This role cannot view retail model results.')
    from app.ml_dashboard.routes import evidence, scoped_report
    try:
        report = scoped_report(evidence(api.state.ml_reports, 'forecast.json'), ctx)
    except (OSError, ValueError, KeyError, TypeError):
        raise HTTPException(503, 'Verified research reports are unavailable.') from None
    model = 'No promoted model'
    source = report['source_label']
    interval = 'Not available for this question; no new prediction is issued.'
    warnings = ['Frozen research results do not establish real-world accuracy.']
    payload = {}
    if index == 0:
        rows, payload, summary = comparison(api, ctx, message, report)
        if len(rows) == 1:
            row = rows[0]
            candidate, baseline = row.get('test_wape'), row.get('baseline_test_wape')
            if all(type(v) in (int, float) and math.isfinite(v) and v >= 0 for v in (candidate, baseline)):
                model = f"{row['candidate']} versus {row['baseline']}"
                summary = (f"For {row['series'][1]}, frozen {row['horizon']}-day-horizon test WAPE is "
                           f"{100*candidate:.4f}% for {row['candidate']} and {100*baseline:.4f}% "
                           f"for {row['baseline']} (candidate minus baseline: {100*(candidate-baseline):+.4f} "
                           'percentage points; lower is better). This is a recorded comparison, '
                           'not a universal winner or model promotion.')
                if payload['forecast_origins']:
                    summary += f" Latest forecast origin was {payload['forecast_origins'][-1]}."
    elif index == 1:
        summary = ('A rain-driven sales change cannot be estimated: no validated weather-conditioned '
                   'model or time-appropriate forecast-vintage comparison is available. '
                   'Observed weather is context, not a measured causal sales adjustment.')
    elif index in (2, 3):
        model = 'Observed event aggregation; no predictive model'
        interval = 'Not applicable to observed counts; coverage may be incomplete.'
        service = getattr(api.state, 'realtime', None)
        if service is None:
            source = 'No connected real-time event/weather service'
            summary = ('Live evidence is unavailable in this launcher. Historical imported sales and '
                       'the separate seasonal simulation do not establish last-hour coverage or weather freshness.')
        else:
            status = service.status(ctx)
            source = ', '.join(status['source_labels']) or 'No sales-event observations'
            payload = status
            if index == 2:
                features = status['features']
                show = lambda value: 'unknown' if value is None else str(value)
                summary = (f"Last-hour observed units: {show(features['units_1hour'])}; "
                           f"same hour last week: {show(features['units_same_hour_last_week'])}. "
                           'Both windows are bounded by event time and receipt time; missing events are not zero sales.')
            else:
                weather = status['weather']
                source += '; Open-Meteo weather observations (when available)'
                summary = (f"Weather fetch: {weather['fetch_status']}; reading freshness: "
                           f"{weather['reading_freshness']['status']}. Latest authorized sales event: "
                           f"{status['latest_event'] or 'unknown'}. Sales freshness: {status['sales']['status']}.")
            warnings.append('Live status is a request-time snapshot; simulator events remain synthetic.')
    elif index == 4:
        summary = ('No validated per-delivery risk ranking is available. The measured delivery candidates '
                   'did not beat the prevalence baseline on Brier score. Their research evaluation '
                   'does not justify ranking current orders or inventing promised-date risk scores.')
    else:
        summary = ('There is insufficient paired forecast evidence to explain a week-to-week increase. '
                   'The exploratory feature-importance report describes predictive associations on a '
                   'small development window, not causal explanations of this forecast. Choose a '
                   'series and horizon to inspect its dated prediction and uncertainty table.')
    return {'question': QUESTIONS[index], 'status': 'evidence_limited',
            'summary': f'{summary} Model: {model}. Source: {source}. Interval: {interval}',
            'model': model, 'source_label': source, 'interval': interval,
            'warnings': warnings, 'evidence': payload, 'agents': ['model-review'],
            'actions': [], 'operational_write_performed': False}
