import csv
import io
import pytest
from fastapi import HTTPException
from app.business.cases import olist
from app.business.review_themes import analyze
from app.business import reports
from app.business.store import migrate
from tests.business.test_cases import fixture
from tests.business.test_reports import context


def supplied_reviews(rows):
    text=io.StringIO();writer=csv.DictWriter(text,fieldnames=['review_id','order_id','review_score','review_comment_message','review_creation_date'])
    writer.writeheader();writer.writerows(rows);return text.getvalue()


def review(identity,text,order='o1',**kwargs):
    return dict(review_id=identity,order_id=order,review_score=3,review_comment_message=text,**kwargs)


def test_optional_text_preserves_delivery_and_missingness():
    result=olist(fixture())
    themes=result['review_themes']
    assert themes['status']=='unavailable: no eligible review text'
    assert themes['missing_text_reviews']==2 and themes['language_hint_reviews']=={}
    assert themes['cohorts']['late']['eligible_orders']==1
    assert themes['cohorts']['late']['orders_with_text']==0
    assert result['total_item_and_freight_centavos']==3300
    assert result['rating_groups']['late']=={'orders':1,'mean_rating':3}


def test_languages_quotes_negation_and_order_grain():
    texts=[review('pt','O produto chegou com atraso na entrega.',review_creation_date='2026-10-05 10:00:00'),
           review('negated','Não houve atraso na entrega.'),
           review('en','The product arrived late with damaged packaging.'),
           review('unknown','服务很好。'),review('mixed','produto delivery'),review('short','late'),
           review('excluded','The product arrived late.',order='o2')]
    result=olist(fixture().model_copy(update={'reviews_csv':supplied_reviews(texts)}))
    themes=result['review_themes']
    assert themes['language_hint_reviews']=={'en':1,'undetermined':3,'pt':2}
    assert themes['cohorts']['late']['topic_mention_orders']['delivery_timing']==1
    assert themes['cohorts']['late']['topic_mention_orders']['product_quality']==1
    assert themes['cohorts']['on_time']['orders_with_text']==0
    assert themes['matched_reviews']==3
    by_id={r['review_id']:r for r in texts}
    for evidence in themes['evidence']:
        assert evidence['order_id']=='o1'
        original=by_id[evidence['review_id']]['review_comment_message']
        for quote in evidence['quotes']:
            assert original[quote['start']:quote['end']]==quote['passage']
            assert quote['term'] in quote['passage']
    assert next(r for r in themes['evidence'] if r['review_id']=='pt')['review_date']=='2026-10-05 10:00:00'
    assert next(r for r in themes['evidence'] if r['review_id']=='negated')['review_date'] is None
    assert 'sentiment' in ' '.join(themes['definitions'])
    assert result['total_item_and_freight_centavos']==3300


def test_bounded_evidence_and_unknown_language_date_validation():
    rows=[review(f'r{i:03}','The product arrived late.') for i in range(55)]
    data=analyze(rows,[{'order_id':'o1','late':False}])
    assert len(data['evidence'])==50 and data['evidence_omitted_reviews']==5
    assert data['matched_reviews']==55
    assert data['cohorts']['on_time']['topic_mention_orders']['delivery_timing']==1
    # Optional timestamps are validated even for skipped/unsampled language text.
    for stamp in ['invalid','2026-10-05T10:00:00+00:00']:
        with pytest.raises(ValueError):
            analyze(rows+[review('last','服务很好。',review_creation_date=stamp)],[{'order_id':'o1','late':False}])


def test_saved_theme_quotes_are_owner_scoped_and_versioned(tmp_path,monkeypatch):
    path=tmp_path/'planning.db';migrate(path)
    body=fixture().model_copy(update={'reviews_csv':supplied_reviews([review('r1','The product arrived late.')])})
    with monkeypatch.context() as patch:
        patch.setattr(reports,'VERSION','case-analysis-3')
        old=reports.save(path,context(),'olist',body,{'case_study':'Previous report'})
    new=reports.save(path,context(),'olist',body,olist(body))
    assert old['report_id']!=new['report_id'] and new['analysis_version']=='case-analysis-4'
    assert reports.read(path,context(),old['report_id'])==old
    assert reports.read(path,context(),new['report_id'])['review_themes']['evidence'][0]['review_id']=='r1'
    with pytest.raises(HTTPException) as denied:
        reports.read(path,context('other'),new['report_id'])
    assert denied.value.status_code==404
