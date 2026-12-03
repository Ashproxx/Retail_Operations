'use strict';
// Read-only browser orchestration; the server remains the authority for scope and evidence.
window.retailFlow = (api, review) => {
  const el=(tag,text)=>{const n=document.createElement(tag);if(text!=null)n.textContent=text;return n;};
  const root=el('section');root.className='retail-flow';
  root.append(el('h2','From sales to stock decisions'),el('p','SIMULATED · The local worker records activity. While this page is open, refresh checks one visible low-stock item and prepares a read-only scenario. No purchase is placed.'));
  const stages=el('ol');stages.className='retail-flow-stages';
  const states=['Receive sales','Update stock','Analyse demand','Review decision'].map(title=>{
    const row=el('li'),heading=el('h3',title),text=el('p','Waiting for evidence');row.append(heading,text);stages.append(row);return text;
  });
  const status=el('p','Connect to read committed activity.');status.role='status';
  const result=el('div');result.className='retail-flow-result';
  root.append(stages,status,result);
  let epoch=0,stopped=false,cached=null;
  const policy={lead_days:2,review_days:7,safety_units:0};
  function invalidate(message='Refreshing committed evidence…') {
    epoch++;result.replaceChildren();states[0].textContent='Checking worker activity';states[1].textContent='Checking committed stock';states[2].textContent='Waiting for current evidence';states[3].textContent='No current decision';status.textContent=message;
  }
  function render(data,body) {
    result.replaceChildren();
    const success=data.status==='success';
    states[2].textContent=success?'Forecast ready · History through '+data.cutoff:'Analysis withheld: insufficient evidence';
    states[3].textContent=success?(data.suggested_units>0?'Suggested quantity needs human review':'No additional units suggested under this policy'):'Resolve the evidence gap first';
    status.textContent=success?'Read-only analysis ready. No order or approval recorded.':data.reason;
    result.append(el('h3',body.store_id+' / '+body.sku_id),el('p','One lowest-stock candidate from the displayed sample, not a scan or ranking of the whole catalog.'),el('p','Preview assumptions: 2-day lead time + 7-day review period; 0 safety units. These are editable demonstration assumptions, not an approved purchasing policy.'));
    if(success) {
      result.append(el('p','Suggested quantity: '+data.suggested_units+' units'),
        el('p','Yesterday’s closing stock: '+data.stock_units+' units · Forecast recorded sales: '+Number(data.forecast_units).toLocaleString('en-IN',{maximumFractionDigits:2})+' units · Scheduled inbound: '+data.scheduled_inbound_units+' units.'),
        el('p',data.pre_arrival_shortfall?'Projected shortage before arrival: review delivery timing.':'No projected end-of-day shortage before arrival under these assumptions.'));
      result.append(el('p',data.forecast?.validation?.status==='horizon_evaluated'?'Forecast checked on a later historical window of simulated sales; this is not independent real-world accuracy.':'Limited forecast evidence: horizon validation is unavailable. Treat this as a provisional scenario.'));
    }
    const details=el('details');details.append(el('summary','Why this result?'));
    const evidence=el('dl');
    const fields={cutoff:data.cutoff,known_at:data.known_at,history_days:data.history_days,
      model:data.forecast?.model,model_version:data.forecast?.version,policy_version:data.policy_version,
      validation_status:data.forecast?.validation?.status,holdout_mae_units:data.forecast?.validation?.holdout?.metrics?.mae,
      ledger_sha256:data.ledger_sha256,history_sha256:data.forecast?.series_sha256};
    for(const [key,value] of Object.entries(fields))evidence.append(el('dt',key.replaceAll('_',' ')),el('dd',value??'Unavailable'));
    details.append(evidence);if(data.formula)details.append(el('p',data.formula));
    (data.limitations||[]).forEach(line=>details.append(el('p',line)));result.append(details);
    (data.forecast?.limitations||[]).forEach(line=>details.append(el('p',line)));
    const button=el('button','Review assumptions and calculation');button.type='button';button.onclick=()=>review(body);result.append(button);
  }
  async function update(summary,scope) {
    const ticket=++epoch;result.replaceChildren();
    states[0].textContent=(summary.worker==='running'?'Worker reporting activity':'Worker stopped or heartbeat unavailable')+' · Last committed run: '+(summary.last_success||'Unavailable');
    if(summary.generation_note)states[0].textContent+=' · '+summary.generation_note;
    states[1].textContent=(summary.stock_summary.known_units??'Unknown')+' known units · '+summary.stock_summary.low_stock_pairs+' low-stock pairs · '+summary.freshness+' data';
    const today=new Date(summary.now).toLocaleDateString('en-CA',{timeZone:'Asia/Kolkata'});
    if(summary.end!==today||summary.source==='imported') {
      states[2].textContent='Current simulation analysis paused';states[3].textContent='No current decision';
      status.textContent='Choose a range ending today and All sources or Generated simulation for automatic screening. Historical and copied-only views are not current purchasing evidence.';return;
    }
    const candidates=(summary.low_stock||[]).filter(row=>Number.isFinite(row.available)).sort((a,b)=>a.available-b.available||a.store_id.localeCompare(b.store_id)||a.sku_id.localeCompare(b.sku_id));
    if(!candidates.length) {
      states[2].textContent='No candidate in the displayed stock sample';states[3].textContent='No scenario prepared';
      status.textContent='No low-stock candidate among the first '+summary.stock_limit+' displayed pairs. This is not a forecast of all products or proof that no replenishment is needed.';return;
    }
    const target=candidates[0],body={store_id:target.store_id,sku_id:target.sku_id,...policy};
    const key=JSON.stringify([scope,summary.last_received,summary.last_success,summary.end,target,policy]);
    states[2].textContent='Checking completed history and forecasting demand…';states[3].textContent='Waiting for analysis';
    status.textContent='Automatically checking the lowest-stock candidate among the first '+summary.stock_limit+' displayed pairs: '+target.store_id+' / '+target.sku_id+'. Other products are not screened by this preview.';
    if(cached?.key===key){render(cached.data,body);return;}
    try {
      const data=await api('demo/replenishment',body);
      if(stopped||ticket!==epoch)return;
      cached={key,data};render(data,body);
    } catch(error) {
      if(stopped||ticket!==epoch)return;
      states[2].textContent='Analysis unavailable';states[3].textContent='No current decision';
      status.textContent=error.message+' Automatic screening will retry on refresh. No order was placed.';
    }
  }
  return {root,update,invalidate,stop(){stopped=true;epoch++;cached=null;root.remove();}};
};
