"""Local candidate-model preview; never activates models or sends retention messages."""
import argparse
from datetime import date, datetime, timezone
import json
from math import exp, isfinite
from pathlib import Path
from app.ml.customer_segments import SegmentInput, segment, write_snapshot
from app.ml.registry import fingerprint
from app.ml.customer_cohorts import FEATURES


def preview(report, history: SegmentInput):
    if report['version'] != 'shopper-logistic-evaluation-1' or report['status'] != 'evaluated_local_proxy_labels' or report['features'] != FEATURES:
        raise ValueError('Require a supported evaluated shopper report')
    scope = report['provenance']
    if any(getattr(history, key) != scope[key] for key in ['store_id', 'currency', 'source']):
        raise ValueError('Prediction scope must match the evaluation')
    if history.cutoff <= date.fromisoformat(report['splits']['test']['observed_through']):
        raise ValueError('Preview cutoff must follow the final evaluation observation date')
    if (history.cutoff-history.history_start).days+1 != scope['feature_window_days_inclusive']:
        raise ValueError('Use the same feature-window duration as training')
    if type(scope['inactivity_days']) is not int or not 1 <= scope['inactivity_days'] <= 3650:
        raise ValueError('Invalid inactivity definition')
    training = report['training']
    means, scales = training['standardization_mean'], training['standardization_scale']
    if len(means) != len(FEATURES) or len(scales) != len(FEATURES) or set(training['standardized_log_odds']) != set(FEATURES):
        raise ValueError('Invalid model feature dimensions')
    weights = [training['standardized_log_odds'][key] for key in FEATURES]
    intercept, threshold = training['intercept'], report['selected_threshold']
    if any(type(v) not in (int, float) or not isfinite(v) for v in [*means, *scales, *weights, intercept, threshold]):
        raise ValueError('Model parameters must be finite numbers')
    if any(v <= 0 for v in scales) or not 0 < threshold < 1:
        raise ValueError('Invalid scale or decision threshold')
    snapshot = segment(history)
    predictions, exclusions = [], []
    mean_shift = dict.fromkeys(FEATURES, 0.0)
    for row in snapshot['assignments']:
        if row['frequency_orders'] < 2 or row['recency_days'] >= scope['inactivity_days']:
            exclusions.append({'customer_id': row['customer_id'], 'reason': 'not_an_active_repeat_shopper'})
            continue
        standardized = {key: (row[key]-mean)/scale for key,mean,scale in zip(FEATURES,means,scales)}
        contributions = {key: standardized[key]*weight for key,weight in zip(FEATURES,weights)}
        logit = intercept + sum(contributions.values())
        if not isfinite(logit) or any(not isfinite(v) for v in contributions.values()):
            raise ValueError('Feature values exceed supported numeric range')
        probability = 1/(1+exp(-logit)) if logit >= 0 else exp(logit)/(1+exp(logit))
        flagged = probability >= threshold
        review = None
        if flagged:
            review = {
                'status': 'suggestions_only_requires_human_review',
                'observed_features': {key: row[key] for key in FEATURES},
                'suggested_actions': [
                    'Verify complete purchase/refund history and the supplied identity before acting on this flag.',
                    'Review any documented unresolved service issue with the responsible staff; no issue is inferred from this score.',
                    'Consider an optional service check-in only after a human verifies contact permission and preferences. Do not send or offer a discount automatically.'
                ],
                'missing_context': ['contact_permission', 'contact_preferences', 'service_issue_history'],
            }
        predictions.append({'customer_id': row['customer_id'], 'inactivity_probability': probability,
                            'flagged_for_review': flagged, 'retention_review': review,
                            'log_odds_contributions': contributions})
        for key in FEATURES:
            mean_shift[key] += (standardized[key]-mean_shift[key])/len(predictions)
    return {'version': 'shopper-preview-1', 'mode': 'unapproved_candidate_preview',
            'generated_at': datetime.now(timezone.utc).isoformat(), 'model_sha256': fingerprint(report),
            'input_sha256': snapshot['observed_sha256'], 'feature_cutoff': str(history.cutoff),
            'retention_suggestion_version': 'shopper-human-review-1',
            'provenance': scope, 'selected_threshold': threshold, 'predictions': predictions, 'exclusions': exclusions,
            'data_shift': {'eligible_rows': len(predictions),
                           'standardized_mean_shift': mean_shift if predictions else None,
                           'interpretation': 'Batch mean minus training mean in saved scaler units. Descriptive input shift only; no significance test, drift threshold or performance degradation claim.'},
            'limitations': ['Local preview of an evaluated candidate, not an approved or active production model.',
                            'Probabilities and coefficients have no independent accuracy or causal guarantee.',
                            'Retention suggestions are unevaluated review prompts, not approved actions or evidence of retention uplift. Null review means no threshold flag, not guaranteed retention.',
                            'Contributions are standardized feature log-odds relative to the training means; the intercept is not shown per row.',
                            'Review purchase-history completeness before any retention decision. No outreach or pricing action is executed.']}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--model', type=Path, required=True)
    parser.add_argument('--input', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    if any(path.stat().st_size > 10_000_000 for path in [args.model, args.input]):
        parser.error('Files must be at most 10 MB')
    saved = json.loads(args.model.read_text(encoding='utf-8'))
    if fingerprint(saved['payload']) != saved['sha256']:
        parser.error('Model report checksum mismatch')
    history = SegmentInput.model_validate_json(args.input.read_text(encoding='utf-8'))
    write_snapshot(args.output, preview(saved['payload'], history))
    print('Local unapproved candidate preview saved. No messages sent.')


if __name__ == '__main__':
    main()
