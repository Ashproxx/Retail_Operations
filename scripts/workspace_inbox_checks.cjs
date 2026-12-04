/* Real API acceptance for the inbox editor, immutable history and response races. */
const assert = require('node:assert/strict');
const {randomUUID} = require('node:crypto');
const path = require('node:path');

module.exports = async function checkInbox({connect, api, checks, output}) {
  const route = 'specialists/clients/drafts';
  const create = () => api('author', route, {operation_id:randomUUID(), query:{client_id:'client-1',project_id:'project-1',mode:'weekly_report'}});
  const update = (record, body) => api('author', route+'/'+record.id, {
    operation_id:randomUUID(), expected_version:record.version,
    subject:record.data.subject, body, reason:'Synthetic browser acceptance revision'
  }, 'PATCH');
  const click = (p, name) => p.getByRole('button', {name,exact:true}).click();
  async function inbox(role) {
    const p = await connect(role);
    await click(p, 'Draft inbox');
    await p.locator('.draft-list button').first().click();
    await p.locator('.draft > h3').waitFor();
    return p;
  }
  async function countRevisions(p, count) {
    await p.waitForFunction(n => document.querySelectorAll('.revision-history ol > li').length === n, count);
  }

  const original = await create();
  const author = await inbox('author');
  await author.getByRole('button', {name:'Edit draft',exact:true}).focus();
  await author.keyboard.press('Enter');
  await author.getByLabel('Draft subject', {exact:true}).waitFor();
  assert.equal(await author.getByLabel('Draft subject', {exact:true}).evaluate(e=>e===document.activeElement), true);
  assert.equal(await author.getByLabel('Draft subject', {exact:true}).getAttribute('maxlength'), '200');
  assert.equal(await author.getByLabel('Draft body', {exact:true}).getAttribute('maxlength'), '10000');
  const subject = 'S'.repeat(200);
  const body = '<img src=x onerror=alert(1)>\nSynthetic author revision: stock figures still need evidence review.';
  await author.getByLabel('Draft subject', {exact:true}).fill(subject);
  await author.getByLabel('Draft body', {exact:true}).fill(body);
  await author.getByLabel('Edit reason', {exact:true}).fill('   ');
  assert(await author.getByRole('button', {name:'Save new revision',exact:true}).isDisabled());
  await author.getByLabel('Edit reason', {exact:true}).fill('Clarified wording for synthetic acceptance');
  await author.setViewportSize({width:390,height:844});
  assert.equal(await author.evaluate(()=>document.documentElement.scrollWidth>innerWidth), false);
  await author.screenshot({path:path.join(output,'editor-390.png'),fullPage:true});

  let dropped = false;
  const receipts = [];
  const itemUrl = '**/api/'+route+'/'+original.id;
  await author.route(itemUrl, async r => {
    if (r.request().method() !== 'PATCH') return r.continue();
    receipts.push(r.request().postDataJSON().operation_id);
    if (!dropped) {dropped = true; await r.fetch(); await r.abort('failed');}
    else await r.continue();
  });
  await author.getByLabel('Edit reason', {exact:true}).focus();
  await author.keyboard.press('Tab');
  assert.equal(await author.evaluate(()=>document.activeElement.textContent), 'Save new revision');
  await author.keyboard.press('Enter');
  await author.getByRole('alert').waitFor();
  assert.equal(await author.getByLabel('Draft body', {exact:true}).inputValue(), body);
  assert.equal((await api('author',route+'/'+original.id)).version, 2);
  await click(author, 'Save new revision');
  await author.getByText('Version 2 · Pending · Not sent', {exact:true}).waitFor();
  assert.equal(receipts.length, 2); assert.equal(receipts[0],receipts[1]);
  const saved = await api('author',route+'/'+original.id);
  assert.equal(saved.version,2); assert.equal(saved.data.human_edited,true);
  assert.equal(saved.data.body,body); assert.equal(saved.data.subject,subject);
  assert.deepEqual(saved.data.evidence,original.data.evidence);
  const revisions = await api('author',route+'/'+original.id+'/history');
  assert.equal(revisions.total,2);
  assert.equal(revisions.items[0].snapshot.record.data.body,original.data.body);
  assert.equal(await author.locator('.draft img').count(),0);
  assert.equal(await author.evaluate(()=>document.documentElement.scrollWidth>innerWidth),false);
  await author.screenshot({path:path.join(output,'edited-draft-390.png'),fullPage:true});
  await author.unroute(itemUrl);
  checks.push('keyboard author edit: lost response retries once, original evidence/history and literal text retained');

  await click(author,'Edit draft');
  await author.getByLabel('Draft body',{exact:true}).fill('Unsaved text');
  await click(author,'Cancel edits');
  assert.equal((await api('author',route+'/'+original.id)).version,2);
  await click(author,'Edit draft');
  await author.getByLabel('Draft body',{exact:true}).fill('Keep this if reload fails');
  await author.route(itemUrl, r=>r.abort('failed'));
  await click(author,'Reload saved draft');
  await author.getByRole('alert').waitFor();
  assert.equal(await author.getByLabel('Draft body',{exact:true}).inputValue(),'Keep this if reload fails');
  await author.unroute(itemUrl);
  await click(author,'Reload saved draft');
  await author.getByRole('button',{name:'Edit draft',exact:true}).waitFor();
  assert.equal(await author.locator('.draft-editor').count(),0);
  checks.push('cancel writes nothing; failed reload preserves unsaved input; successful reload restores saved version');

  const reviewer = await inbox('reviewer');
  assert.equal(await reviewer.getByRole('button',{name:'Edit draft',exact:true}).count(),0);
  await click(author,'Edit draft');
  await author.getByLabel('Draft body',{exact:true}).fill('Unsaved stale edit');
  await author.getByLabel('Edit reason',{exact:true}).fill('Stale edit acceptance');
  const changed = await update(saved,'Concurrent author revision');
  await reviewer.getByLabel('Reason',{exact:true}).fill('Review before refreshing');
  await click(reviewer,'Approve this version');
  await reviewer.getByRole('alert').waitFor();
  assert(await reviewer.getByRole('button',{name:'Approve this version',exact:true}).isDisabled());
  assert.equal((await api('author',route+'/'+original.id)).version,changed.version);
  await click(reviewer,'Reload saved draft');
  await reviewer.getByText('Version 3 · Pending · Not sent',{exact:true}).waitFor();
  await reviewer.getByLabel('Reason',{exact:true}).fill('Reviewed the new saved text');
  await click(reviewer,'Approve this version');
  await reviewer.getByText('Version 4 · Approved · Not sent',{exact:true}).waitFor();
  await click(author,'Save new revision');
  await author.getByRole('alert').waitFor();
  assert.equal(await author.getByLabel('Draft body',{exact:true}).inputValue(),'Unsaved stale edit');
  assert(await author.getByRole('button',{name:'Save new revision',exact:true}).isDisabled());
  await click(author,'Reload saved draft');
  await author.getByText('Version 4 · Approved · Not sent',{exact:true}).waitFor();
  assert.equal(await author.locator('.draft-editor').count(),0);
  assert.equal(await author.getByRole('button',{name:'Edit draft',exact:true}).count(),0);
  assert.equal((await api('author',route+'/'+original.id)).data.body,'Concurrent author revision');
  checks.push('non-author cannot edit; stale reviews/edits cannot overwrite competing revisions or approval');

  let many = await create();
  for(let version=2;version<=105;version++) many=await update(many,'Synthetic revision '+version);
  assert.equal((await api('reviewer',route+'?client_id=client-1')).items[0].id,many.id);
  await click(reviewer,'Refresh inbox');
  await reviewer.locator('.draft-list button').first().click();
  await reviewer.getByText('Version 105 · Pending · Not sent',{exact:true}).waitFor();
  await click(reviewer,'Load revision history'); await countRevisions(reviewer,10);
  many=await update(many,'New revision arriving while history is open');
  const historyUrl='**/api/'+route+'/'+many.id+'/history?*';
  await reviewer.route(historyUrl,r=>r.abort('failed'));
  await click(reviewer,'Load more revisions'); await reviewer.getByRole('alert').waitFor();
  await countRevisions(reviewer,10);
  await reviewer.unroute(historyUrl);
  let release, arrived;
  const received=new Promise(r=>arrived=r); let requests=0;
  await reviewer.route(historyUrl,async r=>{requests++;const response=await r.fetch();arrived();await new Promise(resolve=>release=resolve);await r.fulfill({response});});
  await reviewer.getByRole('button',{name:'Load more revisions',exact:true}).evaluate(b=>{b.click();b.click();});
  await received; release(); await countRevisions(reviewer,20);
  assert.equal(requests,1); await reviewer.unroute(historyUrl);
  await reviewer.getByText('This draft has changed.',{exact:false}).waitFor();
  assert(await reviewer.getByRole('button',{name:'Approve this version',exact:true}).isDisabled());
  for(let count=30;count<=110;count+=10){await click(reviewer,'Load more revisions');await countRevisions(reviewer,Math.min(count,105));}
  assert.equal(await reviewer.getByRole('button',{name:'Load more revisions',exact:true}).count(),0);
  const labels=await reviewer.locator('.revision-history ol > li > strong').allTextContents();
  assert.deepEqual(labels.map(t=>Number(t.match(/Version (\d+)/)[1])),Array.from({length:105},(_,i)=>i+1));
  assert.equal(await reviewer.getByText('105 of 105 revisions loaded.',{exact:true}).count(),1);
  await click(reviewer,'Reload saved draft');
  await reviewer.getByText('Version 106 · Pending · Not sent',{exact:true}).waitFor();
  assert.equal(await reviewer.locator('.revision-history').count(),0);
  checks.push('105-revision pagination: failed page retry, double-click deduplication and frozen ceiling during concurrent edit');

  const late=new Promise(r=>arrived=r);
  await reviewer.route(historyUrl,async r=>{const response=await r.fetch();arrived();await new Promise(resolve=>release=resolve);await r.fulfill({response});});
  await click(reviewer,'Load revision history'); await late;
  await reviewer.getByLabel('Client',{exact:true}).selectOption('client-2');
  release(); await reviewer.waitForResponse(r=>r.url().includes('/history?'));
  await reviewer.getByText('No drafts recorded for this client.',{exact:false}).waitFor();
  assert.equal(await reviewer.locator('.revision-history').count(),0);
  assert.equal(await reviewer.locator('.draft').count(),0);
  await reviewer.unroute(historyUrl);
  checks.push('delayed history cannot leak across a client switch');
  await author.close(); await reviewer.close();
};
