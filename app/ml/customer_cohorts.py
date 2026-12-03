"""Cutoff-safe repeat-shopper cohorts; missing follow-up never becomes a churn label."""
from datetime import date, timedelta
from pydantic import Field, model_validator
from app.api.schemas import Contract
from app.ml.customer_segments import SegmentInput, segment
from app.ml.registry import fingerprint

FEATURES = ['recency_days', 'frequency_orders', 'net_monetary_minor']


class CohortInput(Contract):
    history: SegmentInput
    inactivity_days: int = Field(default=90, ge=1, le=3650)
    horizon_days: int = Field(default=30, ge=1, le=365)
    observed_through: date
    followup_complete: bool = False

    @model_validator(mode='after')
    def observation(self):
        if self.observed_through < self.history.cutoff:
            raise ValueError('Observation date must cover feature cutoff')
        return self


def cohort(body: CohortInput):
    history = body.history
    features = segment(history)
    # Validate observed order/refund grain without allowing later data into features.
    segment(history.model_copy(update={'cutoff': body.observed_through}))
    target = history.cutoff + timedelta(days=body.horizon_days)
    label_start = target - timedelta(days=body.inactivity_days)
    mature = body.followup_complete and body.observed_through >= target
    later_buyers = {e.customer_id for e in history.events if e.kind == 'sale'
                    and label_start < e.occurred_on <= target and e.known_on <= body.observed_through}
    rows, exclusions = [], []
    for row in features['assignments']:
        reason = ('fewer_than_two_observed_purchases' if row['frequency_orders'] < 2 else
                  'already_inactive_at_cutoff' if row['recency_days'] >= body.inactivity_days else None)
        if reason:
            exclusions.append({'customer_id': row['customer_id'], 'reason': reason})
            continue
        rows.append({'customer_id': row['customer_id'],
                     'features': {k: row[k] for k in FEATURES},
                     'baseline_at_risk': row['recency_days'] + body.horizon_days >= body.inactivity_days,
                     'inactive_at_horizon': int(row['customer_id'] not in later_buyers) if mature else None})
    return {'version': 'shopper-inactivity-cohort-1', 'store_id': history.store_id,
            'source': history.source, 'currency': history.currency, 'history_start': str(history.history_start),
            'feature_cutoff': str(history.cutoff), 'label_date': str(target),
            'label_window_start_exclusive': str(label_start), 'observed_through': str(body.observed_through),
            'inactivity_days': body.inactivity_days, 'horizon_days': body.horizon_days,
            'features_sha256': fingerprint(features), 'rows': rows, 'exclusions': exclusions,
            'label_status': 'declared_complete_followup' if mature else 'insufficient_followup',
            'definitions': ['Eligible shoppers have at least two observed purchases in the feature window and are not already inactive.',
                            'Inactivity means no positive sale in (label_date - inactivity_days, label_date]. A sale exactly on the left boundary is inactive.',
                            'A fully returned purchase is still a purchase occasion; refunds do not reactivate customers.',
                            'Features exclude events ingested after feature cutoff. Labels may use late events known by observed_through, never purchases after label_date.',
                            'Completeness is a caller declaration, not independently verified. Missing follow-up yields null labels.',
                            'Baseline flags customers who would reach inactivity by the horizon without another purchase; it is not a probability.',
                            'These are behavioral proxy labels, not actual customer intent or independently measured churn.']}
