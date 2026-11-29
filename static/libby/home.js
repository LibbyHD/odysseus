// Libby home board. Reads only this Odysseus server's own APIs.
// A source that fails is shown as "could not load", never as empty.

const TZ = Intl.DateTimeFormat().resolvedOptions().timeZone;
const $ = (id) => document.getElementById(id);

function esc(s) {
  return String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
}

async function getJSON(url) {
  const r = await fetch(url, { credentials: 'same-origin', headers: { Accept: 'application/json' } });
  if (r.status === 401) { location.href = '/login'; throw new Error('signed out'); }
  if (!r.ok) throw new Error(`${url} → ${r.status}`);
  return r.json();
}

const fmtTime = (d) => d.toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' });
const pad = (n) => String(n).padStart(2, '0');
const localISO = (d) => `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}:00`;

function parseEventDate(s, isUtc) {
  if (!s) return null;
  if (/^\d{4}-\d{2}-\d{2}$/.test(s)) return new Date(s + 'T00:00:00');
  if (isUtc && !/[zZ]|[+-]\d{2}:?\d{2}$/.test(s)) return new Date(s + 'Z');
  return new Date(s);
}

function relative(from, to) {
  const mins = Math.round((to - from) / 60000);
  if (mins <= 0) return 'now';
  if (mins < 60) return `in ${mins} min`;
  const h = Math.floor(mins / 60), m = mins % 60;
  return m ? `in ${h} h ${m} min` : `in ${h} h`;
}

function failed(el, what) {
  el.innerHTML = `<p class="muted">Could not load ${esc(what)}. It will retry in a minute.</p>`;
}

/* ---------- clock ---------- */
function tick() {
  const now = new Date();
  $('clock-time').textContent = fmtTime(now);
  $('clock-date').textContent = now.toLocaleDateString([], { weekday: 'long', month: 'long', day: 'numeric' });
}

/* ---------- sources ---------- */
const health = {};

async function loadCalendar() {
  const now = new Date();
  const start = new Date(now); start.setHours(0, 0, 0, 0);
  const end = new Date(start); end.setDate(end.getDate() + 7);
  try {
    const { events = [] } = await getJSON(`/api/calendar/events?start=${encodeURIComponent(localISO(start))}&end=${encodeURIComponent(localISO(end))}`);
    health.calendar = true;
    const list = events
      .map((e) => ({ ...e, s: parseEventDate(e.dtstart, e.is_utc), e: parseEventDate(e.dtend, e.is_utc) }))
      .filter((e) => e.s)
      .sort((a, b) => a.s - b.s);
    const tomorrow = new Date(start); tomorrow.setDate(tomorrow.getDate() + 1);
    const today = list.filter((e) => e.s < tomorrow);
    renderToday(today, now);
    renderNow(list, now);
  } catch (err) {
    health.calendar = false;
    failed($('today-list'), 'your calendar');
    failed($('now-body'), 'your calendar');
  }
}

function renderToday(today, now) {
  const ol = $('today-list');
  if (!today.length) { ol.innerHTML = '<li class="muted">Nothing on the calendar today.</li>'; return; }
  ol.innerHTML = today.map((e) => {
    const past = e.e && e.e < now;
    const when = e.all_day ? 'All day' : fmtTime(e.s);
    return `<li class="${past ? 'past' : ''}"><span class="t-time">${esc(when)}</span>
      <span><span class="t-title">${esc(e.summary || '(no title)')}</span>${e.location ? `<span class="t-where">${esc(e.location)}</span>` : ''}</span></li>`;
  }).join('');
}

function renderNow(list, now) {
  const body = $('now-body');
  const current = list.find((e) => !e.all_day && e.s <= now && e.e && e.e > now);
  const next = list.find((e) => !e.all_day && e.s > now);
  const hour = now.getHours();
  const greet = hour < 12 ? 'Good morning' : hour < 18 ? 'Good afternoon' : 'Good evening';
  if (current) {
    body.innerHTML = `<span class="now-kicker">Happening now · until ${esc(fmtTime(current.e))}</span>
      <p class="now-title">${esc(current.summary || '(no title)')}</p>
      ${current.location ? `<span class="now-meta">${esc(current.location)}</span>` : ''}`;
  } else if (next) {
    const sameDay = next.s.toDateString() === now.toDateString();
    const when = sameDay ? `${fmtTime(next.s)} · ${relative(now, next.s)}`
      : next.s.toLocaleDateString([], { weekday: 'long' }) + ' · ' + fmtTime(next.s);
    body.innerHTML = `<span class="now-kicker">Next up · ${esc(when)}</span>
      <p class="now-title">${esc(next.summary || '(no title)')}</p>
      ${next.location ? `<span class="now-meta">${esc(next.location)}</span>` : ''}`;
  } else {
    body.innerHTML = `<span class="now-kicker">${greet}</span>
      <p class="now-title">Nothing scheduled this week.</p>
      <span class="now-meta">Ask Libby anything below, or open your calendar.</span>`;
  }
}

async function loadNotes() {
  const ul = $('todo-list');
  try {
    const { notes = [] } = await getJSON('/api/notes');
    health.notes = true;
    const items = [];
    for (const n of notes) {
      if (n.note_type === 'checklist' && Array.isArray(n.items)) {
        for (const it of n.items) if (!it.done && it.text) items.push({ text: it.text, note: n.title, due: n.due_date });
      } else if (n.due_date) {
        items.push({ text: n.title || 'Untitled note', note: '', due: n.due_date });
      }
    }
    items.sort((a, b) => (a.due || '9999').localeCompare(b.due || '9999'));
    if (!items.length) { ul.innerHTML = '<li class="muted">No open to-dos. Add a checklist in Notes.</li>'; return; }
    const todayStr = new Date().toISOString().slice(0, 10);
    ul.innerHTML = items.slice(0, 7).map((i) => {
      const late = i.due && i.due.slice(0, 10) < todayStr;
      const due = i.due ? new Date(i.due.slice(0, 10) + 'T12:00:00').toLocaleDateString([], { month: 'short', day: 'numeric' }) : '';
      return `<li><span class="box" aria-hidden="true"></span>
        <span>${esc(i.text)}${i.note ? `<span class="from-note">${esc(i.note)}</span>` : ''}</span>
        ${due ? `<span class="due ${late ? 'late' : ''}">${late ? 'Late · ' : ''}${esc(due)}</span>` : ''}</li>`;
    }).join('');
  } catch {
    health.notes = false;
    failed(ul, 'your notes');
  }
}

async function loadInbox(accounts) {
  const box = $('inbox-body');
  if (accounts === null) { failed(box, 'your email'); return; }
  if (!accounts.length) {
    box.innerHTML = `<p class="big-caption">No mailbox connected yet.</p>
      <p class="muted">Connect Gmail in Email, and unread mail shows here.</p>`;
    return;
  }
  try {
    const [state, list] = await Promise.all([
      getJSON('/api/email/unread-state'),
      getJSON('/api/email/list?filter=unread&limit=3&cached_only=1'),
    ]);
    health.email = true;
    const n = state.unread_count ?? 0;
    const mails = (list.emails || []).slice(0, 3);
    box.innerHTML = `<div><span class="big-number">${n}</span> <span class="big-caption">unread</span></div>
      ${mails.length ? `<ul class="mail">${mails.map((m) => `<li><span class="from">${esc((m.from_name || m.from || '').split('<')[0].trim())}</span> · ${esc(m.subject || '(no subject)')}</li>`).join('')}</ul>` : ''}`;
  } catch {
    health.email = false;
    failed(box, 'your email');
  }
}

async function loadConnections() {
  const safe = (p) => p.then((v) => v).catch(() => null);
  const [models, mail, cal, mcp] = await Promise.all([
    safe(getJSON('/api/model-endpoints')),
    safe(getJSON('/api/email/accounts')),
    safe(getJSON('/api/calendar/config/accounts')),
    safe(getJSON('/api/mcp/servers')),
  ]);
  const mailAccounts = mail ? (mail.accounts || []) : null;
  const calAccounts = cal ? (cal.accounts || []) : null;
  const servers = Array.isArray(mcp) ? mcp : (mcp && mcp.servers) || null;
  const drive = servers ? servers.filter((s) => /drive|google/i.test(`${s.name || ''} ${s.id || ''}`)) : null;
  const eps = Array.isArray(models) ? models : (models && models.endpoints) || null;

  const row = (name, data, okText, offText, fix) => {
    if (data === null) return `<li class="bad"><span class="dot"></span><span><span class="name">${name}</span> <span class="state">· could not check</span></span></li>`;
    const ok = data.length > 0;
    return `<li class="${ok ? 'ok' : 'off'}"><span class="dot"></span>
      <span><span class="name">${name}</span> <span class="state">· ${ok ? esc(okText(data)) : offText}</span></span>
      ${ok ? '' : `<a class="fix" href="${fix}" data-focus>Set up</a>`}</li>`;
  };
  $('links-list').innerHTML = [
    row('AI models', eps, (d) => d.map((e) => e.name || e.provider || 'endpoint').slice(0, 2).join(', ') + (d.length > 2 ? ` +${d.length - 2}` : ''), 'none yet', '/?libby=models'),
    row('Email', mailAccounts, (d) => `${d.length} mailbox${d.length > 1 ? 'es' : ''}`, 'not connected', '/email'),
    row('Calendar sync', calAccounts, (d) => `${d.length} account${d.length > 1 ? 's' : ''}`, 'local calendar only', '/calendar'),
    row('Google Drive', drive, (d) => d.map((s) => s.name).join(', '), 'not connected', '/?libby=connectors'),
  ].join('');
  health.connections = !!(eps && mailAccounts && calAccounts && servers);
  return mailAccounts;
}

/* ---------- status ---------- */
function updateMode() {
  const vals = Object.values(health);
  const anyDown = vals.some((v) => v === false);
  const el = $('mode');
  let state, label;
  if (!navigator.onLine) { state = 'local'; label = 'Local'; }
  else if (anyDown) { state = 'degraded'; label = 'Degraded'; }
  else { state = 'online'; label = 'Online'; }
  el.dataset.state = state;
  $('mode-label').textContent = label;
  $('strip-health').textContent = `Updated ${fmtTime(new Date())}`;
}

async function refresh() {
  const mailAccounts = await loadConnections();
  await Promise.all([loadCalendar(), loadNotes(), loadInbox(mailAccounts)]);
  updateMode();
}

/* ---------- ask Libby ---------- */
$('ask-form').addEventListener('submit', (e) => {
  e.preventDefault();
  const q = $('ask-input').value.trim();
  location.href = q ? `/?ask=${encodeURIComponent(q)}` : '/';
});

/* ---------- arrow-key / TV remote navigation ---------- */
function focusables() {
  return [...document.querySelectorAll('[data-focus]')].filter((el) => el.offsetParent !== null);
}
document.addEventListener('keydown', (e) => {
  const dirs = { ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1] };
  const d = dirs[e.key];
  if (!d) return;
  const cur = document.activeElement;
  if (cur && cur.tagName === 'INPUT') {
    // Let the caret move inside the text; leave the box only from its edges.
    const atStart = cur.selectionStart === 0 && cur.selectionEnd === 0;
    const atEnd = cur.selectionStart === cur.value.length;
    if ((e.key === 'ArrowLeft' && !atStart) || (e.key === 'ArrowRight' && !atEnd)) return;
  }
  const all = focusables();
  if (!all.length) return;
  if (!cur || !all.includes(cur)) { all[0].focus(); e.preventDefault(); return; }
  const r = cur.getBoundingClientRect();
  const cx = r.left + r.width / 2, cy = r.top + r.height / 2;
  let best = null, bestScore = Infinity;
  for (const el of all) {
    if (el === cur) continue;
    const b = el.getBoundingClientRect();
    const dx = b.left + b.width / 2 - cx, dy = b.top + b.height / 2 - cy;
    const along = dx * d[0] + dy * d[1];
    if (along <= 4) continue;
    const across = Math.abs(dx * d[1] + dy * d[0]);
    const score = along + across * 2.5;
    if (score < bestScore) { bestScore = score; best = el; }
  }
  if (best) { best.focus(); e.preventDefault(); }
});

window.addEventListener('online', updateMode);
window.addEventListener('offline', updateMode);

tick();
setInterval(tick, 15000);
refresh();
setInterval(refresh, 60000);
