/* Real client scope, pinned Chroma index and visible evidence in the workspace. */
const assert = require('node:assert/strict');

module.exports = async function ({connect, checks}) {
  const page = await connect('reviewer');
  await page.getByRole('button', {name: 'Assistant', exact: true}).click();
  const scope = page.getByLabel('Client', {exact: true});
  await scope.selectOption('client-1');

  async function verify(message, pattern, kind, count, status = 'success') {
    const reply = page.waitForResponse(r => r.url().endsWith('/api/supervisor/chat'));
    await page.getByLabel('Ask RetailOps').fill(message);
    await page.getByRole('button', {name: 'Ask assistant', exact: true}).click();
    const result = await (await reply).json();
    assert.deepEqual(result.plan, ['clients']);
    assert.equal(result.status, status);
    const record = result.results.clients;
    assert(!record.rows.some(row => row.kind === "draft"));
    assert(record.summary_sources.every(ref => record.sources[ref].record_ids.length));
    const panel = page.locator('.turn').filter({hasText: message}).locator('.specialist');
    await panel.getByText('Records and limitations', {exact: true}).click();
    assert.match(await panel.innerText(), pattern);
    assert.equal(await panel.getByRole('heading', {name: kind, exact: true}).count(), count);
    checks.push('Scoped client evidence for ' + message);
  }

  await verify('Show meeting minutes', /Check the ticket log for stock discrepancies/, 'Meeting action', 2);
  await verify('Show agreement history', /96 hours/, 'Agreement revision', 2);
  await verify('Show ticket-001 history', /document-1/, 'Ticket event', 1);
  await verify('How long do we keep tickets?', /90 days/, 'Quotation', 1);
  await scope.selectOption('client-2');
  await verify('What is the ticket retention policy?', /sources conflict/, 'Quotation', 0, 'insufficient_data');
  await scope.selectOption('client-3');
  await verify('How long should we retain tickets?', /has expired/, 'Quotation', 0, 'insufficient_data');
  await page.close();
};
