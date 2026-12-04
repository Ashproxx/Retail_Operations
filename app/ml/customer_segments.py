"""Local, explicit-identity shopper RFM snapshots; never infer anonymous identities."""
import argparse
from datetime import date
import json
from pathlib import Path
from typing import Annotated, Literal
from pydantic import Field, model_validator
from app.api.schemas import Contract
from app.ml.registry import fingerprint

ID = Annotated[str, Field(min_length=1, max_length=128)]


class Shopper(Contract):
    customer_id: ID
    known_on: date


class PurchaseEvent(Contract):
    event_id: ID
    customer_id: ID
    order_id: ID
    occurred_on: date
    known_on: date
    kind: Literal['sale', 'refund']
    amount_minor: Annotated[int, Field(strict=True, gt=0)]

    @model_validator(mode='after')
    def dates(self):
        if self.known_on < self.occurred_on:
            raise ValueError('An event cannot be known before it occurs')
        return self


class SegmentInput(Contract):
    store_id: ID
    currency: Annotated[str, Field(pattern=r'^[A-Z]{3}$')]
    source: Literal['operational', 'simulated', 'copied-unverified']
    cutoff: date
    history_start: date
    recent_days: int = Field(default=30, ge=1, le=3650)
    repeat_orders: int = Field(default=3, ge=2)
    high_value_minor: Annotated[int, Field(strict=True, gt=0)]
    customers: list[Shopper] = Field(max_length=100000)
    events: list[PurchaseEvent] = Field(max_length=100000)

    @model_validator(mode='after')
    def identities(self):
        if self.history_start > self.cutoff:
            raise ValueError('History start must not follow cutoff')
        customers = {c.customer_id: c for c in self.customers}
        if len(customers) != len(self.customers):
            raise ValueError('Duplicate customer ID')
        if len({e.event_id for e in self.events}) != len(self.events):
            raise ValueError('Duplicate event ID; deduplicate before importing')
        for event in self.events:
            customer = customers.get(event.customer_id)
            if customer is None or customer.known_on > event.known_on:
                raise ValueError('Every event requires a supplied identity known by event ingestion')
        return self


def segment(body: SegmentInput):
    eligible = sorted((e for e in body.events if e.known_on <= body.cutoff and e.occurred_on <= body.cutoff),
                      key=lambda e: (e.occurred_on, e.kind != 'sale', e.event_id))
    orders = {}
    for event in eligible:
        if event.kind == 'sale':
            if event.order_id in orders:
                raise ValueError('Supply one aggregated sale per order, not line items')
            orders[event.order_id] = {'sale': event, 'refund_minor': 0}
        else:
            order = orders.get(event.order_id)
            if order is None or order['sale'].customer_id != event.customer_id:
                raise ValueError('Refund requires an earlier same-customer sale in supplied history')
            order['refund_minor'] += event.amount_minor
            if order['refund_minor'] > order['sale'].amount_minor:
                raise ValueError('Refunds exceed the recorded sale')
    purchases = {}
    for order in orders.values():
        if order['sale'].occurred_on >= body.history_start:
            purchases.setdefault(order['sale'].customer_id, []).append(order)
    assignments = []
    for customer in sorted(body.customers, key=lambda c: c.customer_id):
        if customer.known_on > body.cutoff:
            continue
        bought = purchases.get(customer.customer_id, [])
        recency = (body.cutoff - max(o['sale'].occurred_on for o in bought)).days if bought else None
        monetary = sum(o['sale'].amount_minor - o['refund_minor'] for o in bought)
        activity = 'no_purchase_in_window' if not bought else 'recent' if recency <= body.recent_days else 'inactive'
        frequency = 'none' if not bought else 'single_purchase' if len(bought) == 1 else 'repeat' if len(bought) >= body.repeat_orders else 'occasional'
        value = 'none' if not bought else 'high' if monetary >= body.high_value_minor else 'standard'
        assignments.append({'customer_id': customer.customer_id, 'recency_days': recency,
                            'frequency_orders': len(bought), 'net_monetary_minor': monetary,
                            'activity': activity, 'frequency_group': frequency, 'value_group': value})
    rules = {'version': 'shopper-rfm-1', 'recent_days': body.recent_days,
             'repeat_orders': body.repeat_orders, 'high_value_minor': body.high_value_minor}
    sizes, characteristics = {}, {}
    for row in assignments:
        key = '/'.join(row[k] for k in ['activity', 'frequency_group', 'value_group'])
        sizes[key] = sizes.get(key, 0) + 1
        bounds = characteristics.setdefault(key, {})
        for field in ['recency_days', 'frequency_orders', 'net_monetary_minor']:
            value = row[field]
            previous = bounds.get(field)
            if value is None:
                bounds.setdefault(field, None)
            else:
                bounds[field] = [value, value] if previous is None else [min(previous[0], value), max(previous[1], value)]
    observed = {'customers': [c.model_dump(mode='json') for c in sorted(body.customers, key=lambda c:c.customer_id) if c.known_on <= body.cutoff],
                'events': [e.model_dump(mode='json') for e in eligible]}
    return {'kind': 'retail_shopper_segments', 'rules': rules, 'rules_sha256': fingerprint(rules),
            'store_id': body.store_id, 'currency': body.currency, 'source': body.source,
            'history_start': str(body.history_start), 'cutoff': str(body.cutoff),
            'observed_sha256': fingerprint(observed), 'assignments': assignments, 'segment_sizes': sizes,
            'segment_characteristics': characteristics,
            'definitions': ['End-of-day dates use the supplied store business calendar; known_on excludes late ingestion.',
                            'Frequency counts positive sale orders in the inclusive window, including later fully refunded orders.',
                            'Recency uses those sale dates; refunds do not reset it. Monetary nets linked refunds known by cutoff.',
                            'Returns for pre-window purchases are validated but excluded from window monetary value.',
                            'No currency conversion, scaling, clipping or clustering; large values remain visible.',
                            'No purchase in window does not prove a new customer or lifetime inactivity.',
                            'Inputs must contain complete order/refund history and stable supplied IDs; completeness is not independently verified.',
                            'Group characteristics are observed minimum/maximum ranges, not confidence intervals; missing recency remains null.',
                            'Behavior groups are rules, not churn probabilities, personal traits or retention effectiveness.']}


def changes(previous, current):
    for field in ['kind', 'store_id', 'currency', 'source', 'history_start', 'rules', 'rules_sha256']:
        if previous[field] != current[field]:
            raise ValueError('Compare snapshots only within the same scope, window start and rules')
    if date.fromisoformat(previous['cutoff']) >= date.fromisoformat(current['cutoff']):
        raise ValueError('Previous snapshot must have an earlier cutoff')
    before = {row['customer_id']: row for row in previous['assignments']}
    after = {row['customer_id']: row for row in current['assignments']}
    if len(before) != len(previous['assignments']) or len(after) != len(current['assignments']):
        raise ValueError('Duplicate snapshot customer ID')
    def groups(row):
        return {k: row[k] for k in ['activity', 'frequency_group', 'value_group']}
    return {'previous_sha256': fingerprint(previous), 'previous_cutoff': previous['cutoff'],
            'entered_customer_ids': sorted(after.keys() - before.keys()),
            'absent_customer_ids': sorted(before.keys() - after.keys()),
            'transitions': [{'customer_id': key, 'before': groups(before[key]), 'after': groups(after[key])}
                            for key in sorted(before.keys() & after.keys()) if groups(before[key]) != groups(after[key])],
            'interpretation': 'Changes in supplied snapshots, including corrections or roster changes; not measured retention effects. Absence is not churn.'}


def write_snapshot(path: Path, result):
    encoded = json.dumps({'payload': result, 'sha256': fingerprint(result)}, indent=2, allow_nan=False).encode('utf-8')
    if len(encoded) > 10_000_000:
        raise ValueError('Snapshot exceeds 10 MB; reduce the supplied cohort')
    with path.open('xb') as stream:
        stream.write(encoded)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--input', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--previous', type=Path)
    args = parser.parse_args()
    if args.input.stat().st_size > 10_000_000:
        parser.error('Input must be at most 10 MB')
    result = segment(SegmentInput.model_validate_json(args.input.read_text(encoding='utf-8')))
    if args.previous:
        if args.previous.stat().st_size > 10_000_000:
            parser.error('Previous snapshot must be at most 10 MB')
        saved = json.loads(args.previous.read_text(encoding='utf-8'))
        previous = saved['payload']
        if fingerprint(previous) != saved['sha256'] or previous['kind'] != 'retail_shopper_segments':
            parser.error('Previous snapshot is corrupt or unsupported')
        result['changes'] = changes(previous, result)
    write_snapshot(args.output, result)
    print('Local shopper snapshot saved. No records imported into operational databases.')


if __name__ == '__main__':
    main()
