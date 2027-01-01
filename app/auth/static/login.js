(() => {
  'use strict';
  const $ = id => document.getElementById(id);
  const mode = new URLSearchParams(location.search);
  const resetting = mode.has('reset');
  let challenge = '', enrolling = false, busy = false;
  const status = text => { $('status').textContent = text; $('status').focus(); };
  async function api(path, body) {
    const response = await fetch('/api/password/' + path, {method: body ? 'POST' : 'GET', cache:'no-store', headers:{'Content-Type':'application/json','X-RetailOps-Request':'1'}, ...(body ? {body:JSON.stringify(body)} : {})});
    if (!response.ok) throw new Error(response.status === 429 ? 'Too many attempts. Wait a minute and try again.' : 'Access could not be verified. Check your details or start again.');
    return response.json();
  }
  async function run(action) {
    if (busy) return;
    $('status').textContent = '';
    busy = true; document.querySelectorAll('button').forEach(b => b.disabled = true);
    try { await action(); } catch (error) { status(error.message); }
    finally { busy = false; document.querySelectorAll('button').forEach(b => b.disabled = false); }
  }
  function showCodes(result) {
    $('entry-title').textContent = 'Account recovery';
    $('codes').textContent = result.recovery_codes.join('\n');
    $('backup').hidden = false;
    requestAnimationFrame(() => $('saved').focus());
  }
  $('handoff-form').addEventListener('submit', event => { event.preventDefault(); run(async () => {
    const password = $('new-password').value;
    if (password !== $('confirm-password').value) {
      status('The passwords do not match. Enter them again.');
      $('confirm-password').value = '';
      $('confirm-password').focus();
      return;
    }
    const body = {challenge: $('handoff').value.trim(), password};
    if (resetting) {
      body.code = $('reset-code').value.trim();
      body.recovery = $('reset-recovery').checked;
    }
    try { await api(resetting ? 'reset' : 'accept-invite', body); }
    finally { $('handoff-form').reset(); }
    history.replaceState(null, '', '/login');
    $('handoff-form').hidden = true;
    $('password-form').hidden = false;
    $('entry-title').textContent = 'Sign in';
    status(resetting
      ? 'Password reset. Sign in again using a fresh authenticator code or another unused recovery code.'
      : 'Password saved. Sign in to set up your authenticator.');
    $('email').focus();
  }); });
  $('password-form').addEventListener('submit', event => { event.preventDefault(); run(async () => {
    let proof;
    try { proof = await api('begin', {email:$('email').value,password:$('password').value}); }
    finally { $('password').value = ''; }
    challenge = proof.challenge; enrolling = proof.purpose === 'enroll';
    if (enrolling) $('setup-key').textContent = (await api('setup',{challenge})).setup_key;
    $('setup').hidden = !enrolling; $('recovery-label').hidden = enrolling;
    $('lost-factors').hidden = enrolling;
    $('entry-title').textContent = 'Verify your identity';
    $('password-form').hidden = true; $('factor-form').hidden = false;
    $('status').textContent = 'Enter your code within five minutes.'; $('code').focus();
  }); });
  $('factor-form').addEventListener('submit', event => { event.preventDefault(); run(async () => {
    let result;
    try {
      result = await api(enrolling ? 'enroll' : 'complete', {challenge,code:$('code').value,recovery:!enrolling && $('recovery').checked});
    } finally { $('code').value = ''; }
    challenge = ''; $('setup-key').textContent = ''; $('factor-form').hidden = true;
    if (enrolling) showCodes(result);
    else location.assign('/models');
  }); });
  $('restart').addEventListener('click', () => location.replace('/login'));
  $('saved').addEventListener('click', () => { $('codes').textContent = ''; location.assign('/models'); });
  $('rotation-form').addEventListener('submit', event => { event.preventDefault(); run(async () => {
    let result;
    try {
      result = await api('recovery/rotate', {password: $('current-password').value, code: $('rotate-code').value});
    } finally { $('rotation-form').reset(); }
    $('sessions').hidden = true;
    showCodes(result);
  }); });
  async function sessions() {
    const [result, activity] = await Promise.all([api('sessions'), api('alerts')]);
    $('entry-title').textContent = 'Account security';
    $('password-form').hidden = true; $('sessions').hidden = false; $('session-list').replaceChildren();
    $('alerts').replaceChildren();
    const messages = activity.alerts.map(row => new Date(row.at * 1000).toLocaleString() + ' · ' + row.message);
    if (!messages.length) messages.push('No recent alerts.');
    for (const message of messages) {
      const item = document.createElement('li');
      item.textContent = message;
      $('alerts').append(item);
    }
    for (const row of result.sessions) {
      const item = document.createElement('p'), button = document.createElement('button');
      item.textContent = (row.current ? 'This session' : 'Another session') + ' · started ' + new Date(row.created_at * 1000).toLocaleString() + ' ';
      button.textContent = row.current ? 'Sign out here' : 'Revoke session';
      button.addEventListener('click', () => run(async () => { await api('revoke',{session_id:row.id}); if(row.current) location.replace('/login'); else await sessions(); }));
      item.append(button); $('session-list').append(item);
    }
  }
  // Discard setup material and one-time codes when leaving, including back/forward cache entries.
  window.addEventListener('pagehide', () => {
    challenge = '';
    $('codes').textContent = $('setup-key').textContent = '';
    document.querySelectorAll('form').forEach(form => form.reset());
  });
  window.addEventListener('pageshow', event => { if (event.persisted) location.reload(); });
  if (resetting || mode.has('invite')) {
    $('password-form').hidden = true;
    $('entry-title').textContent = 'Account access';
    $('handoff-title').textContent = resetting ? 'Reset your password' : 'Accept an invitation';
    $('reset-factor').hidden = $('reset-code').disabled = !resetting;
    $('handoff-form').hidden = false;
    $('handoff').focus();
  }
  else if (mode.has('sessions')) run(sessions);
  else if (document.cookie.includes('retailops_csrf=')) run(async () => {
    // Resume after a page navigation when the short-lived access cookie has expired.
    try { await api('refresh', {}); location.replace('/models'); }
    catch { $('status').textContent = 'Your session ended. Sign in again.'; }
  });
})();
