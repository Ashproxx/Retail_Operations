"""One role-aware home report. All facts are assembled locally and reauthorized."""
from datetime import timedelta
import hashlib
import json
import re
import secrets
from fastapi import APIRouter, Request, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from app.integration.routes import context, audit_operation
from app.live_demo.config import TZ
from app.live_demo.store import now_utc
from app.live_demo.briefing import report as retail_report, answer as retail_answer
from app.business.briefing import work_report
from app.security.policy import AccessDenied

router = APIRouter(prefix='/api/briefing')
# Opaque, process-local identity for retaining unsent text on a same-scope refresh.
# A restart intentionally forgets drafts. This value grants no access.
_DRAFT_KEY = secrets.token_bytes(32)


class Question(BaseModel):
    question: str = Field(min_length=1,max_length=2000)
    report_id: str = Field(pattern=r'^[a-f0-9]{64}$')


def assemble(request, ctx, now):
    retail = None
    reason = 'Daily retail simulation is not configured.'
    path = getattr(request.app.state.retail,'live_demo_path',None)
    if path:
        try:
            retail = retail_report(path,ctx,now)
        except AccessDenied:
            reason = 'Retail figures are not available to your access role.'
    work = work_report(request.app.state.business,ctx,now)
    from app.live_demo.actions import daily
    decisions = daily(path,ctx,now) if path else {'status':'unconfigured','rows':[]}
    from app.ml.shopper_history import daily as shopper_daily
    shopper_reviews = shopper_daily(path, ctx, now)
    from app.ml.shopper_models import daily as model_daily
    model_activity = model_daily(path, ctx, now)
    result = {'date':str(now.astimezone(TZ).date()-timedelta(days=1)), 'timezone':'Asia/Kolkata',
              'decisions':decisions, 'shopper_reviews':shopper_reviews, 'model_activity':model_activity, 'retail':retail, 'retail_note':None if retail else reason, 'work':work,
              'method':'Local evidence lookup and calculation',
              'limitations':['Retail and planning are read from separate local snapshots; this is not a cross-database transaction.',
                             'A report describes recorded activity, not everything a person did. No productivity or causal claims.',
                             'Questions use bounded local evidence lookup, not an unrestricted language model.']}
    result['report_id']=hashlib.sha256(json.dumps(result,sort_keys=True).encode()).hexdigest()
    return result


def answer(data, question):
    q=question.casefold()
    refs=[]
    if re.search(r'\b(why|cause|profit|productivity|performance)\b',q):
        text='This report cannot establish causes, profit or employee productivity. Ask what was recorded in sales, stock or project work.'
    elif re.search(r'\b(model[s]?|prediction[s]?|batch|batches)\b',q):
        activity=data.get('model_activity',{'status':'unconfigured','rows':[]})
        refs=activity['rows']
        text=('Shopper model activity is unavailable for this scope.' if activity['status']!='available' else
              f"{activity['total']} authorized shopper model revisions, prediction batches and outcome checks were recorded yesterday; up to 100 are shown. Rule fallback and approved model batches are labelled separately. No independent accuracy or causal effect is established.")
    elif re.search(r'\b(shopper[s]?|retention|customer[s]?)\b',q):
        reviews = data.get('shopper_reviews', {'status':'unconfigured','rows':[]})
        refs = reviews['rows']
        text = ('Shopper review activity is unavailable for this scope.' if reviews['status'] != 'available' else
                f"{reviews['total']} authorized shopper review revisions were recorded yesterday; up to 100 are shown. Follow-up purchases are observations, not evidence that a review caused retention.")
    elif re.search(r'\b(decision[s]?|approval[s]?|action[s]?|outcome[s]?)\b',q):
        decisions=data.get('decisions',{'status':'unconfigured','rows':[]})
        refs=decisions['rows']
        text=('Recorded decision activity is unavailable for this scope.' if decisions['status']!='available' else f"{len(refs)} decision revisions are shown for yesterday. Outcomes remain pending until their window closes and linked delivery evidence exists.")
    elif re.search(r'\b(task[s]?|project[s]?|work|completed|milestone[s]?|changed)\b',q):
        work=data['work']
        if work['status']!='available':
            text=work['note']
        elif work['total_changes']==0:
            text='No authorized project, task or milestone revisions were recorded yesterday. This does not mean no work was done.'
        else:
            rows=work['changes']
            if re.search(r'\b(completed|done|finished)\b',q):
                rows=[r for r in rows if r['change']=='updated' and r['previous_status']!=r['status'] and r['status'] in {'done','completed','accepted'}]
                text=f"{len(rows)} completion/acceptance transitions appear in the displayed revisions. These are recorded status changes, not independent verification."
            else:
                text=f"{work['total_changes']} authorized revisions were recorded yesterday. The report shows the first 100; matching evidence is listed below."
            refs=rows
    elif data['retail'] is not None:
        text=retail_answer(data['retail'],question)['answer']
        if re.search(r'\b(stock|low|reorder|inventory)\b',q): refs=data['retail']['low_stock']
    else:
        text=data['retail_note']+' You can ask about recorded project work when planning access is available.'
    return {'answer':text,'evidence':refs,'date':data['date'],'report_id':data['report_id'],'method':data['method']}


@router.get('')
def get_report(request:Request):
    ctx=context(request,'home-briefing')
    now = now_utc()
    result = assemble(request, ctx, now)
    tomorrow = now.astimezone(TZ).replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)
    result['valid_until'] = tomorrow.isoformat()
    identity = json.dumps([ctx.principal_id, ctx.role.value, sorted(ctx.store_ids)])
    result['draft_scope'] = hashlib.blake2b(identity.encode(), key=_DRAFT_KEY, digest_size=16).hexdigest()
    audit_operation(request.app.state.runtime,ctx,'briefing.read')
    return JSONResponse(result,headers={'Cache-Control':'no-store'})


@router.post('/ask')
def ask(request:Request,body:Question):
    ctx=context(request,'home-briefing-question')
    result=assemble(request,ctx,now_utc())
    if result['report_id']!=body.report_id:
        raise HTTPException(409,'Report evidence changed. Refresh the report before asking again.')
    audit_operation(request.app.state.runtime,ctx,'briefing.ask')
    return JSONResponse(answer(result,body.question),headers={'Cache-Control':'no-store'})
