const API_BASE = 'https://panel.deizzen.net/api';

const $ = (id) => document.getElementById(id);

const views = ['view-auth', 'view-list', 'view-detail'];
function show(id) {
  for (const v of views) $(v).classList.toggle('hidden', v !== id);
}

function toast(msg) {
  const t = $('toast');
  t.textContent = msg;
  t.classList.remove('hidden');
  clearTimeout(t._timer);
  t._timer = setTimeout(() => t.classList.add('hidden'), 2200);
}

async function api(path, { method = 'GET', body, token, timeoutMs = 15000 } = {}) {
  const headers = { 'Content-Type': 'application/json' };
  if (token) headers.Authorization = `Bearer ${token}`;
  const ctl = new AbortController();
  const timer = setTimeout(() => ctl.abort(), timeoutMs);
  try {
    const res = await fetch(`${API_BASE}${path}`, {
      method,
      headers,
      body: body === undefined ? undefined : JSON.stringify(body),
      signal: ctl.signal,
    });
    let data = null;
    try { data = await res.json(); } catch { data = null; }
    if (!res.ok) {
      const err = new Error((data && data.error) || 'server_error');
      err.detail = data && data.detail ? String(data.detail) : '';
      throw err;
    }
    return data;
  } catch (err) {
    if (err.name === 'AbortError') throw new Error('timeout');
    throw err;
  } finally {
    clearTimeout(timer);
  }
}

function describeError(err) {
  const msg = String(err && err.message ? err.message : err);
  if (msg === 'timeout') return 'The server did not answer in time. Try again in a moment.';
  if (msg === 'Failed to fetch' || msg === 'NetworkError when attempting to fetch resource.') {
    return 'Cannot reach the panel. If the Deizzen VPN is on, turn it off and try again.';
  }
  if (msg === 'no_active_plan') return 'Your trial has ended. Choose a plan in the app.';
  if (msg === 'account_blocked') return 'This account is blocked. Contact @deizzen.';
  if (msg === 'not_signed_in') return 'Your sign-in ended. Log in again.';
  if (msg === 'rate_limited') return 'Too many tries. Wait a few minutes and try again.';
  return err && err.detail ? err.detail : 'The server could not complete the request. Try again.';
}

function statusMeta(status) {
  if (status === 'active') return { text: 'On', cls: 'ok' };
  if (status === 'suspended') return { text: 'Suspended', cls: 'warn' };
  if (status === 'expired') return { text: 'Expired', cls: 'bad' };
  return { text: status || 'Unknown', cls: '' };
}

function gb(bytes) {
  if (!bytes) return 'Unlimited';
  return `${(bytes / 1024 ** 3).toFixed(2).replace(/\.00$/, '')} GB`;
}

// ---------- auth ----------

let token = null;
let me = null;

async function restoreSession() {
  const stored = await chrome.storage.local.get(['token', 'username']);
  if (!stored.token) return false;
  token = stored.token;
  try {
    me = await api('/me', { token });
    return true;
  } catch {
    token = null;
    await chrome.storage.local.remove(['token', 'username']);
    return false;
  }
}

async function signIn(e) {
  e.preventDefault();
  const username = $('login-user').value.trim();
  const password = $('login-pass').value;
  const btn = $('login-btn');
  const errEl = $('auth-error');
  errEl.classList.add('hidden');
  if (!username || !password) return;
  btn.disabled = true;
  btn.textContent = 'Signing in…';
  try {
    const res = await api('/app/login', { method: 'POST', body: { username, password } });
    token = res.token;
    me = res.me;
    await chrome.storage.local.set({ token, username });
    await openList();
  } catch (err) {
    errEl.textContent = err.message === 'invalid_credentials'
      ? 'Wrong username or password. Try again.'
      : describeError(err);
    errEl.classList.remove('hidden');
  } finally {
    btn.disabled = false;
    btn.textContent = 'Sign in';
  }
}

async function signOut() {
  try { if (token) await api('/app/logout', { method: 'POST', body: {}, token, timeoutMs: 5000 }); } catch { /* ignore */ }
  token = null;
  me = null;
  await chrome.storage.local.remove(['token', 'username']);
  show('view-auth');
}

// ---------- accounts list ----------

let accounts = [];

async function openList() {
  show('view-list');
  $('list-error').classList.add('hidden');
  $('list-loading').classList.remove('hidden');
  $('account-list').innerHTML = '';
  $('list-empty').classList.add('hidden');
  const name = me && (me.first_name || me.username) ? (me.first_name || me.username) : '';
  $('hello').textContent = name ? `Welcome back, ${name}` : 'Welcome back';
  try {
    const res = await api('/app/accounts', { token });
    accounts = res.accounts || [];
    renderList();
  } catch (err) {
    $('list-error').textContent = describeError(err);
    $('list-error').classList.remove('hidden');
  } finally {
    $('list-loading').classList.add('hidden');
  }
}

function renderList() {
  const wrap = $('account-list');
  wrap.innerHTML = '';
  if (!accounts.length) {
    $('list-empty').classList.remove('hidden');
    return;
  }
  for (const a of accounts) {
    const meta = statusMeta(a.status);
    const card = document.createElement('div');
    card.className = 'account-card';
    card.setAttribute('role', 'button');
    card.innerHTML = `
      <div class="acct-row">
        <span class="dot" style="background:${meta.cls === 'ok' ? 'var(--green)' : meta.cls === 'warn' ? 'var(--amber-warn)' : meta.cls === 'bad' ? 'var(--red)' : 'var(--mute)'}"></span>
        <span class="acct-name"></span>
        <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="var(--mute)" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="m9 18 6-6-6-6"/></svg>
      </div>
      <p class="acct-sub"></p>
      <span class="badge"></span>`;
    card.querySelector('.acct-name').textContent = a.username;
    card.querySelector('.acct-sub').textContent =
      `${a.label} · ${meta.text} · ${a.days_left} days left · Data ${gb(a.used_bytes)} of ${gb(a.quota_bytes)}`;
    card.querySelector('.badge').textContent = a.protocol.toUpperCase();
    card.addEventListener('click', () => openDetail(a.id));
    wrap.appendChild(card);
  }
}

// ---------- detail ----------

let detailCache = null;

async function openDetail(id) {
  show('view-detail');
  $('detail-error').classList.add('hidden');
  $('detail-links').innerHTML = '';
  $('detail-info').innerHTML = '';
  $('detail-status').innerHTML = '';
  $('detail-info-group').classList.remove('hidden');
  try {
    detailCache = await api(`/app/accounts/${id}`, { token });
    renderDetail(detailCache);
  } catch (err) {
    $('detail-error').textContent = describeError(err);
    $('detail-error').classList.remove('hidden');
  }
}

function renderDetail(a) {
  $('detail-name').textContent = a.username;
  const meta = statusMeta(a.status);
  $('detail-meta').textContent = `${a.label} · ${a.protocol.toUpperCase()}`;
  $('detail-status').innerHTML = `
    <span class="status-pill ${meta.cls}">${meta.text}</span>
    <span class="status-pill">${a.expires_at ? a.expires_at.slice(0, 10) : 'No expiry'}</span>
    <span class="status-pill">${a.days_left} days left</span>
    <span class="status-pill">${a.online === null || a.online === undefined ? 'Monitor n/a' : a.online ? 'Online now' : 'Offline'}</span>`;

  const links = $('detail-links');
  const rows = [];
  if (a.link) rows.push({ label: 'Share link', value: a.link });
  for (const p of a.payloads || []) rows.push({ label: p.label, value: p.value });
  for (const l of a.links || []) rows.push({ label: l.label, value: l.value });
  if (a.credential) rows.push({ label: 'ID / password', value: a.credential });
  if (!rows.length) $('detail-info-group').classList.add('hidden');
  for (const r of rows) {
    const row = document.createElement('div');
    row.className = 'copy-group';
    const label = document.createElement('span');
    label.className = 'copy-label';
    label.textContent = r.label;
    const wrap = document.createElement('div');
    wrap.className = 'copy-row';
    const txt = document.createElement('code');
    txt.className = 'copy-text';
    txt.textContent = r.value;
    const btn = document.createElement('button');
    btn.className = 'copy-btn';
    btn.type = 'button';
    btn.textContent = 'Copy';
    btn.addEventListener('click', async () => {
      try {
        await navigator.clipboard.writeText(r.value);
        btn.textContent = 'Copied';
        setTimeout(() => { btn.textContent = 'Copy'; }, 1500);
      } catch {
        toast('Copy failed. Select the text and copy manually.');
      }
    });
    wrap.appendChild(txt);
    wrap.appendChild(btn);
    row.appendChild(label);
    row.appendChild(wrap);
    links.appendChild(row);
  }

  const info = $('detail-info');
  const kv = (k, v) => `<div class="kv"><span class="k">${k}</span><span class="v"></span></div>`;
  info.innerHTML =
    kv('Bandwidth') + kv('Speed limit') + kv('Device limit') + kv('Server');
  const vals = info.querySelectorAll('.v');
  vals[0].textContent = `${gb(a.used_bytes)} used of ${gb(a.quota_bytes)}`;
  vals[1].textContent = a.rate_limit_kbps ? `${a.rate_limit_kbps / 1024} Mbps` : 'Unlimited';
  vals[2].textContent = a.protocol === 'ssh' ? (a.device_limit ? String(a.device_limit) : 'Unlimited') : '—';
  vals[3].textContent = a.host || '—';
}

// ---------- wiring ----------

$('login-form').addEventListener('submit', signIn);
$('pw-eye').addEventListener('click', () => {
  const pass = $('login-pass');
  const showing = pass.type === 'text';
  pass.type = showing ? 'password' : 'text';
  $('pw-eye').textContent = showing ? 'Show' : 'Hide';
});
$('refresh-btn').addEventListener('click', openList);
$('signout-btn').addEventListener('click', signOut);
$('detail-back').addEventListener('click', () => openList());

(async () => {
  const ok = await restoreSession();
  if (ok) await openList();
  else show('view-auth');
  $('login-user').focus();
})();
