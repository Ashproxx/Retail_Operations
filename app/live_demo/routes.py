from datetime import date, datetime, timedelta
import json
from typing import Literal
from fastapi import HTTPException, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from app.api.schemas import Role
from app.employees.security import FULL
from app.enterprise.retail import permits
from app.integration.routes import context, audit_operation
from app.security.policy import AccessDenied
from app.live_demo.config import Config, TZ, instant, factors
from app.live_demo.store import APPAREL_LEDGER, connect, state, now_utc
from app.live_demo.worker import correct
from app.live_demo.replenishment import Replenishment, plan


class Correction(BaseModel):
    event_id: str=Field(min_length=1,max_length=64)
    reason: str=Field(min_length=1,max_length=300)
    replacement_units: int|None=Field(None,ge=1,le=100)


def clauses(ctx,store='',category='',source='all',alias='e'):
    permits(ctx);parts=['1=1'];args=[]
    if ctx.role!=Role.ADMIN:
        parts.append(alias+'.store_id IN ('+','.join('?' for _ in ctx.store_ids)+')');args.extend(ctx.store_ids)
    if store:
        if ctx.role!=Role.ADMIN and store not in ctx.store_ids: raise AccessDenied('Outside store scope')
        parts.append(alias+'.store_id=?');args.append(store)
    if category:
        parts.append(alias+".sku_id IN (SELECT sku_id FROM retail_products WHERE COALESCE(json_extract(payload,'$.normalized_category'),json_extract(payload,'$.category'),'Unknown')=?)")
        args.append(category)
    if source=='generated': parts.append(alias+'.synthetic=1')
    if source=='imported': parts.append(alias+".source='copied-unverified'")
    return ' AND '.join(parts),args


def totals(db,where,args,start,end,as_known):
    row=dict(db.execute("SELECT COUNT(*) records,SUM(quantity) units,SUM(net_paise) net_paise,COUNT(DISTINCT CASE WHEN kind IN('sale','imported') THEN order_id END) orders,SUM(CASE WHEN kind IN('return','damaged_return') THEN -quantity ELSE 0 END) returned_units FROM demo_events e WHERE "+where+
        " AND e.kind IN('sale','imported','return','damaged_return','reversal') AND occurred_at>=? AND occurred_at<=? AND received_at<=?",
        [*args,start.isoformat(),end.isoformat(),as_known.isoformat()]).fetchone())
    if row['records']==0:
        row.update(units=None,net_paise=None,orders=None,returned_units=None)
    return row


def install(api,path):
    from contextlib import asynccontextmanager
    original=api.router.lifespan_context
    @asynccontextmanager
    async def lifespan(app):
        async with original(app):
            app.state.retail.live_demo_path=path
            yield
    api.router.lifespan_context=lifespan
    @api.get('/api/demo/enabled')
    def enabled(): return {'enabled':True,'banner':'SIMULATED DEMO DATA'}

    from app.live_demo.briefing import report as daily_report, answer as report_answer
    class ReportQuestion(BaseModel):
        question: str = Field(min_length=1, max_length=2000)
        report_id: str = Field(pattern=r'^[a-f0-9]{64}$')

    @api.get('/api/demo/briefing')
    def briefing(request:Request):
        ctx=context(request,'daily-briefing')
        result=daily_report(path,ctx,now_utc())
        audit_operation(request.app.state.runtime,ctx,'demo.briefing')
        return JSONResponse(result,headers={'Cache-Control':'no-store'})

    @api.post('/api/demo/briefing/ask')
    def briefing_question(request:Request,body:ReportQuestion):
        ctx=context(request,'daily-briefing-question')
        result=daily_report(path,ctx,now_utc())
        if result['report_id']!=body.report_id:
            raise HTTPException(409,'The report changed. Refresh it before asking again.')
        audit_operation(request.app.state.runtime,ctx,'demo.briefing.ask')
        return JSONResponse(report_answer(result,body.question),headers={'Cache-Control':'no-store'})

    from app.live_demo import actions
    from app.api.schemas import Contract
    class Decision(Contract):
        command: Literal['propose','approve','reject','assign','complete','link_delivery','evaluate']
        operation_id: str = Field(min_length=1,max_length=128)
        id: str | None = Field(default=None,max_length=128)
        expected_revision: int = Field(default=0,ge=0,strict=True)
        reason: str = Field(min_length=1,max_length=1000)
        policy: Replenishment | None = None
        approved_units: int | None = Field(default=None,ge=0,le=100000,strict=True)
        owner: str | None = Field(default=None,max_length=128)
        delivery_id: str | None = Field(default=None,max_length=128)

    @api.get('/api/demo/actions')
    def action_list(request:Request,offset:int=Query(0,ge=0,le=2147483647),limit:int=Query(25,ge=1,le=100),snapshot:int|None=Query(None,ge=0,le=9007199254740991)):
        ctx=context(request,'decision-list')
        result=actions.listing(path,ctx,offset,limit,snapshot)
        audit_operation(request.app.state.runtime,ctx,'demo.decision.list')
        return JSONResponse(result,headers={'Cache-Control':'no-store'})

    @api.get('/api/demo/actions/{identity}/history')
    def action_history(request:Request,identity:str,offset:int=Query(0,ge=0,le=2147483647),limit:int=Query(25,ge=1,le=100)):
        return JSONResponse(actions.history_page(path,context(request,'decision-history'),identity,offset,limit),headers={'Cache-Control':'no-store'})

    @api.get('/api/demo/actions/{identity}')
    def action_detail(request:Request,identity:str):
        ctx=context(request,'decision-detail')
        result=actions.detail(path,ctx,identity)
        audit_operation(request.app.state.runtime,ctx,'demo.decision.read')
        return JSONResponse(result,headers={'Cache-Control':'no-store'})

    @api.get('/api/demo/owners')
    def action_owners(request:Request,store:str):
        ctx=context(request,'decision-owners');actions.permitted(ctx,store,True)
        return {'owners':actions.owner_ids(request.app.state.runtime.auth.grants(),store,now_utc())}

    @api.post('/api/demo/actions')
    def action_save(request:Request,body:Decision):
        ctx=context(request,'decision-write')
        if not body.reason.strip() or (body.command=='propose' and (body.policy is None or body.expected_revision!=0)) or (body.command!='propose' and not body.id):
            raise HTTPException(422,'Supply a reason and the required recommendation/decision reference')
        result=actions.mutate(path,ctx,body.model_dump(mode='json'),now_utc(),request.app.state.runtime.auth.grants())
        audit_operation(request.app.state.runtime,ctx,'demo.decision.'+body.command)
        return JSONResponse(result,headers={'Cache-Control':'no-store'})

    @api.post('/api/demo/replenishment')
    def replenishment(request:Request,body:Replenishment):
        ctx=context(request,'demo-replenishment')
        clauses(ctx,body.store_id)
        result=plan(path,body,now_utc())
        audit_operation(request.app.state.runtime,ctx,'demo.replenishment')
        return JSONResponse(result,headers={'Cache-Control':'no-store'})

    from app.ml import lifecycle
    @api.get('/api/demo/models')
    def model_list(request:Request,offset:int=Query(0,ge=0),limit:int=Query(25,ge=1,le=100)):
        ctx=context(request,'model-release-list')
        result=lifecycle.listing(path,ctx,offset,limit)
        audit_operation(request.app.state.runtime,ctx,'demo.model.list')
        return JSONResponse(result,headers={'Cache-Control':'no-store'})

    @api.get('/api/demo/models/{identity}/history')
    def model_history(request:Request,identity:str):
        ctx=context(request,'model-release-history')
        result=lifecycle.history(path,ctx,identity)
        audit_operation(request.app.state.runtime,ctx,'demo.model.history')
        return JSONResponse({'rows':result},headers={'Cache-Control':'no-store'})

    @api.post('/api/demo/models')
    def model_change(request:Request,body:lifecycle.Mutation):
        ctx=context(request,'model-release-write')
        status='denied'
        try:
            result=lifecycle.mutate(path,ctx,body,now_utc());status='success'
            return JSONResponse(result,headers={'Cache-Control':'no-store'})
        finally:
            audit_operation(request.app.state.runtime,ctx,'demo.model.'+body.command,status)

    @api.get('/api/demo/summary')
    def summary(request:Request,start:date|None=None,end:date|None=None,store:str='',category:str='',sku:str='',
                source:Literal['all','generated','imported']='all'):
        ctx=context(request,'live-demo');now=now_utc();today=now.astimezone(TZ).date()
        start=start or today;end=end or today
        if end<start or (end-start).days>800 or end>today: raise HTTPException(422,'Use a historical range of at most 800 days')
        where,args=clauses(ctx,store,category,source)
        if sku: where+=' AND e.sku_id=?';args.append(sku)
        low=instant(start,0);high=min(now,instant(end+timedelta(days=1),0)-timedelta(microseconds=1))
        with connect(path) as db:
            cfg=Config.model_validate(state(db,'config'))
            result=totals(db,where,args,low,high,now)
            current=totals(db,where,args,instant(today,0),now,now)
            yesterday=totals(db,where,args,instant(today-timedelta(days=1),0),now-timedelta(days=1),now)
            trends=[dict(r) for r in db.execute("SELECT business_date day,SUM(quantity) units,SUM(net_paise) net_paise FROM demo_events e WHERE "+where+
                " AND kind IN('sale','imported','return','damaged_return','reversal') AND occurred_at BETWEEN ? AND ? GROUP BY business_date ORDER BY business_date",[*args,low.isoformat(),high.isoformat()])]
            monthly=[dict(r) for r in db.execute("SELECT substr(business_date,1,7) month,SUM(quantity) units,SUM(net_paise) net_paise FROM demo_events e WHERE "+where+
                " AND kind IN('sale','imported','return','damaged_return','reversal') AND occurred_at BETWEEN ? AND ? GROUP BY month ORDER BY month",[*args,low.isoformat(),high.isoformat()])]
            stock_where,stock_args=clauses(ctx,store,category,'all')
            if sku: stock_where+=' AND e.sku_id=?';stock_args.append(sku)
            stock_query="SELECT store_id,sku_id,CASE WHEN SUM(CASE WHEN kind='opening' THEN 1 ELSE 0 END)>0 THEN SUM(stock_delta) ELSE NULL END available FROM demo_events e WHERE "+stock_where+' AND occurred_at<=? GROUP BY store_id,sku_id'
            stock=[dict(r) for r in db.execute(stock_query+' ORDER BY available IS NULL,store_id,sku_id LIMIT 100',[*stock_args,high.isoformat()])]
            # Only look up labels for the already scoped, bounded stock sample.
            keys = sorted({r['sku_id'] for r in stock})
            if keys:
                marks = ','.join('?' for _ in keys)
                labels = {}
                for code, raw in db.execute(f'SELECT sku_id,payload FROM retail_products WHERE sku_id IN ({marks})', keys):
                    product = json.loads(raw)
                    parts = [product.get(k) for k in ('style_name', 'color', 'size')]
                    labels[code] = ' · '.join(p for p in parts if isinstance(p, str) and p) or None
                for item in stock:
                    item['name'] = labels.get(item['sku_id'])
            stock_summary=dict(db.execute('SELECT COUNT(*) catalog_pairs,COUNT(available) known_pairs,SUM(available) known_units,SUM(CASE WHEN available<=? THEN 1 ELSE 0 END) low_stock_pairs FROM ('+stock_query+')',
                                          [cfg.reorder_at,*stock_args,high.isoformat()]).fetchone())
            catalog=[i for i in state(db,'catalog') if ctx.role==Role.ADMIN or i['store'] in ctx.store_ids]
            categories=sorted({i['category'] for i in catalog})
            overlay=[{'category':c,'month':m,'factor':cfg.monthly.get(c,[1]*12)[m-1]} for c in categories for m in range(1,13)]
            last=db.execute('SELECT MAX(received_at) FROM demo_events e WHERE '+where,args).fetchone()[0]
            heartbeat=state(db,'worker_heartbeat')
            status='running' if heartbeat and (now-datetime.fromisoformat(heartbeat)).total_seconds()<120 else 'worker-stopped'
            next_due=state(db,'next_slot')
            # The local workspace projects completed days only. An intraday worker
            # cannot write this ledger, even when the laptop is awake.
            closed_through = None
            if cfg.version == APPAREL_LEDGER and next_due:
                closed_through = datetime.fromisoformat(next_due).astimezone(TZ).date() - timedelta(days=1)
            generation_state='caught_up' if next_due and datetime.fromisoformat(next_due)>now else 'pending_slots'
            warnings=['No verified named festival calendar: missing years omit festival effects.',
                      'Baseline uses observed source days only; missing days were not treated as zero.',
                      'Copied source provenance is unverified. Generated stock and staff are simulation assumptions.']
            unused=set(cfg.monthly)-set(categories)
            if unused: warnings.append('Unmatched category weights ignored: '+', '.join(sorted(unused)))
            answer=dict(banner='SIMULATED DEMO DATA',timezone='Asia/Kolkata',source=source,start=str(start),end=str(end),
                totals=result,today=current,yesterday_elapsed=yesterday,comparison='Today to now versus the same elapsed Kolkata time yesterday; both are partial days.',
                revenue_definition='Integer paise; generated amounts after discount, before tax. Imported tax treatment unverified. Orders count distinct original sale order IDs; returns and reversals are separate signed lines.',
                daily=trends,monthly=monthly,stock=stock,stock_summary=stock_summary,stock_as_of=high.isoformat(),stock_limit=100,reorder_at=cfg.reorder_at,
                low_stock=[r for r in stock if r['available'] is not None and r['available']<=cfg.reorder_at],
                stores=sorted({i['store'] for i in catalog}),categories=categories,seasonal_overlay=overlay,
                events=[e.model_dump(mode='json') for e in cfg.events],warnings=warnings,
                last_received=last,last_success=state(db,'last_success'),next_due=next_due,
                completed_through=str(closed_through) if closed_through else None,
                generation_state=generation_state,
                generation_note=('All due simulation slots are committed. No new slot is due until '+next_due+'. The laptop must be awake and worker running then.' if generation_state=='caught_up' else 'Simulation slots are pending. Start or inspect the local worker to catch up.'),
                worker=status,scenario=cfg.scenario,now=now.isoformat(),
                freshness='unavailable' if not last else 'fresh' if (now-datetime.fromisoformat(last)).total_seconds()<7200 else 'stale',
                can_review_runs=ctx.role==Role.ADMIN,can_correct=ctx.role==Role.ADMIN)
            if cfg.version == APPAREL_LEDGER:
                # Projection keys identify daily item rows. Assigned times cannot
                # establish elapsed intraday totals or customer basket counts.
                result['orders']=None
                for partial in (current,yesterday):
                    partial.update(records=None,units=None,net_paise=None,orders=None,returned_units=None)
                answer.update(
                    grain='store_sku_day',
                    comparison='Only completed days are available. Intraday comparisons are unavailable.',
                    revenue_definition='Signed sales and returns in integer paise. Daily item totals have no customer basket or order evidence.',
                )
            if closed_through:
                answer.update(
                    worker='completed-days-only',
                    generation_state='caught_up' if closed_through >= today - timedelta(days=1) else 'pending_days',
                    generation_note='This workspace imports completed simulated days during local catch-up. Today is excluded.',
                    next_due=None,
                )
        audit_operation(request.app.state.runtime,ctx,'demo.summary')
        return JSONResponse(answer,headers={'Cache-Control':'no-store'})

    @api.get('/api/demo/events')
    def events(request:Request,after:int=Query(0,ge=0),limit:int=Query(50,ge=1,le=100),store:str='',sku:str='',
               category:str='',source:Literal['all','generated','imported']='all',start:date|None=None,end:date|None=None,
               known_at:datetime|None=None):
        ctx=context(request,'demo-events');where,args=clauses(ctx,store,category,source)
        now=now_utc()
        if known_at and (known_at.tzinfo is None or known_at>now): raise HTTPException(422,'Historical arrival cutoff must be timezone aware')
        if sku: where+=' AND e.sku_id=?';args.append(sku)
        if start: where+=' AND e.business_date>=?';args.append(start.isoformat())
        if end: where+=' AND e.business_date<=?';args.append(end.isoformat())
        with connect(path) as db:
            rows=[dict(r) for r in db.execute('SELECT e.rowid cursor,e.* FROM demo_events e WHERE '+where+
                ' AND e.rowid>? AND e.received_at<=? AND e.occurred_at<=? ORDER BY e.rowid LIMIT ?',
                [*args,after,(known_at or now).isoformat(),now.isoformat(),limit])]
        audit_operation(request.app.state.runtime,ctx,'demo.events')
        return JSONResponse({'rows':rows,'next':rows[-1]['cursor'] if rows else after},headers={'Cache-Control':'no-store'})

    @api.get('/api/demo/staff')
    def staff(request:Request,start:date|None=None,end:date|None=None,after:str='',limit:int=Query(50,ge=1,le=100)):
        ctx=context(request,'demo-staff')
        if ctx.role not in FULL: raise AccessDenied('HR details restricted')
        now=now_utc();today=now.astimezone(TZ).date();start=start or today;end=end or today
        if end<start or (end-start).days>800 or end>today: raise HTTPException(422,'Invalid staff date range')
        where='s.business_date BETWEEN ? AND ? AND s.id>?';args=[str(start),str(end),after]
        if ctx.role==Role.HR_USER:
            if not ctx.store_ids: raise AccessDenied('No HR stores')
            where+=' AND s.store_id IN ('+','.join('?' for _ in ctx.store_ids)+')';args+=ctx.store_ids
        with connect(path) as db:
            rows=[]
            for row in db.execute('SELECT s.*,e.payload profile FROM demo_shifts s JOIN employees e ON s.employee_id=e.employee_id AND s.store_id=e.store_id WHERE '+where+' ORDER BY s.id LIMIT ?',args+[limit]):
                record=dict(row);record['profile']=json.loads(record['profile'])
                record['attendance']=[dict(r) for r in db.execute('SELECT status,occurred_at,received_at FROM demo_attendance WHERE shift_id=? AND occurred_at<=? ORDER BY occurred_at',(row['id'],now.isoformat()))]
                statuses={r['status'] for r in record['attendance']}
                record['current_status']='absent' if 'absent' in statuses else 'finished' if 'clock_out' in statuses else 'on-shift' if 'clock_in' in statuses and row['start_at']<=now.isoformat()<row['end_at'] else 'unknown'
                rows.append(record)
        audit_operation(request.app.state.runtime,ctx,'demo.staff')
        return JSONResponse({'rows':rows,'next':rows[-1]['id'] if rows else after,
            'page_summary':{s:sum(r['current_status']==s for r in rows) for s in ['absent','finished','on-shift','unknown']}},headers={'Cache-Control':'no-store'})

    @api.get('/api/demo/runs')
    def runs(request:Request,after:int=Query(0,ge=0),limit:int=Query(50,ge=1,le=100)):
        ctx=context(request,'demo-runs')
        if ctx.role!=Role.ADMIN: raise AccessDenied('Operator history restricted')
        with connect(path) as db:
            rows=[dict(r) for r in db.execute('SELECT rowid cursor,* FROM demo_runs WHERE rowid>? ORDER BY rowid LIMIT ?',(after,limit))]
        audit_operation(request.app.state.runtime,ctx,'demo.runs')
        return JSONResponse({'rows':rows,'next':rows[-1]['cursor'] if rows else after},headers={'Cache-Control':'no-store'})

    @api.post('/api/demo/correct')
    def correction(request:Request,body:Correction):
        ctx=context(request,'demo-correction')
        if ctx.role!=Role.ADMIN: raise AccessDenied('Only operators can correct demo records')
        try: result=correct(path,body.event_id,reason=body.reason,actor=ctx.principal_id,replacement_units=body.replacement_units)
        except (ValueError,sqlite3.IntegrityError): raise HTTPException(409,'Correction conflicts with retained history or stock') from None
        audit_operation(request.app.state.runtime,ctx,'demo.correct')
        return JSONResponse(result,headers={'Cache-Control':'no-store'})


import sqlite3


def inventory(path,ctx,selection):
    where,args=clauses(ctx,selection.get('store_id') or '')
    if stores := selection.get('store_subset'):
        where+=' AND e.store_id IN ('+','.join('?' for _ in stores)+')'
        args.extend(stores)
    if selection.get('sku_id'): where+=' AND e.sku_id=?';args.append(selection['sku_id'])
    with connect(path) as db:
        rows=[dict(r) for r in db.execute("SELECT store_id,sku_id,CASE WHEN SUM(CASE WHEN kind='opening' THEN 1 ELSE 0 END)>0 THEN SUM(stock_delta) ELSE NULL END available_units FROM demo_events e WHERE "+where+
            ' AND occurred_at<=? GROUP BY store_id,sku_id ORDER BY available_units IS NULL,store_id,sku_id LIMIT 100',[*args,now_utc().isoformat()])]
    return {'status':'success','summary':'SIMULATED DEMO DATA. Stock is the signed movement ledger; sales are subtracted exactly once. Unknown means no opening balance. Showing up to 100 store/SKU pairs; use Daily operations filters for drill-down.',
            'table':rows,'source':'Persistent demo movement ledger','synthetic':True}
