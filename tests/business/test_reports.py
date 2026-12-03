import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
import pytest
from fastapi import HTTPException
from app.api.schemas import RequestContext
from app.business import reports
from app.business.cases import Experiment, experiment
from app.business.store import migrate, connect, SCHEMA


def context(name='admin', role='ADMIN'):
    return RequestContext(session_id='reports',principal_id=name,role=role)


def inputs():
    return Experiment(csv='user_id,variant,exposed_on,outcome\na,control,2026-10-01,1\nb,treatment,2026-10-01,0\n',
                      as_of='2026-11-05',outcome_days=7,primary_metric='Retention',licence_confirmation='Synthetic fixture')


def test_v1_explicit_migration_preserves_planning(tmp_path):
    path=tmp_path/'planning.db'
    with sqlite3.connect(path) as db:
        db.executescript(SCHEMA)
        db.execute("INSERT INTO business_schema VALUES(1,'before')")
        db.execute("INSERT INTO business_records VALUES('a','account','S1','simulated',1,?, 'before','before')", (json.dumps({'name':'retain'}),))
    with pytest.raises(HTTPException) as exc:
        reports.list_reports(path,context())
    assert exc.value.status_code==503
    migrate(path);migrate(path)
    with connect(path) as db:
        assert db.execute('SELECT MAX(version) FROM business_schema').fetchone()[0]==2
        assert json.loads(db.execute('SELECT data FROM business_records').fetchone()[0])=={'name':'retain'}
    assert reports.list_reports(path,context())['total']==0


def test_owner_scope_idempotence_and_no_raw_csv_persistence(tmp_path):
    path=tmp_path/'planning.db';migrate(path)
    body=inputs();result=experiment(body)
    def save(_):return reports.save(path,context(),'experiment',body,result)
    with ThreadPoolExecutor(max_workers=2) as pool:
        first,second=list(pool.map(save,range(2)))
    assert first==second
    assert reports.read(path,context(),first['report_id'])==first
    assert reports.list_reports(path,context())['total']==1
    assert reports.list_reports(path,context('other'))['total']==0
    with pytest.raises(HTTPException) as hidden:
        reports.read(path,context('other'),first['report_id'])
    assert hidden.value.status_code==404
    with pytest.raises(HTTPException) as denied:
        reports.list_reports(path,context(role='MANAGEMENT'))
    assert denied.value.status_code==403
    with connect(path) as db:
        saved=db.execute('SELECT result,declarations FROM case_reports').fetchone()
        assert body.csv not in ''.join(saved)
        assert json.loads(saved['declarations'])['licence_confirmation']=='Synthetic fixture'
    with pytest.raises(sqlite3.IntegrityError),connect(path,write=True) as db:
        db.execute('DELETE FROM case_reports')


def test_report_pagination_and_changed_inputs(tmp_path):
    path=tmp_path/'planning.db';migrate(path)
    for metric in ['Retention','Conversion','Completion']:
        body=inputs().model_copy(update={'primary_metric':metric})
        reports.save(path,context(),'experiment',body,experiment(body))
    first=reports.list_reports(path,context(),0,2)
    last=reports.list_reports(path,context(),2,2)
    assert first['total']==3 and len(last['reports'])==1
    assert not {r['id'] for r in first['reports']} & {r['id'] for r in last['reports']}
