"""Local topic mentions with conservative language hints, never sentiment claims."""
import re
import unicodedata
from collections import Counter
from datetime import datetime

VERSION = 'review-mentions-1'
LANGUAGE_WORDS = {
    'pt': set('produto entrega chegou com nao muito foi meu veio excelente obrigado qualidade embalagem prazo atrasado'.split()),
    'en': set('the was with this very arrived delivery product quality packaging thank excellent late delayed'.split()),
}
TOPICS = {
    'delivery_timing': set('atraso atrasado atrasada demorou demora prazo pontual late delayed delay early timely'.split()),
    'delivery': set('entrega entregue chegou delivery delivered arrived'.split()),
    'product_quality': set('qualidade defeito defeituoso quebrado quebrada quality defective broken damaged'.split()),
    'packaging': set('embalagem embalado embalada caixa packaging packaged package box'.split()),
    'service': set('atendimento vendedor vendedora suporte service seller support'.split()),
}


def normalize(word):
    return ''.join(c for c in unicodedata.normalize('NFD',word.casefold()) if not unicodedata.combining(c))


def analyze(reviews, eligible):
    by_order={r['order_id']:r for r in eligible}
    languages=Counter(); missing=0; text_orders=set(); supported_orders=set(); counts={k:set() for k in TOPICS}
    evidence=[]; matched_reviews=0
    for review in sorted(reviews,key=lambda r:r['review_id']):
        if review['order_id'] not in by_order:
            continue
        timestamp=review.get('review_creation_date') or None
        if timestamp and datetime.fromisoformat(timestamp).tzinfo is not None:
            raise ValueError('Use source-local review timestamps')
        text=review.get('review_comment_message') or ''
        if not text.strip():
            missing+=1
            continue
        text_orders.add(review['order_id'])
        tokens=[(normalize(m.group()),m.start(),m.end()) for m in re.finditer(r'[^\W\d_]+',text)]
        words={t[0] for t in tokens}
        scores={lang:len(words & vocabulary) for lang,vocabulary in LANGUAGE_WORDS.items()}
        candidates=[lang for lang,score in scores.items() if score>=2 and all(other==lang or value==0 for other,value in scores.items())]
        language=candidates[0] if len(candidates)==1 else 'undetermined'
        languages[language]+=1
        if language=='undetermined':
            continue
        supported_orders.add(review['order_id'])
        quotes=[]
        for topic,vocabulary in TOPICS.items():
            match=next((t for t in tokens if t[0] in vocabulary),None)
            if match:
                counts[topic].add(review['order_id'])
                start=max(0,match[1]-80); end=min(len(text),match[2]+80)
                quotes.append({'topic':topic,'term':text[match[1]:match[2]],'start':start,'end':end,'passage':text[start:end]})
        if quotes:
            matched_reviews+=1
            if len(evidence)<50:
                evidence.append({'review_id':review['review_id'],'order_id':review['order_id'],
                                 'review_date':timestamp,'language_hint':language,'quotes':quotes})
    cohorts={}
    for late,name in [(False,'on_time'),(True,'late')]:
        ids={identity for identity,row in by_order.items() if row['late']==late}
        cohorts[name]={'eligible_orders':len(ids),'orders_with_text':len(ids & text_orders),
                       'orders_with_supported_language_hint':len(ids & supported_orders),
                       'topic_mention_orders':{k:len(ids & identities) for k,identities in counts.items()}}
    return {'version':VERSION,'status':'unavailable: no eligible review text' if not text_orders else 'descriptive keyword mentions',
            'language_hint_reviews':dict(languages),'missing_text_reviews':missing,
            'cohorts':cohorts,'evidence':evidence,'matched_reviews':matched_reviews,
            'evidence_limit':50,'evidence_omitted_reviews':max(0,matched_reviews-50),
            'definitions':[
                'Only reviews linked to eligible delivered orders; each order counts once per topic per cohort.',
                'Language hints require two distinct Portuguese or English cue words and no cues for the other language. All other text is undetermined and skipped.',
                'Case/accent-insensitive whole-word matching; fixed rule vocabularies, not trained or independently evaluated language identification.',
                'Mentions do not establish sentiment, complaints or causation. Negation and sarcasm are not interpreted.',
                'Quotes use Unicode code-point offsets in the trimmed imported review_comment_message. Missing review dates stay unknown.',
                'Evidence includes the first 50 matching reviews sorted by review_id, not a representative sample. Counts cover all eligible reviews.',
                'Review text and source IDs in saved reports/downloads remain private local data; no text is sent to a model or external service.']}
