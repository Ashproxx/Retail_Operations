/* Run the real launcher against disposable CSVs only. No external connections. */
const {chromium} = require('playwright');
const {spawn, execFileSync} = require('node:child_process');
const {randomUUID, createHash} = require('node:crypto');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const assert = require('node:assert/strict');
const {once} = require('node:events');
const {setTimeout: pause} = require('node:timers/promises');

async function run() {
  const folder = fs.mkdtempSync(path.join(os.tmpdir(),'retailops-test-'));
  const file = name => path.join(folder,name);
  const token = randomUUID()+randomUUID();
  const python = process.env.RETAILOPS_PYTHON || 'python';
  const base = 'http://127.0.0.1:18843';
  const db = file('test.sqlite');
  let browser, server;
  try {
    fs.writeFileSync(file('stores.csv'),'client_id,store_id,name\nA,S1,Test Store\n');
    fs.writeFileSync(file('products.csv'),'client_id,sku_id,name\nA,SKU1,Test Item\n');
    fs.writeFileSync(file('opening_stock.csv'),'store_id,sku_id,quantity\nS1,SKU1,12\n');
    fs.writeFileSync(file('grants.json'),JSON.stringify([{
      principal_id:'fixture',role:'STORE_MANAGER',store_ids:['S1'],client_ids:['A'],
      token_sha256:createHash('sha256').update(token).digest('hex')
    }]));
    execFileSync(python,['-m','app.real','init','--db',db,'--csv-dir',folder]);
    server = spawn(python,['-m','app.real','serve','--db',db,'--grants',file('grants.json'),'--port','18843'],{stdio:'inherit'});
    let ready = false;
    for(let i=0;i<150 && server.exitCode===null;i++){
      try {
        const session = await (await fetch(base+'/api/auth/session')).json();
        if(session.source==='REAL'){ready=true;break;}
      } catch {}
      await pause(300);
    }
    assert(ready,'real fixture did not start');
    browser = await chromium.launch({headless:true,channel:process.env.WORKSPACE_BROWSER||'chrome'});
    const page = await browser.newPage({viewport:{width:390,height:844}});
    const syntheticRequests = [];
    page.on('request',request=>{
      const path = new URL(request.url()).pathname;
      if (/^\/api\/(briefing|specialists)(\/|$)/.test(path)) syntheticRequests.push(path);
    });
    page.on('pageerror',err=>console.error(err.name,err.message));
    page.on('response',r=>{if(r.status()>=400) console.error(r.status(),new URL(r.url()).pathname);});
    page.setDefaultTimeout(10000);
    await page.goto(base+'/models');
    await page.getByText(/Real store ledger · Connect/).waitFor();
    await require('./workspace_accessibility.cjs').checkStudio(page);
    assert.equal(await page.getByRole('link',{name:'Sign in'}).count(),0);
    await page.getByLabel('Access token').fill(token);
    await page.getByRole('button',{name:'Connect workspace'}).click();
    await page.getByLabel('Store',{exact:true}).selectOption('S1');
    await page.getByLabel('Product',{exact:true}).selectOption('SKU1');
    await page.getByText(/12 units in stock/).waitFor();
    async function submit(kind,id,units,status){
      await page.getByLabel('Movement').selectOption(kind);
      await page.getByLabel('Units',{exact:true}).fill(String(units));
      await page.getByLabel('Transaction ID').fill(id);
      await page.getByRole('button',{name:'Record '+kind}).click();
      await page.getByRole('status').filter({hasText:status+' · '+id}).waitFor();
    }
    await submit('sale','sale-1',3,'Recorded');
    await submit('sale','sale-1',3,'Duplicate ignored');
    await page.getByText(/9 units in stock/).waitFor();
    await page.getByLabel('Question').fill('How many units sold?');
    await page.getByRole('button',{name:'Ask',exact:true}).click();
    await page.locator('.answer-summary').filter({hasText:/3 units sold.*Data as of/}).waitFor();
    await submit('return','return-1',2,'Recorded');
    await submit('restock','restock-1',5,'Recorded');
    await page.getByText(/16 units in stock/).waitFor();
    assert.equal(await page.locator('.answer-summary').count(),0);
    assert(await page.evaluate(()=>document.documentElement.scrollWidth<=window.innerWidth),'horizontal overflow');
    await page.getByRole('button',{name:'Disconnect'}).click();
    await page.getByLabel('Access token').waitFor();
    assert.deepEqual(syntheticRequests,[]);
    console.log('PASS real store login, balances, retries, sales answers, returns, restocks and disconnect');
  } finally {
    if(browser) await browser.close();
    if(server && server.exitCode===null){
      const closed=once(server,'close');
      server.kill();
      await closed;
    }
    fs.rmSync(folder,{recursive:true,force:true,maxRetries:3});
  }
}
run().catch(e=>{console.error(e);process.exitCode=1;});
