// Libby home board — LifeOS wall board + One-Tap Capture + Separate Person Views + Live Cloud & Graph status.
// Reads only this server's own APIs. A source that fails shows "could not load", never empty.

const $ = (id) => document.getElementById(id);

let activePerson = 'HOUSEHOLD';
let cachedNotes = [];
let cachedHomeSummary = null;
let cachedEvents = [];

function esc(s) {
  return String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
}

function toast(msg) {
  const el = $('libby-toast');
  if (!el) return;
  el.textContent = msg;
  el.hidden = false;
  clearTimeout(toast._t);
  toast._t = setTimeout(() => { el.hidden = true; }, 3200);
}

async function getJSON(url) {
  const r = await fetch(url, { credentials: 'same-origin', headers: { Accept: 'application/json' } });
  if (r.status === 401) { location.href = '/login'; throw new Error('signed out'); }
  if (!r.ok) throw new Error(`${url} → ${r.status}`);
  return r.json();
}

async function postJSON(url, body) {
  const r = await fetch(url, {
    method: 'POST',
    credentials: 'same-origin',
    headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
    body: JSON.stringify(body),
  });
  const data = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(data.detail || data.error || `HTTP ${r.status}`);
  return data;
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
    cachedEvents = list;
    const tomorrow = new Date(start); tomorrow.setDate(tomorrow.getDate() + 1);
    const today = list.filter((e) => e.s < tomorrow);
    renderToday(today, now);
    renderNow(list, now);
  } catch {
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
  const heading = $('now-heading-label');
  const personLabels = {
    HOUSEHOLD: 'Now',
    'USER-001': 'Now · Matthew (USER-001)',
    'USER-002': 'Now · Kellsie (USER-002)',
    'USER-003': 'Now · Callum (Baby A · left)',
    'USER-004': 'Now · Finnley (Baby B · right)',
  };
  if (heading) heading.textContent = personLabels[activePerson] || 'Now';

  if (activePerson === 'USER-003' || activePerson === 'USER-004') {
    const ratios = cachedHomeSummary?.care_ratios;
    const child = activePerson === 'USER-003' ? ratios?.callum : ratios?.finnley;
    const safety = activePerson === 'USER-004'
      ? 'Safety first: breathing, colour, or responsiveness changes override logging.'
      : 'Individual Callum record (Baby A · left) — strictly separated from Finnley.';
    body.innerHTML = `
      <span class="now-kicker">${esc(child?.role || activePerson)} · Last 7 days</span>
      <p class="now-title">${child ? `${child.feed_count} feeds · ${child.total_care_minutes} min care` : 'Ready to log'}</p>
      <span class="now-meta">${esc(safety)}</span>`;
    return;
  }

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
    const sub = activePerson === 'USER-001'
      ? 'One-tap or voice capture above preserves observations without relying on memory.'
      : activePerson === 'USER-002'
        ? 'Log trained caregiver coverage & protected rest blocks in Command Center.'
        : 'Ask Libby anything below, or capture an event with one tap above.';
    body.innerHTML = `<span class="now-kicker">${greet}</span>
      <p class="now-title">Nothing scheduled this week.</p>
      <span class="now-meta">${esc(sub)}</span>`;
  }
}

async function loadNotes() {
  const ul = $('todo-list');
  try {
    const { notes = [] } = await getJSON('/api/notes');
    cachedNotes = notes;
    health.notes = true;
    const items = [];
    for (const n of notes) {
      if (n.note_type === 'checklist' && Array.isArray(n.items)) {
        n.items.forEach((it, idx) => {
          if (!it.done && it.text) {
            items.push({
              noteId: n.id,
              index: idx,
              bodyRevision: n.body_revision,
              updatedAt: n.updated_at,
              text: it.text,
              note: n.title,
              due: n.due_date,
              toggleable: true,
            });
          }
        });
      } else if (n.due_date) {
        items.push({ noteId: n.id, text: n.title || 'Untitled note', note: '', due: n.due_date, toggleable: false });
      }
    }
    items.sort((a, b) => (a.due || '9999').localeCompare(b.due || '9999'));
    if (!items.length) { ul.innerHTML = '<li class="muted">No open to-dos. Add one below.</li>'; return; }
    const todayStr = new Date().toISOString().slice(0, 10);
    ul.innerHTML = items.slice(0, 7).map((i, idx) => {
      const late = i.due && i.due.slice(0, 10) < todayStr;
      const due = i.due ? new Date(i.due.slice(0, 10) + 'T12:00:00').toLocaleDateString([], { month: 'short', day: 'numeric' }) : '';
      return `<li>
        <button class="todo-toggle" data-todo-idx="${idx}" data-focus ${i.toggleable ? '' : 'disabled'} title="${i.toggleable ? 'Mark done' : 'Open in Notes'}"></button>
        <span>${esc(i.text)}${i.note ? `<span class="from-note">${esc(i.note)}</span>` : ''}</span>
        ${due ? `<span class="due ${late ? 'late' : ''}">${late ? 'Late · ' : ''}${esc(due)}</span>` : ''}
      </li>`;
    }).join('');
    ul.querySelectorAll('.todo-toggle:not([disabled])').forEach((btn) => {
      btn.addEventListener('click', async () => {
        const item = items[Number(btn.dataset.todoIdx)];
        if (!item) return;
        btn.classList.add('done');
        btn.textContent = '✓';
        try {
          await postJSON(`/api/notes/${encodeURIComponent(item.noteId)}/items/${item.index}/toggle`, {
            text: item.text,
            done: true,
            body_revision: item.bodyRevision,
            base_updated_at: item.updatedAt,
          });
          toast('To-do completed');
          await loadNotes();
        } catch (err) {
          btn.classList.remove('done');
          btn.textContent = '';
          toast(`Could not update to-do: ${err.message}`);
        }
      });
    });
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

async function loadHomeSummary() {
  const strip = $('photos-strip');
  const meta = $('photos-meta');
  const urgentEl = $('urgent-strip');
  const waitEl = $('waiting-strip');
  const ratioPill = $('care-ratio-pill');
  try {
    const data = await getJSON('/api/libbyhd/home-summary');
    cachedHomeSummary = data;
    health.libbyhd = true;

    // Photos strip
    const p = data.photos || {};
    if (meta) {
      meta.textContent = `${p.total || 0} photos${p.active_shares ? ` · ${p.active_shares} shared` : ''}`;
    }
    const recent = p.recent || [];
    if (strip) {
      strip.innerHTML = recent.length
        ? recent.map((img) => `<a href="/gallery" data-focus title="${esc(img.title)}"><img src="${esc(img.url)}" alt="${esc(img.title)}" loading="lazy"></a>`).join('')
        : '<p class="muted" style="grid-column:1/-1;margin:0;">No photos imported yet. Open Gallery → Cloud &amp; Share.</p>';
    }

    // Separate Callum vs Finnley live stats + auto ratio
    const c = data.care_ratios?.callum;
    const f = data.care_ratios?.finnley;
    const r = data.care_ratios?.ratios;
    if (c && $('callum-stat')) {
      $('callum-stat').textContent = c.care_event_count
        ? `${c.feed_count} feeds · ${c.total_care_minutes}m (7d)`
        : 'Separate record · 0 logged (7d)';
    }
    if (f && $('finnley-stat')) {
      $('finnley-stat').textContent = f.care_event_count
        ? `${f.feed_count} feeds · ${f.total_care_minutes}m${f.choking_or_regurg_count ? ` · ${f.choking_or_regurg_count} episode${f.choking_or_regurg_count > 1 ? 's' : ''}` : ''}`
        : 'Separate record · 0 logged (7d)';
    }
    if (ratioPill) {
      const ratioVal = r?.finnley_to_callum_total_care ?? r?.finnley_to_callum_avg_feed;
      if (ratioVal !== null && ratioVal !== undefined) {
        ratioPill.textContent = `Finnley:Callum ${ratioVal}x`;
        ratioPill.hidden = false;
      } else {
        ratioPill.hidden = true;
      }
    }

    // Urgent NOW items from FamilyOS Knowledge Graph
    const urgent = data.graph?.urgent_now || [];
    if (urgentEl) {
      if (urgent.length) {
        urgentEl.hidden = false;
        urgentEl.innerHTML = urgent.slice(0, 2).map((row) =>
          `<div><span class="u-tag">${esc(row.priority || 'NOW')}</span>${esc(row.case || row.task)} — <span class="muted">${esc(row.waiting_on || '')}</span></div>`
        ).join('');
      } else {
        urgentEl.hidden = true;
      }
    }

    // Waiting On strip inside Inbox card
    const waiting = data.graph?.waiting_on || [];
    if (waitEl) {
      if (waiting.length) {
        waitEl.hidden = false;
        waitEl.innerHTML = `<strong>Waiting on</strong>${waiting.slice(0, 2).map((w) => `<div>• ${esc(w.slice(0, 110))}</div>`).join('')}`;
      } else {
        waitEl.hidden = true;
      }
    }
  } catch {
    health.libbyhd = false;
    if (strip) failed(strip, 'your photos');
  }
}

async function loadConnections() {
  const safe = (p) => p.then((v) => v).catch(() => null);
  const [models, mail, cal, gmedia, immich] = await Promise.all([
    safe(getJSON('/api/model-endpoints')),
    safe(getJSON('/api/email/accounts')),
    safe(getJSON('/api/calendar/config/accounts')),
    safe(getJSON('/api/gallery/google/status')),
    safe(getJSON('/api/gallery/immich/status')),
  ]);
  const mailAccounts = mail ? (mail.accounts || []) : null;
  const calAccounts = cal ? (cal.accounts || []) : null;
  const eps = Array.isArray(models) ? models : (models && models.endpoints) || null;

  const row = (name, stateCls, text, fix) => `
    <li class="${stateCls}"><span class="dot"></span>
      <span><span class="name">${name}</span> <span class="state">· ${esc(text)}</span></span>
      ${fix ? `<a class="fix" href="${fix}" data-focus>Set up</a>` : ''}
    </li>`;

  const items = [];
  if (eps === null) items.push(row('AI models', 'bad', 'could not check', ''));
  else if (eps.length) items.push(row('AI models', 'ok', eps.map((e) => e.name || e.provider || 'endpoint').slice(0, 2).join(', '), ''));
  else items.push(row('AI models', 'off', 'none yet', '/?libby=models'));

  if (mailAccounts === null) items.push(row('Email', 'bad', 'could not check', ''));
  else if (mailAccounts.length) items.push(row('Email', 'ok', `${mailAccounts.length} mailbox${mailAccounts.length > 1 ? 'es' : ''}`, ''));
  else items.push(row('Email', 'off', 'not connected', '/email'));

  if (calAccounts === null) items.push(row('Calendar', 'bad', 'could not check', ''));
  else if (calAccounts.length) items.push(row('Calendar', 'ok', `${calAccounts.length} synced`, ''));
  else items.push(row('Calendar', 'ok', 'local calendar', ''));

  if (gmedia === null) items.push(row('Photos & Drive', 'bad', 'could not check', ''));
  else if (gmedia.connected) items.push(row('Photos & Drive', 'ok', gmedia.account_email || 'connected', ''));
  else items.push(row('Photos & Drive', 'off', gmedia.configured ? 'ready to connect' : 'not configured', '/gallery'));

  if (immich && immich.configured) {
    items.push(row('Immich', 'ok', immich.base_url.replace(/^https?:\/\//, ''), ''));
  }

  $('links-list').innerHTML = items.join('');
  health.connections = !!(eps && mailAccounts && calAccounts && gmedia);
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
  await Promise.all([loadCalendar(), loadNotes(), loadInbox(mailAccounts), loadHomeSummary()]);
  renderNow(cachedEvents, new Date());
  updateMode();
}

/* ---------- person view switcher ---------- */
document.querySelectorAll('.ps-btn').forEach((btn) => {
  btn.addEventListener('click', () => {
    document.querySelectorAll('.ps-btn').forEach((b) => {
      b.classList.remove('active');
      b.setAttribute('aria-selected', 'false');
    });
    btn.classList.add('active');
    btn.setAttribute('aria-selected', 'true');
    activePerson = btn.dataset.person || 'HOUSEHOLD';
    renderNow(cachedEvents, new Date());
  });
});

/* ---------- ask Libby ---------- */
$('ask-form').addEventListener('submit', (e) => {
  e.preventDefault();
  const q = $('ask-input').value.trim();
  location.href = q ? `/?ask=${encodeURIComponent(q)}` : '/';
});

/* ---------- quick add to-do ---------- */
$('quick-todo-form')?.addEventListener('submit', async (e) => {
  e.preventDefault();
  const inp = $('quick-todo-input');
  const text = inp.value.trim();
  if (!text) return;
  inp.disabled = true;
  try {
    // Append to first active checklist note, or create a "Libby Quick To-dos" checklist
    const existing = cachedNotes.find((n) => n.note_type === 'checklist');
    if (existing) {
      await postJSON(`/api/notes/${encodeURIComponent(existing.id)}/items`, { text });
    } else {
      await postJSON('/api/notes', {
        title: 'Libby Quick To-dos',
        note_type: 'checklist',
        content: `- [ ] ${text}`,
      });
    }
    inp.value = '';
    toast('To-do added');
    await loadNotes();
  } catch (err) {
    toast(`Could not add to-do: ${err.message}`);
  } finally {
    inp.disabled = false;
    inp.focus();
  }
});

/* ---------- unified instant search (Graph + Events + OCR Photos) ---------- */
let omniTimer = null;
const omniInput = $('omni-search');
const omniBox = $('omni-results');
omniInput?.addEventListener('input', () => {
  clearTimeout(omniTimer);
  const q = omniInput.value.trim();
  if (!q) { omniBox.hidden = true; omniBox.innerHTML = ''; return; }
  omniTimer = setTimeout(async () => {
    try {
      const data = await getJSON(`/api/libbyhd/search?q=${encodeURIComponent(q)}&limit=6`);
      const parts = [];
      if (data.graph?.length) {
        parts.push('<div class="omni-group-h">FamilyOS Knowledge Graph</div>');
        for (const g of data.graph) {
          parts.push(`<a class="omni-item" href="/libbyhd?search=${encodeURIComponent(q)}"><strong>${esc(g.title)}</strong><span class="omni-snip">${esc(g.snippet || g.path)}</span></a>`);
        }
      }
      if (data.events?.length) {
        parts.push('<div class="omni-group-h">Evidence &amp; Care Ledger</div>');
        for (const ev of data.events) {
          parts.push(`<a class="omni-item" href="/libbyhd#ledger"><strong>${esc(ev.event_id)} · ${esc(ev.person_name)}</strong><span class="omni-snip">${esc(ev.summary)}</span></a>`);
        }
      }
      if (data.photos?.length) {
        parts.push('<div class="omni-group-h">Photos &amp; OCR</div>');
        for (const ph of data.photos) {
          parts.push(`<a class="omni-item" href="/gallery"><strong>${esc(ph.title)}</strong><span class="omni-snip">${esc(ph.ocr_snippet || ph.source)}</span></a>`);
        }
      }
      if (!parts.length) parts.push('<div class="muted" style="font-size:.85em;">No matches in graph, ledger, or photos.</div>');
      omniBox.innerHTML = parts.join('');
      omniBox.hidden = false;
    } catch {
      omniBox.hidden = true;
    }
  }, 240);
});
document.addEventListener('click', (e) => {
  if (omniBox && !omniBox.hidden && !omniBox.contains(e.target) && e.target !== omniInput) omniBox.hidden = true;
});

/* ---------- One-Tap & Voice Capture Modal ---------- */
const capModal = $('cap-modal');
function openCapture({ person = 'USER-001', type = 'observation', caseId = 'MATTHEW', title = 'Capture Event', startVoice = false } = {}) {
  $('cap-modal-title').textContent = title;
  $('cap-person').value = person;
  $('cap-type').value = type;
  $('cap-case').value = caseId;
  $('cap-summary').value = '';
  $('cap-quote').value = '';
  $('cap-duration').value = '';
  $('cap-money').value = '';
  $('cap-contact').value = '';
  $('cap-flag-choking').checked = false;
  $('cap-flag-svt').checked = false;
  $('cap-status').textContent = 'Auto-creates EVT + paired COST record.';
  capModal.hidden = false;
  $('cap-summary').focus();
  if (startVoice) startVoiceDictation();
}

$('cap-callum-feed')?.addEventListener('click', () => openCapture({ person: 'USER-003', type: 'feed', caseId: 'CALLUM', title: 'Log Callum Feed (Baby A · left)' }));
$('cap-finnley-feed')?.addEventListener('click', () => openCapture({ person: 'USER-004', type: 'feed', caseId: 'FINNLEY_CARE', title: 'Log Finnley Feed / Care (Baby B · right)' }));
$('cap-voice-note')?.addEventListener('click', () => openCapture({ person: activePerson === 'HOUSEHOLD' ? 'USER-001' : activePerson, type: 'observation', caseId: activePerson === 'USER-004' ? 'FINNLEY_CARE' : 'MATTHEW', title: 'Voice / Verbatim Quote Capture', startVoice: true }));
$('cap-cost-log')?.addEventListener('click', () => openCapture({ person: 'USER-001', type: 'call', caseId: 'ODSP', title: 'Log Call, Cost or Support Event' }));
$('cap-close')?.addEventListener('click', () => { capModal.hidden = true; });
capModal?.addEventListener('click', (e) => { if (e.target === capModal) capModal.hidden = true; });

function startVoiceDictation() {
  const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
  const mic = $('cap-mic-btn');
  if (!SR) { toast('Browser speech dictation unavailable — type directly'); return; }
  const rec = new SR();
  rec.lang = 'en-CA';
  rec.interimResults = false;
  mic?.classList.add('recording');
  rec.onresult = (ev) => {
    const transcript = ev.results?.[0]?.[0]?.transcript || '';
    if (transcript) {
      if (!$('cap-summary').value) $('cap-summary').value = transcript;
      $('cap-quote').value = $('cap-quote').value ? `${$('cap-quote').value} ${transcript}` : transcript;
    }
  };
  rec.onend = () => mic?.classList.remove('recording');
  rec.onerror = () => mic?.classList.remove('recording');
  rec.start();
}
$('cap-mic-btn')?.addEventListener('click', startVoiceDictation);

$('cap-form')?.addEventListener('submit', async (e) => {
  e.preventDefault();
  const st = $('cap-status');
  st.textContent = 'Saving…';
  try {
    const duration = $('cap-duration').value;
    const money = $('cap-money').value;
    const res = await postJSON('/api/libbyhd/events', {
      person_id: $('cap-person').value,
      event_type: $('cap-type').value,
      case_id: $('cap-case').value,
      source_status: $('cap-source-status').value,
      summary: $('cap-summary').value.trim(),
      verbatim_quote: $('cap-quote').value.trim(),
      contact: $('cap-contact').value.trim(),
      duration_minutes: duration !== '' ? Number(duration) : null,
      care_flags: {
        choking: $('cap-flag-choking').checked,
        svt_check: $('cap-flag-svt').checked,
      },
      cost: {
        money_amount: money !== '' ? Number(money) : null,
        time_minutes: duration !== '' ? Number(duration) : null,
      },
    });
    capModal.hidden = true;
    toast(`Saved ${res.event.event_id} (+ ${res.event.cost?.cost_id || 'cost'})`);
    await loadHomeSummary();
    renderNow(cachedEvents, new Date());
  } catch (err) {
    st.textContent = err.message;
  }
});

/* ---------- arrow-key / TV remote navigation ---------- */
function focusables() {
  return [...document.querySelectorAll('[data-focus]')].filter((el) => el.offsetParent !== null);
}
document.addEventListener('keydown', (e) => {
  if (e.key === 'Escape' && capModal && !capModal.hidden) { capModal.hidden = true; return; }
  if (capModal && !capModal.hidden) return;
  const dirs = { ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1] };
  const d = dirs[e.key];
  if (!d) return;
  const cur = document.activeElement;
  if (cur && (cur.tagName === 'INPUT' || cur.tagName === 'TEXTAREA')) {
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
