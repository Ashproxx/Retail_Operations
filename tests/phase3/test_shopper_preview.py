import hashlib
from fastapi.testclient import TestClient
from app.integration.config import RuntimeSettings
from app.integration.runtime import Runtime
from app.main import create_app
from app.ml.registry import fingerprint
from app.security.policy import Grant
from tests.ml.test_customer_segments import supplied


def test_shopper_preview_auth_scope_validation_and_no_store(tmp_path):
    roles=['ADMIN','MANAGEMENT','STORE_MANAGER','EMPLOYEE','ANALYST','HR_ADMIN']
    tokens={role:role+'-token-'*8 for role in roles}
    grants=[Grant(token_sha256=hashlib.sha256(token.encode()).hexdigest(),principal_id=role,role=role,store_ids=['S1']) for role,token in tokens.items()]
    app=create_app(RuntimeSettings(_env_file=None,database_url='sqlite:///'+str(tmp_path/'data.db'),state_dir=tmp_path/'state'),
                   runtime_factory=lambda db,cfg:Runtime(db,cfg,grants=grants))
    with TestClient(app) as client:
        path='/api/retail/shopper-segments'
        headers=lambda role:{'Authorization':'Bearer '+tokens[role]}
        assert client.post(path,json=supplied()).status_code==401
        for role in ['EMPLOYEE','ANALYST','HR_ADMIN']:
            assert client.post(path,headers=headers(role),json=supplied()).status_code==403
        for role in ['ADMIN','MANAGEMENT','STORE_MANAGER']:
            result=client.post(path,headers=headers(role),json=supplied())
            assert result.status_code==200 and result.headers['cache-control']=='no-store'
            assert result.json()['sha256']==fingerprint(result.json()['payload'])
        assert client.post(path,headers=headers('MANAGEMENT'),json=supplied()|{'store_id':'S2'}).status_code==403
        invalid=supplied();invalid['events'][0]['customer_id']='PRIVATE-UNKNOWN'
        response=client.post(path,headers=headers('ADMIN'),json=invalid)
        assert response.status_code==422 and 'PRIVATE-UNKNOWN' not in response.text
        invalid=supplied();invalid['events'][1]['order_id']=invalid['events'][0]['order_id']
        assert client.post(path,headers=headers('ADMIN'),json=invalid).status_code==422
        assert client.post(path,headers=headers('ADMIN'),content='x'*10_000_001).status_code==413
        large=supplied();large['events'][0]['amount_minor']=2**53+1
        assert client.post(path,headers=headers('ADMIN'),json=large).status_code==422
        total=supplied()
        for event in total['events']:event['amount_minor']=2**52
        response=client.post(path,headers=headers('ADMIN'),json=total)
        assert response.status_code==422 and 'totals exceed' in response.json()['detail']
        boundary=supplied();boundary['events']=boundary['events'][:1];boundary['events'][0]['amount_minor']=2**53-1
        assert client.post(path,headers=headers('ADMIN'),json=boundary).status_code==200
        assert app.state.business is None
