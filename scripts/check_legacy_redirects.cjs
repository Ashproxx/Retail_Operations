/* Real redirect, authentication and daily report on disposable synthetic fixtures. */
const {chromium}=require('playwright');
const {spawn}=require('node:child_process');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const delay=ms=>new Promise(resolve=>setTimeout(resolve,ms));

async function checkLegacyRedirect({route,port,directory}) {
  const base=`http://127.0.0.1:${port}`;
  const output=path.resolve('validation-output',directory);
  fs.mkdirSync(output,{recursive:true});
  const server=spawn(process.env.RETAILOPS_PYTHON||'python',
    ['-m','tests.phase3.browser_server','--port',String(port),'--token-login'],
    {stdio:['ignore','pipe','pipe']});
  let startup='',browser;
  server.stdout.on('data',chunk=>startup+=chunk.toString());
  server.stderr.on('data',()=>{}); // Never persist temporary credentials or request logs.
  try {
    let ready=false;
    for(let i=0;i<240;i++) {
      if(server.exitCode!==null)throw Error('Synthetic fixture exited before readiness');
      try {if((await fetch(base+'/health',{signal:AbortSignal.timeout(1000)})).ok){ready=true;break;}}catch{}
      await delay(500);
    }
    assert(ready,'Synthetic fixture startup timed out');
    const token=startup.match(/Temporary token \(expires in 8 hours\): (\S+)/)?.[1];
    assert(token?.length>=32,'Missing synthetic fixture token');
    const redirect=await fetch(base+route+'?demo=1',{redirect:'manual'});
    assert.equal(redirect.status,307);
    assert.equal(redirect.headers.get('location'),'/models');
    assert.equal((await fetch(base+'/api/retail/options')).status,401,'redirect must not grant API access');
    browser=await chromium.launch({headless:true,channel:process.env.RETAILOPS_BROWSER||undefined});
    const page=await browser.newPage({viewport:{width:1440,height:1050}});
    const errors=[];
    page.on('pageerror',error=>errors.push(error.message));
    await page.goto(base+route+'?demo=1');
    assert.equal(new URL(page.url()).pathname,'/models');
    await page.getByRole('heading',{name:'Your daily briefing.',exact:true}).waitFor();
    await page.locator('#connect').click();
    await page.locator('#token').fill('invalid');
    const denied=page.waitForResponse(r=>new URL(r.url()).pathname.startsWith('/api/')&&r.status()===401);
    await page.getByRole('button',{name:'Connect workspace',exact:true}).click();
    await denied;
    await page.locator('#connection-error').filter({hasText:/\S/}).waitFor();
    assert(await page.locator('#connection').isVisible(),'invalid token must not connect');
    await page.locator('#token').fill(token);
    await page.getByRole('button',{name:'Connect workspace',exact:true}).click();
    await page.locator('#connection').waitFor({state:'hidden'});
    await page.locator('#briefing-question').waitFor();
    assert.equal(await page.locator('#token').inputValue(),'');
    assert.equal(await page.evaluate(()=>localStorage.length+sessionStorage.length),0);
    for(const [label,width,height] of [['desktop',1440,1050],['mobile',390,844]]) {
      await page.setViewportSize({width,height});
      assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth),false,`${label} overflow`);
      await page.screenshot({path:path.join(output,label+'.png'),fullPage:true});
    }
    await page.locator('#disconnect').click();
    await page.locator('#connect').waitFor();
    assert.equal(await page.locator('#briefing-question').count(),0,'disconnect must clear the authorized report');
    assert.deepEqual(errors,[]);
    console.log(`PASS: ${route} redirects to the unified briefing, denies unauthenticated access, validates tokens, renders desktop/mobile and clears data on disconnect`);
  } finally {
    if(browser)await browser.close();
    server.kill('SIGTERM');
  }
}
module.exports={checkLegacyRedirect};
