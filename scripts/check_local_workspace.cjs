/* Run via python -m tests.platform.check_local_workspace with disposable data only. */
const assert = require('node:assert/strict');
const {execFileSync} = require('node:child_process');
const {readFileSync} = require('node:fs');
const {chromium} = require('playwright');
const {base, accounts, python, model, stock} = JSON.parse(readFileSync(0, 'utf8'));
assert.match(base, /^http:\/\/127\.0\.0\.1:\d+$/);
const errors = [];
const click = (page, name) => page.getByRole('button', {name, exact:true}).click();
const label = (page, name) => page.getByLabel(name, {exact:true});
let stage = 'launch Chrome';

async function signIn(browser, role) {
  stage = role + ' demo enrollment';
  const context = await browser.newContext();
  const page = await context.newPage();
  page.on('pageerror', () => errors.push('page exception'));
  page.on('response', r => {
    if (r.status() >= 500) errors.push(new URL(r.url()).pathname);
  });
  await page.goto(base + '/models');
  assert.equal(page.url(), base + '/login');
  const email = role + '@example.test';
  await label(page, 'Email address').fill(email);
  await label(page, 'Password').fill(accounts[email]);
  await click(page, 'Continue');
  await page.locator('#code').waitFor();
  const key = await page.locator('#setup-key').innerText();
  const code = execFileSync(python, ['-c', 'import pyotp; print(pyotp.TOTP(input()).now())'],
    {input:key + '\n', encoding:'utf8'}).trim();
  await label(page, 'Authenticator or recovery code').fill(code);
  await click(page, 'Verify and sign in');
  await page.locator('#codes').waitFor();
  await click(page, 'I saved my codes — open workspace');
  await page.getByRole('button', {name:'Assistant', exact:true}).waitFor();
  console.log(role, 'signed in');
  return page;
}

async function ask(page, message, plan, routing = 'local_model', expectedStatus = null) {
  stage = message;
  await label(page, 'Ask RetailOps').fill(message);
  const [response] = await Promise.all([
    page.waitForResponse(r => r.url() === base + '/api/supervisor/chat', {timeout:120000}),
    click(page, 'Ask assistant')
  ]);
  assert.equal(response.status(), 200);
  const data = await response.json();
  console.log(message, data.status, data.plan.join('+'), data.routing, data.routing_model || '', Math.round(data.elapsed_ms), 'ms');
  assert.equal(data.routing, routing);
  assert.deepEqual([...data.plan].sort(), [...plan].sort());
  assert.equal(data.operational_write_performed, false);
  const turn = page.locator('.turn').filter({has:page.getByRole('heading',{name:message,exact:true})}).last();
  await turn.locator('.execution').waitFor();
  if (expectedStatus === 'clarification') {
    assert.equal(data.status, expectedStatus);
    assert.equal(data.claims.length + data.steps.length, 0);
    await turn.getByText(data.answer, {exact:true}).waitFor();
    assert.equal(await turn.locator('.verified-claims').count(), 0);
    return data;
  }
  assert.ok(['success', 'partial'].includes(data.status));
  assert.ok(data.claims.length && data.claims.every(c => c.sources.length && c.sources.every(s => data.sources[s])));
  await turn.locator('.verified-claims').filter({hasText:data.claims.length + ' claims checked'}).waitFor();
  if (routing === 'local_model') {
    assert.equal(data.routing_model, model);
    assert.ok(data.input_tokens > 0 && data.output_tokens > 0);
    await turn.locator('.execution').getByText(model, {exact:true}).waitFor();
  } else {
    assert.equal(data.routing_model, null);
  }
  return data;
}

async function check(browser) {
  const page = await signIn(browser, 'admin');
  stage = 'daily briefing';
  await page.getByText('Complete trading-day coverage', {exact:false}).first().waitFor();
  if(process.env.WORKSPACE_WORKFLOWS_ONLY==='1'){
    stage='daily briefing and linked workflows';
    await require('./check_linked_workflows.cjs')({page,base,openHR:()=>signIn(browser,'hr')});
    assert.deepEqual(errors, []);
    return;
  }
  stage = 'linked workflows';
  const legacy = await page.context().newPage();
  legacy.on('pageerror', () => errors.push('legacy page exception'));
  legacy.on('response', r => {
    if (r.status() >= 400) errors.push(new URL(r.url()).pathname + ' ' + r.status());
  });
  for (const [route, paths] of Object.entries({
    '/retail':['retail/options'],
    '/employee-work':['business/records'],
    '/management':['business/records'],
    '/datasets':['datasets/products', 'datasets/employees']
  })) {
    stage = route;
    const ready = paths.map(path => legacy.waitForResponse(r => new URL(r.url()).pathname === '/api/' + path));
    await legacy.goto(base + route + '?workspace=unified');
    for (const response of await Promise.all(ready)) {
      assert.equal(response.status(), 200);
      await response.json();
    }
    assert.equal(new URL(legacy.url()).pathname, route);
    assert.deepEqual(errors, []);
    console.log(route, 'loaded', paths.join(', '));
  }
  await legacy.close();
  console.log('Daily briefing and all four linked workflows loaded');
  stage = 'select client and project';
  await click(page, 'Assistant');
  await label(page, 'Client').selectOption('client-1');
  const choice = await ask(page, 'What is the lead time?', [], 'local_rules', 'clarification');
  assert.match(choice.answer, /supplier.*project/);
  const lead = await ask(page, 'Project completion for project-1', ['projects'], 'local_rules');
  assert.ok(lead.follow_up_used);
  const leadPanel = page.getByRole('region', {name:'Requested finding'});
  const leadClaim = lead.claims.find(c => c.id === 'projects.lead_explanation');
  await leadPanel.getByText(leadClaim.text, {exact:true}).waitFor();
  await leadPanel.locator('summary').press('Enter');
  await leadPanel.getByText(leadClaim.sources[0], {exact:true}).waitFor();
  await click(page, 'New conversation');
  const portfolio = await ask(page, 'What is our sprint velocity?', ['projects']);
  const velocities = portfolio.claims.filter(c => c.id.startsWith('projects.velocity.'));
  assert.equal(velocities.length, 3);
  const panel = page.getByRole('region', {name:'Sprint velocity by project'});
  for (const claim of velocities) await panel.getByText(claim.text, {exact:true}).waitFor();
  const selected = await ask(page, 'What about project-1?', ['projects'], 'local_rules');
  assert.equal(selected.follow_up_used, true);
  assert.equal(selected.selection.project_id, 'project-1');
  assert.equal(selected.results.projects.metrics.velocity.value,
    velocities.find(c => c.id === 'projects.velocity.project-1').value);
  const rating = await ask(page, 'Why is it red?', ['projects'], 'local_rules');
  const finding = rating.claims.find(c => c.id === 'projects.detail.project-1');
  assert.ok(finding.text.includes('rating is ' + rating.results.projects.metrics.rag.value));
  await page.getByRole('region', {name:'Project findings'}).getByText(finding.text, {exact:true}).waitFor();
  const gaps = await ask(page, 'How many hours are we short?', ['projects'], 'local_rules');
  const metrics = gaps.results.projects.metrics;
  const gap = metrics.required_weekly_hours.value - metrics.next_7_day_assigned_capacity.value;
  assert.ok(gap > 0 && gaps.answer.includes('capacity shortfall is ' + gap));
  const blocked = await ask(page, 'Which tasks are blocked?', ['projects'], 'local_rules');
  assert.equal(blocked.selection.project_id, 'project-1');
  const switched = await ask(page, 'And project-4?', ['projects'], 'local_rules');
  assert.equal(switched.selection.project_id, 'project-4');
  assert.match(switched.claims.find(c => c.id === 'projects.detail.project-4').text, /recorded tasks are blocked/);
  const repeated = await ask(page, 'Same for all projects?', ['projects'], 'local_rules');
  assert.ok(repeated.follow_up_used && !repeated.selection.project_id);
  const findings = repeated.claims.filter(c => c.id.startsWith('projects.detail.'));
  assert.equal(findings.length, 3);
  for (const {fields} of repeated.results.projects.rows) {
    const claim = findings.find(c => c.id === 'projects.detail.' + fields.project_id);
    const counts = fields.blocked_count + ' of ' + fields.task_count + ' recorded tasks are blocked';
    assert.ok(claim.text.includes(counts));
    await page.locator('.turn').last().getByText(claim.text, {exact:true}).waitFor();
  }
  const all = await ask(page, 'Which projects have capacity gaps?', ['projects'], 'local_rules');
  assert.equal(all.selection.project_id, undefined);
  assert.equal(all.claims.filter(c => c.id.startsWith('projects.detail.')).length, 3);
  await label(page, 'Project scope').selectOption('project-1');
  const inventory = await ask(page, 'How many units are in stock?', ['inventory']);
  assert.equal(inventory.results.inventory.metrics.on_hand.value, stock);
  await ask(page, 'How many employees are on the roster?', ['employees']);
  const availability = await ask(page, 'How many staff are available?', ['employees']);
  const requested = page.locator('.turn').last().getByLabel('Requested measurements');
  await requested.waitFor();
  assert.ok(availability.view.extra_metrics.includes('employees.min_available_people_next_7'));
  assert.match(await requested.innerText(), /available people/i);
  await ask(page, 'What is our sprint velocity?', ['projects']);
  await ask(page, 'How many support tickets are open?', ['clients'], 'local_rules');
  await ask(page, 'Give me an overall executive status update.', ['inventory','employees','projects','clients']);
  await ask(page, 'Which SKUs would run short if demand rises 20%?', ['inventory'], 'local_rules');
  const policy = await ask(page, 'How quickly should we respond to a high-priority ticket for Aster Thread?', ['clients'], 'local_rules');
  assert.match(policy.answer, /48 hours/);
  await ask(page, 'Draft a weekly report', ['clients'], 'local_rules');
  await page.getByRole('heading', {name:'Weekly report', exact:true}).waitFor();
  const follow = await ask(page, 'Why is it amber?', ['clients'], 'local_rules');
  assert.equal(follow.follow_up_used, true);

  stage = 'save unsent draft';
  await click(page, 'Draft inbox');
  await page.getByText('Create an evidence-backed weekly draft', {exact:true}).click();
  await label(page, 'Project').selectOption('project-1');
  await click(page, 'Save unsent draft');
  await page.getByText('Version 1 · Pending · Not sent', {exact:true}).waitFor();
  const reviewer = await signIn(browser, 'reviewer');
  stage = 'independent review';
  await click(reviewer, 'Draft inbox');
  await label(reviewer, 'Client').selectOption('client-1');
  await reviewer.locator('.draft-list button').first().click();
  await label(reviewer, 'Reason').fill('Reviewed the synthetic evidence.');
  await click(reviewer, 'Approve this version');
  await reviewer.getByText('Version 2 · Approved · Not sent', {exact:true}).waitFor();
  assert.deepEqual(errors, []);
  console.log('Independent approval without sending passed');
}

(async () => {
  const browser = await chromium.launch({headless:true, channel:process.env.WORKSPACE_BROWSER || 'chrome'});
  try { await check(browser); } finally { await browser.close(); }
})().catch(error => {
  // Do not include Playwright call logs, which could contain form values.
  const detail = stage.includes('enrollment') ? '' : error.message.split('\n')[0];
  console.error('Failed at', stage, error.name, detail, errors);
  process.exitCode = 1;
});
