 'use strict';
window.dailyBriefing=(()=>{
 let stop=()=>{};
 const el=(tag,text)=>{const n=document.createElement(tag);if(text!=null)n.textContent=text;return n;};
 const evidence=(parent,rows)=>{const list=el('ul');for(const r of rows){const text=r.model_activity ? `${r.store_id} — ${r.command} · ${r.status} · ${r.source} · ${r.at}` : r.customer_id ? `${r.store_id} / ${r.customer_id} — ${r.command} · ${r.source} · revision ${r.revision} · ${r.at}` : r.command ? `${r.store_id} / ${r.sku_id} — ${r.command} · ${r.id} v${r.revision} · ${r.at}` : r.id ? `${r.title} — ${r.previous_status??'new'} → ${r.status??'not recorded'} · ${r.source} · ${r.id} v${r.version} · ${r.at}` : `${r.store} / ${r.sku}: ${r.units} units`;list.append(el('li',text));}parent.append(list);};
 async function start(api){
  stop();let stopped=false,epoch=0;
  const root=document.getElementById('daily-briefing');root.replaceChildren();
  stop=()=>{stopped=true;epoch++;root.replaceChildren();};
  const status=el('p','Loading yesterday’s report…'),content=el('div'),refresh=el('button','Refresh report');
  status.role='status';refresh.type='button';root.append(status,refresh,content);
  async function load(){const current=++epoch;content.replaceChildren();refresh.disabled=true;status.textContent='Loading yesterday’s report…';
   try{const data=await api('briefing');if(stopped||current!==epoch)return;
    status.textContent=data.date+' · '+data.timezone+' · Your authorized activity';
    content.append(el('h2','Retail activity'));
    const retail=data.retail;
    if(retail){
     content.append(el('p',retail.source+' · '+(retail.coverage==='complete'?'Complete trading-day coverage':'Incomplete coverage — totals unknown')));
     const list=el('dl');for(const [label,value] of [['Net sales',retail.net_paise==null?'Unknown':'INR '+(retail.net_paise/100).toLocaleString('en-IN',{minimumFractionDigits:2})],['Net units',retail.net_units??'Unknown'],['Returned units',retail.returned_units??'Unknown'],['Delivery movements',retail.deliveries??'Unknown']])list.append(el('dt',label),el('dd',String(value)));content.append(list);
     content.append(el('p',retail.coverage==='complete'?retail.low_stock.length+' generated pairs were low on stock at close.':'Complete generation before relying on yesterday’s totals.'));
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
    input.id='briefing-question';input.required=true;input.maxLength=2000;input.rows=2;label.htmlFor=input.id;input.placeholder='What work was recorded yesterday?';answers.setAttribute('aria-live','polite');
    form.append(label,input,send);content.append(el('h2','Understand yesterday'),el('p','Local evidence lookup: ask about sales, low stock, returns, deliveries, shopper reviews, saved predictions or recorded project work.'),form,answers);
    let stale=false;
    form.onsubmit=async event=>{event.preventDefault();const q=input.value.trim();if(!q||send.disabled||stale)return;send.disabled=true;
     try{const result=await api('briefing/ask',{question:q,report_id:data.report_id});if(stopped||epoch!==current)return;
      answers.append(el('h3',q),el('p',result.answer));if(result.evidence?.length)evidence(answers,result.evidence);
      answers.append(el('small',result.method+' · '+result.date));input.value='';
     }catch(e){if(!stopped&&epoch===current){stale=e.status===409;answers.append(el('p',stale?'The report changed. Use Refresh report before asking again.':e.message));}}
     finally{if(!stopped&&epoch===current)send.disabled=stale;}
    };
   }catch(e){if(!stopped&&current===epoch)status.textContent=e.message+' Use Refresh report to try again.';throw e;}
   finally{if(!stopped&&current===epoch)refresh.disabled=false;}
  }
  refresh.onclick=()=>load().catch(()=>{});await load();
 }
 return {start,stop:()=>stop()};
})();
