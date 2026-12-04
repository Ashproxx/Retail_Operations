const assert = require('node:assert/strict'), fs = require('node:fs'), vm = require('node:vm');
const source = fs.readFileSync('app/enterprise/static/session-controls.js','utf8');
const origin = 'https://retail.test';
class BrowserRequest extends Request { constructor(input, options) { super(typeof input === 'string' ? new URL(input, origin) : input, options); } }
async function main() {
  let refreshes = 0, apiCalls = 0, waiting;
  const calls = [];
  const fake = async (request, options) => {
    const r = new BrowserRequest(request, options); calls.push(r);
    if(r.url.endsWith('/refresh')) { refreshes++; await new Promise(resolve => waiting=resolve); return new Response('{}'); }
    if(r.url.endsWith('/work')) { apiCalls++; return new Response('{}',{status:apiCalls <= 2 ? 401 : 200}); }
    return new Response('{}');
  };
  const ctx = {window:{fetch:fake}, document:{cookie:'retailops_csrf=test-csrf'}, location:{origin,href:origin+'/models'}, URL, Headers, Request:BrowserRequest};
  vm.runInNewContext(source,ctx);
  const first=ctx.window.fetch('/work',{method:'POST',body:'{"one":1}'});
  const second=ctx.window.fetch('/work',{method:'POST',body:'{"two":2}'});
  await new Promise(resolve=>setImmediate(resolve));
  assert.equal(refreshes,1,'parallel expired calls share refresh'); waiting();
  assert.equal((await first).status,200); assert.equal((await second).status,200);
  assert.equal(calls[0].headers.get('x-csrf-token'),'test-csrf');
  assert.equal(await calls.findLast(r=>r.url.endsWith('/work')).text(),'{"two":2}');
  await ctx.window.fetch('https://elsewhere.test/data',{method:'POST',body:'{}'});
  assert.equal(calls.at(-1).headers.get('x-csrf-token'),null,'never leak CSRF to another origin');
  ctx.document.cookie=''; await ctx.window.fetch('/legacy',{method:'POST'});
  assert.equal(calls.at(-1).headers.get('x-csrf-token'),null);
  console.log('PASS coalesced refresh, body retry, same-origin CSRF and legacy compatibility');
}
main().catch(error=>{console.error(error);process.exitCode=1;});
