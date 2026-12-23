/* Real password/TOTP/cookie flow against disposable synthetic accounts only. */
const {chromium}=require('playwright');
const {spawn,execFileSync}=require('node:child_process');
const {randomUUID}=require('node:crypto');
const fs=require('node:fs'),path=require('node:path'),assert=require('node:assert/strict');
const base='http://127.0.0.1:18770';
const output=path.resolve(process.env.WORKSPACE_OUTPUT_DIR||'validation-output/workspace');
fs.mkdirSync(output,{recursive:true});
const password=randomUUID()+randomUUID();
const tokens=Object.fromEntries(['author','reviewer','hr'].map(r=>[r,randomUUID()+randomUUID()]));
const venv=path.resolve('.venv',process.platform==='win32'?'Scripts/python.exe':'bin/python');
const python=process.env.RETAILOPS_PYTHON||(fs.existsSync(venv)?venv:'python');
const server=spawn(python,['-m','tests.platform.workspace_server','--invite-pipe'],{stdio:['pipe','pipe','pipe'],env:{...process.env,WORKSPACE_TEST_PORT:'18770',WORKSPACE_TEST_PASSWORD:password,WORKSPACE_TEST_TOKENS:JSON.stringify(tokens)}});
let invitation;
require('node:readline').createInterface({input:server.stdout}).on('line',line=>{
  if(line.startsWith('invite='))invitation=line.slice(7);
});
server.stdin.end('invite\n');
let serverError='';server.stderr.on('data',c=>serverError+=c);
const pause=ms=>new Promise(r=>setTimeout(r,ms));
(async()=>{let browser;const checks=[];try{
  let ready=false;for(let i=0;i<150;i++){if(server.exitCode!==null)throw Error('Fixture server failed to start');try{if((await fetch(base+'/health',{signal:AbortSignal.timeout(1000)})).ok){ready=true;break;}}catch{}await pause(300);}assert(ready,'fixture ready');
  browser=await chromium.launch({headless:true,channel:process.env.WORKSPACE_BROWSER||'chrome'});
  const context=await browser.newContext({viewport:{width:1440,height:1000},reducedMotion:'reduce'});
  const page=await context.newPage();const errors=[];page.on('pageerror',e=>errors.push(e.message));
  const click=name=>page.getByRole('button',{name,exact:true}).click();
  async function passwordStep(){await page.getByLabel('Email address',{exact:true}).fill('author@example.test');await page.getByLabel('Password',{exact:true}).fill(password);await click('Continue');await page.locator('#code').waitFor();}
  await page.goto(base+'/models');assert.equal(new URL(page.url()).pathname,'/login');
  await passwordStep();await page.getByRole('heading',{name:'Set up your authenticator',exact:true}).waitFor();
  const key=await page.locator('#setup-key').innerText();
  // Feed the disposable setup key through stdin, never a command line or log.
  const code=execFileSync(python,['-c','import pyotp; print(pyotp.TOTP(input()).now())'],{input:key+'\n',encoding:'utf8'}).trim();
  await page.getByLabel('Authenticator or recovery code',{exact:true}).fill(code);await click('Verify and sign in');
  await page.getByRole('heading',{name:'Save your recovery codes',exact:true}).waitFor();
  const recovery=(await page.locator('#codes').innerText()).trim().split('\n');assert.equal(recovery.length,10);
  await click('I saved my codes — open workspace');await page.getByRole('button',{name:'Assistant',exact:true}).waitFor();
  assert.equal(await page.locator('#codes').count(),0);
  assert.equal(await page.evaluate(()=>localStorage.length+sessionStorage.length),0);
  const cookies=await context.cookies();
  for(const name of ['retailops_access','retailops_refresh']){const c=cookies.find(c=>c.name===name);assert(c.httpOnly);assert.equal(c.sameSite,'Strict');assert.equal(await page.evaluate(n=>document.cookie.includes(n+'='),name),false);}
  checks.push('password plus real TOTP enrollment opens React workspace; recovery codes clear and credentials stay out of browser storage');

  let csrfSeen=false;
  page.on('request',r=>{if(r.url()===base+'/api/specialists/clients/drafts'&&r.method()==='POST')csrfSeen=Boolean(r.headers()['x-csrf-token']);});
  await click('Draft inbox');await page.getByText('Create an evidence-backed weekly draft',{exact:true}).click();
  await page.getByLabel('Project',{exact:true}).selectOption('project-1');await click('Save unsent draft');
  await page.getByText('Version 1 · Pending · Not sent',{exact:true}).waitFor();assert(csrfSeen);
  assert.equal(await page.getByRole('button',{name:'Approve this version',exact:true}).count(),0);
  checks.push('cookie-authenticated draft write carries CSRF and preserves author/reviewer separation');

  const oldRefresh=cookies.find(c=>c.name==='retailops_refresh').value;
  await context.clearCookies({name:'retailops_access'});
  let rotations=0;
  await page.route('**/api/password/refresh',async r=>{rotations++;const response=await r.fetch();await pause(150);await r.fulfill({response});});
  const statuses=await page.evaluate(async()=>Promise.all(['/api/supervisor/options','/api/password/sessions'].map(async url=>(await fetch(url,{cache:'no-store'})).status)));
  assert.deepEqual(statuses,[200,200]);assert.equal(rotations,1);
  assert.notEqual((await context.cookies()).find(c=>c.name==='retailops_refresh').value,oldRefresh);
  await page.unroute('**/api/password/refresh');
  await click('Assistant');await page.getByLabel('Ask RetailOps').fill('Executive summary');await click('Ask assistant');await page.locator('.turn').waitFor();
  assert.equal(await page.locator('.specialist').count(),3);
  checks.push('missing access cookie triggers one real refresh rotation for parallel requests; scoped analysis still works');

  await page.getByText('Existing workflows',{exact:true}).click();await page.getByRole('link',{name:'Account security',exact:true}).click();
  await page.getByRole('heading',{name:'Active sessions',exact:true}).waitFor();await click('Sign out here');await page.locator('#password-form').waitFor();
  assert.equal(await page.evaluate(async()=>(await fetch('/api/auth/session')).status),401);
  assert.equal((await context.cookies()).filter(c=>c.name.startsWith('retailops_')).length,0);
  checks.push('account session revocation invalidates workspace access and clears cookies');

  await passwordStep();assert.equal(await page.locator('#setup').isVisible(),false);
  await page.getByLabel('Use a recovery code',{exact:true}).check();await page.getByLabel('Authenticator or recovery code',{exact:true}).fill(recovery[0]);await click('Verify and sign in');
  await page.getByRole('button',{name:'Assistant',exact:true}).waitFor();await Promise.all([page.waitForResponse(r=>r.url()===base+'/api/auth/logout'),click('Sign out')]);await page.getByRole('link',{name:'Sign in',exact:true}).waitFor();
  assert.equal((await context.cookies()).filter(c=>c.name.startsWith('retailops_')).length,0);
  await page.getByRole('link',{name:'Sign in',exact:true}).click();await passwordStep();
  await page.getByLabel('Use a recovery code',{exact:true}).check();await page.getByLabel('Authenticator or recovery code',{exact:true}).fill(recovery[0]);await click('Verify and sign in');
  await page.getByRole('status').filter({hasText:'Access could not be verified.'}).waitFor();
  assert.equal(await page.evaluate(async()=>(await fetch('/api/auth/session')).status),401);
  assert.deepEqual(errors,[]);
  checks.push('recovery-code login works once; workspace disconnect logs out and replay is rejected');
  assert(invitation,'fixture provided invitation');
  const viewerPassword=randomUUID()+randomUUID();
  async function acceptInvitation(secret){
    await page.goto(base+'/login?invite');
    // Playwright can include the fill value in error details.
    await page.locator('#handoff').fill(invitation).catch(()=>{throw Error('Invitation input failed');});
    await page.locator('#new-password').fill(secret);
    await page.locator('#confirm-password').fill(secret);
    const [response]=await Promise.all([
      page.waitForResponse(r=>r.url()===base+'/api/password/accept-invite'),
      page.locator('#handoff-form button').first().click()
    ]);
    return response.status();
  }
  async function assertSignedOut(){
    assert.equal(await page.evaluate(async()=>(await fetch('/api/auth/session')).status),401);
    assert.equal((await context.cookies()).filter(c=>['retailops_access','retailops_refresh'].includes(c.name)).length,0);
  }
  assert.equal(await acceptInvitation(viewerPassword),200);
  await page.getByText('Password saved. Sign in to set up your authenticator.',{exact:true}).waitFor();
  await assertSignedOut();
  const replay=await acceptInvitation(randomUUID()+randomUUID());
  invitation=undefined;
  assert([400,401,403].includes(replay),'invitation replay rejected');
  await page.getByRole('status').filter({hasText:'Access could not be verified.'}).waitFor();
  await assertSignedOut();
  await page.goto(base+'/login');
  await page.locator('#email').fill('viewer@example.test');
  await page.locator('#password').fill(viewerPassword);
  await click('Continue');
  await page.getByRole('heading',{name:'Set up your authenticator',exact:true}).waitFor();
  await assertSignedOut();
  const viewerKey=await page.locator('#setup-key').innerText();
  const viewerCode=execFileSync(python,['-c','import pyotp; print(pyotp.TOTP(input()).now())'],{input:viewerKey+'\n',encoding:'utf8'}).trim();
  await page.locator('#code').fill(viewerCode);
  await click('Verify and sign in');
  await page.getByRole('heading',{name:'Save your recovery codes',exact:true}).waitFor();
  assert.equal(await page.evaluate(async()=>(await fetch('/api/auth/session')).status),200);
  assert.deepEqual(errors,[]);
  checks.push('viewer invitation accepts once, rejects replay and requires TOTP enrollment before session access');
  // Screenshots are deliberately excluded: login/setup/recovery screens contain secrets, even in this fixture.
  fs.writeFileSync(path.join(output,'sessions-report.json'),JSON.stringify({passed:true,checks,limits:['Disposable synthetic accounts and local HTTP exception','No production HTTPS or cross-tab/distributed refresh claim','Account reset/role-mapping acceptance remains open']},null,2));
  console.log('PASS '+checks.length+' connected password/session checks');
}catch(e){console.error('Workspace session acceptance failed (credential screens are not captured).');throw e;}
finally{if(browser)await browser.close();try{await fetch(base+'/test-shutdown',{method:'POST',headers:{Authorization:'Bearer '+tokens.reviewer,Origin:base},signal:AbortSignal.timeout(3000)});}catch{}for(let i=0;i<30&&server.exitCode===null;i++)await pause(200);if(server.exitCode===null)server.kill();}})().catch(e=>{console.error(e.stack);process.exitCode=1;});
