 'use strict';
window.dailyBriefing=(()=>{
 let stop=()=>{};
 const el=(tag,text)=>{const n=document.createElement(tag);if(text!=null)n.textContent=text;return n;};
 const evidence=(parent,rows)=>{const list=el('ul');for(const r of rows){const text=r.model_activity ? `${r.store_id} — ${r.command} · ${r.status} · ${r.source} · ${r.at}` : r.customer_id ? `${r.store_id} / ${r.customer_id} — ${r.command} · ${r.source} · revision ${r.revision} · ${r.at}` : r.command ? `${r.store_id} / ${r.sku_id} — ${r.command} · ${r.id} v${r.revision} · ${r.at}` : r.id ? `${r.title} — ${r.previous_status??'new'} → ${r.status??'not recorded'} · ${r.source} · ${r.id} v${r.version} · ${r.at}` : `${r.store} / ${r.sku}: ${r.units} units`;list.append(el('li',text));}parent.append(list);};
 function stockTable(rows) {
  const table=el('table'), head=el('thead'), header=el('tr'), body=el('tbody');
  table.className='stock-preview';
  table.setAttribute('aria-label','Low stock in units, lowest closing balance first');
  for (const title of ['Item / store','Opening','Close']) {
   const field=el('th',title);
   field.scope='col';
   header.append(field);
  }
  head.append(header);
  for (const row of rows) {
   const tr=el('tr'), item=el('th');
   item.scope='row';
   item.append(el('strong',row.name || row.sku),el('small',(row.name ? row.sku+' · ':'')+row.store));
   tr.append(item,el('td',row.opening_units??'Unknown'),el('td',row.units));
   body.append(tr);
  }
  table.append(head,body);
  return table;
 }
 // A completed calculation and its evidence are rendered together, never a timer-based progress feed.
 function closingCheck(data, input) {
  const {retail:r,work} = data;
  const group = el('section'), summary = el('div'), checks = el('ol');
  group.className='closing-check';
  summary.className='closing-summary';
  checks.className='check-log';
  checks.setAttribute('aria-label','Automatic checks');
  const step = (label,detail) => {
   const row=el('li');
   row.append(el('strong',label),el('span',detail));
   checks.append(row);
  };
  const complete = r?.coverage==='complete';
  const counted = complete && r.known_stock_pairs>0;
  const flags = counted ? [...r.low_stock].sort((a,b)=>a.units-b.units) : [];
  const n = flags.length;
  let heading, note, prompt;
  if (!r) {
   heading = work.status==='available' ? 'Project activity' : 'Daily records unavailable';
   note = data.retail_note;
  } else if (!r.stores.length) {
   heading = 'No stores in scope';
   note = 'No simulated store records are available for this account.';
  } else if (!complete) {
   heading = 'The trading day is incomplete';
   note = 'Sales and stock remain unknown. Refresh once the simulation has caught up.';
  } else if (!counted) {
   heading = 'Closing stock is unknown';
   note = 'No opening balances were available for the stock check.';
  } else if (n) {
   heading = n===1 ? '1 stock position needs review' : n.toLocaleString('en-IN')+' stock positions need review';
   note = 'These items closed at or below '+r.reorder_at+' units. Check expected deliveries before reordering.';
   prompt = 'Which items were low on stock at close?';
  } else {
   heading = 'Stock closed above the reorder point';
   note = 'No low stock was recorded among the known balances.';
   prompt = 'What were net sales yesterday?';
  }
  summary.append(el('h2',heading),el('p',note));
  if (r?.stores.length) {
   step('Trading hours', r.hours_recorded+' of '+r.hours_expected+' recorded across '+r.stores.length+(r.stores.length===1?' store':' stores'));
   step('Closing stock',counted ? r.known_stock_pairs.toLocaleString('en-IN')+' item and store combinations checked' : 'Check unavailable');
   step('Reorder check',counted ? n+' at or below '+r.reorder_at+' units' : 'Waiting for complete balances');
  } else step('Retail records',r ? 'No stores in scope' : 'Unavailable for this report');
  if (work.status==='available') {
   step('Project history',work.total_changes+' recorded revisions');
   if (!prompt) prompt='What work was recorded yesterday?';
  }
  for (const [key,label] of [['model_activity','Shopper model activity'],['decisions','Replenishment history'],['shopper_reviews','Shopper reviews']]) {
   const log=data[key];
   if(log?.status==='available' && log.total>0) step(label,log.total+' recorded entries');
  }
  const review=el('div');
  review.className='stock-review';
  if (n) {
   review.append(stockTable(flags.slice(0,3)));
   if (n>3) {
    const rest=el('details'), scroll=el('div');
    scroll.tabIndex=0;
    scroll.setAttribute('role','region');
    scroll.setAttribute('aria-label','Other low stock positions');
    scroll.append(stockTable(flags.slice(3)));
    rest.append(el('summary','View '+(n-3)+' more stock position'+(n===4?'':'s')),scroll);
    review.append(rest);
   }
  }
  if (prompt) {
   const ask=el('button',n?'Ask about low stock':counted?'Ask about sales':'Ask about project work');
   ask.type='button';
   ask.onclick=()=>{if (!input.value.trim()) input.value=prompt;input.focus();};
   review.append(ask);
  }
  const log=el('div');
  log.className='automatic-log';
  log.append(el('h3','Automatic checks'),checks);
  group.append(summary,log);
  if(prompt || n) group.append(review);
  return group;
 }
 async function start(api){
  stop();let stopped=false,epoch=0;
  const root=document.getElementById('daily-briefing');root.replaceChildren();
  let expiryTimer, checkDate, editor, draft;
  const recheck = () => checkDate?.();
  const disarm = () => {
   if (expiryTimer!=null) window.clearTimeout(expiryTimer);
   checkDate=null;
  };
  document.addEventListener?.('visibilitychange',recheck);
  window.addEventListener?.('pageshow',recheck);
  stop=()=>{
   stopped=true;epoch++;disarm();editor=null;draft=null;
   document.removeEventListener?.('visibilitychange',recheck);
   window.removeEventListener?.('pageshow',recheck);
   root.replaceChildren();
  };
  const status=el('p','Loading yesterday’s report…'),report=el('div'),refresh=el('button','Refresh report');
  status.role='status';refresh.type='button';root.append(status,refresh,report);
  async function load(){
   if(stopped)return;
   disarm();
   if(editor){
    draft=editor.scope && editor.input.value.trim() ? {scope:editor.scope,text:editor.input.value} : null;
    editor=null;
   }
   const current=++epoch,content=el('div');report.replaceChildren();refresh.disabled=true;status.textContent='Loading yesterday’s report…';
   try{const data=await api('briefing');if(stopped||current!==epoch)return;
    const date=new Date(data.date+'T00:00:00Z').toLocaleDateString('en-GB',{timeZone:'UTC',day:'numeric',month:'short',year:'numeric'});
    status.className='';
    status.textContent=date+' · '+(data.timezone==='Asia/Kolkata'?'IST':data.timezone)+(data.retail?' · Simulated retail':' · Authorized records');
    content.append(el('h2','Retail activity'));
    const retail=data.retail;
    if(retail){
     content.append(el('p',retail.source+' · '+(retail.coverage==='complete'?'Complete trading-day coverage':'Incomplete coverage — totals unknown')));
     const list=el('dl');for(const [label,value] of [['Net sales',retail.net_paise==null?'Unknown':(retail.net_paise/100).toLocaleString('en-IN',{style:'currency',currency:'INR'})],['Net units',retail.net_units??'Unknown'],['Returned units',retail.returned_units??'Unknown'],['Delivery movements',retail.deliveries??'Unknown']])list.append(el('dt',label),el('dd',String(value)));content.append(list);
     if(retail.stores.length) {
      const scope=el('details');
      scope.append(el('summary','Included stores ('+retail.stores.length+')'),el('p',retail.stores.join(', ')));
      content.append(scope);
     }
    }else content.append(el('p',data.retail_note));
    const work=data.work;content.append(el('h2','Recorded project work'));
    content.append(el('p',work.status==='available' ? work.total_changes===0?'No authorized revisions recorded yesterday. This does not mean no work was done.':work.total_changes+' project, task and milestone revisions recorded. Showing up to 100.':work.note));
    if(work.changes.length){const details=el('details');details.append(el('summary','Review recorded changes'));evidence(details,work.changes);content.append(details);}
    const details=el('details');details.append(el('summary','Report evidence and limits'));
    if(retail){evidence(details,retail.low_stock);retail.limitations.forEach(t=>details.append(el('p',t)));}
    data.limitations.forEach(t=>details.append(el('p',t)));details.append(el('p',work.note),el('p','Report reference: '+data.report_id));content.append(details);
    if(data.decisions?.rows?.length){content.append(el('h2','Yesterday’s replenishment decisions'),el('p',(data.decisions.total??data.decisions.rows.length)+' authorized revisions; showing up to 100. Each link opens the current decision with its retained revision history.'));const allDecisions=el('a','Browse all saved decisions');allDecisions.href='/retail#replenishment-decisions';content.append(allDecisions);for(const a of data.decisions.rows){const link=el('a',a.store_id+' / '+a.sku_id+' · '+a.command+' · revision '+a.revision);link.href='/retail#decision-'+a.id;content.append(link,el('p',a.actor+' · '+a.at+' · '+a.reason));if(a.outcome)content.append(el('p','Outcome '+a.outcome.status+'; received '+(a.outcome.received_units??'unknown')+'; remaining '+(a.outcome.remaining_units??'unknown')));}}
    if(data.shopper_reviews?.rows?.length){content.append(el('h2','Yesterday’s shopper reviews'),el('p',data.shopper_reviews.total+' authorized revisions; showing up to 100. Follow-up observations do not establish retention effects.'));evidence(content,data.shopper_reviews.rows);const link=el('a','Open saved shopper history');link.href='/retail#shopper-history';content.append(link);}
    if(data.model_activity?.rows?.length){content.append(el('h2','Yesterday’s shopper model activity'),el('p',data.model_activity.total+' recorded version changes, prediction batches and outcome checks. Showing up to 100.'));evidence(content,data.model_activity.rows);const link=el('a','Open shopper models and saved predictions');link.href='/retail#shopper-models';content.append(link);}
    const form=el('form'),label=el('label','Ask about this report'),input=el('textarea'),send=el('button','Ask'),answers=el('div');
    input.id='briefing-question';input.required=true;input.maxLength=2000;input.rows=3;label.htmlFor=input.id;input.placeholder=retail?'How many units were returned?':'What work was recorded yesterday?';answers.setAttribute('aria-live','polite');
    const questions=el('section');
    questions.className='briefing-questions';
    const pending=el('small');
    pending.role='status';
    form.append(label,input,send,pending);
    questions.append(el('h2','Ask about the day'),el('p','Answers use this report’s records and local calculations. The assistant uses a separate snapshot.'),form,answers);
    report.append(closingCheck(data,input),content,questions);
    editor={input,scope:data.draft_scope};
    if (draft && draft.scope===data.draft_scope) {
     input.value=draft.text;
     pending.textContent='Unsent question restored. Check the report date before asking.';
    }
    draft=null;
    let stale=false;
    const expires=Date.parse(data.valid_until);
    if(Number.isFinite(expires)){
     checkDate=()=>{
      if(stopped || epoch!==current || stale || Date.now()<expires)return;
      stale=true;
      status.textContent=date+' · Out of date. A new trading day has started. Refresh report to see yesterday’s activity.';
      status.className='expired-report';
      pending.textContent='Refresh the report before asking. Your question will be kept for the same account and access scope.';
      send.disabled=true;
      report.querySelectorAll('h2').forEach(h=>{h.textContent=h.textContent.replace('Yesterday’s',date+' ·');});
     };
     expiryTimer=window.setTimeout(recheck,Math.max(0,expires-Date.now()));
     recheck();
    }
    form.onsubmit=async event=>{event.preventDefault();recheck();const q=input.value.trim();if(!q||send.disabled||stale)return;send.disabled=true;pending.textContent='Checking report evidence…';
     try{const result=await api('briefing/ask',{question:q,report_id:data.report_id});if(stopped||epoch!==current)return;
      recheck();if(stale)return;
      answers.append(el('h3',q),el('p',result.answer));if(result.evidence?.length)evidence(answers,result.evidence);
      answers.append(el('small',result.method+' · '+result.date));if(input.value.trim()===q)input.value='';
     }catch(e){if(!stopped&&epoch===current&&!stale){stale=e.status===409;pending.textContent=stale?'The report changed. Use Refresh report before asking again.':'';if(!stale)answers.append(el('p',e.message));}}
     finally{if(!stopped&&epoch===current){if(!stale)pending.textContent='';send.disabled=stale;}}
    };
   }catch(e){if(!stopped&&current===epoch){if([401,403].includes(e.status))draft=null;status.textContent=e.message+' Use Refresh report to try again.';}throw e;}
   finally{if(!stopped&&current===epoch)refresh.disabled=false;}
  }
  refresh.onclick=()=>load().catch(()=>{});await load();
 }
 return {start,stop:()=>stop()};
})();
