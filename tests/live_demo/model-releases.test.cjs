const assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm');
class Node {
 constructor(tag){this.tag=tag;this.children=[];this.value='';this.disabled=false;}
 append(...nodes){for(const n of nodes){n.parentNode=this;this.children.push(n);if(this.tag==='select'&&this.children.length===1)this.value=n.value;}}
 replaceChildren(...nodes){this.children=[];this.append(...nodes);}remove(){this.removed=true;}focus(){}scrollIntoView(){}
}
const find=(n,p)=>p(n)?n:n.children.map(x=>find(x,p)).find(Boolean),text=n=>[n.textContent,...n.children.map(text)].join(' '),tick=()=>new Promise(setImmediate),event={preventDefault(){}};
const row={id:'candidate',revision:3,status:'approved',horizon:7,store_id:'S1',sku_id:'sku',deployment:{revision:2},artifact:{forecast:{model:'naive',cutoff:'2026-01-01',validation:{holdout:{metrics:{mae:2,wape:null}}}}}};
function fixture(){const root=new Node('section'),queue=[];let id=0;const c=vm.createContext({window:{},crypto:{randomUUID:()=>String(++id)},document:{createElement:t=>new Node(t),getElementById:()=>root}});vm.runInContext(fs.readFileSync('app/enterprise/static/model-releases.js','utf8'),c);return{root,queue,ui:c.window.modelReleases,api:(path,body)=>new Promise((resolve,reject)=>queue.push({path,body,resolve,reject}))};}
(async()=>{
 const s=fixture(),start=s.ui.start(s.api,'retail');s.queue.shift().resolve({configured:true,can_manage:true,rows:[row],total:30});await start;
 const view=s.root.children[0],form=find(view,n=>n.tag==='form');find(form,n=>n.tag==='input').value='Administrator fixture review';form.onsubmit(event);
 const activation=s.queue.shift();assert.equal(activation.body.command,'activate');assert.equal(activation.body.expected_revision,3);assert.equal(activation.body.deployment_revision,2);
 activation.reject(Error('Temporary failure'));await tick();form.onsubmit(event);const retry=s.queue.shift();assert.equal(retry.body.operation_id,activation.body.operation_id);
 retry.reject(Object.assign(Error('Stale deployment'),{status:409}));await tick();assert.equal(find(form,n=>n.textContent==='Record model review').disabled,true);assert.match(text(view),/Refresh versions/);
 find(view,n=>n.textContent==='Next versions').onclick();const older=s.queue.shift();assert.match(older.path,/offset=25/);
 find(view,n=>n.textContent==='Refresh versions').onclick();const fresh=s.queue.shift();fresh.resolve({configured:true,can_manage:false,rows:[{...row,id:'read-only'}],total:26});await tick();
 older.resolve({configured:true,can_manage:true,rows:[row],total:30});await tick();assert(!find(view,n=>n.tag==='form'),'stale page cannot restore manager controls');
 s.ui.offer({store_id:'S1',sku_id:'sku'});assert.match(text(view),/Only an administrator/);
 const p=fixture(),initial=p.ui.start(p.api,'retail');p.queue.shift().resolve({configured:true,can_manage:true,rows:[],total:0});await initial;
 const screen=p.root.children[0];p.ui.offer({store_id:'S1',sku_id:'sku',lead_days:2,review_days:5,safety_units:0});const draft=find(screen,n=>n.tag==='form');find(draft,n=>n.tag==='input').value='New evaluation';draft.onsubmit(event);
 const captured=p.queue.shift();assert.equal(captured.body.command,'capture');assert.equal(captured.body.policy.store_id,'S1');assert.equal(captured.body.artifact,undefined);
 p.ui.offer({store_id:'S1',sku_id:'new'});const newForm=find(screen,n=>n.tag==='form');captured.resolve({});await tick();assert.equal(find(screen,n=>n.tag==='form'),newForm,'newer proposal survives late capture');
 newForm.onsubmit(event);const late=p.queue.shift();p.ui.stop();late.resolve({});await tick();assert.equal(screen.removed,true);assert.equal(p.queue.length,0);
 console.log('PASS model release permissions, revision/slot conflicts, idempotent retries, page/draft/disconnect races and server-owned evaluation');
})().catch(e=>{console.error(e);process.exitCode=1;});
