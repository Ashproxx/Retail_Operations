const assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm');
class Node {
 constructor(tag){this.tag=tag;this.children=[];this.value='';this.disabled=false;}
 append(...nodes){for(const n of nodes){n.parentNode=this;this.children.push(n);if(this.tag==='select'&&this.children.length===1)this.value=n.value;}}
 replaceChildren(...nodes){this.children=[];this.append(...nodes);}
 get firstChild(){return this.children[0];}
 remove(){this.removed=true;}scrollIntoView(){}focus(){this.focused=true;}setAttribute(k,v){this[k]=v;}
}
const find=(n,p)=>p(n)?n:n.children.map(x=>find(x,p)).find(Boolean);
const text=n=>[n.textContent,...n.children.map(text)].join(' ');
const tick=()=>new Promise(setImmediate),event={preventDefault(){}};
const source=fs.readFileSync('app/enterprise/static/decisions.js','utf8');
const policy={store_id:'S1',sku_id:'sku',lead_days:1,review_days:1,safety_units:0};
const row={id:'a',status:'proposed',revision:1,store_id:'S1',sku_id:'sku',evidence:{suggested_units:12},owner:null,actor:'fixture',at:'fixture-date'};
function setup(){
 const root=new Node('section'),queue=[],listeners={};let id=0;const location={hash:''};
 const ctx=vm.createContext({window:{addEventListener:(k,f)=>listeners[k]=f,removeEventListener:k=>delete listeners[k],history:{replaceState:(_,__,hash)=>location.hash=hash}},crypto:{randomUUID:()=>String(++id)},location,document:{getElementById:()=>root,createElement:t=>new Node(t)}});
 vm.runInContext(source,ctx);
 const api=(path,body)=>new Promise((resolve,reject)=>queue.push({path,body,resolve,reject}));
 return {root,queue,actions:ctx.window.replenishmentActions,api,location,listeners};
}
async function boot(s,rows=[],can_review=true){const pending=s.actions.start(s.api,'retail');s.queue.shift().resolve({configured:true,can_review,rows,total:rows.length});await pending;return s.root.children.at(-1);}
(async()=>{
 const s=setup(),section=await boot(s);
 s.actions.offer(policy);let form=find(section,n=>n.tag==='form');find(form,n=>n.tag==='input').value='Review fixture';form.onsubmit(event);
 const first=s.queue.shift();assert.equal(first.body.command,'propose');assert.equal(first.body.policy.store_id,'S1');
 first.reject(Error('Temporary failure'));await tick();form.onsubmit(event);
 const retry=s.queue.shift();assert.equal(retry.body.operation_id,first.body.operation_id,'same retry retains operation ID');
 s.actions.offer({...policy,sku_id:'replacement'});const replacement=find(section,n=>n.tag==='form');
 retry.resolve({id:'saved-old-draft'});await tick();assert.equal(find(section,n=>n.tag==='form'),replacement,'late response cannot remove a newer draft');assert.equal(s.queue.length,0);
 replacement.onsubmit(event);const request=s.queue.shift();s.actions.stop();request.resolve({id:'a'});await tick();assert.equal(section.removed,true);assert.equal(s.queue.length,0);
 const t=setup(),view=await boot(t,[row]);t.queue.shift().resolve({owners:['manager']});await tick();
 const review=find(view,n=>n.tag==='form');const units=find(review,n=>n.type==='number');units.value='10';find(review,n=>n.tag==='input'&&n.type==='text').value='Approve fixture';
 review.onsubmit(event);const approval=t.queue.shift();assert.equal(approval.body.command,'approve');assert.equal(approval.body.approved_units,10);assert.equal(approval.body.expected_revision,1);
 approval.reject(Object.assign(Error('Revision conflict'),{status:409}));await tick();assert.equal(find(review,n=>n.textContent==='Record decision').disabled,true);assert.match(text(view),/Refresh decisions before/);
 const oldRefresh=t.actions.refresh(),old=t.queue.shift(),newRefresh=t.actions.refresh(),fresh=t.queue.shift();
 fresh.resolve({configured:true,can_review:false,rows:[{...row,revision:2,status:'rejected'}],total:1});await newRefresh;
 old.resolve({configured:true,can_review:true,rows:[row],total:1});await oldRefresh;
 assert.match(text(view),/rejected/);assert(!find(view,n=>n.tag==='form'),'stale load cannot restore review controls');
 t.actions.offer(policy);assert.match(text(view),/authorized retail manager/);assert(!find(view,n=>n.tag==='form'));
 const p=setup(),pending=p.actions.start(p.api,'retail');
 const firstPage=p.queue.shift();assert.equal(firstPage.path,'demo/actions?offset=0&limit=25');
 const pageRows=Array.from({length:25},(_,i)=>({...row,id:'page-'+i,status:'rejected'}));
 firstPage.resolve({configured:true,can_review:false,rows:pageRows,total:107,snapshot:120});await pending;
 const pageView=p.root.children.at(-1),next=find(pageView,n=>n.textContent==='Next decisions'),previous=find(pageView,n=>n.textContent==='Previous decisions');
 assert(previous.disabled);assert(!next.disabled);assert.match(text(pageView),/Decisions 1–25 of 107/);
 const nextPending=next.onclick(),nextRequest=p.queue.shift();assert.equal(nextRequest.path,'demo/actions?offset=25&limit=25&snapshot=120');assert(next.disabled);
 nextRequest.resolve({configured:true,can_review:false,rows:pageRows,total:107,snapshot:120});await nextPending;assert(!previous.disabled);
 const oldPage=previous.onclick(),stalePage=p.queue.shift(),latestPage=p.actions.refresh(),latestRequest=p.queue.shift();
 assert.equal(stalePage.path,'demo/actions?offset=0&limit=25&snapshot=120');assert.equal(latestRequest.path,'demo/actions?offset=0&limit=25');
 latestRequest.resolve({configured:true,can_review:false,rows:[{...row,id:'latest',status:'rejected'}],total:1,snapshot:121});await latestPage;
 stalePage.reject(Error('Old page failure'));await oldPage;assert(!text(pageView).includes('Old page failure'));assert.match(text(pageView),/Decisions 1–1 of 1/);
 const history=find(pageView,n=>n.textContent==='Load decision history');
 const historyStart=history.onclick(),historyRequest=p.queue.shift();assert.equal(historyRequest.path,'demo/actions/latest/history?offset=0&limit=25');
 historyRequest.resolve({rows:Array.from({length:25},(_,i)=>({revision:i+1})),total:30});await historyStart;
 const nextHistory=find(pageView,n=>n.textContent==='Next revisions');assert(!nextHistory.disabled);
 const oldHistory=nextHistory.onclick(),oldHistoryRequest=p.queue.shift(),freshHistory=history.onclick(),freshHistoryRequest=p.queue.shift();
 assert.equal(oldHistoryRequest.path,'demo/actions/latest/history?offset=25&limit=25');
 freshHistoryRequest.resolve({rows:[{revision:1,reason:'fresh-history'}],total:1});await freshHistory;
 oldHistoryRequest.resolve({rows:[{revision:26,reason:'stale-history'}],total:30});await oldHistory;
 assert.match(text(pageView),/fresh-history/);assert(!text(pageView).includes('stale-history'));
 const deep=setup();deep.location.hash='#decision-older';const deepStart=deep.actions.start(deep.api,'retail'),deepRequest=deep.queue.shift();assert.equal(deepRequest.path,'demo/actions/older');
 deepRequest.resolve({row:{...row,id:'older',status:'rejected'},can_review:false});await deepStart;const deepView=deep.root.children.at(-1);
 assert(find(deepView,n=>n.id==='decision-older').focused);assert.match(text(deepView),/Linked decision/);
 const backPending=find(deepView,n=>n.textContent==='Back to decisions').onclick(),backRequest=deep.queue.shift();assert.equal(deep.location.hash,'#replenishment-decisions');
 deep.location.hash='#decision-newer';deep.listeners.hashchange();const newLinkRequest=deep.queue.shift();assert.equal(newLinkRequest.path,'demo/actions/newer');
 newLinkRequest.resolve({row:{...row,id:'newer',status:'rejected',revision:5},can_review:false});await tick();
 backRequest.resolve({configured:true,rows:[row],can_review:true,total:1,snapshot:1});await backPending;assert.match(text(deepView),/current revision 5/);assert(!find(deepView,n=>n.tag==='form'));
 deep.location.hash='#decision-denied';deep.listeners.hashchange();deep.queue.shift().reject(Object.assign(Error('Access denied'),{status:403}));await tick();
 assert.match(text(deepView),/Access denied/);assert(!find(deepView,n=>n.tag==='article'),'denied link clears earlier private detail');
 deep.actions.stop();assert.equal(deep.listeners.hashchange,undefined,'disconnect removes navigation listener');p.actions.stop();
 const created=setup(),createdView=await boot(created,[],true);created.actions.offer(policy);
 const createForm=find(createdView,n=>n.tag==='form');find(createForm,n=>n.tag==='input').value='New proposed decision';
 const createPending=createForm.onsubmit(event);created.queue.shift().resolve({id:'new'});await tick();
 const afterCreate=created.queue.shift();assert.equal(afterCreate.path,'demo/actions?offset=0&limit=25','successful proposal opens the fresh first page');
 afterCreate.resolve({configured:true,can_review:true,rows:[],total:0,snapshot:0});await createPending;created.actions.stop();
 console.log('PASS decision quantities/revisions, idempotent retry, draft/refresh/disconnect races, conflict recovery and read-only controls');
 console.log('PASS stable decision pages, refresh and history races, direct links, denial clearing and navigation cleanup');
})().catch(e=>{console.error(e);process.exitCode=1;});
