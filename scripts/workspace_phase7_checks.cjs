/* Production bundle, disposable grants and real dashboard requests. */
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');

module.exports = async function phase7({connect,checks,output}) {
  const page = await connect('reviewer');
  page.setDefaultTimeout(15000);
  const button = name => page.getByRole('button',{name,exact:true});
  const select = name => page.getByRole('combobox',{name,exact:true});
  const chart = page.locator('.chart-plot svg.recharts-surface');
  const rows = page.locator('.records tbody tr');
  const ready = async () => {
    await page.locator('.records').waitFor();
    await chart.waitFor();
    assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth),false);
  };
  const shot = name => page.screenshot({path:path.join(output,name+'.png')});
  const audit = name=>require('./workspace_accessibility.cjs').audit(page,name);
  const log = page.locator('.closing-check');
  await log.getByText('Automatic checks',{exact:true}).waitFor();
  assert.match(await log.innerText(),/10 of 10 recorded/);
  await page.evaluate(()=>document.fonts.ready);
  await shot('briefing-1440');
  await audit('Daily briefing');
  await page.setViewportSize({width:390,height:844});
  assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth),false);
  const trace = log.locator('.automatic-log');
  assert(await trace.evaluate(el=>el.getBoundingClientRect().bottom<=window.innerHeight));
  const table = log.locator('.stock-preview').first();
  if (await table.count()) {
    assert.equal(await table.locator('thead th').count(),3);
    assert(await table.locator('tbody tr').count()<=3);
    const more=log.locator('summary');
    if(await more.count()) {
      await more.press('Enter');
      await log.getByRole('region',{name:'Other low stock positions'}).waitFor();
      await more.press('Enter');
      await page.evaluate(()=>window.scrollTo(0,0));
    }
  }
  await shot('briefing-390');
  await audit('Daily briefing mobile');
  const prompt = log.getByRole('button',{name:/Ask about (low stock|sales)/});
  await prompt.press('Enter');
  const question = page.locator('#briefing-question');
  assert(await question.evaluate(el=>el===document.activeElement && el.value.length>0));
  const answered = page.waitForResponse(r=>r.url().endsWith('/briefing/ask'));
  await button('Ask').click();
  const reply = await (await answered).json();
  await page.getByText(reply.answer,{exact:true}).waitFor();
  assert.equal(reply.method,'Local evidence lookup and calculation');
  await page.setViewportSize({width:1440,height:1000});
  checks.push('Daily ledger, keyboard question, report-bound answer and two briefing accessibility scans');
  await button('Sales').press('Enter');
  await ready();
  const insight = page.locator('.auto-finding');
  assert((await insight.boundingBox()).y < (await page.locator('.filter-block').boundingBox()).y);
  assert.equal(await insight.locator('dl dd').count(),2);
  await shot('sales-1440');
  await audit('Sales desktop');
  await button('View record').press('Enter');
  await page.getByRole('dialog').getByText('Prior units',{exact:true}).waitFor();
  await button('Close details').click();
  assert.equal(await rows.count(),8);
  assert.match(await page.locator('.records').innerText(),/1–8 of 28/);
  const accessible = await page.locator('.chart-panel').ariaSnapshot();
  assert.match(accessible,/Daily trend/);
  assert.match(accessible,/Selected period/);
  assert.match(accessible,/Prior period/);
  await chart.focus();
  await page.keyboard.press('ArrowRight');
  await page.locator('.chart-tip').waitFor();
  await button('Compare with prior period').press('Space');
  assert.equal(await button('Compare with prior period').getAttribute('aria-pressed'),'false');
  await select('Chart measure').selectOption('1');
  await button('Next').press('Enter');
  assert.match(await page.locator('.records').innerText(),/9–16 of 28/);
  const first = rows.first().getByRole('button');
  await first.press('Enter');
  await page.getByRole('dialog').waitFor();
  await page.keyboard.press('Escape');
  await page.getByRole('dialog').waitFor({state:'hidden'});
  assert(await first.evaluate(el=>el===document.activeElement));
  await page.locator('.records thead button').first().click();
  assert.equal(await page.locator('.records th').first().getAttribute('aria-sort'),'ascending');
  checks.push('Keyboard chart, accessible chart table, comparison, sorting, page and dialog focus');
  await select('Period').selectOption('custom');
  await page.getByLabel('Start date').fill('2026-11-23');
  await page.getByLabel('End date').fill('2026-11-25');
  await button('Apply dates').click();
  await ready();
  assert.equal(await rows.count(),3);
  await select('Product').selectOption('sku-001');
  await ready();
  await select('Location').selectOption('location-3');
  await page.getByRole('heading',{name:'No observations'}).waitFor();
  assert.equal(await rows.count(),0);
  await select('Location').selectOption('location-2');
  await ready();
  for(const [label,ext] of [['PDF','pdf'],['Excel','xlsx'],['CSV','csv']]) {
    await page.locator('.report-export summary').press('Enter');
    const saved = page.waitForEvent('download');
    await button(label).press('Enter');
    const file = await saved;
    assert.equal(file.suggestedFilename(),'retailops-sales-2026-12-01.'+ext);
    const content = fs.readFileSync(await file.path());
    assert(content.length>200);
    if(ext==='csv') {
      assert.match(content.toString(),/sku-001/);
      assert.match(content.toString(),/location-2/);
      assert.equal(content.toString().split('\n').filter(l=>l.startsWith('2026-11-')).length,3);
    }
  }
  checks.push('Date, product and store filters, missing data, three real browser downloads');

  const route = '**/api/specialists/dashboard';
  let intercept, release;
  const pending = new Promise(resolve=>intercept=resolve);
  const gate = new Promise(resolve=>release=resolve);
  await page.route(route,async r=>{
    if(r.request().postDataJSON().client_id!=='client-2') return r.continue();
    const response=await r.fetch();
    intercept();
    await gate;
    await r.fulfill({response});
  });
  await select('Client').selectOption('client-2');
  await pending;
  await page.locator('.loading-report').waitFor();
  assert.equal(await insight.count(),0);
  assert.equal(await page.locator('.report-export').count(),0);
  await select('Client').selectOption('client-1');
  await ready();
  const findingBefore = await insight.innerText();
  const before = await page.locator('.measure-strip').innerText();
  const delivered = page.waitForResponse(r=>r.url().endsWith('/dashboard') && r.request().postDataJSON().client_id==='client-2');
  release();
  await (await delivered).finished();
  await page.unroute(route);
  await page.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve))));
  assert.equal(await page.locator('.measure-strip').innerText(),before);
  assert.equal(await insight.innerText(),findingBefore);
  await page.route(route,r=>r.fulfill({status:503,json:{detail:'Fixture unavailable'}}),{times:1});
  await button('Inventory').click();
  await page.getByText('Fixture unavailable').waitFor();
  assert.equal(await rows.count(),0);
  await button('Retry report').click();
  await ready();
  await shot('inventory-1440');
  checks.push('Slow client switch excludes old report and late replies, 503 recovery');
  await page.setViewportSize({width:390,height:844});
  for(const name of ['Sales','Inventory','Workforce','Projects','Client relations']) {
    await button('Menu').press('Enter');
    await button(name).click();
    await ready();
    await shot(name.toLowerCase().replace(' ','-')+'-390');
    await audit(name+' mobile');
    if(name==='Workforce') {
      await select('Client').selectOption('company');
      await ready();
      const roster = await page.locator('.measure-strip dd').first().innerText();
      await select('Simulated department').selectOption('1');
      await ready();
      assert.notEqual(await page.locator('.measure-strip dd').first().innerText(),roster);
    }
    if(name==='Projects') {
      await select('Project').selectOption('project-1');
      await ready();
      assert.equal(await rows.count(),1);
    }
  }
  await page.setViewportSize({width:1440,height:1000});
  await page.emulateMedia({reducedMotion:'no-preference'});
  await button('Sales').click();
  await ready();
  await page.waitForFunction(()=>document.querySelector('.report-body').getBoundingClientRect().height>0 &&
    getComputedStyle(document.querySelector('.report-body')).opacity==='1');
  await page.close();
  const hr = await connect('hr');
  await hr.getByText('Retail figures are not available to your access role.',{exact:true}).first().waitFor();
  assert.equal(await hr.locator('.stock-preview').count(),0);
  await hr.getByRole('button',{name:'Workforce',exact:true}).click();
  await hr.locator('.records').waitFor();
  assert.equal(await hr.locator('option[value="company"]').count(),0);
  assert.equal(await hr.getByRole('button',{name:'Sales',exact:true}).count(),0);
  await hr.close();
  checks.push('Five narrow layouts, company reporting lines, project drill-down, motion and HR role');
  checks.push('Automated axe WCAG A/AA scan of desktop sales and all five mobile report views');
};
