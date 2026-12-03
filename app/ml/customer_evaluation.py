"""Three declared chronological shopper cohorts; final labels never choose a model or threshold."""
import argparse
from pathlib import Path
from sklearn import __version__ as sklearn_version
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler
from app.auxiliary.evaluation import classification_metrics
from app.ml.customer_cohorts import CohortInput, cohort, FEATURES
from app.ml.registry import fingerprint
from app.api.schemas import Contract
from app.ml.customer_segments import write_snapshot

class EvaluationInput(Contract):
    training: CohortInput
    validation: CohortInput
    test: CohortInput


def threshold_metrics(labels, probabilities, threshold):
    predicted = [p >= threshold for p in probabilities]
    tp = sum(y == 1 and p for y, p in zip(labels, predicted))
    fp = sum(y == 0 and p for y, p in zip(labels, predicted))
    fn = sum(y == 1 and not p for y, p in zip(labels, predicted))
    return {'threshold': threshold, 'precision': tp/(tp+fp) if tp+fp else None,
            'recall': tp/(tp+fn) if tp+fn else None, 'f1': 2*tp/(2*tp+fp+fn) if 2*tp+fp+fn else 0,
            'true_positive': tp, 'false_positive': fp, 'false_negative': fn,
            'true_negative': len(labels)-tp-fp-fn}


def evaluate(train: CohortInput, validation: CohortInput, test: CohortInput):
    inputs = [train, validation, test]
    provenance = {'store_id': train.history.store_id, 'currency': train.history.currency,
                  'source': train.history.source, 'inactivity_days': train.inactivity_days,
                  'horizon_days': train.horizon_days,
                  'feature_window_days_inclusive': (train.history.cutoff-train.history.history_start).days+1}
    for body in inputs[1:]:
        if any(getattr(body.history, key) != getattr(train.history, key) for key in ['store_id', 'currency', 'source']):
            raise ValueError('Evaluation cohorts must have the same store, currency and source')
        if (body.inactivity_days, body.horizon_days) != (train.inactivity_days, train.horizon_days):
            raise ValueError('Keep the same label definition across splits')
    for earlier, later in zip(inputs, inputs[1:]):
        if earlier.observed_through >= later.history.cutoff:
            raise ValueError('Earlier labels must be available strictly before the next feature cutoff')
        if (earlier.history.cutoff-earlier.history.history_start).days != (later.history.cutoff-later.history.history_start).days:
            raise ValueError('Feature observation windows must have equal durations')
    splits = [cohort(body) for body in inputs]
    metadata = {name: {'feature_cutoff': part['feature_cutoff'], 'label_date': part['label_date'],
                       'observed_through': part['observed_through'], 'n': len(part['rows']),
                       'exclusions': part['exclusions'], 'cohort_sha256': fingerprint(part)}
                for name, part in zip(['training','validation','test'], splits)}
    if any(not part['rows'] or part['label_status'] != 'declared_complete_followup' for part in splits):
        return {'status': 'insufficient_data', 'provenance': provenance, 'reason': 'Need nonempty eligible cohorts with declared complete follow-up', 'splits': metadata}
    labels = [[r['inactive_at_horizon'] for r in part['rows']] for part in splits]
    if len(set(labels[0])) < 2 or len(set(labels[1])) < 2:
        return {'status': 'insufficient_data', 'provenance': provenance, 'reason': 'Training and validation each require both proxy-label classes', 'splits': metadata}
    values = [[[r['features'][key] for key in FEATURES] for r in part['rows']] for part in splits]
    model = make_pipeline(StandardScaler(), LogisticRegression(C=1.0, solver='lbfgs', max_iter=1000, random_state=42))
    model.fit(values[0], labels[0])
    if max(model.steps[1][1].n_iter_) >= 1000:
        return {'status': 'insufficient_data', 'provenance': provenance, 'reason': 'Logistic optimization did not converge; review inputs before evaluation', 'splits': metadata}
    validation_p = model.predict_proba(values[1])[:,1].tolist()
    choices = [threshold_metrics(labels[1], validation_p, t) for t in [.25,.5,.75]]
    selected = max(choices, key=lambda row: (row['f1'], -abs(row['threshold']-.5), -row['threshold']))['threshold']
    test_p = model.predict_proba(values[2])[:,1].tolist()
    baseline = [float(r['baseline_at_risk']) for r in splits[2]['rows']]
    scale, logistic = model.steps[0][1], model.steps[1][1]
    return {'version': 'shopper-logistic-evaluation-1', 'status': 'evaluated_local_proxy_labels',
            'provenance': provenance, 'splits': metadata, 'features': FEATURES, 'selected_threshold': selected,
            'validation_threshold_tradeoffs': choices,
            'test': {'logistic': classification_metrics(labels[2], test_p),
                     'selected_threshold': threshold_metrics(labels[2], test_p, selected),
                     'inactivity_rule': classification_metrics(labels[2], baseline),
                     'inactivity_rule_threshold': threshold_metrics(labels[2], baseline, .5)},
            'training': {'seed':42, 'sklearn': sklearn_version, 'C':1.0, 'standardization_mean':scale.mean_.tolist(),
                         'standardization_scale':scale.scale_.tolist(), 'standardized_log_odds':dict(zip(FEATURES,logistic.coef_[0].tolist())),
                         'intercept':float(logistic.intercept_[0])},
            'limitations': ['Fixed logistic model; only the decision threshold is selected on validation. Final labels do not tune parameters.',
                            'The inactivity rule returns flags, not calibrated probabilities; its probability metrics describe those uncalibrated 0/1 scores.',
                            'Calibration bins and Brier score describe this test cohort, not calibration on independent customers.',
                            'Returning shoppers can appear in several temporal cohorts; this is not an independent-customer benchmark.',
                            'Coefficients are standardized associations, not causal drivers or retention effectiveness.',
                            'Local evaluation does not approve or activate a production model. No customer messages are sent.']}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--input', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    if args.input.stat().st_size > 10_000_000:
        parser.error('Evaluation input must be at most 10 MB')
    body = EvaluationInput.model_validate_json(args.input.read_text(encoding='utf-8'))
    result = evaluate(body.training, body.validation, body.test)
    write_snapshot(args.output, result)
    print('Local evaluation report saved: '+result['status'])


if __name__ == '__main__':
    main()
