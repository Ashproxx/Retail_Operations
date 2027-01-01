/* Real password/TOTP/cookie flow against disposable synthetic accounts only. */
const {chromium}=require('playwright');
const {spawn,execFileSync}=require('node:child_process');
const {randomUUID}=require('node:crypto');
const {once}=require('node:events');
const {createInterface}=require('node:readline');
const fs=require('node:fs'),path=require('node:path'),assert=require('node:assert/strict');
const output=path.resolve(process.env.WORKSPACE_OUTPUT_DIR||'validation-output/workspace');
const venv=path.resolve('.venv',process.platform==='win32'?'Scripts/python.exe':'bin/python');
const python=process.env.RETAILOPS_PYTHON||(fs.existsSync(venv)?venv:'python');
const pause=ms=>new Promise(r=>setTimeout(r,ms));
const newSecret=()=>randomUUID()+randomUUID();

// Keep the setup key in a private pipe and wait for a real unused authenticator step.
function authenticator(key){
  let last=-1;
  return async function nextTotp(){
    while(Math.floor(Date.now()/30000)<=last)await pause((last+1)*30000-Date.now()+50);
    last=Math.floor(Date.now()/30000);
    return execFileSync(python,['-c','import pyotp,sys; sys.stdout.write(pyotp.TOTP(input()).at(int(input())))'],{
      input:key+'\n'+last*30+'\n',encoding:'utf8',stdio:['pipe','pipe','ignore']
    });
  };
}

async function withEnrolledAuthor(port,checks,journey){
  const base='http://127.0.0.1:'+port;
  const password=newSecret();
  const tokens=Object.fromEntries(['author','reviewer','hr'].map(r=>[r,newSecret()]));
  const server=spawn(python,['-m','tests.platform.workspace_server','--handoff-pipe'],{
    stdio:['pipe','pipe','ignore'],
    env:{...process.env,WORKSPACE_TEST_PORT:String(port),WORKSPACE_TEST_PASSWORD:password,WORKSPACE_TEST_TOKENS:JSON.stringify(tokens)}
  });
  const replies=createInterface({input:server.stdout});
  async function issue(command){
    const reply=once(replies,'line',{signal:AbortSignal.timeout(10000)});
    server.stdin.write(command+'\n');
    const [line]=await reply;
    assert(line.startsWith(command+'=')&&line.length>command.length+32);
    return line.slice(command.length+1);
  }
  let browser;
  try{
    let ready=false;
    for(let i=0;i<150;i++){
      if(server.exitCode!==null)throw Error('Fixture server failed to start');
      try{if((await fetch(base+'/health',{signal:AbortSignal.timeout(1000)})).ok){ready=true;break;}}catch{}
      await pause(300);
    }
    assert(ready,'fixture ready');
    browser=await chromium.launch({headless:true,channel:process.env.WORKSPACE_BROWSER||'chrome'});
    let errors=0;
    async function newPage(){
      const session=await browser.newContext({viewport:{width:1440,height:1000},reducedMotion:'reduce'});
      const page=await session.newPage();
      page.on('pageerror',()=>errors++);
      return page;
    }
    const page=await newPage(),context=page.context();
    const click=name=>page.getByRole('button',{name,exact:true}).click();
    const sessionStatus=(target=page)=>target.evaluate(async()=>(await fetch('/api/auth/session')).status);
    async function assertSignedOut(target=page){
      assert.equal(await sessionStatus(target),401);
      assert.equal((await target.context().cookies()).filter(c=>c.name.startsWith('retailops_')).length,0);
    }
    async function submit(target,button,endpoint,expected=200){
      const [response]=await Promise.all([
        target.waitForResponse(r=>r.url()===base+'/api/password/'+endpoint&&r.request().method()==='POST'),
        target.getByRole('button',{name:button,exact:true}).click()
      ]);
      assert.equal(response.status(),expected);
      if(expected===401){
        await target.getByRole('status').filter({hasText:'Access could not be verified.'}).waitFor();
        if(endpoint==='recovery/rotate')assert.equal(await sessionStatus(target),200);
        else await assertSignedOut(target);
      }
    }
    async function passwordStep(secret=password,expected=200,email='author@example.test'){
      await page.getByLabel('Email address',{exact:true}).fill(email);
      await page.getByLabel('Password',{exact:true}).fill(secret);
      await submit(page,'Continue','begin',expected);
      if(expected===200)await page.locator('#code').waitFor();
      else assert.equal(await page.locator('#code').isVisible(),false);
    }
    async function factorStep(code,recovery=false,expected=200){
      await page.getByLabel('Use a recovery code',{exact:true}).setChecked(recovery);
      await page.getByLabel('Authenticator or recovery code',{exact:true}).fill(code);
      await submit(page,'Verify and sign in','complete',expected);
      if(expected===200)await page.getByRole('button',{name:'Assistant',exact:true}).waitFor();
      else assert.equal(await page.locator('#code').inputValue(),'');
    }
    async function enroll(){
      await page.getByRole('heading',{name:'Set up your authenticator',exact:true}).waitFor();
      await assertSignedOut();
      if (checks.length===1) {
        const viewport=page.viewportSize();
        for (const width of [1440,390,320]) {
          await page.setViewportSize({width,height:844});
          await require('./workspace_accessibility.cjs').checkStudio(page);
        }
        await page.setViewportSize(viewport);
      }
      const nextTotp=authenticator(await page.locator('#setup-key').innerText());
      await page.locator('#code').fill(await nextTotp());
      await submit(page,'Verify and sign in','enroll');
      await page.getByRole('heading',{name:'Save your recovery codes',exact:true}).waitFor();
      const recovery=(await page.locator('#codes').innerText()).trim().split('\n');
      assert.equal(recovery.length,10);
      assert.equal(await sessionStatus(),200);
      return {nextTotp,recovery};
    }

    await page.goto(base+'/models');
    assert.equal(new URL(page.url()).pathname,'/login');
    if (!checks.length) {
      fs.mkdirSync(output,{recursive:true});
      const demo = page.locator('opening-story');
      await demo.getByText('Review order',{exact:true}).waitFor();
      await demo.getByRole('button',{name:/fewer blazer/}).press('Enter');
      await demo.getByText('Stock OK',{exact:true}).waitFor();
      await demo.getByRole('button',{name:/more blazer/}).press('Space');
      await demo.getByText('Review order',{exact:true}).waitFor();
      await require('./workspace_accessibility.cjs').checkEntry(page,'entry',output);
      checks.push('Public demo threshold, keyboard controls and 320–1440 layouts and axe');
    }
    await passwordStep();
    const {nextTotp,recovery}=await enroll();
    await click('I saved my codes — open workspace');
    await page.getByRole('button',{name:'Assistant',exact:true}).waitFor();
    await page.locator('.topbar').filter({hasText:'Manager · Management'}).waitFor();
    assert.equal(await page.locator('#codes').count(),0);
    assert.equal(await page.evaluate(()=>localStorage.length+sessionStorage.length),0);
    await journey({base,page,context,newPage,checks,password,recovery,nextTotp,click,issue,submit,
      passwordStep,factorStep,enroll,sessionStatus,assertSignedOut});
    assert.equal(errors,0);
  }finally{
    server.stdin.end();
    if(browser)await browser.close();
    try{
      await fetch(base+'/test-shutdown',{method:'POST',headers:{Authorization:'Bearer '+tokens.reviewer,Origin:base},signal:AbortSignal.timeout(3000)});
    }catch{}
    for(let i=0;i<30&&server.exitCode===null;i++)await pause(200);
    if(server.exitCode===null)server.kill();
  }
}

async function checkSessions({base,page,context,newPage,checks,password,recovery,nextTotp,click,issue,submit,
  passwordStep,factorStep,enroll,sessionStatus,assertSignedOut}){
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
  assert((await context.cookies()).find(c=>c.name==='retailops_refresh').value!==oldRefresh);
  await page.unroute('**/api/password/refresh');
  await click('Assistant');await page.getByLabel('Ask RetailOps').fill('Executive summary');await click('Ask assistant');await page.locator('.turn').waitFor();
  assert.equal(await page.locator('.specialist').count(),3);
  checks.push('missing access cookie triggers one real refresh rotation for parallel requests; scoped analysis still works');
  await click('Projects');
  await page.locator('.records tbody tr').first().waitFor();
  await page.locator('.report-export summary').click();
  const download=page.waitForEvent('download');
  await click('CSV');
  assert.match((await download).suggestedFilename(),/^retailops-projects-.*\.csv$/);
  checks.push('authenticated manager can read and export a scoped project report with cookie and CSRF protection');

  await page.getByText('Existing workflows',{exact:true}).click();await page.getByRole('link',{name:'Account security',exact:true}).click();
  await page.getByRole('heading',{name:'Active sessions',exact:true}).waitFor();await click('Sign out here');await page.locator('#password-form').waitFor();
  assert.equal(await page.evaluate(async()=>(await fetch('/api/auth/session')).status),401);
  assert.equal((await context.cookies()).filter(c=>c.name.startsWith('retailops_')).length,0);
  checks.push('account session revocation invalidates workspace access and clears cookies');

  await passwordStep();
  assert.equal(await page.locator('#setup').isVisible(),false);
  await factorStep(recovery[0],true);
  async function signOut(){
    await Promise.all([page.waitForResponse(r=>r.url()===base+'/api/auth/logout'),click('Sign out')]);
    await page.getByRole('link',{name:'Sign in',exact:true}).waitFor();
    await assertSignedOut();
    await page.getByRole('link',{name:'Sign in',exact:true}).click();
  }
  await signOut();
  await passwordStep();
  await factorStep(recovery[0],true,401);
  checks.push('recovery-code login works once; workspace disconnect logs out and replay is rejected');
  await factorStep(recovery[1],true);

  async function handoff(target,token,secret,expected,factor,recover=false){
    await target.locator('#handoff').fill(token);
    await target.locator('#new-password').fill(secret);
    await target.locator('#confirm-password').fill(secret);
    if(factor){
      await target.locator('#reset-recovery').setChecked(recover);
      await target.locator('#reset-code').fill(factor);
    }
    await submit(target,'Set password',factor?'reset':'accept-invite',expected);
    if(expected===200){
      await target.getByRole('status').filter({hasText:factor?'Password reset. Sign in again':'Password saved. Sign in to set up your authenticator.'}).waitFor();
      assert.equal(target.url(),base+'/login');
      await assertSignedOut(target);
    }
    assert(await target.locator('#handoff-form input').evaluateAll(items=>items.every(i=>i.type==='checkbox'?!i.checked:!i.value)));
  }

  async function resetPassword(previous,factor,recover,unused){
    // A separate cookie jar keeps the original session alive until a successful reset.
    const resetPage=await newPage();
    await resetPage.goto(base+'/login');
    await resetPage.getByRole('link',{name:'Forgot your password?',exact:true}).click();
    await resetPage.getByRole('heading',{name:'Reset your password',exact:true}).waitFor();
    const token=await issue('reset'),replacement=newSecret();
    if(recover){
      // An already consumed recovery code must fail without burning the administrator's code.
      await handoff(resetPage,token,replacement,401,recovery[0],true);
    }
    assert.equal(await sessionStatus(),200);
    await handoff(resetPage,token,replacement,200,factor,recover);
    const [refresh,access]=await Promise.all([
      page.waitForResponse(r=>r.url()===base+'/api/password/refresh'),
      sessionStatus()
    ]);
    assert.equal(access,401);
    assert.equal(refresh.status(),401);
    // Use an independently valid factor for replay, then prove it still works at sign-in.
    await resetPage.goto(base+'/login?reset');
    await handoff(resetPage,token,newSecret(),401,unused,true);
    await resetPage.context().close();
    await context.clearCookies();
    await page.goto(base+'/login');
    await passwordStep(previous,401);
    await passwordStep(replacement);
    assert.equal(await page.locator('#setup').isVisible(),false);
    if(recover)await factorStep(factor,true,401);
    await factorStep(unused,true);
    assert.equal(await sessionStatus(),200);
    return replacement;
  }
  const replacement=await resetPassword(password,recovery[2],true,recovery[3]);
  checks.push('reset rejects a used factor, consumes one recovery code, rejects replay and the old password, and requires MFA with the new password');
  await resetPassword(replacement,await nextTotp(),false,recovery[4]);
  checks.push('fresh authenticator reset also rejects replay; both resets invalidate access and refresh in a separate browser session');
  const activity=await context.newPage();
  await activity.goto(base+'/login?sessions');
  await activity.getByRole('heading',{name:'Recent security alerts'}).waitFor();
  for(const message of ['An operator issued a password reset code.', 'Your password was reset and previous sessions were closed.']){
    assert.equal(await activity.locator('#alerts li').filter({hasText:message}).count(),2);
  }
  await activity.close();
  await signOut();

  const invitation=await issue('invite'),viewerPassword=newSecret();
  await page.goto(base+'/login?invite');
  await handoff(page,invitation,viewerPassword,200);
  await page.goto(base+'/login?invite');
  await handoff(page,invitation,newSecret(),401);
  await page.goto(base+'/login');
  await passwordStep(viewerPassword,200,'viewer@example.test');
  await enroll();
  await click('I saved my codes — open workspace');
  await page.locator('.topbar').filter({hasText:'Viewer · Analyst'}).waitFor();
  await page.goto(base+'/login?sessions');
  await page.getByRole('heading',{name:'Recent security alerts'}).waitFor();
  for(const message of ['An operator issued an invitation to your account.', 'Your invitation was accepted and a password was set.', 'An authenticator was enrolled and recovery codes were issued.']){
    assert.equal(await page.locator('#alerts li').filter({hasText:message}).count(),1);
  }
  assert.equal(await page.locator('#alerts li').filter({hasText:'reset'}).count(),0);
  checks.push('Manager and Viewer see their own role labels and security alerts for resets, invitations and authenticator enrollment');
  checks.push('viewer invitation accepts once, rejects replay and requires TOTP enrollment before session access');
}

async function checkReenrollment({base,page,context,checks,password,recovery,click,issue,submit,
  passwordStep,factorStep,enroll,sessionStatus,assertSignedOut}){
  const handoff=await issue('reenroll');
  assert.equal(await sessionStatus(),401);
  await context.clearCookies();
  await page.goto(base+'/login');
  await passwordStep(password,401);
  await page.getByRole('link',{name:'Accept an invitation',exact:true}).click();
  const replacement=newSecret();
  await page.locator('#handoff').fill(handoff);
  await page.locator('#new-password').fill(replacement);
  await page.locator('#confirm-password').fill(replacement);
  await submit(page,'Set password','accept-invite');
  await page.locator('#password-form').waitFor();
  await assertSignedOut();
  await passwordStep(replacement);
  const fresh=await enroll();
  assert(fresh.recovery.every(code=>!recovery.includes(code)));
  await click('I saved my codes — open workspace');
  await page.locator('.topbar').filter({hasText:'Manager · Management'}).waitFor();
  await page.goto(base+'/login?sessions');
  await page.locator('#alerts li').filter({hasText:'An operator reset your sign-in methods and closed previous sessions.'}).waitFor();
  await click('Sign out here');
  await passwordStep(replacement);
  await factorStep(recovery[0],true,401);
  await factorStep(fresh.recovery[0],true);
  checks.push('verified operator recovery closes old sessions, requires new password and MFA enrollment, preserves the role, alerts the owner and rejects old backup codes');
}

async function checkRotation({base,page,checks,password,recovery,nextTotp,click,submit,
  passwordStep,factorStep,sessionStatus,assertSignedOut}){
  const replaced='Recovery codes were replaced.',used='A recovery code was used to sign in.';
  const alerts=message=>page.locator('#alerts li').filter({hasText:message});
  const codes=page.locator('#codes');
  let rotations=0,refreshes=0;
  page.on('request',r=>{
    if(r.url()===base+'/api/password/recovery/rotate')rotations++;
    if(r.url()===base+'/api/password/refresh')refreshes++;
  });
  async function security(){
    await page.getByText('Existing workflows',{exact:true}).click();
    await page.getByRole('link',{name:'Account security',exact:true}).click();
    await page.getByRole('heading',{name:'Recent security alerts',exact:true}).waitFor();
    assert.equal(await codes.textContent(),'');
    assert.equal(await page.evaluate(()=>localStorage.length+sessionStorage.length),0);
  }
  async function rotate(secret,code,expected){
    await page.getByLabel('Current password',{exact:true}).fill(secret);
    await page.getByLabel('Authenticator code',{exact:true}).fill(code);
    await submit(page,'Replace all recovery codes','recovery/rotate',expected);
    if(expected===200)await page.getByRole('heading',{name:'Save your recovery codes',exact:true}).waitFor();
    else{
      assert.equal(await codes.isVisible(),false);
      assert.equal(await codes.textContent(),'');
    }
    assert(await page.locator('#rotation-form input').evaluateAll(fields=>fields.length===2&&fields.every(field=>!field.value)));
  }
  async function signOutHere(){
    await click('Sign out here');
    await page.locator('#password-form').waitFor();
    await assertSignedOut();
  }

  await security();
  await page.getByText('Replace recovery codes',{exact:true}).click();
  const fresh=await nextTotp();
  await rotate(newSecret(),fresh,401);
  await rotate(password,fresh,200);
  const replacement=(await codes.innerText()).trim().split('\n');
  assert.equal(replacement.length,10);
  assert.equal(new Set(replacement).size,10);
  assert(replacement.every(code=>/^[A-Za-z0-9_-]{24}$/.test(code)&&!recovery.includes(code)));
  assert.equal(await sessionStatus(),200);
  await click('I saved my codes — open workspace');
  await page.getByRole('button',{name:'Assistant',exact:true}).waitFor();
  await security();
  assert.equal(await alerts(replaced).count(),1);
  assert.equal(await alerts(used).count(),0);
  await page.getByText('Replace recovery codes',{exact:true}).click();
  await rotate(password,fresh,401);
  assert.equal(rotations,3);
  assert.equal(refreshes,0);
  checks.push('replacement rejects a wrong password and a reused authenticator code without retries, clears both fields and issues ten new codes with a fresh factor');

  await signOutHere();
  await passwordStep();
  await factorStep(recovery[0],true,401);
  await factorStep(replacement[0],true);
  await security();
  assert.equal(await alerts(replaced).count(),1);
  assert.equal(await alerts(used).count(),1);
  await signOutHere();
  await passwordStep();
  await factorStep(replacement[0],true,401);
  checks.push('replacement invalidates an unused original code, allows one sign-in per new code and shows both security alerts');
}

async function main(){
  const port=Number(process.env.WORKSPACE_TEST_PORT||18770);
  const checks=[];
  await withEnrolledAuthor(port,checks,checkSessions);
  await withEnrolledAuthor(port+1,checks,checkRotation);
  await withEnrolledAuthor(port+2,checks,checkReenrollment);
  // Screenshots and Playwright error details can include credential values.
  fs.mkdirSync(output,{recursive:true});
  fs.writeFileSync(path.join(output,'sessions-report.json'),JSON.stringify({passed:true,checks,limits:[
    'Disposable synthetic accounts and local HTTP exception',
    'No production HTTPS or cross-tab/distributed refresh claim',
    'Operator identity verification is simulated, with no external notification delivery'
  ]},null,2));
  console.log('PASS '+checks.length+' connected password/session checks');
}

main().catch(error=>{
  const locations=error.stack?.match(/check_workspace_sessions\.cjs:\d+:\d+/g)||[];
  console.error('Workspace session acceptance failed. Credential details withheld.',locations.join(' '));
  process.exitCode=1;
});
