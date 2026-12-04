const assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm');
class Element{
  constructor(tag,text=''){this.tagName=tag.toUpperCase();this.textContent=text;this.children=[];this.value='';}
  append(...children){this.children.push(...children);}
  replaceChildren(...children){this.children=children;}
}
const root=new Element('section'),flatten=n=>[n,...n.children.flatMap(flatten)],all=text=>flatten(root).filter(n=>n.textContent===text),find=text=>all(text)[0];
const pending=[],calls=[];let uuid=0,downloaded;
const context=vm.createContext({window:{},crypto:{randomUUID:()=>String(++uuid)},Blob,URL:{createObjectURL:blob=>{downloaded=blob;return 'blob:local';},revokeObjectURL(){}},setTimeout:fn=>fn(),document:{getElementById:()=>root,createElement:t=>new Element(t)}});
Element.prototype.click=function(){};
vm.runInContext(fs.readFileSync('app/enterprise/static/shopper-history.js','utf8'),context);
const api=(path,body)=>{calls.push({path,body});return new Promise((resolve,reject)=>pending.push({path,resolve,reject}));};
const tick=()=>new Promise(setImmediate),take=match=>{const i=pending.findIndex(p=>p.path.includes(match));assert(i>=0,match);return pending.splice(i,1)[0];};
const page=(rows,total=rows.length,offset=0)=>({configured:true,rows,total,offset,limit:25});
const snapshot=id=>({id,store_id:'S1',currency:'INR',source:'simulated',cutoff:'2026-11-01',revision:1,shoppers:2});
const saved=id=>({id,scope_id:'scope',revision:1,availability_note:'Supplied fixture; no independent availability claim.',report:{store_id:'S1',currency:'INR',source:'simulated',cutoff:'2026-11-01',history_start:'2026-10-01',rules:{recent_days:30,repeat_orders:3,high_value_minor:100}},rows:[{customer_id:'<private-id>',activity:'recent',frequency_orders:3,recency_days:2,net_monetary_minor:250}],total:1,offset:0});
const formFor=label=>flatten(root).find(n=>n.tagName==='FORM'&&flatten(n).some(c=>c.textContent===label));
const input=(form,label)=>flatten(form).find(n=>n.tagName==='LABEL'&&n.textContent===label).children[0];
const submit=form=>form.onsubmit({preventDefault(){}});
(async()=>{
  context.window.shopperHistory.start(api,'employees');assert(root.hidden);
  context.window.shopperHistory.start(api,'retail');assert.equal(calls.length,0);
  const details=flatten(root).find(n=>n.tagName==='DETAILS');details.open=true;details.ontoggle();
  const old=take('snapshots');find('Refresh saved shopper history').onclick();
  take('snapshots').resolve(page([snapshot('new')],26));
  take('actions').resolve(page([]));take('actions').resolve(page([]));await tick();
  old.resolve(page([snapshot('stale')]));await tick();assert.equal(all('S1 · 2026-11-01').length,1);
  find('Next').onclick();take('snapshots?offset=25').resolve(page([snapshot('last')],26,25));await tick();
  assert(find('26–26 of 26'));assert(find('Next').disabled);
  find('Open snapshot').onclick();take('/snapshots/last').resolve(saved('last'));await tick();
  assert(find('<private-id>'));assert.equal(flatten(root).filter(n=>n.tagName==='SCRIPT').length,0);
  find('Download private saved snapshot').onclick();take('export=true').resolve({private:'fixture'});await tick();assert.deepEqual(JSON.parse(await downloaded.text()),{private:'fixture'});
  find('Review this shopper').onclick();const review=formFor('Why does this history need review?');input(review,'Why does this history need review?').value='Check supplied history';
  let save=submit(review);take('/review').reject(new Error('Connection interrupted'));await save;
  const first=calls.at(-1).body.operation_id;save=submit(review);assert.equal(calls.at(-1).body.operation_id,first);take('/review').reject(Object.assign(new Error('Revision changed'),{status:409}));await save;
  assert(find('Save proposed review').disabled);
  // Replacing a draft or leaving the workspace cannot resurrect private results.
  const draft={store_id:'S1',currency:'INR',source:'simulated'};
  context.window.shopperHistory.offer(draft);const outdated=take('scopes');
  context.window.shopperHistory.offer({...draft,store_id:'S2'});take('scopes').resolve(page([]));await tick();outdated.resolve(page([]));await tick();
  assert(find('S2 · INR · simulated. Existing IDs must match their saved content. This stores private identifiers locally.'));
  const importing=formFor('Import reason');input(importing,'Import reason').value='Declared fixture';
  save=submit(importing);assert.equal(calls.at(-1).body.history.store_id,'S2');const inFlight=take('/import');
  context.window.shopperHistory.offer(draft);take('scopes').resolve(page([]));await tick();inFlight.resolve({snapshot_id:'older'});await save;
  assert(find('Save history and snapshot'));assert(find('S1 · INR · simulated. Existing IDs must match their saved content. This stores private identifiers locally.'));
  find('Refresh saved shopper history').onclick();const late=take('snapshots');context.window.shopperHistory.stop();late.resolve(page([snapshot('late')]));take('actions').resolve(page([]));await tick();
  assert(root.hidden);assert.equal(root.children.length,0);
  console.log('PASS: shopper history pagination, stale refresh, private export, inert IDs, conflict/retry, draft replacement and disconnect');
})().catch(error=>{console.error(error);process.exitCode=1;});
