const assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm');
class Element{
  constructor(tag,text=''){this.tagName=tag.toUpperCase();this.textContent=text;this.children=[];this.value='';}
  append(...children){this.children.push(...children);}
  replaceChildren(...children){this.children=children;}
  querySelector(tag){return flatten(this).find(n=>n.tagName===tag.toUpperCase());}
  scrollIntoView(){}
}
const root=new Element('section'),flatten=n=>[n,...n.children.flatMap(flatten)],find=text=>flatten(root).find(n=>n.textContent===text);
let uuid=0;const pending=[],calls=[];
const context=vm.createContext({window:{},Date,crypto:{randomUUID:()=>String(++uuid)},document:{getElementById:()=>root,createElement:t=>new Element(t)}});
vm.runInContext(fs.readFileSync('app/enterprise/static/shopper-models.js','utf8'),context);
const api=(path,body)=>{calls.push({path,body});return new Promise((resolve,reject)=>pending.push({path,resolve,reject}));};
const take=match=>{const i=pending.findIndex(p=>p.path.includes(match));assert(i>=0,match);return pending.splice(i,1)[0];};
const tick=()=>new Promise(setImmediate),page=(rows,can_manage=false,total=rows.length,offset=0)=>({configured:true,rows,can_manage,total,offset,limit:25});
const selected=id=>({id,scope_id:'scope',revision:3,report:{store_id:'S1',source:'simulated',currency:'INR',cutoff:'2026-11-20',history_start:'2026-09-21'}});
const formFor=label=>flatten(root).find(n=>n.tagName==='FORM'&&flatten(n).some(c=>c.textContent===label));
const input=(form,label)=>flatten(form).find(n=>n.tagName==='LABEL'&&n.textContent===label).children[0];
const submit=form=>form.onsubmit({preventDefault(){}});
const batch=id=>({id,store_id:'S1',source:'simulated',method:'inactivity_rule_fallback',feature_cutoff:'2026-11-20',predicted:1,excluded:0,fallback_reason:'No approved active model.',observation_revision:0});
const prediction=id=>({id,snapshot_id:'snapshot',currency:'INR',feature_cutoff:'2026-11-20',source:'simulated',method:'inactivity_rule_fallback',fallback_reason:'No approved active model.',limitations:['Rule flags are not probabilities.'],definition:{horizon_days:30},rows:[{customer_id:'<private>',inactivity_probability:null,flagged_for_review:true,features:{recency_days:20,frequency_orders:2,net_monetary_minor:100}}],total:1,offset:0});
(async()=>{
  context.window.shopperModels.start(api,'employees');assert(root.hidden);
  context.window.shopperModels.start(api,'retail');context.window.shopperModels.offer(selected('first'));
  assert(find('Checking authorized model controls…'));assert(!formFor('Prediction reason'));
  root.querySelector('details').ontoggle();take('/list/models').resolve(page([]));take('/list/batches').resolve(page([]));await tick();
  assert(formFor('Prediction reason'));assert(!formFor('Protocol reason'));
  const form=formFor('Prediction reason');input(form,'Prediction reason').value='Fixture prediction';
  let result=submit(form);const first=calls.at(-1).body.operation_id;take('/predict').reject(new Error('Network interrupted'));await result;
  result=submit(form);assert.equal(calls.at(-1).body.operation_id,first);take('/predict').resolve({batch_id:'saved'});await result;
  take('/list/batches').resolve(page([batch('saved')]));take('/read/batch/saved').resolve(prediction('saved'));await tick();
  assert(find('Rule flag: review suggested'));assert(find('<private>'));assert(!find('Inactivity proxy probability: 0.0%'));
  const review=formFor('Reason to propose a human review');input(review,'Reason to propose a human review').value='Verify history';
  result=submit(review);assert.equal(calls.at(-1).body.prediction_batch_id,'saved');assert.equal(calls.at(-1).body.snapshot_id,'snapshot');take('retail/shoppers/review').resolve({id:'review'});await result;
  assert(find('Proposed review saved. Open Saved shopper history and reviews to approve and assign it.'));
  // A newer page/selection wins; a stale success cannot replace current private detail.
  find('Refresh shopper models and batches').onclick();const older=take('/list/batches');take('/list/models').resolve(page([]));
  find('Refresh shopper models and batches').onclick();take('/list/models').resolve(page([]));take('/list/batches').resolve(page([batch('new')],false,26));await tick();older.resolve(page([batch('stale')]));await tick();
  find('Open saved predictions').onclick();assert(pending.some(p=>p.path.includes('/batch/new')));take('/batch/new').resolve(prediction('new'));await tick();
  const oldForm=formFor('Prediction reason');result=submit(oldForm);const draftResponse=take('/predict');context.window.shopperModels.offer(selected('replacement'));draftResponse.resolve({batch_id:'must-not-open'});await result;
  assert(!pending.some(p=>p.path.includes('must-not-open')));
  context.window.shopperModels.stop();assert(root.hidden);assert.equal(root.children.length,0);
  context.window.shopperModels.start(api,'retail');context.window.shopperModels.offer(selected('admin'));root.querySelector('details').ontoggle();take('/list/models').resolve(page([],true));take('/list/batches').resolve(page([]));await tick();
  const capture=formFor('Protocol reason');assert(capture);input(capture,'Protocol reason').value='Freeze fixture';input(capture,'Training cutoff').value='2026-01-01';input(capture,'Validation cutoff').value='2026-04-01';input(capture,'Final test cutoff').value='2026-07-01';
  result=submit(capture);assert.equal(calls.at(-1).body.command,'capture');take('/release').reject(Object.assign(new Error('Scope changed'),{status:409}));await result;assert(flatten(capture).find(n=>n.tagName==='BUTTON').disabled);
  find('Refresh shopper models and batches').onclick();const late=take('/list/models');context.window.shopperModels.stop();late.resolve(page([],true));take('/list/batches').resolve(page([]));await tick();assert.equal(root.children.length,0);
  console.log('PASS: shopper model permissions, loading gate, retry/conflict, fallback truth, review linkage, stale page/draft and disconnect');
})().catch(error=>{console.error(error);process.exitCode=1;});
