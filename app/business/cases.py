"""Isolated, user-supplied case studies. No operational imports or experiment launches."""
import csv
import hashlib
import io
from datetime import date, datetime, timedelta
from statistics import mean, NormalDist
from math import sqrt, asin, ceil
from pydantic import Field, model_validator
from app.api.schemas import Contract


def rows(text, required, key):
    reader = csv.DictReader(io.StringIO(text.lstrip('\ufeff')))
    if len(reader.fieldnames or []) != len(set(reader.fieldnames or [])):
        raise ValueError('Duplicate CSV headers are ambiguous')
    if not required <= set(reader.fieldnames or []):
        raise ValueError('Missing required CSV columns: ' + ', '.join(sorted(required)))
    result = list(reader)
    if not result or len(result) > 10000:
        raise ValueError('Supply between 1 and 10000 rows per table')
    if any(None in r or any(r[k] is None or not r[k].strip() for k in required) for r in result):
        raise ValueError('Required fields must be present and nonempty; check CSV quoting')
    result = [{k:v.strip() if isinstance(v,str) else v for k,v in r.items()} for r in result]
    keys = [key] if isinstance(key,str) else key
    if len({tuple(r[k] for k in keys) for r in result}) != len(result):
        raise ValueError('Duplicate ' + ', '.join(keys) + '; resolve grain/assignment before analysis')
    return result


class Experiment(Contract):
    csv: str = Field(min_length=1, max_length=1_000_000)
    as_of: date
    outcome_days: int = Field(ge=1, le=365)
    primary_metric: str = Field(min_length=1, max_length=200)
    guardrail_metric: str | None = Field(default=None, min_length=1, max_length=200)
    planned_control_rate: float | None = Field(default=None, gt=0, lt=1)
    planned_treatment_rate: float | None = Field(default=None, gt=0, lt=1)
    planned_power: float = Field(default=.8, ge=.5, le=.99)
    expected_treatment_fraction: float = Field(default=.5, gt=0, lt=1)
    randomized_assignment_verified: bool = False
    fixed_horizon_reached: bool = False
    licence_confirmation: str = Field(min_length=1, max_length=1000)

    @model_validator(mode='after')
    def planning_rates(self):
        if (self.planned_control_rate is None) != (self.planned_treatment_rate is None):
            raise ValueError('Supply both planning rates or neither')
        if self.planned_control_rate is not None and abs(self.planned_control_rate-self.planned_treatment_rate) < .000001:
            raise ValueError('Planning rates must differ by at least 0.000001')
        if self.planned_control_rate is not None and not .001 <= self.expected_treatment_fraction <= .999:
            raise ValueError('Sample planning supports treatment fractions from 0.001 through 0.999')
        return self


def sample_plan(body):
    if body.planned_control_rate is None:
        return None
    effect = abs(2*asin(sqrt(body.planned_treatment_rate))-2*asin(sqrt(body.planned_control_rate)))
    ratio = body.expected_treatment_fraction/(1-body.expected_treatment_fraction)
    alpha = .025 if body.guardrail_metric else .05
    z = NormalDist().inv_cdf(1-alpha/2)+NormalDist().inv_cdf(body.planned_power)
    control = ceil((1+1/ratio)*z*z/(effect*effect))
    treatment = ceil(control*ratio)
    return {'method': 'Approximate two-sided normal planning with Cohen h',
            'assumed_control_rate': body.planned_control_rate, 'assumed_treatment_rate': body.planned_treatment_rate,
            'absolute_effect': body.planned_treatment_rate-body.planned_control_rate,
            'target_power': body.planned_power, 'per_metric_alpha': alpha,
            'control_mature_users': control, 'treatment_mature_users': treatment, 'total_mature_users': control+treatment,
            'limitations': ['Prospective assumptions only; never estimated from the uploaded outcomes.',
                            'Approximation for independent randomized users; not exact small-sample power or a stopping rule.',
                            'Does not plan guardrail power, attrition, clustering, multiple looks or calendar duration.']}


def experiment(body: Experiment):
    required = {'user_id', 'variant', 'exposed_on', 'outcome'}
    if body.guardrail_metric:
        required.add('guardrail_outcome')
    data = rows(body.csv, required, 'user_id')
    counts = {'control': 0, 'treatment': 0}
    eligible = {'control': [], 'treatment': []}
    guardrails = {'control': [], 'treatment': []}
    for row in data:
        if row['variant'] not in counts or row['outcome'] not in ['0', '1']:
            raise ValueError('variant must be control/treatment and outcome must be 0/1')
        if body.guardrail_metric and row['guardrail_outcome'] not in ['0', '1']:
            raise ValueError('guardrail_outcome must be 0/1; one means an adverse event')
        exposed = date.fromisoformat(row['exposed_on'])
        if exposed > body.as_of:
            raise ValueError('Exposure cannot be after the analysis cutoff')
        counts[row['variant']] += 1
        if exposed + timedelta(days=body.outcome_days) <= body.as_of:
            eligible[row['variant']].append(int(row['outcome']))
            if body.guardrail_metric:
                guardrails[row['variant']].append(int(row['guardrail_outcome']))
    if min(counts.values()) == 0:
        raise ValueError('Both assigned variants are required')
    from scipy.stats import chisquare
    n = sum(counts.values())
    srm = float(chisquare([counts['control'], counts['treatment']],
                         [n*(1-body.expected_treatment_fraction), n*body.expected_treatment_fraction]).pvalue)
    control, treatment = eligible['control'], eligible['treatment']
    result = {'case_study': 'Mobile game A/B', 'source': 'user-supplied case study; not retail data',
              'sha256': hashlib.sha256(body.csv.encode()).hexdigest(), 'primary_metric': body.primary_metric,
              'analysis_date': str(body.as_of), 'outcome_days': body.outcome_days, 'assigned': counts,
              'eligible': {k: len(v) for k, v in eligible.items()}, 'immature_excluded': n-len(control)-len(treatment),
              'sample_ratio_mismatch_p': srm, 'sample_ratio_warning': srm < .01,
              'randomization_verified_by_user': body.randomized_assignment_verified,
              'status': 'insufficient mature users', 'absolute_lift': None, 'relative_lift': None,
              'confidence_interval': None, 'winner': None, 'guardrail': None,
              'prospective_sample_plan': sample_plan(body),
              'multiplicity': 'Bonferroni two-metric family; 97.5% intervals' if body.guardrail_metric else 'One primary metric; 95% interval',
              'limitations': ['At most one predeclared binary adverse-event guardrail; one means harm. No sequential winner claims.',
                             'Outcome windows and randomization are user declarations, not independently verified.',
                             'Repeated snapshots are descriptive; do not stop an experiment by peeking at this interval.',
                             'Guardrail-specific power and additional metrics require a separate declared analysis.',
                             'Guardrail intervals describe uncertainty; absence of detected harm does not establish safety.']}
    if min(len(control), len(treatment)) < 2:
        return result
    p0, p1 = mean(control), mean(treatment)
    # Newcombe difference interval uses Wilson bounds, including all-zero/all-one samples.
    def wilson(p, count):
        z = 2.241402727604947 if body.guardrail_metric else 1.959963984540054
        center = (p+z*z/(2*count))/(1+z*z/count)
        radius = z*sqrt(p*(1-p)/count+z*z/(4*count*count))/(1+z*z/count)
        return center-radius, center+radius
    def difference(a, b):
        p0, p1 = mean(a), mean(b)
        lo0, hi0 = wilson(p0, len(a)); lo1, hi1 = wilson(p1, len(b))
        delta = p1-p0
        return [delta-sqrt((p1-lo1)**2+(hi0-p0)**2), delta+sqrt((hi1-p1)**2+(p0-lo0)**2)]
    delta = p1-p0
    interval = difference(control, treatment)
    level = .975 if body.guardrail_metric else .95
    if body.guardrail_metric:
        a, b = guardrails['control'], guardrails['treatment']
        bounds = difference(a, b)
        result['guardrail'] = {'metric': body.guardrail_metric, 'one_means': 'adverse event',
            'control_rate': mean(a), 'treatment_rate': mean(b), 'absolute_increase': mean(b)-mean(a),
            'confidence_interval': {'level': level, 'bounds': bounds},
            'interpretation': 'higher adverse-event rate' if bounds[0] > 0 else 'harm not ruled out' if bounds[1] > 0 else 'lower adverse-event rate'}
    result.update(control_rate=p0, treatment_rate=p1, absolute_lift=delta,
                  relative_lift=delta/p0 if p0 else None,
                  confidence_interval={'level': level, 'method': 'Newcombe-Wilson independent user proportions', 'bounds': interval},
                  status='association only' if not body.randomized_assignment_verified else
                         'inconclusive: allocation mismatch' if srm < .01 else
                         'descriptive interim' if not body.fixed_horizon_reached else 'fixed-horizon estimate; review guardrails')
    return result


class Olist(Contract):
    orders_csv: str = Field(min_length=1, max_length=1_000_000)
    items_csv: str = Field(min_length=1, max_length=1_000_000)
    customers_csv: str = Field(min_length=1, max_length=1_000_000)
    reviews_csv: str = Field(min_length=1, max_length=1_000_000)
    licence_confirmation: str = Field(min_length=1, max_length=1000)


def olist(body: Olist):
    orders = rows(body.orders_csv, {'order_id', 'customer_id', 'order_status', 'order_purchase_timestamp', 'order_estimated_delivery_date'}, 'order_id')
    customers = rows(body.customers_csv, {'customer_id', 'customer_state'}, 'customer_id')
    items = rows(body.items_csv, {'order_id', 'order_item_id', 'price', 'freight_value'}, ['order_id', 'order_item_id'])
    reviews = rows(body.reviews_csv, {'review_id', 'order_id', 'review_score'}, 'review_id')
    order_map = {r['order_id']: r for r in orders}; customer_map = {r['customer_id']: r for r in customers}
    if any(r['customer_id'] not in customer_map for r in orders) or any(r['order_id'] not in order_map for r in items+reviews):
        raise ValueError('Unmatched foreign keys; supply complete related tables')
    from decimal import Decimal, InvalidOperation
    amounts = {}
    for item in items:
        try:
            values = [Decimal(item[k]) for k in ['price', 'freight_value']]
            if any(not v.is_finite() or v < 0 or v != v.quantize(Decimal('.01')) for v in values):
                raise ValueError('Amounts must be nonnegative finite BRL with at most two decimals')
        except (InvalidOperation, TypeError):
            raise ValueError('Invalid item money') from None
        amounts[item['order_id']] = amounts.get(item['order_id'], 0) + int(sum(values)*100)
    ratings = {}
    for review in reviews:
        score = int(review['review_score'])
        if not 1 <= score <= 5:
            raise ValueError('Review score must be 1 through 5')
        ratings.setdefault(review['order_id'], []).append(score)
    eligible = []
    excluded = {'cancelled_or_unavailable': 0, 'undelivered': 0, 'missing_review': 0, 'missing_items': 0}
    for order in orders:
        if order['order_status'] in ['canceled', 'unavailable']:
            excluded['cancelled_or_unavailable'] += 1
            continue
        if order['order_status'] != 'delivered' or not order.get('order_delivered_customer_date'):
            excluded['undelivered'] += 1
            continue
        bought = datetime.fromisoformat(order['order_purchase_timestamp'])
        delivered = datetime.fromisoformat(order['order_delivered_customer_date'])
        promised = datetime.fromisoformat(order['order_estimated_delivery_date'])
        if any(d.tzinfo is not None for d in [bought, delivered, promised]) or delivered < bought:
            raise ValueError('Use consistent source-local Olist timestamps; delivery must follow purchase')
        score = mean(ratings[order['order_id']]) if order['order_id'] in ratings else None
        excluded['missing_review'] += score is None
        excluded['missing_items'] += order['order_id'] not in amounts
        eligible.append({'order_id': order['order_id'], 'state': customer_map[order['customer_id']]['customer_state'],
                         'delivery_days': (delivered-bought).total_seconds()/86400,
                         'late': delivered.date() > promised.date(), 'mean_review': score,
                         'item_and_freight_centavos': amounts.get(order['order_id'])})
    reviewed = [r for r in eligible if r['mean_review'] is not None]
    groups = {}
    for late in [False, True]:
        group = [r['mean_review'] for r in reviewed if r['late'] == late]
        groups['late' if late else 'on_time'] = {'orders': len(group), 'mean_rating': mean(group) if group else None}
    from app.business.review_themes import analyze
    return {'case_study': 'Olist delivery and reviews', 'source': 'Brazilian case study; not Indian operational data',
            'currency': 'BRL', 'money_unit': 'centavos', 'timestamp_policy': 'Source-local naive timestamps; lateness by promised calendar date',
            'hashes': {key: hashlib.sha256(getattr(body,key).encode()).hexdigest() for key in ['orders_csv','items_csv','customers_csv','reviews_csv']},
            'orders': len(orders), 'eligible_delivered_orders': len(eligible), 'exclusions': excluded,
            'total_item_and_freight_centavos': sum(amounts.values()),
            'late_rate': mean(r['late'] for r in eligible) if eligible else None, 'rating_groups': groups,
            'details': eligible, 'review_themes': analyze(reviews,eligible),
            'limitations': ['Observational association, not a causal effect of lateness.',
                'Items aggregate to order before joining. Multiple distinct reviews are averaged within each order.',
                'Missing reviews are excluded only from rating comparisons; missing items remain unknown.',
                'Licensing is user-attested; no dataset downloaded and no prediction accuracy claimed.']}
