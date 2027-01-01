const assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm');
class Element {
  constructor(tag){this.tag=tag;this.children=[];this.textContent='';}
  append(...nodes){this.children.push(...nodes);} replaceChildren(...nodes){this.children=nodes;}
  remove(){this.removed=true;}
}
const flatten=n=>[n,...n.children.flatMap(flatten)];
(async()=>{
  const pending=[],reviews=[],context=vm.createContext({window:{},document:{createElement:t=>new Element(t)},Date,Number,JSON});
  vm.runInContext(fs.readFileSync('app/enterprise/static/retail-flow.js','utf8'),context);
  const flow=context.window.retailFlow((url,body)=>new Promise((resolve,reject)=>pending.push({url,body,resolve,reject})),body=>reviews.push(body));
  const summary={worker:'running',last_success:'run1',last_received:'event1',now:'2026-11-22T12:00:00Z',end:'2026-11-22',source:'all',freshness:'fresh',stock_limit:100,
    stock_summary:{known_units:30,low_stock_pairs:2},low_stock:[{store_id:'S1',sku_id:'P1',available:4},{store_id:'S1',sku_id:'P2',available:2}]};
  const success={status:'success',suggested_units:12,stock_units:2,forecast_units:14,scheduled_inbound_units:0,cutoff:'2026-11-21',known_at:'2026-11-22',history_days:20,policy_version:'fixed-buffer-1',forecast:{model:'baseline',version:'v1'},limitations:['Simulation only']};
  const text=()=>flatten(flow.root).map(n=>n.textContent).join('\n');
  const first=flow.update(summary,'scope1');assert.equal(pending.length,1);assert.equal(pending[0].body.sku_id,'P2');
  assert.equal(pending[0].body.safety_units,0);assert.equal(pending[0].url,'demo/replenishment');
  pending[0].resolve(success);await first;
  assert.match(text(),/Suggested quantity: 12 units/);assert.match(text(),/not an approved purchasing policy/);
  assert.match(text(),/not a scan or ranking of the whole catalog/);
  flatten(flow.root).find(n=>n.tag==='button').onclick();assert.equal(reviews[0].sku_id,'P2');
  flow.invalidate();assert.doesNotMatch(text(),/Suggested quantity/);
  await flow.update(summary,'scope1');assert.equal(pending.length,1,'identical evidence reuses analysis');
  const old=flow.update({...summary,last_received:'event2'},'scope1');flow.invalidate();
  const newer=flow.update({...summary,last_received:'event3'},'scope2');
  pending[2].resolve({...success,status:'insufficient_data',reason:'Need completed history'});await newer;
  pending[1].resolve(success);await old;assert.match(text(),/Need completed history/);assert.doesNotMatch(text(),/Suggested quantity/);
  await flow.update({...summary,end:'2026-11-21'},'historic');assert.equal(pending.length,3);assert.match(text(),/analysis paused/);
  await flow.update({...summary,source:'imported'},'copied');assert.equal(pending.length,3);
  await flow.update({...summary,low_stock:[]},'empty');assert.match(text(),/not a forecast of all products/);
  const failed=flow.update(summary,'retry');pending[3].reject(new Error('Unavailable'));await failed;assert.match(text(),/will retry/);
  const retry=flow.update(summary,'retry');assert.equal(pending.length,5);pending[4].resolve({...success,suggested_units:0});await retry;
  assert.match(text(),/No additional units suggested/);
  await flow.update({...summary,completed_through:'2026-11-20',generation_state:'pending_days'},'missing');
  assert.match(text(),/Run local catch-up/);
  assert.doesNotMatch(text(),/Suggested quantity/);
  const gap=flow.update({...summary,completed_through:'2026-11-21'},'short');
  pending.at(-1).resolve({status:'insufficient_data',history_days:7});await gap;
  assert.match(text(),/7 of 14 days recorded/);
  const constrained=flow.update(summary,'no-stock');
  pending.at(-1).resolve({...success,stock_units:0,forecast_units:0,suggested_units:0});await constrained;
  assert.match(text(),/Out of stock at close/);assert.match(text(),/Demand is uncertain/);
  const last=flow.update({...summary,last_received:'event4'},'retry');flow.stop();pending.at(-1).resolve(success);await last;
  assert.equal(flow.root.removed,true);assert.doesNotMatch(text(),/Suggested quantity: 12/);
  console.log('PASS: automatic screening, scope/evidence cache, truthful states, history exclusion, review handoff, stale results, retry and disconnect');
})().catch(e=>{console.error(e);process.exitCode=1;});
