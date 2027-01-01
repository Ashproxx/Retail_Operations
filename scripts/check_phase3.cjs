/* Real browser/API check. Use RETAILOPS_PHASE3_DATABASE for full imported source acceptance. */
const {chromium}=require('playwright');
const {spawn}=require('node:child_process');
const fs=require('node:fs'),path=require('node:path'),assert=require('node:assert/strict');
const output=path.resolve('validation-output/phase3');fs.mkdirSync(output,{recursive:true});
const db=process.env.RETAILOPS_PHASE3_DATABASE;
const delay=ms=>new Promise(r=>setTimeout(r,ms));
const desktop={width:1440,height:1050},mobile={width:390,height:844};

// Run one role at a time. An imported database has a single-writer audit log.
async function withWorkspace(browser,role,port,check){
  const base='http://127.0.0.1:'+port;
  const server=spawn(process.env.RETAILOPS_PYTHON||'python',[
    '-m',db?'app.enterprise.launch':'tests.phase3.browser_server','--port',String(port),
    '--role',role,'--token-login',...(db?['--database',db]:[])
  ],{stdio:['ignore','pipe','ignore']});
  const closed=new Promise(resolve=>server.once('close',resolve));
  let startup='',failed=false,page;
  server.on('error',()=>{failed=true;});
  server.stdout.on('data',chunk=>{startup+=chunk;});
  try{
    let ready=false;
    for(let i=0;i<240;i++){
      if(failed||server.exitCode!==null)throw Error(role+' server exited');
      try{if((await fetch(base+'/health',{signal:AbortSignal.timeout(1000)})).ok){ready=true;break;}}catch{}
      await delay(500);
    }
    assert(ready,role+' startup timed out');
    const token=startup.match(/Temporary token \(expires in 8 hours\): (\S+)/)?.[1];
    assert(token?.length>=32,role+' token missing');
    page=await browser.newPage({viewport:desktop});
    const errors=[];
    page.on('pageerror',e=>errors.push(e.message));
    await check(page,base,token);
    assert.equal(await page.evaluate(()=>localStorage.length+sessionStorage.length),0);
    await page.locator('#disconnect').click();
    await page.locator('#connect').waitFor();
    assert.equal(await page.locator('.profile-grid, #datasets table').count(),0);
    assert.deepEqual(errors,[]);
  }finally{
    server.kill('SIGTERM');
    await closed;
    if(page)await page.close();
  }
}

async function connect(page,token){
  await page.locator('#connect').click();
  await page.locator('#token').fill(token).catch(()=>{throw Error('Could not fill workspace token');});
  await page.getByRole('button',{name:'Connect workspace',exact:true}).click();
  await page.locator('#connection').waitFor({state:'hidden'});
  assert(!(await page.locator('#token').inputValue()),'Token field should be cleared');
}

async function checkDataset(page,kind){
  const card=page.locator('#dataset-'+kind);
  await card.locator('.chart canvas').waitFor();
  await card.locator(':scope > .table-wrap tbody tr').first().waitFor();
  const next=card.getByRole('button',{name:'Next',exact:true});
  if(await next.isEnabled()){
    await next.click();
    await card.locator('.dataset-pager span').filter({hasText:/^26–/}).waitFor();
    await card.getByRole('button',{name:'Previous',exact:true}).click();
    await card.locator('.dataset-pager span').filter({hasText:/^1–/}).waitFor();
  }
}

async function checkMobileDataset(page,kind){
  await page.setViewportSize(mobile);
  // ECharts updates the backing canvas in ResizeObserver, after the card reflows.
  await page.waitForFunction(kind=>{
    const chart=document.querySelector('#dataset-'+kind+' .chart');
    const canvas=chart?.querySelector('canvas');
    return chart?.clientWidth>0 && canvas?.clientWidth===chart.clientWidth;
  },kind);
  assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth),false,kind+' dataset mobile overflow');
}

async function sendQuestion(page,text){
  const count=await page.locator('.turn').count();
  await page.locator('#message').fill(text);
  await page.locator('#message').press('Enter');
  await page.locator('.turn').nth(count).waitFor();
}

async function checkAdmin(page,base,token){
  const ask=text=>sendQuestion(page,text);
  const headers={Authorization:'Bearer '+token};
  const options=await (await fetch(base+'/api/retail/options',{headers})).json();
  await page.goto(base+'/models');assert.equal(await page.locator('.model-card').count(),0);assert.deepEqual(await page.locator('nav [data-nav]').evaluateAll(nodes=>nodes.map(n=>n.getAttribute('href'))),['/models','/retail','/employees','/employee-work','/management','/datasets']);await page.screenshot({path:path.join(output,'models-desktop.png'),fullPage:true});
  await page.locator('#connect').waitFor();
  await page.locator('nav a[href="/datasets"]').click();
  assert.equal(await page.locator('#datasets').isVisible(),true);
  await connect(page,token);
  await checkDataset(page,'products');
  assert.match(await page.locator('#dataset-products').innerText(),/not stock units/);
  const employees=page.locator('#dataset-employees');
  await employees.locator('.finding').waitFor();
  assert.match(await employees.innerText(),/aggregates only/i);
  assert.equal(await employees.locator('.dataset-pager, :scope > .table-wrap').count(),0);
  if(!db){
    assert.match(await employees.innerText(),/fewer than five/i);
    assert.equal(await employees.locator('.chart, table').count(),0);
  }
  await page.screenshot({path:path.join(output,'datasets-desktop.png'),fullPage:true});
  await checkMobileDataset(page,'products');
  await page.screenshot({path:path.join(output,'datasets-mobile.png'),fullPage:true});
  await page.setViewportSize(desktop);
  await page.locator('a.brand').click();await page.locator('#daily-briefing').waitFor();await page.locator('#briefing-question').waitFor();assert.equal(await page.locator('#datasets').isVisible(),false,'source records stay in their workspace');assert.match(await page.locator('#home-title').innerText(),/daily briefing/i);
  await page.locator('#disconnect').click();assert.equal(await page.locator('#datasets table').count(),0);
  await page.locator('nav a[href="/retail"]').click();await connect(page,token);
  async function choose(text){const count=await page.locator('.turn').count();await page.locator('.answer').last().getByRole('button',{name:text,exact:true}).click();await page.locator('.turn').nth(count).waitFor();}
  await ask('How were sales?');await choose(options.locations[0].label);await choose('Latest available day');assert.match(await page.locator('.answer').last().textContent(),/net sales/);
  await ask('Show pie chart');assert.equal(await page.locator('.answer').last().locator('.chart canvas').count(),1);
  await ask('which product had the lowest sale');assert.match(await page.locator('.answer').last().locator('.summary').textContent(),/lowest net revenue/);
  await ask('and the highest?');assert.match(await page.locator('.answer').last().locator('.summary').textContent(),/highest net revenue/);
  await ask('by units');assert.match(await page.locator('.answer').last().locator('.summary').textContent(),/units sold/);
  await ask('show all sales by category');
  await page.screenshot({path:path.join(output,'retail-desktop.png'),fullPage:true});
  for(const type of ['bar','horizontal bar','doughnut']){await ask('Show '+type+' chart');assert.equal(await page.locator('.answer').last().locator('.chart canvas').count(),1);}
  await ask('Show daily line chart');await ask('Show area chart');
  await ask('Compare stores');await ask('Show grouped bar chart');for(const type of ['stacked bar','multi-line','heatmap']){await ask('Show '+type+' chart');assert.equal(await page.locator('.answer').last().locator('.chart canvas').count(),1);}
  await ask('Show sales on 2030-01-01');assert.match(await page.locator('.answer').last().textContent(),/No sales records/);await choose('Show latest available day');
  await ask('Current inventory');assert.match(await page.locator('.answer').last().textContent(),/no measured on-hand/);
  await page.locator('nav a[href="/employees"]').click();
  await page.locator('#overview .metric').first().waitFor();
  assert.equal(await page.locator('.turn').count(),0);
  assert.equal(await page.locator('#employee-search').isVisible(),false);
  assert.equal((await fetch(base+'/api/employees/search?q=Test',{headers})).status,403);
  await ask('Show staffing');
  assert.match(await page.locator('.answer').last().innerText(),/anonymized staffing statistics/i);
  if(!db)assert.match(await page.locator('.answer').last().innerText(),/fewer than five/i);
  await ask('Show employees');
  assert.match(await page.locator('.answer').last().innerText(),/aggregate staffing statistics only/i);
  await ask('What is her salary?');
  assert.match(await page.locator('.answer').last().innerText(),/cannot access individual compensation/i);
  assert.equal(await page.locator('.profile-grid, .answer .choices button').count(),0);
  await page.setViewportSize(mobile);
  await page.locator('#workspace-menu').click();
  await page.keyboard.press('Escape');
  assert(await page.locator('#workspace-menu').evaluate(node=>node===document.activeElement));
  await page.locator('#workspace-menu').click();
  await page.locator('nav a[href="/employee-work"]').click();await page.locator('#business').waitFor();assert.match(await page.locator('#business').textContent(),/Teams & projects/);await page.locator('#workspace-menu').click();await page.locator('nav a[href="/management"]').click();assert.match(await page.locator('#business').textContent(),/Business & clients/);
  await page.locator('a.brand').click();await page.screenshot({path:path.join(output,'models-mobile.png'),fullPage:true});assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth),false);
  await page.emulateMedia({reducedMotion:'reduce'});await page.locator('#workspace-menu').click();await page.locator('nav a[href="/management"]').click();assert.equal(await page.locator('#main').evaluate(n=>n.getAnimations().length),0);await page.locator('a.brand').click();assert.equal(await page.locator('#selector').isVisible(),true);
}

async function checkHR(page,base,token){
  const ask=text=>sendQuestion(page,text);
  await page.goto(base+'/datasets');
  await connect(page,token);
  await checkDataset(page,'employees');
  await page.locator('#dataset-products .fine').filter({hasText:/access role does not permit/i}).waitFor();
  assert.match(await page.locator('#dataset-products').innerText(),/access role does not permit/i);
  await checkMobileDataset(page,'employees');
  await page.setViewportSize(desktop);
  await page.locator('nav a[href="/employees"]').click();await page.locator('#employee-search').waitFor();assert.equal(await page.locator('.turn').count(),0);
  await ask('Show employees');const name=await page.locator('.answer').last().locator('.choices button').first().evaluate(n=>n.childNodes[0].textContent);
  await page.locator('.answer').last().locator('.choices button').first().click();await page.locator('.profile-grid').waitFor();assert.equal(await page.locator('.profile-grid').count(),1);await ask('What is her attendance?');assert.match(await page.locator('.answer').last().textContent(),/attendance/i);await ask('What is her salary?');assert.match(await page.locator('.answer').last().textContent(),/monthly gross salary/i);
  await page.locator('#reset').click();await page.locator('#search-name').fill(name.split(' ')[0]);await page.locator('#search-form button').click();await page.locator('#search-results button').first().waitFor();await page.locator('#search-results button').first().click();await page.locator('.profile-grid').waitFor();
  await page.screenshot({path:path.join(output,'employee-desktop.png'),fullPage:true});
  await page.setViewportSize(mobile);
  await page.screenshot({path:path.join(output,'employee-mobile.png'),fullPage:true});
  assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth),false,'mobile overflow');
  await ask('Who should be fired?');assert.match(await page.locator('.answer').last().textContent(),/authorized human/);
}

(async()=>{
  const browser=await chromium.launch({headless:true,channel:process.env.RETAILOPS_BROWSER||undefined});
  try{
    await withWorkspace(browser,'ADMIN',18767,checkAdmin);
    await withWorkspace(browser,'HR_ADMIN',18768,checkHR);
  }finally{await browser.close();}
  const report={
    passed:true,
    dataset:db?'Full imported user-supplied synthetic workbooks':'Disposable CI fixtures',
    checks:[
      'dataset browsing and pagination','daily briefing landing','progressive clarification',
      'ten chart types','future date','inventory boundary','ADMIN aggregate staffing and private access denial',
      'HR_ADMIN employee name search','profile followups','decision refusal','separate workspace conversation',
      'planning workspace entry points','desktop/mobile','memory-only credentials'
    ]
  };
  fs.writeFileSync(path.join(output,'browser.json'),JSON.stringify(report,null,2));
  console.log('PASS: Phase 3 browser workflows ('+report.dataset+')');
})().catch(e=>{console.error(e.stack);process.exitCode=1;});
