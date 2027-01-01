/* Disposable synthetic world and real APIs; delayed responses are browser fault injection. */
const {chromium,firefox}=require('playwright');
const {spawn,execFileSync}=require('node:child_process');
const {randomUUID}=require('node:crypto');
const fs=require('node:fs'), path=require('node:path'), assert=require('node:assert/strict');
const base='http://127.0.0.1:18769';
const output=path.resolve(process.env.WORKSPACE_OUTPUT_DIR||'validation-output/workspace');fs.mkdirSync(output,{recursive:true});
const tokens=Object.fromEntries(['author','reviewer','hr'].map(r=>[r,randomUUID()+randomUUID()]));
const venvPython=path.resolve('.venv',process.platform==='win32'?'Scripts/python.exe':'bin/python');
const fixturePython=process.env.RETAILOPS_PYTHON||(fs.existsSync(venvPython)?venvPython:'python');
const server=spawn(fixturePython,['-m','tests.platform.workspace_server'],{stdio:['ignore','pipe','pipe'],env:{...process.env,WORKSPACE_TEST_TOKENS:JSON.stringify(tokens)}});
let serverError='';server.stderr.on('data',c=>serverError+=c);
const pause=ms=>new Promise(r=>setTimeout(r,ms));
async function api(role,route,body,method='POST'){const r=await fetch(base+'/api/'+route,{method:body?method:'GET',signal:AbortSignal.timeout(30000),headers:{Authorization:'Bearer '+tokens[role],'Content-Type':'application/json'},...(body?{body:JSON.stringify(body)}:{})});assert(r.ok,`API ${route} ${r.status}`);return r.json();}
(async()=>{let browser;const checks=[];try{
  let ready=false;for(let i=0;i<150;i++){if(server.exitCode!==null)throw Error(serverError);try{if((await fetch(base+'/health')).ok){ready=true;break;}}catch{}await pause(300);}assert(ready,'fixture server ready');
  execFileSync(fixturePython,['-m','scripts.check_workspace_assets','--base-url',base],{timeout:30000});checks.push('packaged HTML, JavaScript and CSS match real HTTP content');
  browser=process.env.WORKSPACE_BROWSER==='firefox' ? await firefox.launch({headless:true}) :
    await chromium.launch({headless:true,channel:process.env.WORKSPACE_BROWSER||'chrome'});
  const errors=[];
  const {checkEntry,audit}=require('./workspace_accessibility.cjs');
  const publicPage=await browser.newPage({reducedMotion:'reduce'});
  publicPage.on('pageerror',e=>errors.push(e.message));
  for (const [route,entry] of [['/models','token'],['/login','email']]) {
    await publicPage.goto(base+route);
    await checkEntry(publicPage,entry,output);
  }
  await publicPage.close();
  checks.push('Email and local-token views, keyboard shortcut, 320–1440 widths and axe');
  async function connect(role){const p=await browser.newPage({viewport:{width:1440,height:1000},reducedMotion:'reduce'});p.on('pageerror',e=>errors.push(e.message));await p.goto(base+'/models');await p.getByText('Connect with a local access token',{exact:true}).waitFor();await p.getByLabel('Access token',{exact:true}).fill(tokens[role]);await p.getByRole('button',{name:'Connect workspace',exact:true}).click();await p.getByRole('button',{name:'Assistant',exact:true}).waitFor();return p;}
  await require('./workspace_phase7_checks.cjs')({connect,checks,output});
  if (process.argv.includes('--reports-only')) {
    assert.deepEqual(errors,[]);
    console.log('PASS',checks);
    return;
  }
  const page=await connect('reviewer');await page.locator('#daily-briefing').getByText('Refresh report',{exact:true}).waitFor();checks.push('briefing loads via existing API');
  await page.getByRole('button',{name:'Assistant',exact:true}).click();await page.getByLabel('Client',{exact:true}).selectOption('client-1');
  await page.getByLabel('Ask RetailOps').fill('Give me an executive summary');await page.getByLabel('Ask RetailOps').press('Enter');await page.locator('.turn').waitFor();await page.getByRole('button',{name:'Ask assistant',exact:true}).waitFor();
  assert.equal(await page.locator('.specialist').count(),4);assert.equal(await page.locator('.execution li').count(),4);assert.match(await page.locator('.execution').innerText(),/Local rules routing/);assert.match(await page.locator('.source-note').innerText(),/2026-12-01/);assert.match(await page.locator('.turn').innerText(),/No operational changes made/);
  await page.locator('.turn').getByText('Synthetic · Data as of 2026-12-01',{exact:true}).waitFor();
  await audit(page,'Assistant response');
  await page.locator('.sources summary').first().click();assert.match(await page.locator('.sources[open]').first().innerText(),/world|stock|project|sales|snapshot/);checks.push('real four-tool portfolio, actual timing and evidence');
  await page.locator('.sources summary').first().click();await page.screenshot({path:path.join(output,'assistant-1440.png'),fullPage:true});await page.screenshot({path:path.join(output,'viewport-1440.png')});await page.setViewportSize({width:390,height:844});assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth),false);await page.screenshot({path:path.join(output,'assistant-390.png'),fullPage:true});await page.screenshot({path:path.join(output,'viewport-390.png')});
  await page.keyboard.press('Tab');assert(await page.evaluate(()=>document.activeElement!==document.body));assert.equal(await page.evaluate(()=>document.getAnimations().length),0);checks.push('390/1440 layout, keyboard and reduced motion');
  await page.setViewportSize({width:1440,height:1000});
  let release,arrived;const received=new Promise(r=>arrived=r);await page.route('**/api/supervisor/chat',async route=>{const response=await route.fetch();arrived();await new Promise(r=>release=r);await route.fulfill({response});});
  await page.getByLabel('Ask RetailOps').fill('Show project status');await page.getByRole('button',{name:'Ask assistant',exact:true}).click();await received;await page.getByLabel('Client',{exact:true}).selectOption('client-2');release();await pause(200);assert.equal(await page.locator('.turn').count(),0);await page.unroute('**/api/supervisor/chat');checks.push('late response cannot cross a client switch');
  await page.route('**/api/supervisor/chat',route=>route.fulfill({status:401,contentType:'application/json',body:'{"detail":"Expired"}'}));await page.getByLabel('Ask RetailOps').fill('Executive summary');await page.getByRole('button',{name:'Ask assistant',exact:true}).click();await page.getByRole('button',{name:'Connect workspace',exact:true}).waitFor();assert.equal(await page.locator('.specialist').count(),0);assert.equal(await page.evaluate(()=>localStorage.length+sessionStorage.length),0);await page.close();checks.push('session expiry clears all visible data and credentials');
  const route='specialists/clients/drafts';for(let i=0;i<12;i++)await api('author',route,{operation_id:randomUUID(),query:{client_id:'client-1',project_id:'project-1',mode:'weekly_report'}});
  const author=await connect('author');await author.getByRole('button',{name:'Draft inbox',exact:true}).click();await author.locator('.draft-list li').nth(9).waitFor();await author.getByRole('button',{name:'Older drafts',exact:true}).click();await author.waitForFunction(()=>document.querySelectorAll('.draft-list li').length===2);assert(await author.getByRole('button',{name:'Older drafts',exact:true}).isDisabled());checks.push('stable cursor pagination over real persisted drafts');
  await author.getByRole('button',{name:'Newest drafts',exact:true}).click();await author.locator('.draft-list li').nth(9).waitFor();await author.locator('.draft-list button').first().click();await author.getByRole('button',{name:'Withdraw draft',exact:true}).waitFor();assert.equal(await author.getByRole('button',{name:'Approve this version',exact:true}).count(),0);checks.push('author cannot approve own draft');
  await author.getByRole('button',{name:'Back to inbox',exact:true}).click();await author.getByText('Create an evidence-backed weekly draft',{exact:true}).click();await author.getByLabel('Project',{exact:true}).selectOption('project-1');
  await author.getByLabel('Recipient (optional)',{exact:true}).fill('review@example.test');
  let dropped=false;const ids=[];await author.route('**/api/specialists/clients/drafts',async r=>{if(r.request().method()!=='POST')return r.continue();ids.push(r.request().postDataJSON().operation_id);if(!dropped){dropped=true;await r.fetch();await r.abort('failed');}else await r.continue();});await author.getByRole('button',{name:'Save unsent draft',exact:true}).click();await author.getByRole('alert').waitFor();await author.getByRole('button',{name:'Save unsent draft',exact:true}).click();await author.locator('.draft > h3').waitFor();assert.equal(ids.length,2);assert.equal(ids[0],ids[1]);assert.equal((await api('author',route+'?client_id=client-1')).total,13);checks.push('lost mutation response retries with same receipt, one draft only');
  const reviewer=await connect('reviewer');await reviewer.getByRole('button',{name:'Draft inbox',exact:true}).click();await reviewer.locator('.draft-list button').first().click();await reviewer.getByLabel('Reason').fill('Synthetic acceptance: source evidence checked');await reviewer.getByRole('button',{name:'Approve this version',exact:true}).click();await reviewer.getByText('Version 2 · Approved · Not sent',{exact:true}).waitFor();await reviewer.getByRole('button',{name:'Load revision history',exact:true}).click();await reviewer.locator('.revision-history').waitFor();checks.push('different reviewer approves exact version, immutable history, never sent');
  await reviewer.locator('.draft-trail').waitFor();
  await reviewer.getByText(/Synthetic · Data as of .* · Recipient review@example.test/).waitFor();
  assert.equal(await reviewer.getByRole('button',{name:'Send approved version via Gmail'}).count(),0);
  await reviewer.getByRole('button',{name:'Keep in local outbox'}).waitFor();
  await audit(reviewer,'Reviewed draft');
  checks.push('Assistant and draft review accessibility scans');
  await reviewer.screenshot({path:path.join(output,'inbox-1440.png'),fullPage:true});await reviewer.getByRole('button',{name:'Back to inbox',exact:true}).click();await reviewer.locator('.draft-list button').nth(1).click();await reviewer.getByLabel('Reason').fill('Conflicting reviewer acceptance');const pending=(await api('reviewer',route+'?client_id=client-1')).items[1];await api('reviewer',route+'/'+pending.id+'/review',{operation_id:randomUUID(),expected_version:pending.version,decision:'rejected',reason:'Other review won the race'});await reviewer.getByRole('button',{name:'Approve this version',exact:true}).click();await reviewer.getByRole('alert').waitFor();assert.match(await reviewer.getByRole('alert').innerText(),/changed|decided/);checks.push('stale version cannot overwrite another review');
  await require('./workspace_inbox_checks.cjs')({connect,api,checks,output});
  await require('./workspace_inventory_checks.cjs')({connect,api,checks,output});
  await require('./workspace_phase4_checks.cjs')({connect,checks});
  await require('./workspace_phase5_checks.cjs')({connect,checks});
  const hr=await connect('hr');assert.equal(await hr.getByRole('button',{name:'Draft inbox',exact:true}).count(),0);await hr.getByRole('button',{name:'Assistant',exact:true}).click();await hr.getByLabel('Ask RetailOps').fill('Executive summary');await hr.getByRole('button',{name:'Ask assistant',exact:true}).click();await hr.locator('.turn').waitFor();assert.equal(await hr.locator('.specialist').count(),2);checks.push('HR only sees permitted results; inbox hidden');
  await hr.getByRole('button',{name:'Daily briefing',exact:true}).click();await hr.getByRole('button',{name:'Assistant',exact:true}).click();assert.equal(await hr.locator('.turn').count(),1);checks.push('conversation preserved across workspace tabs');await reviewer.getByRole('button',{name:'Disconnect',exact:true}).click();assert.equal(await reviewer.locator('.draft').count(),0);await hr.getByText('Existing workflows',{exact:true}).click();await hr.getByRole('link',{name:'Retail operations & decisions',exact:true}).click();await hr.locator('a.brand').click();await hr.getByRole('heading',{name:'Your operations workspace.',exact:true}).waitFor();checks.push('legacy workflow returns to unified entry without credential storage');assert.deepEqual(errors,[]);assert.equal(await reviewer.evaluate(()=>localStorage.length+sessionStorage.length),0);
  fs.writeFileSync(path.join(output,'report.json'),JSON.stringify({passed:true,checks,limits:['Disposable seeded world; not active daily dataset','Rules routing; no real LLM','Token sessions; password/TOTP regression remains separate','Browser mobile emulation only']},null,2));console.log('PASS '+checks.length+' connected workspace browser checks');
}catch(e){if(browser){const pages=browser.contexts().flatMap(c=>c.pages());for(let i=0;i<pages.length;i++){await pages[i].screenshot({path:path.join(output,'failure-'+i+'.png')});console.error((await pages[i].locator('body').innerText()).slice(0,3500));}}console.error(serverError.slice(-1800));throw e;}finally{if(browser)await browser.close();try{await fetch(base+'/test-shutdown',{method:'POST',headers:{Authorization:'Bearer '+tokens.reviewer}});}catch{}for(let i=0;i<30&&server.exitCode===null;i++)await pause(200);if(server.exitCode===null)server.kill();}})().catch(e=>{console.error(e.stack);process.exitCode=1;});
