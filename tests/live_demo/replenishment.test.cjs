const assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm');
class Element {
  constructor(tag,text){this.tag=tag;this.textContent=text;this.children=[];this.value='';}
  append(...nodes){this.children.push(...nodes);}
  replaceChildren(...nodes){this.children=nodes;}
  remove(){this.removed=true;}
  scrollIntoView(){this.scrolled=true;} focus(){this.focused=true;}
  createTHead(){return this;} createTBody(){return this;}
  insertRow(){const row=new Element('tr');this.append(row);return row;}
  insertCell(){const cell=new Element('td');this.append(cell);return cell;}
}
(async()=>{
  const main=new Element('main'),pending=[];let reviewPolicy;
  const context=vm.createContext({window:{addEventListener(){},removeEventListener(){},retailFlow(api,review){reviewPolicy=review;return {root:new Element('section'),invalidate(){},stop(){}};}},document:{createElement:t=>new Element(t),getElementById:()=>main},Date,URLSearchParams,
    fetch:async()=>({ok:true}),setTimeout(){return 1;},clearTimeout(){}});
  vm.runInContext(fs.readFileSync('app/enterprise/static/demo.js','utf8'),context);
  await context.window.demoWorkspace.start((url,body)=>new Promise((resolve,reject)=>pending.push({url,body,resolve,reject})),'retail');
  const root=main.children[0],panel=root.children.find(n=>n.className==='replenishment-plan'),form=panel.children.find(n=>n.tag==='form');
  const inputs=form.children.filter(n=>n.tag==='label').map(n=>n.children[0]);
  ['S1','P1','2','7','10'].forEach((v,i)=>inputs[i].value=v);
  const button=form.children.at(-1),notice=panel.children.at(-2),out=panel.children.at(-1);
  const submit=()=>form.onsubmit({preventDefault(){}});
  const first=submit();assert.equal(button.disabled,true);
  assert.equal(pending[1].url,'demo/replenishment');assert.equal(pending[1].body.safety_units,10);
  inputs[4].value='50';form.oninput();const second=submit();
  const absent={status:'insufficient_data',reason:'Catch up worker',cutoff:'2026-11-07',policy_version:'fixed-buffer-1',limitations:[]};
  pending[2].resolve(absent);await second;assert.equal(notice.textContent,'Catch up worker');
  pending[1].reject(new Error('older failure'));await first;assert.equal(notice.textContent,'Catch up worker');assert.equal(button.disabled,false);
  const third=submit();pending[3].resolve({...absent,status:'success',suggested_units:12,policy:{safety_units:50},forecast:{},trajectory:[],orders:[],history:[]});await third;
  assert.match(notice.textContent,/12 units/);assert.ok(out.children.length>1);
  form.oninput();assert.equal(out.children.length,0,'edited policy clears stale result');
  reviewPolicy({store_id:'S2',sku_id:'P2',lead_days:2,review_days:7,safety_units:0});
  assert.deepEqual(inputs.map(n=>n.value),['S2','P2','2','7','0']);
  assert.equal(panel.open,true);assert.equal(panel.scrolled,true);assert.equal(inputs[2].focused,true);
  const fourth=submit();context.window.demoWorkspace.stop();pending[4].resolve({...absent,reason:'late'});await fourth;
  assert.notEqual(notice.textContent,'late');assert.equal(root.removed,true);
  console.log('PASS: replenishment submission, input race, stale error, result invalidation and disconnect');
})().catch(e=>{console.error(e);process.exitCode=1;});
