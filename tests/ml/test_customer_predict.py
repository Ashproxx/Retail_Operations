from copy import deepcopy
import json
import subprocess
import sys
import pytest
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler
from app.ml.customer_cohorts import cohort, FEATURES
from app.ml.customer_evaluation import evaluate
from app.ml.customer_predict import preview
from app.ml.customer_segments import segment, write_snapshot
from tests.ml.test_customer_evaluation import example


@pytest.fixture
def candidate():
    return evaluate(*map(example,['2026-06-01','2026-08-01','2026-10-01']))


def test_data_only_preview_matches_trained_pipeline(candidate):
    training=cohort(example('2026-06-01'))['rows']
    model=make_pipeline(StandardScaler(),LogisticRegression(C=1,solver='lbfgs',max_iter=1000,random_state=42))
    model.fit([[r['features'][k] for k in FEATURES] for r in training],[r['inactive_at_horizon'] for r in training])
    history=example('2026-12-01').history
    result=preview(candidate,history)
    rows=segment(history)['assignments']
    expected=model.predict_proba([[r[k] for k in FEATURES] for r in rows])[:,1]
    assert [r['inactivity_probability'] for r in result['predictions']]==pytest.approx(expected)
    assert result['mode']=='unapproved_candidate_preview' and result['generated_at']
    assert result['provenance']['source']=='simulated'
    assert result['data_shift']['eligible_rows']==12
    assert all(abs(v)<1e-10 for v in result['data_shift']['standardized_mean_shift'].values())
    assert all(r['flagged_for_review']==(r['inactivity_probability']>=candidate['selected_threshold']) for r in result['predictions'])
    # Future label outcomes are never required or used for inference.
    history.events=[e for e in history.events if e.occurred_on<=history.cutoff]
    assert preview(candidate,history)['predictions']==result['predictions']
    for event in history.events:event.amount_minor+=100
    changed=preview(candidate,history)
    assert changed['data_shift']['standardized_mean_shift']['net_monetary_minor']>0
    history.events=[]
    empty=preview(candidate,history)
    assert not empty['predictions'] and empty['data_shift']['standardized_mean_shift'] is None


def test_preview_rejects_scope_overlap_and_bad_artifacts(candidate):
    history=example('2026-12-01').history
    with pytest.raises(ValueError):preview(candidate,example('2026-10-01').history)
    history.store_id='OTHER'
    with pytest.raises(ValueError):preview(candidate,history)
    history.store_id='S1'
    for field,value in [('standardization_scale',[0,1,1]),('standardization_mean',[0]),('intercept',float('nan')),('standardized_log_odds',{})]:
        bad=deepcopy(candidate);bad['training'][field]=value
        with pytest.raises(ValueError):preview(bad,history)
    bad=deepcopy(candidate);bad['status']='insufficient_data'
    with pytest.raises(ValueError):preview(bad,history)


def test_preview_cli_checksum_and_exclusive_output(candidate,tmp_path):
    model=tmp_path/'model.json';inputs=tmp_path/'input.json';output=tmp_path/'preview.json'
    write_snapshot(model,candidate)
    inputs.write_text(example('2026-12-01').history.model_dump_json(),encoding='utf-8')
    command=[sys.executable,'-m','app.ml.customer_predict','--model',str(model),'--input',str(inputs),'--output',str(output)]
    assert subprocess.run(command,capture_output=True).returncode==0
    saved=output.read_bytes()
    assert subprocess.run(command,capture_output=True).returncode!=0 and output.read_bytes()==saved
    corrupt=json.loads(model.read_bytes());corrupt['payload']['selected_threshold']=.9
    model.write_text(json.dumps(corrupt),encoding='utf-8')
    refused=tmp_path/'refused.json'
    assert subprocess.run(command[:-1]+[str(refused)],capture_output=True).returncode!=0
    assert not refused.exists()


def test_retention_suggestions_are_cutoff_scoped_and_never_approvals(candidate):
    history=example('2026-12-01').history
    forced=deepcopy(candidate)
    forced['training']['standardized_log_odds']=dict.fromkeys(FEATURES,0.0)
    forced['training']['intercept']=10.0
    report=preview(forced,history)
    source={r['customer_id']:r for r in segment(history)['assignments']}
    assert report['retention_suggestion_version']=='shopper-human-review-1'
    for row in report['predictions']:
        review=row['retention_review']
        assert row['flagged_for_review']
        assert review['status']=='suggestions_only_requires_human_review'
        assert review['observed_features']=={k:source[row['customer_id']][k] for k in FEATURES}
        assert review['missing_context']==['contact_permission','contact_preferences','service_issue_history']
        assert len(review['suggested_actions'])==3
        assert 'Do not send or offer a discount automatically.' in review['suggested_actions'][-1]
    history.events=[e for e in history.events if e.occurred_on<=history.cutoff]
    assert preview(forced,history)['predictions']==report['predictions']
    forced['training']['intercept']=-10.0
    unflagged=preview(forced,history)
    assert all(not r['flagged_for_review'] and r['retention_review'] is None for r in unflagged['predictions'])
    history.events=[]
    assert preview(forced,history)['predictions']==[]
