// Only use the temporary accounts and synthetic data of tests.platform.check_local_workspace.
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const {audit}=require('./workspace_accessibility.cjs');

module.exports=async function check({page,base,openHR}){
  const output=path.resolve(process.env.WORKSPACE_OUTPUT_DIR||'validation-output/workflows');
  fs.mkdirSync(output,{recursive:true});
  const withHistory=process.env.WORKSPACE_WITH_HISTORY==='1';
  const issues=[];
  const errors=[];
  page.on('pageerror',err=>errors.push(err.message));
  await page.emulateMedia({reducedMotion:'reduce'});
  page.setDefaultTimeout(10000);
  const panel=async key=>{
    console.log('Opening',key);
    await page.locator('button[data-panel="'+key+'"]').click();
  };
  const go=async(route,selector)=>{
    console.log('Checking',route);
    await page.goto(base+route);
    await page.locator(selector).first().waitFor();
  };
  async function inspect(name,subject=page){
    console.log('Inspecting',name);
    await subject.evaluate(()=>document.fonts.ready);
    for(const width of [1440,390,320]){
      await subject.setViewportSize({width,height:width===1440?940:844});
      await subject.evaluate(()=>window.scrollTo(0,0));
      const overflow=await subject.evaluate(()=>document.documentElement.scrollWidth-innerWidth);
      if(overflow>0)issues.push([name,width,'overflow',overflow]);
      if(width===320)continue;
      await subject.screenshot({path:path.join(output,name+'-'+width+'.png'),fullPage:true});
      try{await audit(subject,name+' '+width);}catch(e){issues.push(e.message.split('\n')[0]);}
    }
    await subject.setViewportSize({width:1440,height:940});
    if(issues.length)console.log('Review',JSON.stringify(issues));
  }
  const network=await page.context().newCDPSession(page);
  await network.send('Network.enable');
  await network.send('Network.emulateNetworkConditions',{offline:false,latency:350,downloadThroughput:192000,uploadThroughput:64000});
  const question=page.locator('#briefing-question');
  await question.fill('How many units were returned?');
  const refresh=page.getByRole('button',{name:'Refresh report'});
  let release;
  const delayed=new Promise(resolve=>{release=resolve;});
  await page.route('**/api/briefing',async route=>{await delayed;await route.continue();},{times:1});
  await refresh.click();
  assert(await refresh.isDisabled());
  assert.equal(await question.count(),0);
  release();
  await question.waitFor();
  assert.equal(await question.inputValue(),'How many units were returned?');
  await page.route('**/api/briefing',route=>route.abort(),{times:1});
  await refresh.click();
  await page.getByText(/Use Refresh report to try again/).waitFor();
  assert.equal(await question.count(),0);
  await refresh.click();
  await question.waitFor();
  assert.equal(await question.inputValue(),'How many units were returned?');
  const stamp=await page.evaluate(async()=> (await (await fetch('/api/briefing')).json()).valid_until);
  await page.clock.setFixedTime(new Date(Date.parse(stamp)+1));
  await page.evaluate(()=>document.dispatchEvent(new Event('visibilitychange')));
  await page.locator('.expired-report').waitFor();
  assert(await page.locator('.briefing-questions form button').isDisabled());
  await page.clock.setFixedTime(new Date());
  await network.send('Network.emulateNetworkConditions',{offline:false,latency:0,downloadThroughput:-1,uploadThroughput:-1});
  await network.detach();
  console.log('PASS slow refresh, failed refresh, retained draft and resumed tab at midnight');
  await go('/retail?workspace=unified','.retail-flow-result button');
  const stock=page.locator('.retail-flow');
  if(withHistory){
    await stock.locator('.flow-units').waitFor();
    assert.match(await stock.innerText(),/Forecast ready/);
  }else{
    assert.match(await stock.innerText(),/7 of 14 days recorded/);
    assert.equal(await stock.locator('.flow-units').count(),0);
  }
  await inspect('stock');
  await stock.getByRole('button').focus();
  await page.keyboard.press('Enter');
  const lead=page.locator('.replenishment-plan input').nth(2);
  assert(await lead.evaluate(n=>document.activeElement===n));
  await lead.fill('4');
  await panel('decisions');
  await page.locator('#replenishment-decisions').waitFor();
  await panel('stock');
  assert.equal(await lead.inputValue(),'4');
  if(withHistory){
    await page.getByRole('button',{name:'Calculate suggestion'}).click();
    await page.getByRole('button',{name:'Review as a saved decision'}).click();
    await page.getByLabel('Proposal reason').fill('Unsent review draft');
    await panel('stock');
    await panel('decisions');
    assert.equal(await page.getByLabel('Proposal reason').inputValue(),'Unsent review draft');
    assert.equal(await page.locator('#replenishment-decisions article').count(),0);
    console.log('PASS forecast, editable calculation, retained proposal and no automatic save');
  }
  await panel('activity');
  await page.locator('.activity-summary canvas').first().waitFor();
  await page.waitForFunction(()=>{
    const chart=document.querySelector('.activity-summary .chart');
    return chart.clientWidth>0&&chart.querySelector('canvas').clientWidth===chart.clientWidth;
  });
  await inspect('activity');
  const transactions=page.locator('.activity-history');
  const firstCursor=async()=>transactions.locator('tbody tr').first().locator('td').first().textContent();
  const initial=await firstCursor();
  const next=page.getByRole('button',{name:'Next records',exact:true});
  assert(await next.isEnabled());
  await next.click();
  await transactions.getByText('Back to first records',{exact:true}).waitFor();
  assert.notEqual(await firstCursor(),initial);
  const [download]=await Promise.all([
    page.waitForEvent('download'),
    page.getByRole('button',{name:'Export displayed records'}).click()
  ]);
  const exported=JSON.parse(fs.readFileSync(await download.path(),'utf8'));
  assert.equal(exported.length,await transactions.locator('tbody tr').count());
  assert.equal(exported[0].cursor.toLocaleString('en-IN'),await firstCursor());
  await download.delete();
  await transactions.getByText('Back to first records',{exact:true}).click();
  await transactions.getByText('Back to first records',{exact:true}).waitFor({state:'detached'});
  assert.equal(await firstCursor(),initial);
  console.log('PASS second-page export matches displayed rows and first-page reset');
  await page.locator('.activity-controls summary').click();
  await page.locator('.activity-controls select').first().selectOption('yesterday');
  await page.getByRole('button',{name:'Apply / refresh'}).click();
  await panel('stock');
  await stock.getByText(/analysis paused/).waitFor();
  assert.equal(await stock.getByRole('button').count(),0);
  await go('/retail?workspace=unified#shopper-models','#shopper-models details[open]');
  await page.evaluate(()=>{location.hash='shopper-history';});
  await page.locator('#shopper-history details[open]').first().waitFor();
  await panel('questions');
  await page.locator('#message').waitFor();
  console.log('PASS retail review, form retention, historical isolation, chart and linked shopper tools');
  await go('/employees','#staff-activity .work-finding');
  await page.locator('#overview .metric').first().waitFor();
  assert.equal(await page.locator('#employee-search:visible,#live-demo .demo-filters:visible').count(),0);
  await inspect('attendance');
  await go('/datasets','#dataset-products .metric');
  await page.locator('#dataset-employees .metric').first().waitFor();
  await page.locator('#record-links a[href="#dataset-products"]').click();
  assert.equal(await page.evaluate(()=>document.activeElement.id),'dataset-products','source link must place focus on inventory');
  await page.locator('#dataset-products > .table-wrap').focus();
  await page.keyboard.press('PageDown');
  await page.waitForFunction(()=>document.querySelector('#dataset-products > .table-wrap').scrollTop>0);
  assert.equal(await page.locator('#dataset-employees .dataset-pager').count(),0);
  await inspect('sources');
  for(const [route,name] of [['/employee-work','projects'],['/management','clients']]){
    await go(route,'#business .work-finding');
    await inspect(name);
    if(withHistory){
      const review=name==='projects'?'Review blocked tasks':'Review open issues';
      await page.getByRole('button',{name:review}).click();
      assert.equal(await page.locator('.business-record').count(),1);
      assert.match(await page.locator('.business-record h3').innerText(),/Confirm winter delivery|Check the delivery window/);
      assert(await page.locator('#review-results').evaluate(n=>n===document.activeElement));
    }
    await page.locator('#business-source').selectOption('copied-unverified');
    await page.locator('#business .work-label').filter({hasText:/Copied-unverified/i}).waitFor();
    assert.equal(await page.locator('.business-record').count(),0);
  }
  const hr=await openHR();
  hr.on('pageerror',err=>errors.push(err.message));
  await hr.goto(base+'/employees');
  await hr.locator('#employee-search').waitFor();
  await hr.locator('#live-demo .activity-history summary').first().waitFor();
  assert.equal(await hr.locator('#live-demo .activity-history tbody tr').count()>0,true);
  await inspect('hr',hr);
  await hr.locator('#live-demo .activity-history summary').click();
  await audit(hr,'expanded shift records');
  assert.deepEqual(errors,[]);
  assert.deepEqual(issues,[]);
  console.log('PASS linked workflow layouts, aggregate and HR permissions, source changes and accessibility scans');
};
