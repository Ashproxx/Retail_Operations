from datetime import date, timedelta
import json
import subprocess
import sys
import pytest
from app.ml.customer_cohorts import CohortInput
from app.ml.customer_evaluation import evaluate
from app.ml.registry import fingerprint


def example(cutoff):
    cutoff=date.fromisoformat(cutoff);customers=[];events=[]
    for i in range(12):
        customer=f'synthetic-{i}'
        customers.append(dict(customer_id=customer,known_on=str(cutoff-timedelta(days=60))))
        for j, offset in enumerate([-20,-i,10] if i%2 else [-20,-i]):
            day=str(cutoff+timedelta(days=offset))
            events.append(dict(event_id=f'{i}-{j}',order_id=f'{i}-{j}',customer_id=customer,amount_minor=100*(i+1),kind='sale',occurred_on=day,known_on=day))
    return CohortInput(history=dict(store_id='S1',currency='INR',source='simulated',cutoff=cutoff,
                        history_start=cutoff-timedelta(days=60),high_value_minor=1000,customers=customers,events=events),
                       inactivity_days=30,horizon_days=30,observed_through=cutoff+timedelta(days=30),followup_complete=True)


def test_temporal_evaluation_thresholds_and_no_test_tuning():
    train,validation,test=map(example,['2026-06-01','2026-08-01','2026-10-01'])
    result=evaluate(train,validation,test)
    assert result['status']=='evaluated_local_proxy_labels'
    assert result['provenance']=={'store_id':'S1','currency':'INR','source':'simulated','inactivity_days':30,'horizon_days':30,'feature_window_days_inclusive':61}
    assert result['test']['logistic']['n']==12
    assert result['selected_threshold'] in [.25,.5,.75]
    assert result['test']['logistic']['pr_auc_average_precision'] is not None
    assert sum(b['count'] for b in result['test']['logistic']['calibration_bins'])==12
    # Change only post-cutoff outcomes, leaving training and threshold selection untouched.
    test.history.events=[e for e in test.history.events if e.occurred_on<=test.history.cutoff]
    changed=evaluate(train,validation,test)
    assert changed['training']==result['training']
    assert changed['selected_threshold']==result['selected_threshold']
    assert changed['validation_threshold_tradeoffs']==result['validation_threshold_tradeoffs']
    assert changed['test']['logistic']['pr_auc_average_precision'] is None


def test_overlap_scope_and_insufficient_labels():
    train,validation,test=map(example,['2026-06-01','2026-08-01','2026-10-01'])
    with pytest.raises(ValueError):evaluate(train,train,test)
    test.history.currency='USD'
    with pytest.raises(ValueError):evaluate(train,validation,test)
    test.history.currency='INR';test.followup_complete=False
    assert evaluate(train,validation,test)['status']=='insufficient_data'
    test.followup_complete=True
    train.history.events=[e for e in train.history.events if e.occurred_on<=train.history.cutoff]
    assert evaluate(train,validation,test)['reason']=='Training and validation each require both proxy-label classes'


def test_nonconverged_model_does_not_report_test_metrics(monkeypatch):
    from types import SimpleNamespace
    from app.ml import customer_evaluation
    unfinished=SimpleNamespace(fit=lambda *args:None,steps=[None,('logistic',SimpleNamespace(n_iter_=[1000]))])
    monkeypatch.setattr(customer_evaluation,'make_pipeline',lambda *args:unfinished)
    result=evaluate(*map(example,['2026-06-01','2026-08-01','2026-10-01']))
    assert result['status']=='insufficient_data' and 'test' not in result


def test_evaluation_cli_writes_bounded_data_only_report(tmp_path):
    source=tmp_path/'cohorts.json';target=tmp_path/'evaluation.json'
    source.write_text(json.dumps(dict(zip(['training','validation','test'],
        [example(day).model_dump(mode='json') for day in ['2026-06-01','2026-08-01','2026-10-01']]))),encoding='utf-8')
    command=[sys.executable,'-m','app.ml.customer_evaluation','--input',str(source),'--output',str(target)]
    assert subprocess.run(command,capture_output=True).returncode==0
    saved=target.read_bytes();report=json.loads(saved)
    assert report['payload']['status']=='evaluated_local_proxy_labels'
    assert report['sha256']==fingerprint(report['payload'])
    assert subprocess.run(command,capture_output=True).returncode!=0
    assert target.read_bytes()==saved
