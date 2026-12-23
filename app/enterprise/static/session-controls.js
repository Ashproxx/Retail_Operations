/* Cookie authentication only; bearer and legacy email modes retain their behavior. */
(() => {
  'use strict';
  const original = window.fetch.bind(window);
  let refreshing = null;
  const csrf = () => document.cookie.split('; ').find(v => v.startsWith('retailops_csrf='))?.split('=').slice(1).join('=') || '';
  window.fetch = async (input, options = {}) => {
    const url = new URL(typeof input === 'string' ? input : input.url, location.href);
    const token = csrf();
    if (url.origin !== location.origin || !token) return original(input, options);
    const headers = new Headers(input instanceof Request ? input.headers : undefined);
    new Headers(options.headers).forEach((v,k) => headers.set(k,v));
    const method = (options.method || (input instanceof Request ? input.method : 'GET')).toUpperCase();
    if (!['GET','HEAD','OPTIONS'].includes(method)) headers.set('X-CSRF-Token', token);
    const request = new Request(input, {...options, headers});
    const retry = request.clone();
    const response = await original(request);
    // A rejected credential must never be submitted a second time as a refresh retry.
    if (response.status !== 401 || ['/api/password/begin','/api/password/setup','/api/password/complete','/api/password/enroll','/api/password/accept-invite','/api/password/reset','/api/password/recovery/rotate','/api/password/refresh','/api/auth/logout'].includes(url.pathname)) return response;
    if (!refreshing) refreshing = original('/api/password/refresh', {method:'POST',headers:{'Content-Type':'application/json','X-RetailOps-Request':'1','X-CSRF-Token':token},body:'{}'}).then(r => r.ok).catch(() => false).finally(() => {refreshing = null;});
    return await refreshing ? original(retry) : response;
  };
})();
