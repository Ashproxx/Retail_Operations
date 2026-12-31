'use strict';
(() => {
  const $ = id => document.getElementById(id);
  const el = (tag, text, cls) => { const n=document.createElement(tag); if(text!=null)n.textContent=text; if(cls)n.className=cls; return n; };
  const label = value => value.replaceAll('_',' ').replace(/\b\w/g,c=>c.toUpperCase());
  const display = value => value == null ? 'Not recorded' : typeof value==='number' ? value.toLocaleString('en-IN',{maximumFractionDigits:2}) : String(value);
  const returnToUnified=new URLSearchParams(location.search).get('workspace')==='unified';
  let emailLogin=false;
  let token='', model='models', busy=false, generation=0, session=crypto.randomUUID();
  let charts=[];
  const datasetTimers={},datasetRequests={};
  const titles={models:'Home',retail:'Retail Operations',employees:'Employee 360','employee-work':'Teams & Projects',management:'Business & Clients',datasets:'Datasets'};
  function clear(){ window.workflowViews.reset();window.modelReleases?.stop(); window.replenishmentActions?.stop(); window.dailyBriefing?.stop(); window.shopperWorkspace?.stop(); window.shopperHistory?.stop();window.shopperModels?.stop(); window.businessWorkspace?.stop(); Object.values(datasetTimers).forEach(clearTimeout);window.demoWorkspace?.stop(); charts.forEach(([chart,observer])=>{observer.disconnect();chart.dispose();});charts=[]; ['conversation','overview','context','search-results','dataset-products','dataset-employees'].forEach(id=>$(id).replaceChildren());$('search-name').value='';$('message').value='';session=crypto.randomUUID(); }
  function button(text, fn, parent, description){const b=el('button',text);b.type='button';b.onclick=fn;if(description)b.append(el('small',description));parent.append(b);return b;}
  function metric(parent, metrics){const wrap=parent.classList.contains('metrics')?parent:el('div',null,'metrics');for(const [k,v] of Object.entries(metrics||{})){const card=el('div',null,'metric');card.append(el('small',k),el('strong',display(v)));wrap.append(card);}if(wrap!==parent)parent.append(wrap);}
  function forecastEvidence(parent,data){
    if(data.forecast_metadata)table(parent,[data.forecast_metadata],'Forecast origin and version');
    const v=data.validation;if(!v)return;
    if(Array.isArray(v)){table(parent,v,'Forecast baseline validation');return;}
    parent.append(el('p',label(v.status)));
    table(parent,(v.selection||[]).map(r=>({model:r.model,...r.metrics})),'Horizon model selection');
    if(v.one_step_selection)table(parent,[{model:v.one_step_selection.model,mae:v.one_step_selection.mae,wape:v.one_step_selection.wape}],'One-step selection only');
    if(v.holdout)table(parent,[{training_end:v.holdout.training_end,first_target:v.holdout.targets[0],last_target:v.holdout.targets.at(-1),...v.holdout.metrics}],'Later horizon evaluation');
    if(v.intervals)table(parent,[{nominal_coverage:v.nominal_coverage,...v.intervals}],'Interval evaluation');
    table(parent,(v.calibration||[]).map(f=>({training_end:f.training_end,first_target:f.targets[0],last_target:f.targets.at(-1)})),'Calibration windows');
  }
  function table(parent,rows,title){if(!rows?.length)return;const wrap=el('div',null,'table-wrap'),t=el('table');wrap.tabIndex=0;wrap.role='region';wrap.setAttribute('aria-label',title);t.append(el('caption',title));const keys=Object.keys(rows[0]),head=el('thead'),tr=el('tr');keys.forEach(k=>{const th=el('th',label(k));th.scope='col';tr.append(th);});head.append(tr);t.append(head);const body=el('tbody');rows.forEach(row=>{const tr=el('tr');keys.forEach(k=>tr.append(el('td',display(row[k]))));body.append(tr);});t.append(body);wrap.append(t);parent.append(wrap);}
  async function api(path,body){const requestToken=token;const r=await fetch('/api/'+path,{method:body?'POST':'GET',headers:{Authorization:'Bearer '+token,...(body?{'Content-Type':'application/json'}:{})},body:body?JSON.stringify(body):undefined,cache:'no-store'});if(!r.ok){if(r.status===401&&requestToken===token){token='';if(emailLogin)location.replace('/login');else view();}const errorBody=await r.json().catch(()=>({}));const error=new Error(((path.startsWith('business/')||path.startsWith('demo/actions')||path.startsWith('demo/models')||path.startsWith('briefing')||path.startsWith('retail/shopper'))&&typeof errorBody.detail==='string')?errorBody.detail:r.status===403?'Your access role does not permit this information.':r.status===401?'Connect with a valid temporary token.':r.status===422?'Please choose a valid option or refine your question.':'The workspace could not complete this request. Try again.');error.status=r.status;throw error;}return r.json();}
  function chart(parent,v){if(!window.echarts)return;const n=el('div',null,'chart');n.role='img';n.setAttribute('aria-label',v.title);parent.append(n);const c=echarts.init(n,'dark');const pie=['pie','doughnut'].includes(v.type),heat=v.type==='heatmap',horizontal=v.type==='horizontal_bar';const option={backgroundColor:'transparent',animation:false,color:['#f2f4f7','#b8c0ce','#8792a5','#d3d9e2','#67748a','#a1abba'],tooltip:{trigger:pie||heat?'item':'axis',renderMode:'richText'},legend:{bottom:0,type:'scroll'},grid:{left:65,right:25,top:30,bottom:70},aria:{enabled:true}};
    if(pie)option.series=[{type:'pie',radius:v.type==='doughnut'?['35%','65%']:'65%',data:v.labels.map((name,i)=>({name,value:v.datasets[0].values[i]}))}];
    else if(heat){option.xAxis={type:'category',data:v.labels};option.yAxis={type:'category',data:v.datasets.map(d=>d.label)};const data=v.datasets.flatMap((d,y)=>d.values.flatMap((value,x)=>value==null?[]:[[x,y,value]]));option.visualMap={min:0,max:Math.max(1,...data.map(x=>x[2])),orient:'horizontal',bottom:0,calculable:true,inRange:{color:['#303842','#8792a5','#f2f4f7']}};delete option.legend;option.series=[{type:'heatmap',data}];}
    else{option.xAxis=horizontal?{type:'value'}:{type:'category',data:v.labels};option.yAxis=horizontal?{type:'category',data:v.labels}:{type:'value'};option.series=v.datasets.map(d=>({name:d.label,data:d.values,type:['line','area','multi_line'].includes(v.type)?'line':'bar',...(v.type==='area'?{areaStyle:{}}:{}),...(v.type==='stacked_bar'?{stack:'total'}:{}),connectNulls:false}));}
    c.setOption(option);const observer=new ResizeObserver(()=>c.resize());observer.observe(n);charts.push([c,observer]);parent.append(el('p',v.interpretation,'interpretation'));
  }
  function render(data,question){const turn=el('section',null,'turn');if(question)turn.append(el('p',question,'user-message'));const box=el('div',null,'answer');box.append(el('div',titles[model]+' · POC / SYNTHETIC','answer-label'),el('p',data.summary||'Authorized source records.','summary'));metric(box,data.metrics);if(data.profile){const grid=el('div',null,'profile-grid');for(const [name,fields] of Object.entries(data.profile)){const sec=el('section',null,'profile-section'),dl=el('dl');sec.append(el('h3',name));for(const [key,value] of Object.entries(fields))dl.append(el('dt',label(key)),el('dd',display(value)));sec.append(dl);grid.append(sec);}box.append(grid);}
    if(data.visualization)chart(box,data.visualization);table(box,data.table,'Source results');table(box,data.staffing,'Store staffing snapshot');if(data.groups){const details=el('details');details.append(el('summary','Workforce distributions'));for(const [name,values] of Object.entries(data.groups))table(details,Object.entries(values).map(([group,count])=>({group,count})),label(name));box.append(details);}
    (data.findings||[]).forEach(f=>box.append(el('p',f,'finding')));const choices=el('div',null,'choices');(data.choices||[]).forEach(c=>button(c.label,()=>ask('',{action:'select',value:c.value},c.label),choices,c.description));if(data.more_results)box.append(el('p','Showing the first 50 matches. Narrow by name, location or department.','fine'));(data.actions||[]).forEach(a=>button(a.label,()=>ask('',{action:a.action,value:a.value},a.label),choices));if(data.workspace)button('Open '+titles[data.workspace.slice(1)],()=>navigate(data.workspace),choices);box.append(choices);
    const evidence=el('details');evidence.append(el('summary','Source and method'));evidence.append(el('p',data.source||$('source-label').textContent));if(data.evidence)for(const [k,v] of Object.entries(data.evidence))evidence.append(el('p',label(k)+': '+(typeof v==='object'?v.label:display(v))));forecastEvidence(evidence,data);if(data.request_id)evidence.append(el('p','Request reference: '+data.request_id));box.append(evidence);turn.append(box);$('conversation').append(turn);
    if(data.context){$('context').replaceChildren();for(const key of ['location','period','categories','group','filters']){const value=data.context[key];if(value && (typeof value!=='object'||Object.keys(value).length))$('context').append(el('span',key==='period'?value.label:key==='filters'?Object.entries(value).map(([k,v])=>label(k)+': '+v).join(' · '):Array.isArray(value)?value.join(', '):label(String(value))));}}
    turn.scrollIntoView({behavior:window.matchMedia('(prefers-reduced-motion: reduce)').matches?'instant':'smooth',block:'start'});
  }
  async function ask(message,extra={},shown=message){if(busy)return;if(!token){$('connection').showModal();return;}const epoch=generation,workspace=model;busy=true;$('send').disabled=true;$('send').textContent='…';try{const data=await api(workspace+'/chat',{session_id:session,message,...extra});if(epoch===generation)render(data,shown);}catch(e){if(epoch===generation)render({summary:e.message},shown);}finally{busy=false;$('send').disabled=false;$('send').textContent='↑';}}
  async function loadDataset(kind,offset=0,automatic=false){
    const epoch=generation,box=$('dataset-'+kind);
    clearTimeout(datasetTimers[kind]);
    if(automatic&&typeof document!=='undefined'&&(box.contains(document.activeElement)||box.querySelector('details[open]'))){
      datasetTimers[kind]=setTimeout(()=>loadDataset(kind,offset,true),30000);
      return;
    }
    const request=datasetRequests[kind]=(datasetRequests[kind]||0)+1;
    let delay=30000,live=false;
    const heading=kind==='products'?'Product catalog':'Employees';
    box.setAttribute('aria-busy','true');
    try{
      const data=await api('datasets/'+kind+'?offset='+offset);
      if(epoch!==generation||request!==datasetRequests[kind])return;
      live=!!data.live;
      charts=charts.filter(([c,o])=>{if(box.contains(c.getDom())){o.disconnect();c.dispose();return false;}return true;});
      box.replaceChildren(el('h3',data.title||heading),el('p',data.source+' · SYNTHETIC','answer-label'));
      const metrics={...data.metrics};
      if(data.live&&kind==='employees'&&metrics.Employees===metrics['Unknown attendance'])metrics['On duty']=null;
      metric(box,metrics);
      const note=data.as_of?data.note.replace(data.as_of,window.workflowViews.stamp(data.as_of)):data.note;
      box.append(el('p',note,'finding'));
      if(typeof window!=='undefined')window.workflowViews.record(kind,data);
      const entries=Object.entries(data.groups);
      if(data.live&&entries.length===1&&entries[0][0]==='Unknown'){
        box.append(el('p','All attendance records are unknown for this date.','fine'));
      } else if(entries.length){chart(box,{type:'pie',title:data.chart_title,labels:entries.map(([k])=>k),datasets:[{values:entries.map(([,v])=>v)}],interpretation:data.chart_title});
        const details=el('details');details.append(el('summary','View chart counts'));table(details,entries.map(([group,count])=>({group,count})),data.chart_title);box.append(details);}
      else box.append(el('p','No chart data is available for your authorized scope.','fine'));
      table(box,data.rows,'Dataset records');
      if(data.total!==null&&data.rows.length){const pager=el('div',null,'dataset-pager');const start=data.rows.length?data.offset+1:0;
        pager.append(el('span',start+'–'+(data.offset+data.rows.length)+' of '+data.total));
        const prev=button('Previous',()=>loadDataset(kind,Math.max(0,offset-data.limit)),pager);prev.disabled=offset===0;
        const next=button('Next',()=>loadDataset(kind,offset+data.limit),pager);next.disabled=offset+data.limit>=data.total;box.append(pager);}
    }catch(e){if(epoch===generation&&request===datasetRequests[kind]){if(typeof window!=='undefined')window.workflowViews.record(kind,null);box.replaceChildren(el('h3',heading),el('p',e.message+' Data could not be refreshed.','fine'));delay=60000;live=true;}}
    finally{if(epoch===generation&&request===datasetRequests[kind]){box.removeAttribute('aria-busy');if(live&&token)datasetTimers[kind]=setTimeout(()=>loadDataset(kind,offset,true),delay);}}
  }
  async function loadDatasets(){
    await Promise.all(['products','employees'].map(kind=>loadDataset(kind)));
    if(!token)throw new Error('Connect with a valid temporary token.');
    $('dataset-access').textContent='Only records allowed by your access role are shown.';
  }
  async function discover(){window.modelReleases?.start(api,model);window.replenishmentActions?.start(api,model);if(model==='models')return window.dailyBriefing.start(api);window.shopperModels?.start(api,model);window.shopperHistory?.start(api,model);window.shopperWorkspace?.start(api,model);if(['employee-work','management'].includes(model))return window.businessWorkspace.start(api,model);if(model==='datasets'){window.demoWorkspace?.start(api,model);return loadDatasets();}window.demoWorkspace?.start(api,model);const epoch=generation,workspace=model;if(!['retail','employees'].includes(workspace))return;const data=await api(workspace+'/options');if(epoch!==generation)return;if(workspace==='retail')$('source-label').textContent=data.source||'Source information unavailable';$('date-label').textContent=data.date_range?'Sales history · '+data.date_range.join(' — '):'Authorized HR snapshot';$('employee-search').hidden=workspace!=='employees'||!data.can_view_profiles;if(workspace==='employees'){const overview=await api('employees/overview');if(epoch===generation){$('overview').replaceChildren();metric($('overview'),overview.metrics);}}}
  function navigate(path){if(location.pathname!==path)history.pushState({},'',path);view();}
  function view(){const previousModel=model;generation++;clear();model=location.pathname.slice(1)||'models';if(!titles[model])model='models';document.title=titles[model]+' · RetailOps AI';$('breadcrumb').textContent='Workspace / '+titles[model];document.querySelectorAll('[data-nav]').forEach(n=>{n.classList.toggle('current',n.dataset.nav===model);if(n.dataset.nav===model)n.setAttribute('aria-current','page');else n.removeAttribute('aria-current');});$('main').dataset.view=model;const active=['retail','employees'].includes(model);$('selector').hidden=model!=='models';$('coming').hidden=true;$('business').hidden=!['employee-work','management'].includes(model);if(!$('business').hidden){if(token)discover();else $('business').textContent='Connect to open your planning workspace.';}$('datasets').hidden=model!=='datasets';$('workspace').hidden=!active;$('connect').hidden=!!token;$('disconnect').hidden=!token;$('employee-search').hidden=true;$('date-label').textContent='Connect to your authorized records';if(active){$('workspace-title').textContent=titles[model];$('workspace-kicker').textContent=model==='retail'?'01 / RETAIL INTELLIGENCE':'02 / PEOPLE INTELLIGENCE';$('workspace-description').textContent=model==='retail'?'Check stock and inspect the sales behind a decision.':'Check attendance and search the authorized roster.';$('source-label').textContent=model==='retail'?'Connect to load source information':'POC · Navi Mumbai Employee Dataset';$('assistant-label').textContent=titles[model]+' assistant';$('starters').replaceChildren();(model==='retail'?['How were sales?','Show latest sales','Which store has highest delivery delays?','Who is competing with us?']:['Show staffing','Show employees','Who works night shifts?']).forEach(q=>button(q,()=>ask(q),$('starters')));if(token)discover().catch(e=>render({summary:e.message}));}else{$('future-title').textContent=titles[model];$('future-description').textContent=model==='employee-work'?'Project, task and workload intelligence will become available when the required data and workflows are implemented.':'A planned executive workspace bringing together validated operational insights. This model is not active yet.';}if(model==='models'){if(token)window.dailyBriefing.start(api).catch(()=>{});else $('daily-briefing').textContent='Connect to see yesterday’s authorized activity report.';}if(model==='datasets'){$('dataset-access').textContent=token?'Loading authorized records…':'Connect to view your authorized datasets.';for(const kind of ['products','employees'])$('dataset-'+kind).replaceChildren(el('h3',kind==='products'?'Product catalog':'Employees'),el('p','Connect using the button above to load this dataset.','fine'));if(token){window.demoWorkspace?.start(api,model);loadDatasets().catch(()=>{});}}window.scrollTo(0,0);if(previousModel!==model){$('main').getAnimations().forEach(animation=>animation.cancel());if(!window.matchMedia('(prefers-reduced-motion: reduce)').matches)$('main').animate([{opacity:0,transform:'translateY(12px)'},{opacity:1,transform:'translateY(0)'}],{duration:280,easing:'ease-out'});}}
  document.addEventListener('click',event=>{const a=event.target.closest('a');if(a&&a.origin===location.origin&&titles[a.pathname.slice(1)]&&!event.ctrlKey&&!event.metaKey&&!event.shiftKey){event.preventDefault();if(a.hash&&a.pathname===location.pathname)return;if(returnToUnified&&a.pathname==='/models'){location.assign('/models');return;}navigate(a.pathname+a.hash);}});window.addEventListener('popstate',()=>{
    if(location.pathname!=='/'+model)view();
  });
  $('connect').onclick=()=>{$('connection-error').textContent='';$('connection').showModal();};$('close-dialog').onclick=()=>{$('token').value='';$('connection').close();};$('disconnect').onclick=async()=>{if(emailLogin){await fetch('/api/auth/logout',{method:'POST'});location.replace('/login');return;}token='';view();};
  $('connection-form').onsubmit=async event=>{event.preventDefault();token=$('token').value.trim();try{await discover();$('token').value='';$('connection').close();$('connect').hidden=true;$('disconnect').hidden=false;}catch(e){token='';generation++;clear();$('connection-error').textContent=e.message;}};
  $('ask-form').onsubmit=event=>{event.preventDefault();const text=$('message').value.trim();if(text){if(token)$('message').value='';ask(text);}};$('message').onkeydown=event=>{if(event.key==='Enter'&&!event.shiftKey){event.preventDefault();$('ask-form').requestSubmit();}};
  $('reset').onclick=()=>{generation++;clear();if(token)discover().catch(e=>render({summary:e.message}));};
  let searchSequence=0;
  $('search-form').onsubmit=async event=>{event.preventDefault();if(!token)return;const epoch=generation,request=++searchSequence;try{const data=await api('employees/search?q='+encodeURIComponent($('search-name').value.trim()));if(epoch!==generation||request!==searchSequence)return;$('search-results').replaceChildren();data.choices.forEach(c=>button(c.label,()=>ask('',{action:'select',value:c.value},c.label),$('search-results'),c.description));if(!data.choices.length)$('search-results').append(el('p','No matching authorized employees. Try a partial name.'));}catch(e){if(epoch===generation&&request===searchSequence)$('search-results').textContent=e.message;}};
  fetch('/api/auth/session',{cache:'no-store'}).then(async r=>{if(r.status===401){location.replace('/login');return;}const data=await r.json();emailLogin=!!data.enabled;if(emailLogin){token='cookie-session';$('disconnect').textContent='Sign out';}view();}).catch(()=>{view();});
})();

if(document.cookie.includes("retailops_csrf=")) document.getElementById("account-security").hidden=false;
