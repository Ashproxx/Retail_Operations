"""Read-only, end-of-day replenishment scenarios for the simulated ledger."""
from datetime import timedelta
from math import ceil
from pydantic import Field
from app.api.schemas import Contract
from app.live_demo.config import TZ, instant
from app.live_demo.store import connect, state
from app.ml.operational_forecast import forecast


class Replenishment(Contract):
    store_id: str = Field(min_length=1, max_length=128)
    sku_id: str = Field(min_length=1, max_length=128)
    lead_days: int = Field(ge=1, le=30)
    review_days: int = Field(ge=1, le=30)
    safety_units: int = Field(ge=0, le=100000)


def plan(path, body, now, *, use_registry=True):
    # Use completed business days, never fill gaps in imported observations.
    cutoff = now.astimezone(TZ).date() - timedelta(days=1)
    boundary = instant(cutoff+timedelta(days=1), 0)
    horizon = body.lead_days+body.review_days
    result = {'source': 'simulated', 'policy_version': 'fixed-buffer-1',
              'policy': body.model_dump(), 'cutoff': str(cutoff), 'known_at': now.isoformat(),
              'suggested_units': None, 'operational_write_performed': False,
              'limitations': ['End-of-day simulation scenario, not current observed stock or a purchase order.',
                             'Fixed safety units are a declared buffer, not a calibrated service-level guarantee.',
                             'Recorded sales can be stock-constrained; lost demand and copied observations are excluded.',
                             'Late corrections known now revise history. This is not an as-known-at-cutoff backtest.',
                             'Future returns and overdue inbound orders are not assumed available.']}
    with connect(path) as db:
        db.execute('BEGIN')  # Stock, orders and checkpoints must share one read snapshot.
        from app.ml.lifecycle import resolve
        release=resolve(db,body.store_id,body.sku_id,horizon) if use_registry else {'status':'candidate_evaluation','candidate_id':None}
        if not any(i['store']==body.store_id and i['sku']==body.sku_id for i in state(db,'catalog')):
            return result | {'status':'insufficient_data', 'reason':'Choose a store and SKU in the generated simulation catalog.'}
        imported = state(db,'imported_range')
        slots = {r[0] for r in db.execute('SELECT slot FROM demo_checkpoints WHERE slot>=? AND slot<? AND committed_at<=?',
                                        (instant(cutoff-timedelta(days=179),0).isoformat(),boundary.isoformat(),now.isoformat()))}
        days=[]
        for offset in range(180):
            day=cutoff-timedelta(days=offset)
            if imported[0] and imported[0]<=str(day)<=imported[1]: break
            if not all(instant(day,h).isoformat() in slots for h in range(10,20)): break
            days.append(day)
        days.reverse()
        result['history_days']=len(days)
        if len(days)<14:
            return result | {'status':'insufficient_data', 'reason':'Need 14 consecutive fully generated days through yesterday. Catch up the worker; imported or unprocessed days stay unknown.'}
        rows = [dict(r) for r in db.execute('SELECT id,kind,quantity,stock_delta,business_date,digest,original_id FROM demo_events WHERE store_id=? AND sku_id=? AND occurred_at<? AND received_at<=? ORDER BY occurred_at,id',
                                           (body.store_id,body.sku_id,boundary.isoformat(),now.isoformat()))]
        stock = sum(r['stock_delta'] or 0 for r in rows) if any(r['kind']=='opening' for r in rows) else None
        result['stock_units']=stock
        if stock is None:
            return result | {'status':'insufficient_data','reason':'Opening stock is unknown; a purchase quantity cannot be calculated.'}
        sales_ids={r['id'] for r in rows if r['kind']=='sale'}
        daily={str(d):0 for d in days}
        for row in rows:
            if row['business_date'] in daily and (row['kind']=='sale' or row['kind']=='reversal' and row['original_id'] in sales_ids):
                daily[row['business_date']]+=row['quantity']
        orders=[dict(r) for r in db.execute('SELECT id,due_at,quantity FROM demo_orders WHERE store_id=? AND sku_id=? AND ordered_at<? AND (delivered_at IS NULL OR delivered_at>=?) ORDER BY due_at,id',
                                            (body.store_id,body.sku_id,boundary.isoformat(),boundary.isoformat()))]
    if any(v<0 for v in daily.values()):
        return result | {'status':'insufficient_data','reason':'Corrected sales contain negative daily counts; review the ledger.'}
    prediction=forecast(days,list(daily.values()),horizon,model_name=release.get('model'))
    reference=release.pop('reference_values',None)
    prediction['release']=release
    if reference is not None:
        from app.ml.monitor import drift
        prediction['data_drift']=drift(reference,list(daily.values())[-7:])
        prediction['data_drift']['performance_degradation']='Not measured; this is input drift only.'
    end=instant(cutoff+timedelta(days=horizon+1),0).isoformat()
    inbound=sum(o['quantity'] for o in orders if boundary.isoformat()<=o['due_at']<end)
    demand=sum(p['prediction'] for p in prediction['points'])
    target=ceil(demand+body.safety_units)
    position=stock
    trajectory=[]
    for i,point in enumerate(prediction['points'],1):
        low=instant(cutoff+timedelta(days=i),0).isoformat()
        high=instant(cutoff+timedelta(days=i+1),0).isoformat()
        arrivals=sum(o['quantity'] for o in orders if low<=o['due_at']<high)
        position+=arrivals-point['prediction']
        trajectory.append({'date':point['date'],'forecast_units':point['prediction'],
                           'scheduled_inbound_units':arrivals,'projected_end_units':position})
    from app.ml.registry import fingerprint
    return result | {'status':'success','forecast':prediction,'forecast_units':demand,
                     'target_units':target,'scheduled_inbound_units':inbound,
                     'suggested_units':max(0,target-stock-inbound), 'orders':orders,
                     'overdue_inbound_units':sum(o['quantity'] for o in orders if o['due_at']<boundary.isoformat()),
                     'pre_arrival_shortfall':any(r['projected_end_units']<0 for r in trajectory[:body.lead_days]),
                     'trajectory':trajectory, 'history':[{'date':d,'units':v} for d,v in daily.items()],
                     'ledger_sha256':fingerprint([r['digest'] for r in rows]),
                     'ledger_records':len(rows),
                     'formula':'ceil(forecast over lead + review days + safety units) - end-of-day stock - scheduled inbound in that window, floored at zero. Daily projection excludes the suggested order and cannot establish intraday availability.'}
