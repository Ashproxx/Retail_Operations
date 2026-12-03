import json
import subprocess
import sys
import pytest
from pydantic import ValidationError
from app.ml.customer_segments import SegmentInput, segment, changes
from app.ml.registry import fingerprint


def event(identity, order, amount=100, kind='sale', day='2026-10-01', known=None, customer='repeat'):
    return dict(event_id=identity, order_id=order, customer_id=customer, amount_minor=amount,
                kind=kind, occurred_on=day, known_on=known or day)


def supplied(events=None):
    return dict(store_id='S1', currency='INR', source='simulated', cutoff='2026-11-01',
                history_start='2026-10-01', high_value_minor=250,
                customers=[dict(customer_id=c, known_on='2026-09-01') for c in ['repeat','no-orders']],
                events=events if events is not None else [event('a','one'),event('b','two',day='2026-10-20'),event('c','three',day='2026-11-01')])


def test_rfm_refunds_and_missing_history_are_explicit():
    data=supplied();data['events'].append(event('refund','one',100,'refund','2026-10-21'))
    result=segment(SegmentInput(**data));cold,buyer=result['assignments']
    assert cold['recency_days'] is None and cold['activity']=='no_purchase_in_window'
    assert buyer['recency_days']==0 and buyer['frequency_orders']==3 and buyer['net_monetary_minor']==200
    assert buyer['frequency_group']=='repeat' and buyer['value_group']=='standard'
    assert sum(result['segment_sizes'].values())==2
    assert result['rules_sha256']==fingerprint(result['rules'])


def test_cutoff_excludes_future_events_late_ingestion_and_roster():
    data=supplied();before=segment(SegmentInput(**data))
    data['events'] += [event('future','four',day='2026-11-02'),event('late','five',known='2026-11-03'),event('late-refund','one',100,'refund','2026-10-30','2026-11-04')]
    data['customers'].append(dict(customer_id='later-identity',known_on='2026-11-02'))
    assert segment(SegmentInput(**data))==before
    data['events'].reverse();data['customers'].reverse()
    assert segment(SegmentInput(**data))==before


def test_window_boundaries_currency_and_full_return():
    data=supplied([event('old','old-order',day='2026-09-30'),event('old-refund','old-order',100,'refund','2026-10-05'),
                   event('new','new-order',day='2026-10-02'),event('new-refund','new-order',100,'refund','2026-11-01')])
    buyer=segment(SegmentInput(**data))['assignments'][1]
    assert buyer['recency_days']==30 and buyer['activity']=='recent'
    assert buyer['frequency_orders']==1 and buyer['net_monetary_minor']==0
    data['recent_days']=29;data['currency']='BRL'
    result=segment(SegmentInput(**data))
    assert result['currency']=='BRL' and result['assignments'][1]['activity']=='inactive'


@pytest.mark.parametrize('events',[
    [event('same','one'),event('same','two')],
    [event('one','same-order'),event('two','same-order')],
    [event('r','missing',kind='refund')],
    [event('a','one'),event('r','one',101,'refund')],
    [event('a','one'),event('r','one',50,'refund',customer='no-orders')],
    [event('a','one',customer='anonymous-not-in-roster')],
    [event('a','one',amount=1.5)],
    [event('a','one',amount=True)],
    [event('a','one',known='2026-09-01')],
])
def test_invalid_identity_grain_money_and_refunds_rejected(events):
    with pytest.raises(ValueError):segment(SegmentInput(**supplied(events)))


def test_roster_and_rules_validation():
    data=supplied();data['customers'].append(data['customers'][0])
    with pytest.raises(ValidationError):SegmentInput(**data)
    for changes in [{'currency':'mixed'},{'history_start':'2026-12-01'},{'high_value_minor':0},{'repeat_orders':1}]:
        with pytest.raises(ValidationError):SegmentInput(**(supplied()|changes))


def test_local_cli_snapshot_and_no_overwrite(tmp_path):
    source=tmp_path/'input.json';output=tmp_path/'snapshot.json'
    source.write_text(json.dumps(supplied()),encoding='utf-8')
    command=[sys.executable,'-m','app.ml.customer_segments','--input',str(source),'--output',str(output)]
    assert subprocess.run(command,capture_output=True).returncode==0
    saved=output.read_bytes();report=json.loads(saved)
    assert report['sha256']==fingerprint(report['payload'])
    assert subprocess.run(command,capture_output=True).returncode!=0
    assert output.read_bytes()==saved
    updated=supplied()|{'cutoff':'2026-12-15'}
    source.write_text(json.dumps(updated),encoding='utf-8')
    next_path=tmp_path/'next.json'
    assert subprocess.run(command[:-1]+[str(next_path),'--previous',str(output)],capture_output=True).returncode==0
    delta=json.loads(next_path.read_bytes())['payload']['changes']
    assert delta['transitions'][0]['after']['activity']=='inactive'
    assert output.read_bytes()==saved
    bad=json.loads(saved);bad['payload']['currency']='USD';output.write_text(json.dumps(bad),encoding='utf-8')
    refused=tmp_path/'refused.json'
    assert subprocess.run(command[:-1]+[str(refused),'--previous',str(output)],capture_output=True).returncode!=0
    assert not refused.exists()


def test_snapshot_change_scope_and_cohort_boundaries():
    before=segment(SegmentInput(**supplied()))
    later=supplied()|{'cutoff':'2026-12-15'}
    later['customers']=[c for c in later['customers'] if c['customer_id']!='no-orders']+[dict(customer_id='new-roster',known_on='2026-12-01')]
    after=segment(SegmentInput(**later));delta=changes(before,after)
    assert delta['entered_customer_ids']==['new-roster']
    assert delta['absent_customer_ids']==['no-orders']
    assert [r['customer_id'] for r in delta['transitions']]==['repeat']
    assert delta['previous_sha256']==fingerprint(before)
    for update in [{'currency':'USD'},{'store_id':'S2'},{'source':'operational'}, {'history_start':'2026-09-01'},{'cutoff':'2026-11-01'},{'rules':{}}]:
        with pytest.raises(ValueError):changes(before,after|update)


def test_group_characteristics_preserve_missingness_refunds_and_outliers():
    data=supplied([event('a','one',100,day='2026-10-20'),
                   event('r','one',100,'refund','2026-10-21'),
                   event('b','two',200,day='2026-11-01',customer='other'),
                   event('big','large',10**20,day='2026-11-01',customer='outlier')])
    data['customers'] += [dict(customer_id=c,known_on='2026-09-01') for c in ['other','outlier']]
    report=segment(SegmentInput(**data))
    standard=report['segment_characteristics']['recent/single_purchase/standard']
    assert standard=={'recency_days':[0,12], 'frequency_orders':[1,1], 'net_monetary_minor':[0,200]}
    assert report['segment_sizes']['recent/single_purchase/standard']==2
    cold=report['segment_characteristics']['no_purchase_in_window/none/none']
    assert cold=={'recency_days':None, 'frequency_orders':[0,0], 'net_monetary_minor':[0,0]}
    assert report['segment_characteristics']['recent/single_purchase/high']['net_monetary_minor']==[10**20,10**20]
    assert 'customer_id' not in json.dumps(report['segment_characteristics'])
    empty=segment(SegmentInput(**(supplied([])|{'customers':[]})))
    assert empty['segment_characteristics']=={} and empty['segment_sizes']=={}
