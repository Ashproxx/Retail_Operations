'use strict';
// Read-only browser orchestration; the server remains the authority for scope and evidence.
window.retailFlow = (api, review) => {
  const el=(tag,text)=>{const n=document.createElement(tag);if(text!=null)n.textContent=text;return n;};
  const root=el('section');root.className='retail-flow';
  const heading=el('h2','Checking stock…');
  const context=el('p','Reading authorized stock positions');
  const lead=el('div');lead.className='flow-lead';
  const log=el('div');log.className='flow-log';
  const sample=el('p');sample.className='work-label';
  const stages=el('ol');stages.className='retail-flow-stages';
  const states=['Receive sales','Update stock','Analyse demand','Review decision'].map(title=>{
    const row=el('li'),heading=el('h3',title),text=el('p','Waiting for evidence');row.append(heading,text);stages.append(row);return text;
  });
  const status=el('p','Connect to read committed activity.');status.role='status';
  const result=el('div');result.className='retail-flow-result';
  lead.append(sample,heading,context,result,status);
  log.append(el('h3','Automatic checks'),stages);
  root.append(lead,log);
  let targetLabel='',completedThrough=null;
  let epoch=0,stopped=false,cached=null;
  const policy={lead_days:2,review_days:7,safety_units:0};
  function invalidate(message='Refreshing committed evidence…') {
    epoch++;result.replaceChildren();
    sample.textContent='Simulated stock';
    heading.textContent=message.startsWith('Apply')?'Filters changed':message.startsWith('Current')?'Stock unavailable':'Checking stock…';context.textContent='';states[0].textContent='Checking worker activity';states[1].textContent='Checking committed stock';states[2].textContent='Waiting for current evidence';states[3].textContent='No current decision';status.textContent=message;
  }
  function render(data,body) {
    result.replaceChildren();
    const success=data.status==='success';
    states[2].textContent=success?'Forecast ready · History through '+data.cutoff:'Forecast withheld';
    states[3].textContent=success?(data.suggested_units>0?'Suggested quantity needs human review':'No additional units suggested under this policy'):'Resolve the evidence gap first';
    status.textContent=success?'One item screened. A person must review the suggestion. No order placed.':data.reason;
    heading.textContent=success?(data.suggested_units>0?'Review '+data.suggested_units+' units':'No extra units suggested'):'Forecast on hold';
    const constrained=success&&data.stock_units===0&&data.suggested_units===0&&data.forecast_units===0;
    if(constrained){
      heading.textContent='Out of stock at close';
      states[3].textContent='Check missed demand before deciding. The policy suggests 0 units.';
    }
    if(!success&&completedThrough&&data.status==='insufficient_data'&&Number.isInteger(data.history_days)&&data.history_days<14){
      heading.textContent=data.history_days+' of 14 days recorded';
      status.textContent='A forecast requires 14 consecutive completed days through yesterday. No quantity suggested.';
    }
    context.textContent=targetLabel;
    const details=el('details');details.append(el('summary','Why this result?'));
    details.append(el('p','One lowest-stock candidate from the displayed sample, not a scan or ranking of the whole catalog.'),
      el('p','A 2-day lead time, 7-day review period and 0 safety units are editable assumptions, not an approved purchasing policy.'));
    if(success) {
      const measures=el('dl');measures.className='flow-units';
      for(const [title,value] of [['Prior close',data.stock_units],['Forecast sales',data.forecast_units],['Inbound',data.scheduled_inbound_units]]){
        const pair=el('div');
        pair.append(el('dt',title),el('dd',value==null?'Unknown':value.toLocaleString('en-IN',{maximumFractionDigits:2})));
        measures.append(pair);
      }
      result.append(measures,el('p',constrained?'Recorded sales can fall to zero when stock runs out. Demand is uncertain.':data.pre_arrival_shortfall?'A shortage is projected before arrival. Check the delivery date.':'No end-of-day shortage projected before arrival.'));
      details.append(el('p','Suggested quantity: '+data.suggested_units+' units'),
        el('p',data.forecast?.validation?.status==='horizon_evaluated'?'Checked against later simulated sales. Independent accuracy is unknown.':'Provisional scenario. Horizon validation is unavailable.'));
    }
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
    const scopeCount=summary.stock?.length??summary.stock_limit;
    completedThrough=summary.completed_through;
    sample.textContent=completedThrough?'Simulated stock · Through '+(summary.end<completedThrough?summary.end:completedThrough):'Simulated · '+summary.end+' · '+summary.freshness+' data';
    const stock=summary.stock_summary;
    const count=stock.known_pairs;
    const known=count===0||stock.known_units==null?null:stock.known_units;
    heading.textContent=known==null?'Stock is unknown':stock.low_stock_pairs+' low-stock '+(stock.low_stock_pairs===1?'position':'positions');
    context.textContent=known==null?'No opening balances were available.':known.toLocaleString('en-IN')+' known units'+(count!=null?' across '+count+' stock positions':'')+'.';
    states[0].textContent=completedThrough?'Completed sales through '+completedThrough:(summary.worker==='running'?'Worker reporting':'Worker offline or unconfirmed')+' · '+(summary.generation_state==='caught_up'?'All due slots recorded':summary.generation_state==='pending_slots'?'Slots pending':'Coverage unknown');
    states[1].textContent=known==null?'Balance unknown':stock.low_stock_pairs+' low-stock positions'+(summary.reorder_at!=null?' at or below '+summary.reorder_at+' units':'')+' · '+scopeCount+' displayed';
    const today=new Date(summary.now).toLocaleDateString('sv-SE',{timeZone:'Asia/Kolkata'});
    if(summary.end!==today||summary.source==='imported') {
      states[2].textContent='Current simulation analysis paused';states[3].textContent='No current decision';
      status.textContent='Choose a range ending today and All sources or Generated simulation for automatic screening. Historical and copied-only views are not current purchasing evidence.';return;
    }
    if(completedThrough && summary.generation_state==='pending_days'){
      states[2].textContent='Waiting for completed days';states[3].textContent='No current decision';
      status.textContent='Data is behind. Run local catch-up before reviewing a new quantity.';
      return;
    }
    const candidates=(summary.low_stock||[]).filter(row=>Number.isFinite(row.available)).sort((a,b)=>a.available-b.available||a.store_id.localeCompare(b.store_id)||a.sku_id.localeCompare(b.sku_id));
    if(!candidates.length) {
      states[2].textContent='No candidate in the displayed stock sample';states[3].textContent='No scenario prepared';
      status.textContent='No low-stock item in the '+scopeCount+' displayed positions. This is not a forecast of all products.';return;
    }
    const target=candidates[0],body={store_id:target.store_id,sku_id:target.sku_id,...policy};
    targetLabel=(target.name?target.name+' · ':'')+target.store_id+' / '+target.sku_id+' · '+target.available+(completedThrough?' at close':' on hand');
    context.textContent=targetLabel;
    const key=JSON.stringify([scope,summary.completed_through,summary.last_received,summary.last_success,summary.end,target,policy]);
    states[2].textContent='Checking completed history and forecasting demand…';states[3].textContent='Waiting for analysis';
    status.textContent='Automatically checking the lowest-stock candidate among the first '+summary.stock_limit+' displayed pairs: '+target.store_id+' / '+target.sku_id+'. Other products are not screened by this preview.';
    if(cached?.key===key){render(cached.data,body);return;}
    try {
      const data=await api('demo/replenishment',body);
      if(stopped||ticket!==epoch)return;
      cached={key,data};render(data,body);
    } catch(error) {
      if(stopped||ticket!==epoch)return;
      heading.textContent='Forecast unavailable';
      states[2].textContent='Analysis unavailable';states[3].textContent='No current decision';
      status.textContent=error.message+' Automatic screening will retry on refresh. No order was placed.';
    }
  }
  return {root,update,invalidate,stop(){stopped=true;epoch++;cached=null;root.remove();}};
};
