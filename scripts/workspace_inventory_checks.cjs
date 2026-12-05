/* Selected inventory scope uses real discovery, tool results and delayed responses. */
const assert=require('node:assert/strict');
const path=require('node:path');

module.exports=async function({connect,api,checks,output}) {
  const page=await connect('reviewer');
  const options=await api('reviewer','supervisor/options',undefined,'GET');
  await page.getByRole('button',{name:'Assistant',exact:true}).click();
  await page.getByLabel('Client',{exact:true}).selectOption('client-1');
  await page.locator('.inventory-scope summary').click();
  const sku=page.getByLabel('Catalog SKU',{exact:true}), location=page.getByLabel('Inventory location',{exact:true});
  const expected=client=>options.skus.filter(row=>row.client_id===client).map(row=>row.id);
  const listed=()=>sku.locator('option').evaluateAll(nodes=>nodes.map(n=>n.value).filter(Boolean));
  assert.deepEqual(await listed(),expected('client-1'));
  assert.equal((await listed()).length,64);
  await sku.selectOption('sku-001');
  await page.getByLabel('Ask RetailOps').fill('What is current stock?');
  assert(await page.getByRole('button',{name:'Ask assistant',exact:true}).isDisabled());
  await page.getByText('Choose an inventory location to ask about this SKU.',{exact:true}).waitFor();
  let requests=0;page.on('request',r=>{if(r.url().endsWith('/api/supervisor/chat'))requests++;});
  await page.getByLabel('Ask RetailOps').press('Enter');
  assert.equal(requests,0,'Enter cannot submit an incomplete item selection');
  await location.selectOption('location-2');
  const replied=page.waitForResponse(r=>r.url().endsWith('/api/supervisor/chat'));
  await page.getByRole('button',{name:'Ask assistant',exact:true}).click();
  const response=await replied, body=response.request().postDataJSON(), result=await response.json();
  assert.equal(body.sku_id,'sku-001');assert.equal(body.location_id,'location-2');assert.equal(body.client_id,'client-1');
  const recordIds=Object.values(result.results.inventory.sources).flatMap(s=>s.record_ids);
  assert(recordIds.includes('stock-sku-001-location-2'));
  assert(!recordIds.includes('stock-sku-001-location-3'));
  for(const key of ['what_if_14_days','what_if_demand_change','what_if_days_cover']) {
    assert.equal(result.results.inventory.metrics[key].value,null,'plain stock requests cannot invent a scenario');
    const claim=result.claims.find(c=>c.id==='inventory.'+key);
    assert.equal(claim.value,null);assert(claim.sources.includes('inventory/assumption'));
  }
  assert(result.sources['inventory/assumption'].description.includes('No relative demand change was supplied'));
  await page.locator('.turn').waitFor();
  checks.push('authorized SKU choices and required item location reach actual stock evidence');

  await page.setViewportSize({width:390,height:844});
  assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth),false);
  await sku.focus();assert(await sku.evaluate(node=>node===document.activeElement));
  await page.screenshot({path:path.join(output,'inventory-scope-390.png'),fullPage:true});
  await page.setViewportSize({width:1440,height:1000});
  await page.screenshot({path:path.join(output,'inventory-scope-1440.png'),fullPage:true});
  checks.push('inventory selectors fit mobile and support keyboard focus');

  let release,arrived;const received=new Promise(resolve=>arrived=resolve);
  await page.route('**/api/supervisor/chat',async route=>{
    const reply=await route.fetch();arrived();await new Promise(resolve=>release=resolve);await route.fulfill({response:reply});
  });
  await page.getByLabel('Ask RetailOps').fill('Show inventory');
  const late=page.waitForResponse(r=>r.url().endsWith('/api/supervisor/chat'));
  await page.getByRole('button',{name:'Ask assistant',exact:true}).click();await received;
  await location.selectOption('location-3');release();await late;await page.waitForTimeout(150);
  assert.equal(await page.locator('.turn').count(),0,'late item results must not cross a location change');
  await page.unroute('**/api/supervisor/chat');
  const newReply=page.waitForResponse(r=>r.url().endsWith('/api/supervisor/chat'));
  await page.getByRole('button',{name:'Ask assistant',exact:true}).click();
  const newResponse=await newReply;
  assert.notEqual(newResponse.request().postDataJSON().session_id,body.session_id);
  assert.equal(newResponse.request().postDataJSON().location_id,'location-3');
  await page.locator('.turn').waitFor();
  await page.getByLabel('Client',{exact:true}).selectOption('client-2');
  await page.locator('.inventory-scope summary').click();
  assert.deepEqual(await listed(),expected('client-2'));
  assert.equal(await sku.inputValue(),'');assert.equal(await location.inputValue(),'');
  assert.equal(await page.locator('.turn').count(),0);
  checks.push('SKU/location changes isolate conversations; late results and client selections cannot carry over');
  const restricted=await connect('author');
  await restricted.getByRole('button',{name:'Assistant',exact:true}).click();
  assert.equal(await restricted.locator('.inventory-scope').count(),0);
  assert.deepEqual((await api('author','supervisor/options',undefined,'GET')).skus,[]);
  checks.push('accounts without inventory permission receive no SKU choices or inventory controls');
  await page.close();await restricted.close();
};
