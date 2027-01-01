'use strict';
// Reuse the workspace's authenticated request function; never persist bearer tokens.
window.businessWorkspace = (() => {
  let epoch=0, loadVersion=0, api, model, rows=[], schemas={}, session={}, selected=null, source='simulated', reportVersion=0, collection='task', filterText='';
  let checkedAt=null, attentionOnly=false;
  const root=()=>document.getElementById('business');
  const loadingButtons=new WeakMap();
  const node=(tag,text,cls)=>{const n=document.createElement(tag);if(text!=null)n.textContent=text;if(cls)n.className=cls;return n;};
  const label=k=>k.replaceAll('_',' ').replace(/\b\w/g,c=>c.toUpperCase());
  const plural=k=>k==='opportunity'?'Opportunities':label(k)+'s';
  const kinds=()=>model==='management'?['account','contact','opportunity','pipeline','proposal','agreement','communication','issue','decision']:['team','member','project','task','milestone','allocation','requirement','artifact','change','deliverable','communication','decision','issue'];
  function button(parent,text,fn){const b=node('button',text);b.type='button';b.onclick=fn;parent.append(b);return b;}
  function show(parent,value){
    if(value===null||value===undefined){parent.append(node('span','Unavailable'));return;}
    if(Array.isArray(value)){if(!value.length)parent.append(node('p','None recorded.','fine'));value.forEach(v=>{const box=node('div',null,'evidence-item');show(box,v);parent.append(box);});return;}
    if(typeof value==='object'){const dl=node('dl');Object.entries(value).forEach(([k,v])=>{dl.append(node('dt',label(k)));const dd=node('dd');show(dd,v);dl.append(dd);});parent.append(dl);return;}
    parent.append(node('span',String(value)));
  }
  function stop(){epoch++;checkedAt=null;attentionOnly=false;selected=null;rows=[];filterText='';if(root())root().replaceChildren();}
  function status(text){const n=document.getElementById('business-status');if(n)n.textContent=text;}
  async function load(){
    const ticket=epoch, version=++loadVersion;status('Loading authorized records…');
    const actions=Array.from(root().querySelectorAll('button'));actions.forEach(b=>{if(!loadingButtons.has(b))loadingButtons.set(b,b.disabled);b.disabled=true;});
    try{const result=await api('business/records?source='+encodeURIComponent(source));if(ticket!==epoch||version!==loadVersion)return;
      checkedAt=new Date();rows=result.records;draw();status(rows.length+' authorized records · '+source);
    }catch(e){if(ticket===epoch&&version===loadVersion)status(e.message);}
    finally{if(ticket===epoch&&version===loadVersion)actions.forEach(b=>{b.disabled=loadingButtons.get(b);loadingButtons.delete(b);});}
  }
  async function start(request,workspace){
    stop();api=request;model=workspace;collection=model==='management'?'account':'task';const ticket=epoch;
    root().append(node('h1',model==='management'?'Business & clients':'Teams & projects'));
    const st=node('p','Connect to load your authorized planning records.');st.id='business-status';st.role='status';root().append(st);
    try{const data=await api('business/schema');if(ticket!==epoch)return;schemas=data.schemas;session=data;await load();}
    catch(e){if(ticket===epoch)status(e.message);}
  }
  function field(parent,key,spec,value,required,defs){
    const wrap=node('label',label(key));let control;const nullable=!!spec.anyOf?.some(s=>s.type==='null');
    if(spec.anyOf)spec=spec.anyOf.find(s=>s.type!=='null');
    if(spec.$ref){const sub=defs[spec.$ref.split('/').pop()];const group=node('fieldset');group.append(node('legend',label(key)));const children={};Object.entries(sub.properties).forEach(([k,s])=>children[k]=field(group,k,s,value?.[k],sub.required?.includes(k),defs));parent.append(group);return ()=>Object.fromEntries(Object.entries(children).map(([k,get])=>[k,get()]));}
    const refs={account_id:'account',team_id:'team',project_id:'project',milestone_id:'milestone',member_id:'member',communication_id:'communication',opportunity_id:'opportunity',proposal_id:'proposal',pipeline_id:'pipeline'};
    if(spec.enum||refs[key]||spec.type==='boolean'){
      control=node('select');if(nullable||refs[key])control.append(new Option(key==='pipeline_id'?'Standard pipeline':'Choose…',''));
      const options=refs[key]?rows.filter(r=>r.kind===refs[key]).map(r=>[r.id,r.data.name||r.data.title||r.data.principal||r.id]):(spec.enum||[false,true]).map(v=>[String(v),label(String(v))]);
      options.forEach(([v,t])=>control.append(new Option(t,v)));control.value=String(value??spec.default??'');
    }else{
      control=node(spec.type==='array'||(spec.maxLength||0)>500?'textarea':'input');
      if(control.tagName==='INPUT')control.type=spec.format==='date'?'date':spec.type==='number'||spec.type==='integer'?'number':'text';
      if(spec.format==='date-time')control.placeholder='2026-11-04T10:00:00+05:30';
      if(spec.type==='number')control.step='any';
      if(spec.minimum!=null)control.min=String(spec.minimum);if(spec.maximum!=null)control.max=String(spec.maximum);
      if(spec.maxLength)control.maxLength=spec.maxLength;
      control.value=Array.isArray(value??spec.default)?(value??spec.default).join('\n'):(value??spec.default??'');
      if(spec.type==='array')control.placeholder=key==='working_days'?'0 Monday through 6 Sunday; one per line':'One item per line';
    }
    control.id='planning-'+key;wrap.htmlFor=control.id;control.required=!!required&&!nullable;wrap.append(control);parent.append(wrap);
    return ()=>{if(nullable&&control.value==='')return null;if(!required&&control.value===''&&spec.type==='array')return undefined;if(spec.type==='boolean')return control.value==='true';if(spec.type==='array')return control.value.split('\n').map(s=>s.trim()).filter(Boolean).map(s=>spec.items?.type==='integer'?Number(s):s);if(['number','integer'].includes(spec.type))return Number(control.value);return control.value;};
  }
  function editor(kind,item=null){
    selected=item;const host=document.getElementById('business-editor');host.replaceChildren();host.append(node('h2',(item?'Edit ':'Create ')+label(kind)));
    const form=node('form'), grid=node('div',null,'business-form');const spec=schemas[kind],getters={};
    const personal=session.role==='EMPLOYEE';
    const store=personal?()=>item.store_id:field(grid,'store_id',{type:'string',...(session.stores.length?{enum:session.stores}:{})},item?.store_id||session.stores[0],true,{});
    Object.entries(spec.properties).filter(([k])=>!personal||k==='status').forEach(([k,s])=>getters[k]=field(grid,k,kind==='opportunity'&&k==='stage'?{enum:session.default_pipeline_stages,default:'enquiry'}:s,item?.data[k],spec.required?.includes(k),spec.$defs||{}));
    const reason=field(grid,'reason',{type:'string',maxLength:4000},'',true,{});form.append(grid);
    const save=node('button',item?'Save revision':'Create record','primary');save.type='submit';form.append(save);button(form,'Cancel',()=>host.replaceChildren());host.append(form);
    if(kind==='pipeline')host.append(node('p','Enter one stage per line using lowercase letters, digits and underscores. Start with enquiry and end with won. Lost is always available. Once used, stages are retained; create a new pipeline to change the process.','fine'));
    if(kind==='opportunity'){
      const pipeline=document.getElementById('planning-pipeline_id'),stage=document.getElementById('planning-stage');
      const updateStages=()=>{const value=stage.value;const chosen=rows.find(r=>r.id===pipeline.value&&r.kind==='pipeline');const options=chosen?[...chosen.data.stages,'lost']:session.default_pipeline_stages;stage.replaceChildren(...options.map(v=>new Option(label(v),v)));stage.value=options.includes(value)?value:'enquiry';};
      pipeline.onchange=updateStages;pipeline.disabled=!!item;updateStages();
      host.append(node('p','Choose the process when creating an enquiry. Existing opportunities retain their pipeline; stage changes are recorded in History.','fine'));
    }
    form.onsubmit=async e=>{e.preventDefault();const ticket=epoch;save.disabled=true;status('Saving…');
      try{const data={...(personal?item.data:{}),...Object.fromEntries(Object.entries(getters).map(([k,get])=>[k,get()]))};await api('business/records/'+kind+'/'+(item?.id||crypto.randomUUID()),{operation_id:crypto.randomUUID(),expected_version:item?.version||0,store_id:store(),source:item?.source||source,reason:reason(),data});if(ticket!==epoch)return;host.replaceChildren();await load();}
      catch(err){if(ticket===epoch)status(err.message);}finally{save.disabled=false;}
    };
    host.scrollIntoView({block:'start'});form.querySelector('input,select,textarea')?.focus();
  }
  async function inspect(title,path,body){const ticket=epoch,version=++reportVersion;status('Loading evidence…');try{const data=await api(path,body);if(ticket!==epoch||version!==reportVersion)return;const box=document.getElementById('business-insight');box.replaceChildren(node('h2',title));show(box,data);if(data.report_id)button(box,'Download report JSON',()=>{const url=URL.createObjectURL(new Blob([JSON.stringify(data,null,2)],{type:'application/json'}));const link=node('a');link.href=url;link.download='retailops-case-'+data.report_id+'.json';link.click();setTimeout(()=>URL.revokeObjectURL(url),1000);});status('Evidence loaded. Review before making changes.');}catch(e){if(ticket===epoch&&version===reportVersion)status(e.message);}}
  function caseForm(kind){
    const host=document.getElementById('business-editor');host.replaceChildren(node('h2',kind==='experiment'?'Mobile game A/B case study':'Olist delivery case study'));
    host.append(node('p','Separate analysis of your own CSV files. These files are not imported into retail records. Analysis reports are saved locally for your administrator account; raw CSV files are not retained.','lead'));
    const form=node('form'),grid=node('div',null,'business-form'),files={};
    const names=kind==='experiment'?['csv']:['orders_csv','items_csv','customers_csv','reviews_csv'];
    const hints={csv:'user_id, variant (control/treatment), exposed_on (YYYY-MM-DD), outcome (0/1)',orders_csv:'order_id, customer_id, order_status, order_purchase_timestamp, order_estimated_delivery_date, order_delivered_customer_date',items_csv:'order_id, order_item_id, price, freight_value',customers_csv:'customer_id, customer_state',reviews_csv:'review_id, order_id, review_score'};
    names.forEach(name=>{const wrap=node('label',label(name));const input=node('input');input.type='file';input.accept='.csv,text/csv';input.required=true;files[name]=input;wrap.append(input,node('small',hints[name]));grid.append(wrap);});
    if(kind==='olist')grid.append(node('p','Optional review columns: review_comment_message and review_creation_date. Local Portuguese/English keyword hints show topic mentions with quotations; unclear language is skipped. Mentions are not sentiment or confirmed complaints. Saved reports include short review excerpts and must stay private.'));
    const licence=field(grid,'licence_confirmation',{type:'string',maxLength:1000},'',true,{});const getters={};
    if(kind==='experiment'){
      grid.append(node('p','Optional guardrail: predeclare an adverse-event metric and include guardrail_outcome (0/1) for every user in the same outcome window. One means harm. Two-metric intervals adjust for multiple comparisons; they do not establish safety.'));
      getters.guardrail_metric=field(grid,'guardrail_metric',{anyOf:[{type:'string',maxLength:200},{type:'null'}]},null,false,{});
      grid.append(node('p','Optional prospective sample plan: supply both assumed rates (between 0 and 1) before inspecting outcomes. Leave both blank for no plan. This approximation is not a stopping rule.'));
      for(const key of ['planned_control_rate','planned_treatment_rate'])getters[key]=field(grid,key,{anyOf:[{type:'number',minimum:.000001,maximum:.999999},{type:'null'}]},null,false,{});
      getters.planned_power=field(grid,'planned_power',{type:'number',minimum:.5,maximum:.99,default:.8},.8,true,{});
      for(const [k,s] of Object.entries({as_of:{type:'string',format:'date'},outcome_days:{type:'integer',minimum:1,maximum:365,default:7},primary_metric:{type:'string',maxLength:200},expected_treatment_fraction:{type:'number',minimum:.001,maximum:.999,default:.5},randomized_assignment_verified:{type:'boolean',default:false},fixed_horizon_reached:{type:'boolean',default:false}}))getters[k]=field(grid,k,s,null,true,{});
    }
    const submit=node('button','Analyze supplied files','primary');form.append(grid,submit);host.append(form);
    form.onsubmit=async event=>{event.preventDefault();submit.disabled=true;const ticket=epoch,version=++reportVersion;
      const current=()=>ticket===epoch&&version===reportVersion&&document.getElementById('business-editor')===host&&host.contains(form);
      try{
      const body={licence_confirmation:licence(),...Object.fromEntries(Object.entries(getters).map(([k,get])=>[k,get()]))};
      for(const [k,input] of Object.entries(files)){const file=input.files[0];if(!file||file.size>1000000)throw new Error('Choose a CSV file under 1 MB for each table.');body[k]=await file.text();if(!current())return;}
      if(current())await inspect('Case-study evidence','business/cases/'+kind,body);
    }catch(e){if(current())status(e.message);}finally{submit.disabled=false;}};
    host.scrollIntoView({block:'start'});
  }
  async function savedReports(offset){
    const ticket=epoch,version=++reportVersion;status('Loading saved reports…');
    try{const data=await api('business/cases/reports?offset='+offset+'&limit=25');if(ticket!==epoch||version!==reportVersion)return;
      const host=document.getElementById('business-insight');host.replaceChildren(node('h2','Saved case reports'));
      host.append(node('p','Reports belong to your administrator account. External case studies remain separate from operational records.'));
      if(!data.reports.length)host.append(node('p','No saved case reports on this page.'));
      for(const report of data.reports){const row=node('article',null,'business-record');row.append(node('h3',label(report.kind)+' · '+report.created_at));button(row,'Open report',()=>inspect('Saved case-study evidence','business/cases/reports/'+report.id));host.append(row);}
      const pager=node('div',null,'business-controls');button(pager,'Previous reports',()=>savedReports(Math.max(0,offset-25))).disabled=offset===0;
      pager.append(node('span',data.total?((offset+1)+'–'+Math.min(offset+25,data.total)+' of '+data.total):'0 reports'));
      button(pager,'Next reports',()=>savedReports(offset+25)).disabled=offset+25>=data.total;host.append(pager);
      status('Saved reports loaded.');host.scrollIntoView({block:'start'});
    }catch(e){if(ticket===epoch&&version===reportVersion)status(e.message);}
  }
  function evidenceForm(){
    const host=document.getElementById('business-editor');host.replaceChildren(node('h2','Search communication evidence'));
    host.append(node('p','Find literal terms in authorized notes. Results quote source statements; they do not establish facts or create commitments.'));
    const form=node('form'),getQuery=field(form,'query',{type:'string',maxLength:200},'',true,{});
    const getProject=field(form,'project_id',{anyOf:[{type:'string'},{type:'null'}]},null,false,{});
    const submit=node('button','Search notes','primary');form.append(submit);host.append(form);
    async function page(body){
      const ticket=epoch,version=++reportVersion;status('Searching authorized notes…');
      try{const data=await api('business/evidence',body);if(ticket!==epoch||version!==reportVersion)return;
        const box=document.getElementById('business-insight');box.replaceChildren(node('h2','Communication evidence'));show(box,data);
        const pager=node('div',null,'business-controls');button(pager,'Previous matches',()=>page({...body,offset:Math.max(0,body.offset-25)})).disabled=body.offset===0;
        button(pager,'Next matches',()=>page({...body,offset:body.offset+25})).disabled=body.offset+25>=data.total;box.append(pager);status('Quoted evidence loaded. Review source statements before using them.');
      }catch(e){if(ticket===epoch&&version===reportVersion)status(e.message);}
    }
    form.onsubmit=async event=>{event.preventDefault();submit.disabled=true;try{await page({query:getQuery(),project_id:getProject(),source,offset:0,limit:25});}finally{submit.disabled=false;}};
    host.scrollIntoView({block:'start'});form.querySelector('input')?.focus();
  }
  function scenarioForm(item){
    const host=document.getElementById('business-editor');host.replaceChildren(node('h2','Capacity & pricing scenario'));
    host.append(node('p','Try delivery and staffing assumptions. This does not change the opportunity, assign staff or send a proposal. Prices and costs use the opportunity currency in minor units.','lead'));
    const form=node('form'),grid=node('div',null,'business-form'),getters={},spec=session.scenario_schema;
    for(const [key,s] of Object.entries(spec.properties)){
      if(key==='opportunity_id')continue;
      getters[key]=field(grid,key,s,key==='price_minor'?item.data.expected_minor:undefined,spec.required?.includes(key),{});
    }
    const submit=node('button','Review scenario','primary');form.append(grid,submit);host.append(form);
    form.onsubmit=async event=>{event.preventDefault();submit.disabled=true;try{await inspect('Opportunity scenario','business/scenario',{opportunity_id:item.id,...Object.fromEntries(Object.entries(getters).map(([k,get])=>[k,get()]))});}finally{submit.disabled=false;}};
    host.scrollIntoView({block:'start'});form.querySelector('input,select,textarea')?.focus();
  }
  function timeline(project){
    reportVersion++;
    const host=document.getElementById('business-insight');host.replaceChildren(node('h2',project.data.name+' · Milestones & deadlines'));
    host.append(node('p','Due dates, not an inferred execution schedule. The baseline remains '+project.data.baseline_due+'.','fine'));
    const items=rows.filter(r=>r.data.project_id===project.id&&['milestone','task','artifact','issue'].includes(r.kind)).sort((a,b)=>a.data.due.localeCompare(b.data.due));
    if(!items.length){host.append(node('p','No dated work recorded for this project.'));return;}
    const table=node('table'),head=node('thead'),heading=node('tr'),body=node('tbody');
    ['Due','Work','Owner','State','Dependencies'].forEach(text=>{const th=node('th',text);th.scope='col';heading.append(th);});head.append(heading);table.append(head,body);
    for(const item of items){const tr=node('tr');[item.data.due,item.data.name||item.data.title,item.data.owner||'Not recorded',label(item.data.status),(item.data.dependencies||[]).map(id=>rows.find(r=>r.id===id)?.data.title||'Restricted dependency').join(', ')||'None recorded'].forEach(value=>tr.append(node('td',value)));body.append(tr);}
    const wrap=node('div',null,'table-wrap');wrap.append(table);host.append(wrap);host.scrollIntoView({block:'start'});
  }
  function accountOverview(account){
    reportVersion++;
    const host=document.getElementById('business-insight');host.replaceChildren(node('h2',account.data.name+' · Account overview'));
    host.append(node('p','Source: '+account.source+'. Current loaded records in your access scope; hidden work is not counted. Refresh to obtain later revisions.','fine'));
    const facts=node('dl');for(const [name,value] of [['Owner',account.data.owner],['Renewal date',account.data.renewal],['Account ID',account.id]])facts.append(node('dt',name),node('dd',value??'Not recorded'));host.append(facts);
    const scoped=rows.filter(r=>r.store_id===account.store_id&&r.source===account.source);
    const projects=scoped.filter(r=>r.kind==='project'&&r.data.account_id===account.id),projectIds=new Set(projects.map(r=>r.id));
    const related=scoped.filter(r=>r.data.account_id===account.id||projectIds.has(r.data.project_id));
    const groups=[
      ['Active projects',projects.filter(r=>r.data.status==='active'),'baseline_due'],
      ['Approved promises',related.filter(r=>r.kind==='decision'&&r.data.status==='approved'),'due'],
      ['Meetings',related.filter(r=>r.kind==='communication'&&r.data.channel==='meeting'),'occurred_at'],
      ['Open issues',related.filter(r=>r.kind==='issue'&&r.data.status==='open'),'due'],
      ['Follow-ups',related.filter(r=>r.data.follow_up&&((r.kind==='communication'&&r.data.status==='open')||(r.kind==='opportunity'&&!['won','lost'].includes(r.data.stage)))),'follow_up']
    ];
    for(const [title,items,dateField] of groups){
      const section=node('section');section.append(node('h3',title+' · '+items.length));
      if(!items.length)section.append(node('p','None recorded in this source and access scope.','fine'));
      else{
        const table=node('table'),head=node('thead'),heading=node('tr'),body=node('tbody');
        ['Record','Owner',label(dateField),'State','Source ID / revision'].forEach(text=>{const th=node('th',text);th.scope='col';heading.append(th);});head.append(heading);table.append(head,body);
        for(const item of items){const tr=node('tr');[item.data.name||item.data.title||item.data.statement||label(item.kind),item.data.owner||item.data.lead||'Not recorded',item.data[dateField]??'Not recorded',label(item.data.status||item.data.stage||'Recorded'),item.id+' / '+item.version].forEach(value=>tr.append(node('td',value)));body.append(tr);}
        const wrap=node('div',null,'table-wrap');wrap.append(table);section.append(wrap);
      }host.append(section);
    }
    host.append(node('p','Dates are recorded plans and meeting timestamps, not actual delivery or a client-risk score. No messages or commitments are created.','fine'));
    host.tabIndex=-1;host.focus();host.scrollIntoView({block:'start'});status('Account overview loaded from authorized records.');
  }
  function needsReview(item){
    return model==='management' ? item.kind==='issue'&&item.data.status==='open'
      : item.kind==='task'&&item.data.status==='blocked';
  }
  function attention(host){
    if(!checkedAt)return;
    const management=model==='management', kind=management?'issue':'task';
    const scope=rows.filter(item=>item.kind===kind);
    const flagged=scope.filter(needsReview).sort((a,b)=>String(a.data.due||'~').localeCompare(b.data.due||'~'));
    const subject=management?'open issue':'blocked task';
    const heading=flagged.length?flagged.length+' '+subject+(flagged.length===1?'':'s')
      :scope.length?'No '+subject+'s recorded':'No '+plural(kind).toLowerCase()+' in scope';
    const first=flagged[0]?.data;
    const lead=node('div'), section=node('section',null,'work-finding');
    const when=checkedAt.toLocaleString('en-GB',{timeZone:'Asia/Kolkata',day:'numeric',month:'short',year:'numeric',hour:'2-digit',minute:'2-digit'});
    lead.append(node('p',label(source)+' · Checked '+when+' IST','work-label'),node('h2',heading));
    if(first){
      lead.append(node('p',[first.title||label(kind),first.owner?'Owner '+first.owner:null,first.due?'Due '+first.due:null].filter(Boolean).join(' · ')));
      button(lead,'Review '+subject+'s',()=>{
        collection=kind;filterText='';attentionOnly=true;draw();
        const result=document.getElementById('review-results');
        result.focus();result.scrollIntoView({block:'nearest'});
      });
    }else{
      lead.append(node('p',scope.length?'Checked the status of each authorized '+kind+' in this source.':'There are no authorized '+plural(kind).toLowerCase()+' to check for this source.'));
    }
    if(!scope.length){
      section.className+=' empty-check';
      section.append(lead);host.append(section);return;
    }
    const facts=node('dl');
    for(const [name,total] of [[management?'Accounts':'Projects',rows.filter(r=>r.kind===(management?'account':'project')).length],
      [plural(kind)+' checked',scope.length],[management?'Open':'Blocked',scope.length?flagged.length:'—']]){
      facts.append(node('dt',name),node('dd',total));
    }
    section.append(lead,facts);host.append(section);
  }
  function draw(){
    reportVersion++;
    const host=root();host.replaceChildren(node('h1',model==='management'?'Business & clients':'Teams & projects'));
    attention(host);
    const st=node('p');st.id='business-status';st.role='status';host.append(st);
    const controls=node('div',null,'business-controls');const sourceLabel=node('label','Record source'),select=node('select');select.id='business-source';sourceLabel.htmlFor=select.id;['simulated','operational','copied-unverified'].forEach(v=>select.append(new Option(label(v),v)));select.value=source;select.onchange=()=>{source=select.value;filterText='';checkedAt=null;attentionOnly=false;epoch++;rows=[];draw();load();};sourceLabel.append(select);controls.append(sourceLabel);
    button(controls,'Refresh',load);button(controls,'Planning insights',()=>inspect('Capacity, blockers & follow-ups','business/planning?source='+source));
    if(['ADMIN','MANAGEMENT','STORE_MANAGER','TEAM_LEAD'].includes(session.role))button(controls,'Search notes',evidenceForm);
    host.append(controls);
    if(session.role==='ADMIN'&&model==='management'){const cases=node('details',null,'business-cases');cases.append(node('summary','Case studies & saved reports'));const actions=node('div',null,'business-controls');button(actions,'Mobile game case study',()=>caseForm('experiment'));button(actions,'Olist case study',()=>caseForm('olist'));button(actions,'Saved case reports',()=>savedReports(0));cases.append(actions);host.append(cases);}
    const writable=kind=>['ADMIN','MANAGEMENT','STORE_MANAGER'].includes(session.role)||(session.role==='HR_ADMIN'&&kind==='member')||(session.role==='TEAM_LEAD'&&['project','task','milestone','allocation','communication','decision','change','deliverable','issue','requirement','artifact'].includes(kind));
    const create=node('div',null,'business-collection'),collectionLabel=node('label','View records'),picker=node('select');picker.id='business-collection';collectionLabel.htmlFor=picker.id;
    kinds().forEach(kind=>picker.append(new Option(plural(kind)+' · '+rows.filter(r=>r.kind===kind).length,kind)));picker.value=collection;
    picker.onchange=()=>{collection=picker.value;attentionOnly=false;filterText='';draw();document.getElementById('business-collection').focus();status('Showing '+label(collection).toLowerCase()+' records · '+source);};collectionLabel.append(picker);create.append(collectionLabel);
    if(writable(collection))button(create,'New '+label(collection),()=>editor(collection)).className='primary';host.append(create);
    const search=node('form',null,'business-search'),searchLabel=node('label','Find in '+plural(collection).toLowerCase()),query=node('input');
    query.type='search';query.id='business-filter';query.maxLength=200;query.value=filterText;query.placeholder='Name, owner or status';searchLabel.htmlFor=query.id;searchLabel.append(query);search.append(searchLabel);
    const submit=node('button','Find records');submit.type='submit';search.append(submit);
    if(attentionOnly)button(search,'Show all '+plural(collection).toLowerCase(),()=>{attentionOnly=false;filterText='';draw();document.getElementById('business-filter').focus();});
    if(filterText)button(search,'Clear search',()=>{filterText='';draw();document.getElementById('business-filter').focus();});
    search.onsubmit=e=>{e.preventDefault();filterText=query.value.trim();draw();document.getElementById('business-filter').focus();};search.hidden=!rows.some(r=>r.kind===collection);host.append(search);
    const edit=node('section');edit.id='business-editor';host.append(edit);
    const listing=node('div',null,'business-records');
    for(const kind of [collection]){
      const all=rows.filter(r=>r.kind===kind),needle=filterText.toLocaleLowerCase().replaceAll('_',' ');
      const records=all.filter(r=>!attentionOnly||needsReview(r)).filter(r=>!needle||['name','title','principal','owner','status','stage'].some(k=>String(r.data[k]??'').toLocaleLowerCase().replaceAll('_',' ').includes(needle)));
      const count=node('p',records.length+' of '+all.length+' '+plural(kind).toLowerCase()+' in this source and access scope.','fine');count.role='status';count.id='review-results';count.tabIndex=-1;
      if(attentionOnly)count.textContent+=(model==='management'?' Open issues only.':' Blocked tasks only.');
      listing.append(count);
      const section=node('section',null,'answer');section.append(node('h2',plural(kind)));
      if(!records.length)section.append(node('p',filterText?'No matching records. Clear the search or try a name, owner or status.':'No '+label(kind).toLowerCase()+' records in this source and your current access scope. '+(writable(kind)?'Use New '+label(kind)+' to add one.':'Choose another record type or ask your manager about access.'),'business-empty'));
      const board=kind==='task'&&records.length?node('div',null,'task-board'):null,columns={};
      if(board){if(attentionOnly)board.className+=' focused-board';for(const state of (attentionOnly?['blocked']:['backlog','in_progress','blocked','done'])){const column=node('section'),count=records.filter(r=>r.data.status===state).length;column.append(node('h3',label(state)+' · '+count));if(!count)column.append(node('p','No matching tasks','board-empty'));columns[state]=column;board.append(column);}section.append(board);}
      for(const item of records){const card=node('article',null,'business-record');card.append(node('h3',item.data.name||item.data.title||item.data.principal||item.data.statement||label(kind)),node('p',label(item.data.status||item.data.stage||item.data.method||'Recorded')+' · Revision '+item.version,'fine'));
        if(kind==='task'){
          const facts=node('dl',null,'task-facts');
          for(const [name,value] of [['Owner',item.data.owner],['Due',item.data.due],['Priority',item.data.priority?label(item.data.priority):null],['Estimate',item.data.estimate_hours==null?null:item.data.estimate_hours+' hours']])facts.append(node('dt',name),node('dd',value??'Not recorded'));
          card.append(facts);
        }
        const detail=node('details');detail.append(node('summary','View details'));show(detail,item.data);card.append(detail);
        if(writable(kind)||(session.role==='EMPLOYEE'&&kind==='task'))button(card,'Edit',()=>editor(kind,item));
        if(session.role!=='EMPLOYEE')button(card,'History',()=>inspect('Revision history','business/history/'+item.id));
        if(kind==='account')button(card,'Account overview',()=>accountOverview(item));
        if(kind==='project')button(card,'Recommend approach',()=>inspect('SEPM recommendation','business/recommend',item.data.brief));
        if(kind==='project')button(card,'Milestones & deadlines',()=>timeline(item));
        if(kind==='communication')button(card,'Review note candidates',()=>inspect('Source-linked candidates','business/communications/'+item.id+'/candidates'));
        if(kind==='opportunity'&&['ADMIN','MANAGEMENT','STORE_MANAGER'].includes(session.role))button(card,'Review capacity & pricing',()=>scenarioForm(item));
        (board?columns[item.data.status]:section).append(card);
      }listing.append(section);
    }
    host.append(listing);
    host.append(node('p','Only the selected source and authorized records were checked. Reviews never send messages, purchases or contracts.','fine'));
    const insight=node('section',null,'answer');insight.id='business-insight';host.append(insight);
  }
  return {start,stop};
})();
