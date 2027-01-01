'use strict';
window.demoWorkspace = (() => {
  let stop = () => {}, enabled;
  const el = (tag,text) => {const n=document.createElement(tag);if(text!=null)n.textContent=text;return n;};
  const table = (parent,rows,title) => {
    const details=el('details'),summary=el('summary',title);details.append(summary);
    if(!rows.length)details.append(el('p','No records in this selection. Coverage may be unknown.'));
    else {const wrap=el('div'),t=el('table');wrap.className='table-wrap';wrap.tabIndex=0;wrap.role='region';wrap.setAttribute?.('aria-label',title);const head=t.createTHead().insertRow();
      Object.keys(rows[0]).forEach(k=>{const th=el('th',k.replaceAll('_',' '));th.scope='col';head.append(th);});
      const body=t.createTBody();rows.forEach(row=>{const tr=body.insertRow();Object.values(row).forEach(v=>tr.insertCell().textContent=v==null?'Unknown':typeof v==='number'?v.toLocaleString('en-IN',{maximumFractionDigits:2}):typeof v==='object'?JSON.stringify(v):String(v));});wrap.append(t);details.append(wrap);}
    parent.append(details);
  };
  async function start(api,model) {
    stop();let stopped=false,timer,epoch=0,delay=30000;const charts=[];
    const root=el('section');root.className='answer';root.id='live-demo';
    let reviewPolicy=()=>{};
    const flow=model==='retail'&&window.retailFlow?window.retailFlow(api,body=>reviewPolicy(body)):null;
    const heading=el('h2','Daily operations'),banner=el('p','SIMULATED DEMO DATA — Asia/Kolkata'),status=el('p');status.role='status';
    banner.className='badge';root.append(banner,heading,status);
    const attendance=el('div');
    if(flow)root.append(flow.root);
    if(model==='employees')root.append(attendance);
    const audit=document.getElementById('record-audit');
    stop=()=>{stopped=true;epoch++;clearTimeout(timer);flow?.stop();charts.forEach(c=>c.dispose());root.remove();if(model==='datasets'&&audit)audit.hidden=true;};
    if(!['models','retail','employees','datasets'].includes(model))return;
    try { enabled ??= (await fetch('/api/demo/enabled',{cache:'no-store'})).ok; } catch {return;}
    if(stopped||!enabled)return;
    if(model==='retail'||model==='employees'){
      document.getElementById('source-label').textContent=model==='retail'?'SIMULATED DEMO · copied source provenance unverified':'SIMULATED DEMO · synthetic staff';
      document.getElementById('workspace-description').textContent=model==='retail'?'Explore retained sales history and simulated operations. Daily operations shows current stock and freshness.':'Check attendance separately from employment status.';
    }
    if(model==='datasets'&&audit){audit.hidden=false;audit.open=false;}
    const host={retail:'retail-operations',employees:'staff-activity',datasets:'record-audit'}[model];
    document.getElementById(host||'main').append(root);
    const form=el('form'),preset=el('select'),from=el('input'),to=el('input'),store=el('select'),category=el('select'),source=el('select'),sku=el('input');
    from.type=to.type='date';
    [['today','Today'],['yesterday','Yesterday'],['7','Last 7 days'],['30','Last 30 days'],['custom','Custom']].forEach(([v,t])=>{const o=el('option',t);o.value=v;preset.append(o);});
    [['all','All sources'],['generated','Generated simulation'],['imported','Copied / unverified']].forEach(([v,t])=>{const o=el('option',t);o.value=v;source.append(o);});
    source.value='generated';
    [store,category].forEach(s=>{const o=el('option','All');o.value='';s.append(o);});
    const add=(label,node)=>{const l=el('label',label);l.append(node);form.append(l);};
    add('Period',preset);add('From',from);add('Through',to);
    if(model!=='employees'){add('Store',store);add('Category',category);add('Source',source);add('SKU (optional)',sku);}
    const apply=el('button','Apply / refresh');form.append(apply);form.className='demo-filters';
    const controls=el('details'),filterLabel=el('summary','Filter activity');
    controls.className='activity-controls';
    if(model==='models')root.append(form);
    else{controls.append(filterLabel,form);root.append(controls);}
    const summary=el('div'),history=el('div'),auditHistory=el('div');
    summary.className='activity-summary';history.className='activity-history';auditHistory.className='activity-audit';
    root.append(summary,history,auditHistory);
    const pager=el('button','Next records'),exportButton=el('button','Export displayed records'),runs=el('button','Run / import history');
    runs.hidden=true;root.append(pager,exportButton);if(model!=='employees')root.append(runs);
    if(model==='retail') {
      const panel=el('details'),title=el('summary','Plan replenishment'),planning=el('form'),output=el('div'),notice=el('p');
      notice.role='status';planning.className='demo-filters';
      panel.append(title,el('p','Review one simulated store and product using yesterday’s closing stock. Enter a lead time, review period and fixed safety buffer. No order is placed.'));
      panel.className='replenishment-plan';
      const fields={};
      for(const [name,label,min,max] of [['store_id','Store ID'],['sku_id','SKU'],['lead_days','Lead time (days)',1,30],['review_days','Review period (days)',1,30],['safety_units','Safety buffer (units)',0,100000]]) {
        const input=el('input'),wrapper=el('label',label);input.required=true;
        if(min!=null){input.type='number';input.min=min;input.max=max;input.step=1;}
        else {input.type='text';input.maxLength=128;}
        wrapper.append(input);planning.append(wrapper);fields[name]=input;
      }
      const calculate=el('button','Calculate suggestion');planning.append(calculate);panel.append(planning,notice,output);root.append(panel);
      let calculation=0;
      planning.oninput=()=>{calculation++;calculate.disabled=false;output.replaceChildren();notice.textContent='Inputs changed. Calculate again to review this policy.';};
      reviewPolicy=body=>{for(const [key,value] of Object.entries(body))fields[key].value=String(value);planning.oninput();panel.open=true;panel.scrollIntoView({block:'nearest'});fields.lead_days.focus();};
      planning.onsubmit=async e=>{
        e.preventDefault();const request=++calculation;calculate.disabled=true;output.replaceChildren();notice.textContent='Checking stock and completed history…';
        const body=Object.fromEntries(Object.entries(fields).map(([k,v])=>[k,v.type==='number'?Number(v.value):v.value.trim()]));
        try {
          const data=await api('demo/replenishment',body);if(stopped||request!==calculation)return;
          notice.textContent=data.status==='success'?'Suggested quantity: '+data.suggested_units+' units. Review before ordering.':data.reason;
          output.append(el('p','SIMULATED · Closing date '+data.cutoff+' · Policy '+data.policy_version));
          if(data.status==='success') {
            table(output,[{stock_units:data.stock_units,forecast_units:data.forecast_units,safety_units:data.policy.safety_units,scheduled_inbound_units:data.scheduled_inbound_units,target_units:data.target_units}],'Quantity calculation');
            output.append(el('p',data.formula),el('p',data.pre_arrival_shortfall?'Potential shortage before a new order arrives. Review delivery timing.':'No projected end-of-day shortage before arrival; intraday availability is not guaranteed.'));
            table(output,data.trajectory,'Daily forecast and stock projection');table(output,data.orders,'Existing simulated deliveries');table(output,data.history,'Completed sales history');
            table(output,[{model:data.forecast.model,version:data.forecast.version,cutoff:data.forecast.cutoff,history_sha256:data.forecast.series_sha256,ledger_sha256:data.ledger_sha256,known_at:data.known_at}],'Source and method');
          }
          if(data.status==='success'&&window.modelReleases){const review=el('button','Review forecast version');review.type='button';review.onclick=()=>{window.workflowViews?.show('models');window.modelReleases.offer(body);};output.append(review);table(output,[data.forecast.release||{status:'baseline'}],'Active forecast version');if(data.forecast.data_drift)table(output,[data.forecast.data_drift],'Input drift check');}
          if(data.status==='success'&&window.replenishmentActions){const save=el('button','Review as a saved decision');save.type='button';save.onclick=()=>{window.workflowViews?.show('decisions');window.replenishmentActions.offer(body);};output.append(save);}
          data.limitations.forEach(line=>output.append(el('p',line)));
        }catch(error){if(!stopped&&request===calculation)notice.textContent=error.message;}
        finally{if(!stopped&&request===calculation)calculate.disabled=false;}
      };
    }
    let cursor=model==='employees'?'':0,rows=[],params='',loadedOptions=false,pageRequest=0;
    const dateString=d=>d.toISOString().slice(0,10);
    function range() {
      if(preset.value==='custom')return;
      const today=new Date(new Date().toLocaleString('en-US',{timeZone:'Asia/Kolkata'}));
      const end=new Date(Date.UTC(today.getFullYear(),today.getMonth(),today.getDate()));
      if(preset.value==='yesterday')end.setUTCDate(end.getUTCDate()-1);
      const begin=new Date(end);if(['7','30'].includes(preset.value))begin.setUTCDate(begin.getUTCDate()-Number(preset.value)+1);
      from.value=dateString(begin);to.value=dateString(end);
    }
    if(model!=='models')preset.value='7';
    range();preset.onchange=range;
    from.oninput=to.oninput=()=>{preset.value='custom';};
    let dirty=false, browsing=false, mayReadShifts=false;
    form.oninput=()=>{
      dirty=true;epoch++;clearTimeout(timer);pager.disabled=exportButton.disabled=true;
      status.textContent='Filters changed. Apply to check this selection.';
      filterLabel.textContent='Filters · Changes not yet applied';
      flow?.invalidate('Apply the new filters to check stock.');
      history.replaceChildren();summary.replaceChildren();charts.splice(0).forEach(c=>c.dispose());
    };
    function query(){return new URLSearchParams({start:from.value,end:to.value,store:store.value,category:category.value,source:source.value,sku:sku.value}).toString();}
    async function page(current) {
      const request=++pageRequest;pager.disabled=true;exportButton.disabled=true;
      const data=await api('demo/'+(model==='employees'?'staff':'events')+'?'+params+'&after='+encodeURIComponent(cursor));
      if(stopped||current!==epoch||request!==pageRequest)return;
      rows=data.rows;cursor=data.next;history.replaceChildren();table(history,rows,model==='employees'?'Shift and attendance details':'Transactions and stock movements');
      exportButton.disabled=false;
      pager.disabled=rows.length<50;
      if(data.page_summary)summary.replaceChildren(el('p','Displayed shifts · '+Object.entries(data.page_summary).map(([key,count])=>key+' '+count).join(' · ')));
      if (browsing){
        const first=el('button','Back to first records');
        first.onclick=()=>refresh(true);
        history.append(first,el('p','Reviewing a saved page. Return to the first records to resume refresh.'));
      }
    }
    function trend(parent,data,key,label) {
      table(parent,data.map(row=>({[key]:row[key],units:row.units,net_INR:row.net_paise==null?null:row.net_paise/100})),label+' values');if(!window.echarts||!data.length)return;
      const node=el('div');node.className='chart';node.setAttribute('aria-label',label);node.role='img';parent.append(node);
      const chart=echarts.init(node,'dark',{width:node.clientWidth||640});charts.push(chart);
      chart.setOption({backgroundColor:'transparent',color:['#c8c8c6'],animation:false,aria:{enabled:true},tooltip:{trigger:'axis',renderMode:'richText'},grid:{left:8,right:16,bottom:24,top:35,containLabel:true},
        xAxis:{type:'category',axisLabel:{hideOverlap:true},data:data.map(r=>r[key])},
        yAxis:{type:'value',name:'Net INR',nameLocation:'end',nameTextStyle:{align:'left'},axisLabel:{formatter:value=>value.toLocaleString('en-IN',{notation:'compact',maximumFractionDigits:1})}},
        series:[{type:'bar',barMaxWidth:54,data:data.map(r=>r.net_paise==null?null:r.net_paise/100)}]});
    }
    async function refresh(manual=false) {
      if(stopped)return;
      clearTimeout(timer);
      if(!manual && (dirty||browsing))return;
      if(!manual && (root.contains?.(document.activeElement)||root.querySelector?.('.activity-history details[open], .activity-summary details[open], .flow-lead details[open]'))){
        timer=setTimeout(refresh,delay);return;
      }
      dirty=browsing=false;
      range();
      const current=++epoch, prior=params;params=query();cursor=model==='employees'?'':0;
      if(prior!==params){
        charts.splice(0).forEach(c=>c.dispose());summary.replaceChildren();history.replaceChildren();
      }
      flow?.invalidate();
      pageRequest++;rows=[];pager.disabled=true;exportButton.disabled=true;
      status.textContent='Reading committed records…';
      try {
        if(model!=='employees') {
          const data=await api('demo/summary?'+params);if(stopped||current!==epoch)return;
          flow?.update(data,params);
          charts.splice(0).forEach(c=>c.dispose());summary.replaceChildren();
          const format=window.workflowViews?.stamp||String;
          status.textContent=data.completed_through
            ? 'Simulated through '+data.completed_through+' · '+(data.generation_state==='caught_up'?'All completed days loaded':'Catch-up needed')
            : (data.worker==='running'?'Worker reporting':'Worker offline or unconfirmed')+' · '+data.freshness+' · Last run '+format(data.last_success);
          filterLabel.textContent='Filters · '+[data.start===data.end?data.end:data.start+' – '+data.end,store.value,category.value,sku.value,source.options?.[source.selectedIndex]?.text].filter(Boolean).join(' · ');
          const notes=el('details');notes.append(el('summary','Worker, sources and assumptions'),
            el('p','Last event '+format(data.last_received)+(data.completed_through?' · Last import '+format(data.last_success):' · Next slot '+format(data.next_due))),
            el('p',data.generation_note),el('p',data.revenue_definition));
          const money=v=>v==null?'Unknown':'₹'+(v/100).toLocaleString('en-IN',{maximumFractionDigits:2});
          const measures=el('dl');measures.className='activity-totals';
          for(const [label,value] of [['Net sales',money(data.totals.net_paise)],['Net units',data.totals.units],['Orders',data.totals.orders],['Returns',data.totals.returned_units]]) {
            const pair=el('div');pair.append(el('dt',label),el('dd',value??'Unknown'));measures.append(pair);
          }
          summary.append(measures);
          if(data.completed_through){
            const days=data.daily.length;
            summary.append(el('p',days+' recorded sales '+(days===1?'date':'dates')+' in this selection. Today is excluded. Missing amounts stay unknown.'));
          }
          if(!data.completed_through)summary.append(el('p','Today '+money(data.today.net_paise)+' / yesterday at this time '+money(data.yesterday_elapsed.net_paise)),el('p',data.comparison));
          data.warnings.forEach(w=>notes.append(el('p',w)));summary.append(notes);
          trend(summary,data.daily,'day','Daily net revenue');trend(summary,data.monthly,'month','Monthly net revenue');
          table(summary,data.seasonal_overlay,'Monthly category factors — simulation assumptions');table(summary,data.events,'Dated campaign annotations');
          table(summary,data.stock,'Stock through '+(data.completed_through&&data.completed_through<data.end?data.completed_through:format(data.stock_as_of))+' · First 100 positions');table(summary,data.low_stock,'Low stock within displayed pairs');
          summary.append(el('p','Known stock: '+(data.stock_summary.known_units??'Unknown')+' units across '+data.stock_summary.known_pairs+' pairs; '+(data.stock_summary.catalog_pairs-data.stock_summary.known_pairs)+' pairs have unknown stock. Low stock: '+data.stock_summary.low_stock_pairs+' pairs. Select a store / SKU to inspect movements below.'));
          if(!loadedOptions){data.stores.forEach(v=>{const o=el('option',v);o.value=v;store.append(o);});data.categories.forEach(v=>{const o=el('option',v);o.value=v;category.append(o);});loadedOptions=true;}
          runs.hidden=!data.can_review_runs;
        } else {
          const data=await api('datasets/employees?summary_only=true');
          if(stopped||current!==epoch)return;
          window.workflowViews.attendance(attendance,data);
          mayReadShifts=data.can_view_shifts===true;
          controls.hidden=pager.hidden=exportButton.hidden=!mayReadShifts;
          filterLabel.textContent='Shift records · '+from.value+' – '+to.value;
          status.textContent=mayReadShifts?'The current count covers the roster. Filters apply to shift records only.':'Summary access only. Individual shift records are restricted.';
          if(!mayReadShifts){history.replaceChildren();summary.replaceChildren();delay=30000;return;}
        }
        await page(current);delay=30000;
      } catch(error) {if(!stopped&&current===epoch){if(model==='employees'){
          if([401,403].includes(error.status)){attendance.replaceChildren();history.replaceChildren();summary.replaceChildren();}
          controls.hidden=pager.hidden=exportButton.hidden=!mayReadShifts;
        }
        status.textContent=error.message+' Display may be stale.';flow?.invalidate('Current evidence unavailable. Refresh to retry; previous decisions are hidden.');delay=Math.min(delay*2,300000);}}
      finally {if(!stopped&&current===epoch)timer=setTimeout(refresh,delay);}
    }
    form.onsubmit=e=>{e.preventDefault();refresh(true);};
    pager.onclick=async()=>{
      clearTimeout(timer);const current=epoch;browsing=true;
      try{await page(current);}
      catch(e){
        if(!stopped&&current===epoch){
          status.textContent=e.message+' Could not load the next records. Try again.';
          pager.disabled=false;
        }
      }
    };
    runs.onclick=async()=>{runs.disabled=true;try{const data=await api('demo/runs');if(!stopped){auditHistory.replaceChildren();table(auditHistory,data.rows,'Run/import history — first 50, API cursor available');}}catch(e){if(!stopped)status.textContent=e.message;}finally{if(!stopped)runs.disabled=false;}};
    exportButton.onclick=()=>{const blob=new Blob([JSON.stringify(rows,null,2)],{type:'application/json'});const url=URL.createObjectURL(blob),a=el('a');a.href=url;a.download='simulated-demo-records.json';a.click();setTimeout(()=>URL.revokeObjectURL(url),1000);};
    const resize=()=>charts.forEach(c=>{if(c.getDom().clientWidth)c.resize({width:'auto'});});window.addEventListener('resize',resize);
    if(model==='retail')window.workflowViews?.retail(resize);
    if(model==='datasets'&&audit)audit.ontoggle=resize;
    const previousStop=stop;stop=()=>{previousStop();window.removeEventListener('resize',resize);if(model==='datasets'&&audit)audit.ontoggle=null;};
    refresh();
  }
  return {start,stop:()=>stop()};
})();
