/* Exercise each specialist through the same authenticated workspace and real LangGraph route. */
const assert = require('node:assert/strict');

module.exports = async function ({connect, checks}) {
  const page = await connect('reviewer');
  await page.getByRole('button', {name: 'Assistant', exact: true}).click();
  await page.getByLabel('Client', {exact: true}).selectOption('client-1');

  async function verify(message, agent, key, rowKind, count) {
    const reply = page.waitForResponse(r => r.url().endsWith('/api/supervisor/chat'));
    await page.getByLabel('Ask RetailOps').fill(message);
    await page.getByRole('button', {name: 'Ask assistant', exact: true}).click();
    const result = await (await reply).json();
    assert.deepEqual(result.plan, [agent]);
    assert.equal(result.status, 'success');
    const record = result.results[agent];
    const metric = record.metrics[key];
    assert.equal(typeof metric.value, 'number');
    assert(metric.sources.every(ref => record.sources[ref].record_ids.length > 0));
    const turn = page.locator('.turn').filter({hasText: message});
    const panel = turn.locator('.specialist');
    await panel.getByText(/^All measurements/).click();
    const label = key.replaceAll('_', ' ').replace(/^./, c => c.toUpperCase());
    const value = panel.locator('details .metrics > div').filter({
      has: page.getByText(label, {exact: true})
    }).locator('dd');
    const expected = new Intl.NumberFormat('en-IN', {maximumFractionDigits: 2}).format(metric.value);
    assert.equal((await value.innerText()).split(' ')[0], expected);
    await panel.getByText('Records and limitations', {exact: true}).click();
    const heading = rowKind.replaceAll('_', ' ').replace(/^./, c => c.toUpperCase());
    assert.equal(await panel.getByRole('heading', {name: heading, exact: true}).count(), count);
    checks.push(agent + ' routes independently and displays ' + key + ' and ' + rowKind + ' evidence');
  }

  await page.getByLabel('Project scope').selectOption('project-1');
  await verify('Show attendance and allocation history', 'employees', 'recorded_attendance_hours', 'allocation_week', 4);
  await verify('Show earned value and cycle time', 'projects', 'earned_value', 'burndown', 14);
  await page.locator('.inventory-scope summary').click();
  await page.getByLabel('Catalog SKU', {exact: true}).selectOption('sku-001');
  await page.getByLabel('Inventory location', {exact: true}).selectOption('location-2');
  await verify('Show the promotion forecast', 'inventory', 'promotion_forecast_14_days', 'stock_projection', 14);
  await page.close();
};
