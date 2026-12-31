const assert=require('node:assert/strict');
const fs=require('node:fs');
const vm=require('node:vm');
const source=fs.readFileSync('app/enterprise/static/business.js','utf8');
class Element {
  constructor(tag,text=''){this.tagName=tag.toUpperCase();this.textContent=text;this.children=[];this.value='';}
  append(...children){this.children.push(...children);}
  replaceChildren(...children){this.children=children;}
  scrollIntoView(){}
  focus(){}
  contains(child){return flatten(this).includes(child);}
  querySelector(){return null;}
  querySelectorAll(tag){return flatten(this).filter(n=>n.tagName===tag.toUpperCase());}
}
const root=new Element('section');root.id='business';
const flatten=n=>[n,...n.children.flatMap(flatten)];
const find=text=>flatten(root).find(n=>n.textContent===text);
const byId=id=>flatten(root).find(n=>n.id===id);
const ctx=vm.createContext({window:{},document:{getElementById:byId,createElement:tag=>new Element(tag)},
  Option:class extends Element{constructor(text,value){super('option',text);this.value=value;}},
  crypto:{randomUUID:()=> 'test-operation'},Date,console});
vm.runInContext(source,ctx);
const schema={schemas:{task:{properties:{project_id:{type:'string'},title:{type:'string'},status:{enum:['backlog','in_progress','done']},owner:{type:'string'}}},member:{properties:{principal:{type:'string'}}}},role:'EMPLOYEE',stores:['S1']};
const item={id:'t1',kind:'task',store_id:'S1',source:'simulated',version:1,data:{project_id:'private-parent',title:'My task',status:'backlog',owner:'me'}};
const member={id:'m1',kind:'member',data:{principal:'me'},version:1};
let pending=[],writes=[];
const api=(path,body)=>{
  if(path==='business/schema')return Promise.resolve(schema);
  if(body){writes.push({path,body});if(path!=='business/evidence')return Promise.resolve({});}
  return new Promise((resolve,reject)=>pending.push({resolve,reject}));
};
const tick=()=>new Promise(setImmediate);
(async()=>{
  const starting=ctx.window.businessWorkspace.start(api,'employee-work');await tick();
  pending.shift().resolve({records:[item,member]});await starting;
  assert(find('Backlog · 1'));assert(find('Done · 0'));assert(find('Not recorded'));
  const searchRecords=()=>flatten(root).find(n=>n.className==='business-search').onsubmit({preventDefault(){}});
  byId('business-filter').value='  MY TASK  ';searchRecords();
  assert(find('My task'));assert(find('1 of 1 tasks in this source and access scope.'));
  byId('business-filter').value='missing';searchRecords();
  assert(!find('My task'));assert(find('0 of 1 tasks in this source and access scope.'));
  assert(find('No matching records. Clear the search or try a name, owner or status.'));assert(!find('New Task'));
  find('Clear search').onclick();assert(find('My task'));assert.equal(byId('business-filter').value,'');
  const abandonedInsight=find('Planning insights').onclick();
  byId('business-filter').value='my task';searchRecords();
  pending.shift().resolve({summary:'Outdated planning evidence'});await abandonedInsight;
  assert(!find('Outdated planning evidence'));find('Clear search').onclick();
  assert(!find('New Task'));assert(!find('History'));
  assert.equal(flatten(root).filter(n=>n.textContent==='Edit').length,1);
  find('Edit').onclick();
  assert(byId('planning-status'));assert(!byId('planning-project_id'));assert(!byId('planning-owner'));
  byId('planning-status').value='in_progress';byId('planning-reason').value='Started work';
  const saving=flatten(byId('business-editor')).find(n=>n.tagName==='FORM').onsubmit({preventDefault(){}});await tick();
  assert.deepEqual(JSON.parse(JSON.stringify(writes[0].body.data)),{...item.data,status:'in_progress'});
  assert.equal(writes[0].body.expected_version,1);
  pending.shift().resolve({records:[{...item,version:2}]});await saving;
  const progressRefresh=find('Refresh').onclick();
  pending.shift().resolve({records:[{...item,data:{...item.data,status:'in_progress',estimate_hours:0}}]});await progressRefresh;
  byId('business-filter').value='In Progress';searchRecords();
  assert(find('My task'));assert(find('In Progress · 1'));assert(find('0 hours'));
  find('Clear search').onclick();
  const oldEvidence=find('Planning insights').onclick(),refreshed=find('Refresh').onclick();
  pending[1].resolve({records:[item]});await refreshed;
  pending[0].resolve({summary:'Before refresh'});await oldEvidence;pending=[];
  assert(!find('Before refresh'));
  const older=find('Refresh').onclick(),newer=find('Refresh').onclick();
  pending[1].resolve({records:[{...item,data:{...item.data,title:'Newest'}}]});await newer;
  pending[0].resolve({records:[item]});await older;pending=[];
  assert(find('Newest'));assert(!find('My task'));
  byId('business-filter').value='newest';searchRecords();assert(find('Newest'));
  const filteredRefresh=find('Refresh').onclick();pending.shift().resolve({records:[item]});await filteredRefresh;
  assert(!find('My task'));assert.equal(byId('business-filter').value,'newest');find('Clear search').onclick();
  const stale=find('Refresh').onclick(),current=find('Refresh').onclick();
  pending[1].resolve({records:[item]});await current;
  pending[0].reject(new Error('Stale failure'));await stale;pending=[];
  assert(!find('Stale failure'));
  const failure1=find('Refresh').onclick(),failure2=find('Refresh').onclick();
  assert(find('Refresh').disabled);
  pending[1].reject(new Error('Latest failure'));await failure2;
  pending[0].reject(new Error('Older failure'));await failure1;pending=[];
  assert(!find('Refresh').disabled);assert(find('Latest failure'));
  byId('business-source').value='operational';byId('business-source').onchange();
  assert(!find('My task'));assert(find('Refresh').disabled);assert.equal(byId('business-filter').value,'');
  pending.shift().resolve({records:[]});await tick();
  assert(!find('Refresh').disabled);
  byId('business-source').value='simulated';byId('business-source').onchange();
  pending.shift().resolve({records:[item]});await tick();
  const late=find('Refresh').onclick();ctx.window.businessWorkspace.stop();
  pending.shift().resolve({records:[item]});await late;
  assert.equal(root.children.length,0);
  schema.role='MANAGEMENT';
  const project={id:'p1',kind:'project',version:1,data:{name:'Project',baseline_due:'2026-12-01',brief:{}}};
  const timelineRows=[project,
    {id:'late',kind:'milestone',version:1,data:{project_id:'p1',name:'Later milestone',due:'2026-11-20',status:'planned'}},
    {...item,data:{...item.data,project_id:'p1',due:'2026-11-10',dependencies:[]}},
    {id:'other',kind:'milestone',version:1,data:{project_id:'another',name:'Other project',due:'2026-11-01',status:'planned'}}];
  const restart=ctx.window.businessWorkspace.start(api,'employee-work');await tick();
  pending.shift().resolve({records:timelineRows});await restart;
  assert(!find('Other project'));assert(!find('New Project'));assert(find('New Task'));
  byId('business-collection').value='project';byId('business-collection').onchange();
  assert(find('New Project'));assert(!find('New Task'));
  find('Milestones & deadlines').onclick();
  const table=flatten(byId('business-insight')).find(n=>n.tagName==='TBODY');
  assert.deepEqual(table.children.map(r=>r.children[0].textContent),['2026-11-10','2026-11-20']);
  assert(!flatten(byId('business-insight')).some(n=>n.textContent==='Other project'));
  schema.role='ADMIN';
  const business=ctx.window.businessWorkspace.start(api,'management');await tick();
  pending.shift().resolve({records:[]});await business;
  find('Mobile game case study').onclick();
  assert(byId('planning-guardrail_metric'));assert(!byId('planning-guardrail_metric').required);
  assert(!byId('planning-planned_control_rate').required);assert.equal(byId('planning-planned_power').value,.8);
  const startFileRead=()=>{
    find('Mobile game case study').onclick();
    let resolve,reject;
    const reading=new Promise((yes,no)=>{resolve=yes;reject=no;});
    flatten(byId('business-editor')).find(n=>n.type==='file').files=[{size:100,text:()=>reading}];
    const submitted=flatten(byId('business-editor')).find(n=>n.tagName==='FORM').onsubmit({preventDefault(){}});
    return {resolve,reject,submitted};
  };
  const writeCount=writes.length;
  const abandonedFile=startFileRead();find('Search notes').onclick();
  abandonedFile.resolve('fixture');await abandonedFile.submitted;assert.equal(writes.length,writeCount);
  const abandonedError=startFileRead();find('Search notes').onclick();
  abandonedError.reject(new Error('Old file failure'));await abandonedError.submitted;assert(!find('Old file failure'));
  const supersededFile=startFileRead();const newerReports=find('Saved case reports').onclick();
  pending.shift().resolve({reports:[],total:0});await newerReports;
  supersededFile.resolve('fixture');await supersededFile.submitted;assert.equal(writes.length,writeCount);
  const failedFile=startFileRead();failedFile.reject(new Error('File could not be read'));await failedFile.submitted;
  assert(find('File could not be read'));assert(!find('Analyze supplied files').disabled);assert.equal(writes.length,writeCount);
  find('Mobile game case study').onclick();
  flatten(byId('business-editor')).find(n=>n.type==='file').files=[{size:1000001,text:()=>{throw new Error('Oversized file must not be read');}}];
  await flatten(byId('business-editor')).find(n=>n.tagName==='FORM').onsubmit({preventDefault(){}});
  assert(find('Choose a CSV file under 1 MB for each table.'));assert.equal(writes.length,writeCount);
  const disconnectedFile=startFileRead();ctx.window.businessWorkspace.stop();
  disconnectedFile.resolve('fixture');await disconnectedFile.submitted;
  assert.equal(writes.length,writeCount);assert.equal(root.children.length,0);
  const reconnectCases=ctx.window.businessWorkspace.start(api,'management');await tick();
  pending.shift().resolve({records:[]});await reconnectCases;
  const validFile=startFileRead();validFile.resolve('fixture');await validFile.submitted;
  assert.equal(writes.at(-1).path,'business/cases/experiment');assert.equal(writes.at(-1).body.csv,'fixture');
  find('Search notes').onclick();byId('planning-query').value='Stock';
  const searching=flatten(byId('business-editor')).find(n=>n.tagName==='FORM').onsubmit({preventDefault(){}});
  pending.shift().resolve({matches:[{passage:'<script>Untrusted note</script>'}],total:26});await searching;
  assert.equal(writes.at(-1).body.source,'simulated');assert.equal(writes.at(-1).body.offset,0);
  assert(find('<script>Untrusted note</script>'));assert(find('Previous matches').disabled);
  const more=find('Next matches').onclick();pending.shift().resolve({matches:[],total:26});await more;
  assert.equal(writes.at(-1).body.offset,25);assert(find('Next matches').disabled);
  const staleSearch=find('Previous matches').onclick();
  const listing=find('Saved case reports').onclick();
  pending[1].resolve({reports:[{id:'r1',kind:'experiment',created_at:'2026-11-05'}],total:26,offset:0,limit:25});await listing;
  pending[0].resolve({matches:[{passage:'Late search'}],total:1});await staleSearch;pending=[];
  assert(!find('Late search'));
  assert(find('Previous reports').disabled);assert(!find('Next reports').disabled);
  const next=find('Next reports').onclick();
  pending.shift().resolve({reports:[{id:'r26',kind:'olist',created_at:'2026-11-04'}],total:26,offset:25,limit:25});await next;
  assert(find('Next reports').disabled);assert(!find('Previous reports').disabled);
  assert(find('26–26 of 26'));
  const opening=find('Open report').onclick(),relisting=find('Saved case reports').onclick();
  pending[1].resolve({reports:[],total:0,offset:0,limit:25});await relisting;
  pending[0].resolve({case_study:'Late report'});await opening;pending=[];
  assert(find('Saved case reports'));assert(!find('Late report'));
  const lateReport=find('Saved case reports').onclick();ctx.window.businessWorkspace.stop();
  pending.shift().resolve({reports:[{id:'r1',kind:'experiment',created_at:'2026-11-05'}],total:26});await lateReport;
  assert.equal(root.children.length,0);
  schema.default_pipeline_stages=['enquiry','qualification','proposal','negotiation','won','lost'];
  schema.schemas.opportunity={properties:{pipeline_id:{anyOf:[{type:'string'},{type:'null'}]},stage:{type:'string',default:'enquiry'}}};
  const customPipeline={id:'flow',kind:'pipeline',version:1,data:{name:'Custom process',stages:['enquiry','discovery','won']}};
  const pipelines=ctx.window.businessWorkspace.start(api,'management');await tick();
  pending.shift().resolve({records:[customPipeline]});await pipelines;
  byId('business-collection').value='opportunity';byId('business-collection').onchange();find('New Opportunity').onclick();
  assert.deepEqual(byId('planning-stage').children.map(n=>n.value),schema.default_pipeline_stages);
  byId('planning-pipeline_id').value='flow';byId('planning-pipeline_id').onchange();
  assert.deepEqual(byId('planning-stage').children.map(n=>n.value),['enquiry','discovery','won','lost']);
  byId('planning-stage').value='discovery';byId('planning-pipeline_id').value='';byId('planning-pipeline_id').onchange();
  assert.equal(byId('planning-stage').value,'enquiry');
  const existingOpportunity={id:'op',kind:'opportunity',store_id:'S1',source:'simulated',version:1,data:{title:'Existing enquiry',pipeline_id:'flow',stage:'discovery'}};
  const refreshPipelines=find('Refresh').onclick();pending.shift().resolve({records:[customPipeline,existingOpportunity]});await refreshPipelines;
  find('Edit').onclick();assert.equal(byId('planning-pipeline_id').disabled,true);assert.equal(byId('planning-stage').value,'discovery');
  const record=(kind,id,data,extra={})=>({kind,id,data,version:1,store_id:'S1',source:'simulated',...extra});
  const accountRows=[
    record('account','client',{name:'Client overview fixture',owner:'manager',renewal:null}),
    record('project','project',{name:'Active delivery',account_id:'client',status:'active',lead:'lead',baseline_due:'2026-12-01'}),
    record('project','closed-project',{name:'Closed delivery',account_id:'client',status:'completed'}),
    record('decision','promise',{project_id:'project',statement:'<b>Approved scope</b>',status:'approved'}),
    record('decision','candidate',{project_id:'project',statement:'Unapproved scope',status:'candidate'}),
    record('communication','meeting',{account_id:'client',channel:'meeting',occurred_at:'2026-11-10T10:00:00+05:30',status:'open',follow_up:'2026-11-12'}),
    record('communication','closed-meeting',{account_id:'client',channel:'meeting',status:'closed',follow_up:'2026-11-11'}),
    record('issue','issue',{account_id:'client',title:'Open escalation',status:'open'}),
    record('issue','resolved',{account_id:'client',title:'Resolved escalation',status:'resolved'}),
    record('opportunity','open-enquiry',{account_id:'client',title:'Open enquiry',stage:'enquiry',follow_up:'2026-11-15'}),
    record('opportunity','won-enquiry',{account_id:'client',title:'Won enquiry',stage:'won',follow_up:'2026-11-15'}),
    record('issue','unrelated',{account_id:'another',title:'Other account issue',status:'open'}),
    record('issue','other-source',{account_id:'client',title:'Other source issue',status:'open'},{source:'operational'}),
    record('issue','other-store',{account_id:'client',title:'Other store issue',status:'open'},{store_id:'S2'})
  ];
  const accounts=find('Refresh').onclick();pending.shift().resolve({records:accountRows});await accounts;
  byId('business-collection').value='account';byId('business-collection').onchange();
  const previousEvidence=find('Planning insights').onclick();find('Account overview').onclick();
  pending.shift().resolve({summary:'Obsolete account evidence'});await previousEvidence;
  assert(!find('Obsolete account evidence'));
  for(const heading of ['Active projects · 1','Approved promises · 1','Meetings · 2','Open issues · 1','Follow-ups · 2'])assert(find(heading));
  const overview=flatten(byId('business-insight'));
  for(const hidden of ['Closed delivery','Unapproved scope','Resolved escalation','Won enquiry','Other account issue','Other source issue','Other store issue'])assert(!overview.some(n=>n.textContent===hidden));
  assert(overview.some(n=>n.tagName==='TD'&&n.textContent==='<b>Approved scope</b>'));
  assert(overview.some(n=>n.textContent==='Not recorded'));assert(overview.some(n=>n.textContent==='promise / 1'));
  assert.equal(byId('business-insight').tabIndex,-1);
  const reloaded=find('Refresh').onclick();pending.shift().resolve({records:accountRows});await reloaded;
  assert.equal(byId('business-insight').children.length,0);
  const reviewRequest=find('Planning insights').onclick();
  pending.shift().resolve({accounts:[{account_id:'client',review_suggestions:{status:'draft_only',actions:[{indicator:'open_issues',source_ids:['issue'],suggestion:'Verify recorded issue'}],follow_up_draft:'<b>Review before sending</b>',review_note:'Human review required'}}]});
  await reviewRequest;
  const reviewNodes=flatten(byId('business-insight'));
  for(const text of ['Review Suggestions','draft_only','issue','Human review required'])assert(reviewNodes.some(n=>n.textContent===text));
  assert(reviewNodes.some(n=>n.tagName==='SPAN'&&n.textContent==='<b>Review before sending</b>'));
  const agingRequest=find('Planning insights').onclick();
  pending.shift().resolve({follow_up_aging:{counts_by_band:{'1_to_7_days':1,'8_to_30_days':0,'31_plus_days':0},items:[{source_id:'follow-up-1',source_kind:'communication',source_version:2,owner:'<b>Owner</b>',overdue_days:7,age_band:'1_to_7_days'}]}});
  await agingRequest;
  const agingNodes=flatten(byId('business-insight'));
  for(const text of ['Follow Up Aging','Counts By Band','Source Version','follow-up-1','Overdue Days'])assert(agingNodes.some(n=>n.textContent===text));
  assert(agingNodes.some(n=>n.tagName==='SPAN'&&n.textContent==='<b>Owner</b>'));
  ctx.window.businessWorkspace.stop();
  for(const [workspace,kind,status,review,all] of [
    ['employee-work','task','blocked','Review blocked tasks','Show all tasks'],
    ['management','issue','open','Review open issues','Show all issues']
  ]){
    const start=ctx.window.businessWorkspace.start(api,workspace);await tick();
    const flagged={...item,kind,data:{...item.data,status,title:'Review this',due:'2026-11-20'}};
    const other={...item,id:'other',kind,data:{...item.data,title:'Already done',status:kind==='issue'?'resolved':'done'}};
    pending.shift().resolve({records:[flagged,other]});await start;
    assert(find(review));find(review).onclick();
    assert(find('Review this'));assert(!find('Already done'));
    find(all).onclick();assert(find('Already done'));
    const picker=byId('business-source');
    picker.value='copied-unverified';picker.onchange();assert(!find(review));
    pending.shift().resolve({records:[]});await tick();
    assert(!find(review));assert(find('No '+(kind==='task'?'tasks':'issues')+' in scope'));
    ctx.window.businessWorkspace.stop();
  }
  console.log('PASS: automatic blocker and issue review, reset and source isolation');
  console.log('PASS: follow-up aging counts and source revisions render safely');
  console.log('PASS: client review evidence and draft render as inert text');
  console.log('PASS: account overview scope, state filters, source evidence and stale-response protection');
  console.log('PASS: scoped record search, refresh retention, clear and task summaries');
  console.log('PASS: custom pipeline stage options and retained process identity');
  console.log('PASS: employee status-only editor, role controls, refresh races and disconnect');
  console.log('PASS: project deadline ordering and project isolation');
  console.log('PASS: saved report pagination and disconnect cleanup');
})().catch(e=>{console.error(e);process.exitCode=1;});
