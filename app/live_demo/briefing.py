"""Scoped previous-day evidence and bounded local report questions."""
from datetime import timedelta
import hashlib
import json
import re
from app.api.schemas import Role
from app.enterprise.retail import permits
from app.live_demo.config import TZ, instant, Config
from app.live_demo.store import connect, state


def report(path, ctx, now):
    permits(ctx)
    day = now.astimezone(TZ).date() - timedelta(days=1)
    end = instant(day + timedelta(days=1), 0).isoformat()
    with connect(path) as db:
        db.execute('BEGIN')
        cfg = Config.model_validate(state(db, 'config'))
        catalog = [i for i in state(db, 'catalog') if ctx.role == Role.ADMIN or i['store'] in ctx.store_ids]
        stores = sorted({i['store'] for i in catalog})
        marks = ','.join('?' for _ in stores) or 'NULL'
        rows = [dict(r) for r in db.execute(f"SELECT id,digest,kind,store_id,sku_id,quantity,net_paise,stock_delta,business_date FROM demo_events WHERE synthetic=1 AND store_id IN ({marks}) AND occurred_at<? AND received_at<=? ORDER BY id", [*stores,end,now.isoformat()])]
        slots = {r[0] for r in db.execute('SELECT slot FROM demo_checkpoints WHERE committed_at<=?', (now.isoformat(),))}
        complete = bool(stores) and all(instant(day,h).isoformat() in slots for h in range(10,20))
    today = [r for r in rows if r['business_date']==str(day)]
    sales = [r for r in today if r['kind'] in {'sale','return','damaged_return','reversal'}]
    balances = {}
    for r in rows:
        pair=(r['store_id'],r['sku_id'])
        if r['kind']=='opening': balances.setdefault(pair,0)
    for r in rows:
        pair=(r['store_id'],r['sku_id'])
        if pair in balances: balances[pair]+=r['stock_delta'] or 0
    low=[{'store':a,'sku':b,'units':n} for (a,b),n in sorted(balances.items()) if n<=cfg.reorder_at]
    result={'date':str(day),'timezone':'Asia/Kolkata','source':'Generated simulation only',
            'coverage':'complete' if complete else 'incomplete_or_unavailable', 'stores':stores,
            'net_paise':sum(r['net_paise'] for r in sales) if complete else None,
            'net_units':sum(r['quantity'] for r in sales) if complete else None,
            'returned_units':sum(-r['quantity'] for r in today if r['kind'] in {'return','damaged_return'}) if complete else None,
            'deliveries':sum(r['kind']=='delivery' for r in today) if complete else None,
            'known_stock_pairs':len(balances),'low_stock':low if complete else [],
            'limitations':['This is a retrospective simulated retail report, not employee productivity or completed project work.',
                           'Missing generation is unknown, not zero. Stock covers generated pairs only.',
                           'Late corrections can change this report. Questions are answered from its scoped evidence.',
                           'Local report questions use bounded intent matching and calculations, not an unrestricted language model.']}
    evidence=[(r['id'],r['digest']) for r in rows]
    result['report_id']=hashlib.sha256(json.dumps([result,evidence],sort_keys=True).encode()).hexdigest()
    return result


def answer(report, question):
    q=question.casefold()
    if report['coverage']!='complete':
        text='Yesterday is not fully generated for your accessible stores. Totals remain unknown; catch up the worker and refresh the report.'
    elif re.search(r'\b(why|cause|profit|employee|staff|task|project)\b',q):
        text='This report cannot establish causes, profit or employee/project work. It contains simulated sales, returns, deliveries and closing stock only.'
    elif re.search(r'\b(stock|reorder|low|inventory)\b',q):
        text=f"{len(report['low_stock'])} generated store/product pairs were at or below the scenario reorder threshold at yesterday's close. Review the listed pairs; no purchase order has been placed."
    elif re.search(r'\b(return|returns|refund|refunds)\b',q):
        text=f"Yesterday recorded {report['returned_units']} returned units, including damaged returns."
    elif re.search(r'\b(delivery|deliveries|received)\b',q):
        text=f"Yesterday recorded {report['deliveries']} delivery movements."
    elif re.search(r'\b(sales|revenue|summary|happened|units|sold)\b',q):
        text=f"Yesterday's net recorded revenue was INR {report['net_paise']/100:,.2f}, with {report['net_units']} net units after returns/corrections. These are simulated results."
    else:
        text='Ask about yesterday’s sales, returns, deliveries or low stock. Other questions need evidence beyond this report.'
    return {'answer':text,'date':report['date'],'report_id':report['report_id'],'method':'Local evidence lookup and calculation','source':report['source']}
