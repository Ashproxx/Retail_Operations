const assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm');
class Element{
  constructor(tag,text=''){this.tagName=tag.toUpperCase();this.textContent=text;this.children=[];}
  append(...children){this.children.push(...children);}
  replaceChildren(...children){this.children=children;}
}
const root=new Element('section'),flatten=n=>[n,...n.children.flatMap(flatten)];
const find=text=>flatten(root).find(n=>n.textContent===text),tag=name=>flatten(root).find(n=>n.tagName===name);
let downloaded,clicked,revoked;const timers=[];
Element.prototype.click=function(){clicked={href:this.href,download:this.download};};
const context=vm.createContext({window:{},Blob,URL:{createObjectURL:blob=>{downloaded=blob;return 'blob:private-preview';},revokeObjectURL:url=>{revoked=url;}},setTimeout:fn=>timers.push(fn),document:{getElementById:()=>root,createElement:t=>new Element(t)}});
vm.runInContext(fs.readFileSync('app/enterprise/static/shopper.js','utf8'),context);
let calls=[];const pending=[];
const api=(path,body)=>{calls.push({path,body});return new Promise((resolve,reject)=>pending.push({resolve,reject}));};
const tick=()=>new Promise(setImmediate);
const report={payload:{source:'simulated',store_id:'S1',currency:'INR',history_start:'2026-10-01',cutoff:'2026-11-01',assignments:[{customer_id:'private-id'}],rules:{version:'shopper-rfm-1',recent_days:30,repeat_orders:3,high_value_minor:250},segment_sizes:{'<script>':1},segment_characteristics:{'<script>':{recency_days:null,frequency_orders:[0,0],net_monetary_minor:[0,200]}},definitions:['Fixture rule']},sha256:'fixture'};
const submit=()=>tag('FORM').onsubmit({preventDefault(){}});
const file=()=>{tag('INPUT').files=[{size:10,text:async()=>'{"store_id":"S1"}'}];};
(async()=>{
  context.window.shopperWorkspace.start(api,'employees');assert(root.hidden);
  context.window.shopperWorkspace.start(api,'retail');file();
  const first=submit();await tick();assert.equal(calls[0].path,'retail/shopper-segments');
  pending.shift().resolve(report);await first;
  assert(find('History window: 2026-10-01 through 2026-11-01 (inclusive). Recent: at most 30 days since purchase. Repeat: at least 3 orders. High value: at least 250 INR minor units, net of linked refunds.'));
  assert(find('Not recorded'));assert(find('0 to 0'));assert(find('0 to 200'));assert(find('Net value (range, INR minor units)'));
  assert(find('<script>'));assert(!find('private-id'));assert(find('Download private snapshot JSON'));
  find('Download private snapshot JSON').onclick();
  assert.deepEqual(JSON.parse(await downloaded.text()),report);
  assert.equal(downloaded.type,'application/json');
  assert.deepEqual(clicked,{href:'blob:private-preview',download:'retailops-shopper-snapshot.json'});
  timers.shift()();assert.equal(revoked,'blob:private-preview');
  tag('INPUT').onchange();assert(!find('Download private snapshot JSON'));
  const stale=submit();await tick();tag('INPUT').onchange();
  pending.shift().resolve(report);await stale;assert(!find('Download private snapshot JSON'));
  const failed=submit();await tick();pending.shift().reject(new Error('Access denied'));await failed;
  assert(find('Access denied'));assert(!find('Preview segments').disabled);
  let read;tag('INPUT').files=[{size:10,text:()=>new Promise(resolve=>read=resolve)}];
  const abandoned=submit();const count=calls.length;context.window.shopperWorkspace.stop();read('{}');await abandoned;
  assert.equal(calls.length,count);assert(root.hidden);assert.equal(root.children.length,0);
  context.window.shopperWorkspace.start(api,'retail');file();const late=submit();await tick();context.window.shopperWorkspace.stop();pending.shift().resolve(report);await late;
  assert.equal(root.children.length,0);
  context.window.shopperWorkspace.start(api,'retail');tag('INPUT').files=[{size:10_000_001,text:()=>{throw Error('must not read');}}];await submit();
  assert(find('Choose a JSON file of at most 10 MB.'));
  const beforeInvalid=calls.length;
  for(const text of ['null','false','[]','bad json','{"high_value_minor":9007199254740993}','{"high_value_minor":1.5}']){tag('INPUT').files=[{size:10,text:async()=>text}];await submit();assert.equal(calls.length,beforeInvalid);assert(!find('Preview segments').disabled);}
  console.log('PASS: shopper preview scope entry, summary, private download and URL cleanup, inert text, file races, failures and disconnect');
})().catch(e=>{console.error(e);process.exitCode=1;});
