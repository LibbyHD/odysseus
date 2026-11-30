// Libby Commons Front Door — Messy Input -> Intent Router -> Confirm/Learn Triage Queue
// + Office Rooms (Call-Forward) + Sky Node Brain + Nonverbal Handoff + Live LifeOS context.

const $ = (id) => document.getElementById(id);

let pendingFile = null;
let cachedNotes = [];
let cachedRooms = [];
let cachedTriage = [];
const health = {};

function esc(s) {
  return String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
}

function toast(msg) {
  const el = $('libby-toast');
  if (!el) return;
  el.textContent = msg;
  el.hidden = false;
  clearTimeout(toast._t);
  toast._t = setTimeout(() => { el.hidden = true; }, 3400);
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

function tick() {
  const now = new Date();
  $('clock-time').textContent = fmtTime(now);
  $('clock-date').textContent = now.toLocaleDateString([], { weekday: 'long', month: 'long', day: 'numeric' });
}

/* ---------- 1. Messy Input -> Intent Router (Text + Voice + Drag/Drop File) ---------- */
function setAttachedFile(file) {
  pendingFile = file || null;
  const chip = $('messy-file-label');
  if (!chip) return;
  if (pendingFile) {
    chip.textContent = `Attached: ${pendingFile.name} ×`;
    chip.hidden = false;
  } else {
    chip.hidden = true;
    chip.textContent = '';
  }
}

$('messy-file')?.addEventListener('change', (e) => {
  if (e.target.files?.[0]) setAttachedFile(e.target.files[0]);
});
$('messy-file-label')?.addEventListener('click', () => {
  setAttachedFile(null);
  if ($('messy-file')) $('messy-file').value = '';
});

const dropZone = $('drop-zone');
if (dropZone) {
  dropZone.addEventListener('dragover', (e) => { e.preventDefault(); dropZone.classList.add('drag-over'); });
  dropZone.addEventListener('dragleave', () => dropZone.classList.remove('drag-over'));
  dropZone.addEventListener('drop', (e) => {
    e.preventDefault();
    dropZone.classList.remove('drag-over');
    if (e.dataTransfer?.files?.[0]) {
      setAttachedFile(e.dataTransfer.files[0]);
      toast(`Ready to route: ${e.dataTransfer.files[0].name}`);
    }
  });
}

$('messy-mic')?.addEventListener('click', () => {
  const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
  const btn = $('messy-mic');
  if (!SR) { toast('Browser voice dictation unavailable — type directly'); return; }
  const rec = new SR();
  rec.lang = 'en-CA';
  btn.classList.add('recording');
  rec.onresult = (ev) => {
    const t = ev.results?.[0]?.[0]?.transcript || '';
    if (t) $('messy-input').value = ($('messy-input').value ? `${$('messy-input').value} ` : '') + t;
  };
  rec.onend = () => btn.classList.remove('recording');
  rec.onerror = () => btn.classList.remove('recording');
  rec.start();
});

/* ---------- 1b. Continuous Hands-Free Voice Control (Speak -> Route / Confirm / Open) ---------- */
const handsFree = { active: false, rec: null, speaking: false, restartTimer: null };

function setHfStatus(msg) {
  const el = $('handsfree-status');
  if (el) el.textContent = msg;
}

function speakBack(text) {
  if (!('speechSynthesis' in window) || !text) return Promise.resolve();
  return new Promise((resolve) => {
    handsFree.speaking = true;
    try { handsFree.rec?.stop(); } catch { /* noop */ }
    window.speechSynthesis.cancel();
    const u = new SpeechSynthesisUtterance(text);
    u.lang = 'en-CA';
    u.rate = 1.02;
    const done = () => {
      handsFree.speaking = false;
      resolve();
      if (handsFree.active) scheduleHfRestart(250);
    };
    u.onend = done;
    u.onerror = done;
    window.speechSynthesis.speak(u);
  });
}

function scheduleHfRestart(ms = 300) {
  clearTimeout(handsFree.restartTimer);
  handsFree.restartTimer = setTimeout(() => {
    if (handsFree.active && !handsFree.speaking) startHfRecognition();
  }, ms);
}

async function handleHandsFreeUtterance(raw) {
  const text = (raw || '').trim();
  if (!text) return;
  const low = text.toLowerCase().replace(/[.,!?]+$/g, '').trim();
  setHfStatus(`Heard: “${text}”`);

  // Voice commands first
  if (['stop listening', 'hands free off', 'turn off hands free', 'go quiet'].includes(low)) {
    stopHandsFree('Hands-free mode off.');
    return;
  }
  if (['confirm', 'confirm it', 'yes confirm', 'confirm latest', 'log it'].includes(low)) {
    const latest = cachedTriage[0];
    if (!latest) { await speakBack('There are no pending triage items to confirm.'); return; }
    try {
      const res = await postJSON(`/api/libbyhd/triage/${encodeURIComponent(latest.triage_id)}/confirm`, {});
      toast(`Confirmed ${res.event.event_id}`);
      await Promise.all([loadTriage(), loadRooms(), loadSummary()]);
      await speakBack(`Confirmed into ${latest.room_name}.`);
    } catch (err) {
      await speakBack(`Could not confirm: ${err.message}`);
    }
    return;
  }
  if (['keep raw', 'dismiss', 'skip it', 'keep raw only'].includes(low)) {
    const latest = cachedTriage[0];
    if (!latest) { await speakBack('Nothing pending in triage.'); return; }
    try {
      await postJSON(`/api/libbyhd/triage/${encodeURIComponent(latest.triage_id)}/dismiss`, {});
      await Promise.all([loadTriage(), loadRooms()]);
      await speakBack('Kept raw only.');
    } catch (err) {
      await speakBack(`Could not dismiss: ${err.message}`);
    }
    return;
  }
  if (low.includes('sky brain') || low.includes('node brain') || low.includes('constellation')) {
    $('open-sky-btn')?.click();
    await speakBack('Opening Sky Node Brain.');
    return;
  }
  if (low.includes('handoff') || low.includes('hand off') || low.includes('nonverbal')) {
    $('open-handoff-btn')?.click();
    await speakBack('Opening Nonverbal Handoff.');
    return;
  }
  if (['close', 'close drawer', 'go back', 'close it'].includes(low)) {
    if ($('sky-overlay')) $('sky-overlay').hidden = true;
    if ($('handoff-overlay')) $('handoff-overlay').hidden = true;
    if ($('room-drawer')) $('room-drawer').hidden = true;
    await speakBack('Closed.');
    return;
  }
  const roomVoiceMap = [
    ['finnley', 'finnley_care'], ['callum', 'callum_care'], ['formula', 'formula_supply'],
    ['odsp', 'odsp_mccss'], ['traverse', 'odsp_mccss'], ['matthew', 'matthew_medical'],
    ['kellsie', 'kellsie_support'], ['rogers', 'rogers_dispute'], ['receipts', 'finance_receipts'],
  ];
  if (low.startsWith('open ')) {
    const hit = roomVoiceMap.find(([k]) => low.includes(k));
    if (hit) {
      openRoomDrawer(hit[1]);
      await speakBack(`Opening ${hit[0]} room.`);
      return;
    }
  }

  // Otherwise: route messy speech directly into Triage!
  try {
    const res = await postJSON('/api/libbyhd/intake', { text, channel: 'voice_handsfree' });
    const item = res.item;
    toast(`Routed ${item.triage_id} → ${item.room_name}`);
    await Promise.all([loadTriage(), loadRooms()]);
    const mins = item.proposed?.duration_minutes ? `, ${item.proposed.duration_minutes} minutes` : '';
    const money = item.proposed?.money_amount != null ? `, $${item.proposed.money_amount}` : '';
    const warn = item.uncertainty_notes?.some((u) => u.toLowerCase().includes('callum') && u.toLowerCase().includes('finnley'))
      ? ' Note: both twins were mentioned, please pick one child.'
      : '';
    await speakBack(`Routed to ${item.room_name}${mins}${money}. Say confirm to log it, or keep raw.${warn}`);
  } catch (err) {
    toast(err.message);
    await speakBack('Sorry, I could not route that.');
  }
}

function startHfRecognition() {
  const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
  if (!SR) {
    toast('Hands-free voice requires Chrome or Edge');
    stopHandsFree();
    return;
  }
  const rec = new SR();
  rec.lang = 'en-CA';
  rec.continuous = false;
  rec.interimResults = true;
  handsFree.rec = rec;
  rec.onresult = (ev) => {
    let interim = '';
    let finalTxt = '';
    for (let i = ev.resultIndex; i < ev.results.length; i++) {
      const tr = ev.results[i][0]?.transcript || '';
      if (ev.results[i].isFinal) finalTxt += tr;
      else interim += tr;
    }
    if (interim) setHfStatus(`Listening: ${interim}…`);
    if (finalTxt.trim()) handleHandsFreeUtterance(finalTxt.trim());
  };
  rec.onerror = (ev) => {
    if (ev.error === 'not-allowed' || ev.error === 'service-not-allowed') {
      toast('Microphone permission blocked');
      stopHandsFree();
    } else if (handsFree.active && !handsFree.speaking) {
      scheduleHfRestart(600);
    }
  };
  rec.onend = () => {
    if (handsFree.active && !handsFree.speaking) scheduleHfRestart(350);
  };
  try { rec.start(); } catch { scheduleHfRestart(500); }
}

function startHandsFree() {
  handsFree.active = true;
  const btn = $('handsfree-btn');
  if (btn) {
    btn.classList.add('active');
    btn.setAttribute('aria-pressed', 'true');
    btn.textContent = '🎙 Hands-Free: ON';
  }
  if ($('handsfree-banner')) $('handsfree-banner').hidden = false;
  setHfStatus('Listening hands-free — speak naturally to route, or say “confirm”, “keep raw”, “open Finnley”, “open sky brain”, “stop listening”.');
  speakBack('Hands-free mode on. Go ahead whenever you are ready.');
}

function stopHandsFree(announce) {
  handsFree.active = false;
  clearTimeout(handsFree.restartTimer);
  try { handsFree.rec?.stop(); } catch { /* noop */ }
  handsFree.rec = null;
  const btn = $('handsfree-btn');
  if (btn) {
    btn.classList.remove('active');
    btn.setAttribute('aria-pressed', 'false');
    btn.textContent = '🎙 Hands-Free: Off';
  }
  if ($('handsfree-banner')) $('handsfree-banner').hidden = true;
  if (announce && 'speechSynthesis' in window) {
    window.speechSynthesis.cancel();
    const u = new SpeechSynthesisUtterance(announce);
    u.lang = 'en-CA';
    window.speechSynthesis.speak(u);
  }
}

$('handsfree-btn')?.addEventListener('click', () => {
  if (handsFree.active) stopHandsFree('Hands-free mode off.');
  else startHandsFree();
});

$('ask-chat-btn')?.addEventListener('click', () => {
  const q = $('messy-input').value.trim();
  location.href = q ? `/?ask=${encodeURIComponent(q)}` : '/';
});

$('messy-form')?.addEventListener('submit', async (e) => {
  e.preventDefault();
  const text = $('messy-input').value.trim();
  if (!text && !pendingFile) { toast('Type a note or drop a file first'); return; }
  const btn = $('route-btn');
  btn.disabled = true;
  btn.textContent = 'Routing…';
  try {
    let res;
    if (pendingFile) {
      const fd = new FormData();
      fd.append('text', text);
      fd.append('channel', 'drop');
      fd.append('file', pendingFile);
      const r = await fetch('/api/libbyhd/intake', { method: 'POST', credentials: 'same-origin', body: fd });
      res = await r.json();
      if (!r.ok) throw new Error(res.detail || 'Intake failed');
    } else {
      res = await postJSON('/api/libbyhd/intake', { text, channel: 'front_door' });
    }
    $('messy-input').value = '';
    setAttachedFile(null);
    if ($('messy-file')) $('messy-file').value = '';
    toast(`Routed ${res.item.triage_id} → ${res.item.room_name} (${res.item.confidence})`);
    await Promise.all([loadTriage(), loadRooms()]);
  } catch (err) {
    toast(err.message);
  } finally {
    btn.disabled = false;
    btn.textContent = 'Route to Triage →';
  }
});

/* ---------- 2. Triage Queue (Confirm 1-tap OR Correct & Teach) ---------- */
async function loadTriage() {
  const sec = $('triage-section');
  const list = $('triage-list');
  const countEl = $('triage-count');
  try {
    const [tRes, rRes] = await Promise.all([
      getJSON('/api/libbyhd/triage?status=pending'),
      getJSON('/api/libbyhd/rules'),
    ]);
    const rules = rRes.rules || [];
    if ($('learned-rules-pill')) {
      $('learned-rules-pill').textContent = `${rules.length} learned rule${rules.length === 1 ? '' : 's'}`;
    }
    const items = tRes.items || [];
    cachedTriage = items;
    if (countEl) countEl.textContent = String(items.length);
    if (!items.length) { sec.hidden = true; return; }
    sec.hidden = false;

    const roomOpts = (sel) => cachedRooms.map((r) => `<option value="${esc(r.id)}" ${r.id === sel ? 'selected' : ''}>${esc(r.name)}</option>`).join('');
    const personOpts = (sel) => [
      ['USER-001', 'Matthew (USER-001)'],
      ['USER-002', 'Kellsie (USER-002)'],
      ['USER-003', 'Callum (Baby A · left · USER-003)'],
      ['USER-004', 'Finnley (Baby B · right · USER-004)'],
      ['HOUSEHOLD', 'Household'],
    ].map(([id, lbl]) => `<option value="${id}" ${id === sel ? 'selected' : ''}>${lbl}</option>`).join('');

    list.innerHTML = items.map((it) => `
      <div class="triage-card" data-tid="${esc(it.triage_id)}" style="border-left-color:${esc(it.room_accent)}">
        <div class="tr-head">
          <span class="tr-id">${esc(it.triage_id)}</span>
          <span class="pill" style="border-color:${esc(it.room_accent)};color:${esc(it.room_accent)}">${esc(it.room_name)}</span>
          <span class="pill" style="border-color:${esc(it.person_accent)};color:${esc(it.person_accent)}">${esc(it.person_name)} · ${esc(it.inferred_person_id)}</span>
          <span class="pill">${esc(it.inferred_case_id)} · ${esc(it.inferred_event_type)}</span>
          <span class="pill">${esc(it.inferred_source_status)}</span>
          <span class="pill conf-${esc(it.confidence)}">confidence: ${esc(it.confidence)}</span>
          ${it.matched_rules?.length ? '<span class="pill conf-high">★ learned rule</span>' : ''}
        </div>
        <div class="tr-raw">${esc(it.raw_text || '(file attachment only)')}</div>
        ${it.attachment_name ? `<div class="muted" style="font-size:.84em;">📎 ${esc(it.attachment_name)}${it.attachment_sha256 ? ` · sha256:${esc(it.attachment_sha256.slice(0, 10))}` : ''}${it.attachment_ocr_text ? ` · OCR: “${esc(it.attachment_ocr_text.slice(0, 120))}”` : ''}</div>` : ''}
        ${it.uncertainty_notes?.length ? `<div class="tr-unc"><strong>Visible uncertainty:</strong> ${it.uncertainty_notes.map(esc).join(' · ')}</div>` : ''}
        <div class="tr-edit" id="edit-${esc(it.triage_id)}" hidden>
          <label>Office Room<select class="ed-room">${roomOpts(it.inferred_room)}</select></label>
          <label>Person (never merge twins)<select class="ed-person">${personOpts(it.inferred_person_id)}</select></label>
          <label>Case<input class="ed-case" type="text" value="${esc(it.inferred_case_id)}"></label>
          <label>Type<select class="ed-type">
            ${['observation','feed','symptom','call','appointment','cost','coverage','medication_note'].map((t) => `<option value="${t}" ${t === it.inferred_event_type ? 'selected' : ''}>${t}</option>`).join('')}
          </select></label>
          <label>Teach Libby phrase (optional)<input class="ed-phrase" type="text" placeholder="e.g. traverse / hespeler"></label>
        </div>
        <div class="tr-actions">
          <button class="act-btn act-primary tr-confirm" data-tid="${esc(it.triage_id)}" data-focus>✓ Confirm into Ledger</button>
          <button class="act-btn tr-toggle-edit" data-tid="${esc(it.triage_id)}" data-focus>✎ Correct &amp; Teach</button>
          <button class="act-btn tr-dismiss" data-tid="${esc(it.triage_id)}" data-focus>Keep Raw Only</button>
        </div>
      </div>
    `).join('');

    list.querySelectorAll('.tr-toggle-edit').forEach((b) => {
      b.addEventListener('click', () => {
        const box = $(`edit-${b.dataset.tid}`);
        if (box) box.hidden = !box.hidden;
      });
    });

    list.querySelectorAll('.tr-confirm').forEach((b) => {
      b.addEventListener('click', async () => {
        const tid = b.dataset.tid;
        const box = $(`edit-${tid}`);
        const overrides = {};
        if (box && !box.hidden) {
          overrides.room = box.querySelector('.ed-room').value;
          overrides.person_id = box.querySelector('.ed-person').value;
          overrides.case_id = box.querySelector('.ed-case').value.trim();
          overrides.event_type = box.querySelector('.ed-type').value;
          const phrase = box.querySelector('.ed-phrase').value.trim();
          if (phrase) overrides.learn_phrase = phrase;
        }
        b.disabled = true;
        try {
          const res = await postJSON(`/api/libbyhd/triage/${encodeURIComponent(tid)}/confirm`, overrides);
          toast(`Committed ${res.event.event_id}${res.learned_rule ? ` · Learned “${res.learned_rule.trigger_phrase}”` : ''}`);
          await Promise.all([loadTriage(), loadRooms(), loadSummary()]);
        } catch (err) {
          toast(err.message);
          b.disabled = false;
        }
      });
    });

    list.querySelectorAll('.tr-dismiss').forEach((b) => {
      b.addEventListener('click', async () => {
        try {
          await postJSON(`/api/libbyhd/triage/${encodeURIComponent(b.dataset.tid)}/dismiss`, {});
          toast('Kept raw without promoting to ledger');
          await Promise.all([loadTriage(), loadRooms()]);
        } catch (err) { toast(err.message); }
      });
    });
  } catch {
    sec.hidden = true;
  }
}

/* ---------- 3. Office Rooms (Assembly Hall) & Call-Forward Drawer ---------- */
async function loadRooms() {
  const grid = $('rooms-grid');
  try {
    const res = await getJSON('/api/libbyhd/rooms');
    cachedRooms = res.rooms || [];
    health.rooms = true;
    grid.innerHTML = cachedRooms.map((r) => `
      <button class="room-card" data-room="${esc(r.id)}" data-focus style="box-shadow:inset 0 4px 0 ${esc(r.accent)}">
        <div class="room-top">
          <span class="room-name">${esc(r.name)}</span>
          ${r.risk === 'urgent' ? '<span class="pill risk-urgent">URGENT</span>' : (r.risk === 'high' ? '<span class="pill risk-high">HIGH</span>' : '')}
        </div>
        <div class="room-sub">${esc(r.subtitle)}</div>
        <div class="room-pills">
          <span class="pill">${r.event_count} record${r.event_count === 1 ? '' : 's'}</span>
          ${r.pending_triage ? `<span class="pill conf-medium">${r.pending_triage} in triage</span>` : ''}
          ${r.missing_proof_count ? `<span class="pill conf-low">${r.missing_proof_count} confirm needed</span>` : ''}
        </div>
      </button>
    `).join('');
    grid.querySelectorAll('.room-card').forEach((c) => {
      c.addEventListener('click', () => openRoomDossier(c.dataset.room));
    });
  } catch {
    health.rooms = false;
    grid.innerHTML = '<p class="muted">Could not load Office Rooms (restart Libby on port 7000 to activate new routes).</p>';
  }
}

async function openRoomDossier(roomId) {
  const modal = $('room-modal');
  modal.hidden = false;
  $('rm-body').innerHTML = '<p class="muted">Calling everyone into the room…</p>';
  try {
    const d = await getJSON(`/api/libbyhd/rooms/${encodeURIComponent(roomId)}`);
    $('rm-badge').textContent = `OFFICE ROOM · ${d.person.name} (${d.person.id})`;
    $('rm-title').textContent = d.room.name;
    $('rm-sub').textContent = d.room.subtitle;
    $('rm-body').innerHTML = `
      <div class="dossier-box boundary-box">
        <h4>Privacy &amp; Export Boundary</h4>
        <div>${esc(d.privacy_boundary)}</div>
      </div>
      <div class="dossier-box">
        <h4>Recommended Next Action</h4>
        <div>${esc(d.next_action)}</div>
      </div>
      <div class="dossier-box">
        <h4>Agencies &amp; Contacts</h4>
        <div>${(d.agencies || []).map((a) => `<span class="pill" style="margin-right:6px;">${esc(a)}</span>`).join('') || '<span class="muted">None listed</span>'}</div>
      </div>
      <div class="dossier-box">
        <h4>Witnesses on Call (${(d.witnesses || []).length})</h4>
        ${(d.witnesses || []).map((w) => `<div style="margin-bottom:6px;"><strong>${esc(w.name)}</strong> — <span class="muted">${esc(w.role)}</span></div>`).join('')}
      </div>
      <div class="dossier-box">
        <h4>Missing Evidence / Confirm Needed (${(d.missing_evidence || []).length})</h4>
        ${d.missing_evidence?.length ? `<ul class="mini-list">${d.missing_evidence.map((m) => `<li>• ${esc(m)}</li>`).join('')}</ul>` : '<span class="muted">None flagged in this room.</span>'}
      </div>
      <div class="dossier-box">
        <h4>Knowledge Graph Files (${(d.graph_docs || []).length})</h4>
        ${d.graph_docs?.length ? `<ul class="mini-list">${d.graph_docs.map((g) => `<li><code>${esc(g.path)}</code> — <span class="muted">${esc(g.snippet)}</span></li>`).join('')}</ul>` : '<span class="muted">No synced graph docs matched yet.</span>'}
      </div>
      <div class="dossier-box">
        <h4>Recent Ledger Records (${(d.events || []).length})</h4>
        ${d.events?.length ? `<ul class="mini-list">${d.events.slice(0, 8).map((e) => `<li><code>${esc(e.event_id)}</code> [${esc(e.source_status)}] — ${esc(e.summary)}</li>`).join('')}</ul>` : '<span class="muted">No committed ledger events in this room yet.</span>'}
      </div>
      <div style="display:flex;gap:8px;flex-wrap:wrap;">
        <a class="act-btn act-primary" href="/?ask=${encodeURIComponent(`Open ${d.room.name} (${d.person.name}). Summarize verified facts, missing evidence, and next safe action.`)}">Call Libby into this Room →</a>
        <a class="act-btn" href="/libbyhd#packets">Build Rule 6 Packet</a>
      </div>
    `;
  } catch (err) {
    $('rm-body').innerHTML = `<p class="muted">${esc(err.message)}</p>`;
  }
}
$('rm-close')?.addEventListener('click', () => { $('room-modal').hidden = true; });
$('room-modal')?.addEventListener('click', (e) => { if (e.target === $('room-modal')) $('room-modal').hidden = true; });

/* ---------- 4. Full-Screen Sky Node Brain (Interactive Living Constellation) ---------- */
let skyData = null;
let skyFilter = 'all';
let skyPositions = [];

async function openSkyBrain() {
  $('sky-modal').hidden = false;
  try {
    skyData = await getJSON('/api/libbyhd/constellation');
    drawSky();
  } catch (err) {
    toast(err.message);
  }
}

function drawSky() {
  const canvas = $('sky-canvas');
  if (!canvas || !skyData) return;
  const rect = canvas.getBoundingClientRect();
  const dpr = window.devicePixelRatio || 1;
  canvas.width = rect.width * dpr;
  canvas.height = rect.height * dpr;
  const ctx = canvas.getContext('2d');
  ctx.scale(dpr, dpr);

  const W = rect.width, H = rect.height;
  const cx = W / 2, cy = H / 2;
  const nodes = skyData.nodes.filter((n) => skyFilter === 'all' || n.group === skyFilter || n.id === 'hub_libby');
  const idSet = new Set(nodes.map((n) => n.id));

  // Concentric constellation layout: hub center -> ring1 people/systems -> ring2 rooms -> ring3 witnesses
  const ringMap = { system: [], person: [], room: [], witness: [] };
  for (const n of nodes) if (n.id !== 'hub_libby' && ringMap[n.group]) ringMap[n.group].push(n);

  const pos = { hub_libby: { x: cx, y: cy } };
  const placeRing = (arr, rx, ry, offset = 0) => {
    arr.forEach((n, i) => {
      const ang = (i / Math.max(1, arr.length)) * Math.PI * 2 + offset;
      pos[n.id] = { x: cx + Math.cos(ang) * rx, y: cy + Math.sin(ang) * ry };
    });
  };
  const minDim = Math.min(W, H);
  placeRing([...ringMap.person, ...ringMap.system], minDim * 0.21, minDim * 0.19, -Math.PI / 2);
  placeRing(ringMap.room, minDim * 0.37, minDim * 0.34, -Math.PI / 3);
  placeRing(ringMap.witness, minDim * 0.45, minDim * 0.41, 0.2);

  // Stars backdrop
  ctx.fillStyle = 'rgba(255,255,255,0.22)';
  for (let i = 0; i < 60; i++) {
    const sx = ((i * 197) % 1000) / 1000 * W;
    const sy = ((i * 353) % 1000) / 1000 * H;
    ctx.beginPath(); ctx.arc(sx, sy, (i % 3 === 0 ? 1.5 : 0.9), 0, Math.PI * 2); ctx.fill();
  }

  // Edges
  ctx.lineWidth = 1.2;
  for (const e of skyData.edges) {
    if (!idSet.has(e.from) || !idSet.has(e.to)) continue;
    const a = pos[e.from], b = pos[e.to];
    if (!a || !b) continue;
    ctx.strokeStyle = 'rgba(232,178,92,0.18)';
    ctx.beginPath(); ctx.moveTo(a.x, a.y); ctx.lineTo(b.x, b.y); ctx.stroke();
  }

  // Nodes
  skyPositions = [];
  for (const n of nodes) {
    const p = pos[n.id];
    if (!p) continue;
    skyPositions.push({ ...n, x: p.x, y: p.y, r: n.size || 16 });
    ctx.save();
    ctx.shadowColor = n.color || '#e8b25c';
    ctx.shadowBlur = 14;
    ctx.fillStyle = n.color || '#e8b25c';
    ctx.beginPath(); ctx.arc(p.x, p.y, (n.size || 16) * 0.65, 0, Math.PI * 2); ctx.fill();
    ctx.restore();

    ctx.fillStyle = '#f0ece4';
    ctx.font = n.id === 'hub_libby' ? '600 14px Inter, sans-serif' : '500 12px Inter, sans-serif';
    ctx.textAlign = 'center';
    ctx.fillText(n.label, p.x, p.y + (n.size || 16) * 0.65 + 16);
  }
}

$('open-sky-btn')?.addEventListener('click', openSkyBrain);
$('sky-close')?.addEventListener('click', () => { $('sky-modal').hidden = true; });
document.querySelectorAll('.sf-btn').forEach((b) => {
  b.addEventListener('click', () => {
    document.querySelectorAll('.sf-btn').forEach((x) => x.classList.remove('active'));
    b.classList.add('active');
    skyFilter = b.dataset.group;
    drawSky();
  });
});
window.addEventListener('resize', () => { if (!$('sky-modal').hidden) drawSky(); });

$('sky-canvas')?.addEventListener('mousemove', (ev) => {
  const rect = ev.target.getBoundingClientRect();
  const mx = ev.clientX - rect.left, my = ev.clientY - rect.top;
  const hit = skyPositions.find((n) => Math.hypot(n.x - mx, n.y - my) <= n.r + 6);
  const tip = $('sky-tooltip');
  if (hit) {
    tip.textContent = `${hit.label} — ${hit.subtitle || hit.group}${hit.room_id ? ' (click to open room)' : ''}`;
    tip.hidden = false;
  } else {
    tip.hidden = true;
  }
});
$('sky-canvas')?.addEventListener('click', (ev) => {
  const rect = ev.target.getBoundingClientRect();
  const mx = ev.clientX - rect.left, my = ev.clientY - rect.top;
  const hit = skyPositions.find((n) => Math.hypot(n.x - mx, n.y - my) <= n.r + 6);
  if (hit?.room_id) {
    $('sky-modal').hidden = true;
    openRoomDossier(hit.room_id);
  }
});

/* ---------- 5. Nonverbal Handoff Mode ---------- */
async function loadHandoff(mode = 'matthew_advocacy') {
  const body = $('handoff-body');
  body.innerHTML = '<p class="muted">Preparing calm handoff card…</p>';
  try {
    const d = await getJSON(`/api/libbyhd/handoff?mode=${encodeURIComponent(mode)}`);
    body.innerHTML = `
      <span class="eyebrow" style="color:${esc(d.accent)}">${esc(d.badge)}</span>
      <h2>${esc(d.title)}</h2>
      <div class="ho-alert">${esc(d.alert)}</div>
      <ul class="ho-list">${(d.bullets || []).map((b) => `<li>${esc(b)}</li>`).join('')}</ul>
      ${d.recent_observations?.length ? `
        <div class="dossier-box">
          <h4>Recent Logged Observations (Verbatim)</h4>
          <ul class="mini-list">${d.recent_observations.map((o) => `<li><strong>${esc(o.when)}</strong> [${esc(o.status)}]: ${esc(o.summary)}${o.quote ? ` — <em>“${esc(o.quote)}”</em>` : ''}</li>`).join('')}</ul>
        </div>` : ''}
    `;
  } catch (err) {
    body.innerHTML = `<p class="muted">${esc(err.message)}</p>`;
  }
}
$('open-handoff-btn')?.addEventListener('click', () => { $('handoff-modal').hidden = false; loadHandoff('matthew_advocacy'); });
$('handoff-close')?.addEventListener('click', () => { $('handoff-modal').hidden = true; });
document.querySelectorAll('.ho-tab').forEach((b) => {
  b.addEventListener('click', () => {
    document.querySelectorAll('.ho-tab').forEach((x) => x.classList.remove('active'));
    b.classList.add('active');
    loadHandoff(b.dataset.mode);
  });
});

/* ---------- 6. Unified Search & Live Context Strip ---------- */
let omniTimer = null;
$('omni-search')?.addEventListener('input', () => {
  clearTimeout(omniTimer);
  const q = $('omni-search').value.trim();
  const box = $('omni-results');
  if (!q) { box.hidden = true; return; }
  omniTimer = setTimeout(async () => {
    try {
      const d = await getJSON(`/api/libbyhd/search?q=${encodeURIComponent(q)}&limit=6`);
      const parts = [];
      if (d.graph?.length) parts.push('<div class="omni-group-h">FamilyOS Graph</div>', ...d.graph.map((g) => `<a class="omni-item" href="/libbyhd?search=${encodeURIComponent(q)}"><strong>${esc(g.title)}</strong> · <span class="muted">${esc(g.snippet)}</span></a>`));
      if (d.events?.length) parts.push('<div class="omni-group-h">Ledger Events</div>', ...d.events.map((e) => `<a class="omni-item" href="/libbyhd#ledger"><code>${esc(e.event_id)}</code> (${esc(e.person_name)}) — ${esc(e.summary)}</a>`));
      if (d.photos?.length) parts.push('<div class="omni-group-h">Photos &amp; OCR</div>', ...d.photos.map((p) => `<a class="omni-item" href="/gallery"><strong>${esc(p.title)}</strong> · <span class="muted">${esc(p.ocr_snippet || p.source)}</span></a>`));
      box.innerHTML = parts.length ? parts.join('') : '<span class="muted">No matches found.</span>';
      box.hidden = false;
    } catch { box.hidden = true; }
  }, 240);
});

async function loadCalendar() {
  const now = new Date();
  const start = new Date(now); start.setHours(0, 0, 0, 0);
  const end = new Date(start); end.setDate(end.getDate() + 7);
  try {
    const { events = [] } = await getJSON(`/api/calendar/events?start=${encodeURIComponent(localISO(start))}&end=${encodeURIComponent(localISO(end))}`);
    health.calendar = true;
    const list = events.map((e) => ({ ...e, s: new Date(e.dtstart) })).filter((e) => !isNaN(e.s)).sort((a, b) => a.s - b.s);
    const next = list.find((e) => e.s >= now);
    $('now-mini').textContent = next ? `Next: ${fmtTime(next.s)} · ${next.summary || '(no title)'}` : 'Clear schedule right now.';
    const tomorrow = new Date(start); tomorrow.setDate(tomorrow.getDate() + 1);
    const today = list.filter((e) => e.s < tomorrow);
    $('today-list').innerHTML = today.length
      ? today.slice(0, 4).map((e) => `<li><strong>${esc(e.all_day ? 'All day' : fmtTime(e.s))}</strong> ${esc(e.summary || '(no title)')}</li>`).join('')
      : '<li class="muted">Nothing on today’s calendar.</li>';
  } catch {
    health.calendar = false;
    $('today-list').innerHTML = '<li class="muted">Could not load calendar.</li>';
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
          if (!it.done && it.text) items.push({ noteId: n.id, index: idx, bodyRevision: n.body_revision, updatedAt: n.updated_at, text: it.text });
        });
      }
    }
    ul.innerHTML = items.length
      ? items.slice(0, 5).map((i, idx) => `<li><button class="todo-toggle" data-idx="${idx}" title="Mark done"></button><span>${esc(i.text)}</span></li>`).join('')
      : '<li class="muted">No open to-dos.</li>';
    ul.querySelectorAll('.todo-toggle').forEach((b) => {
      b.addEventListener('click', async () => {
        const it = items[Number(b.dataset.idx)];
        b.classList.add('done'); b.textContent = '✓';
        try {
          await postJSON(`/api/notes/${encodeURIComponent(it.noteId)}/items/${it.index}/toggle`, {
            text: it.text, done: true, body_revision: it.bodyRevision, base_updated_at: it.updatedAt,
          });
          toast('To-do completed');
          loadNotes();
        } catch (err) { toast(err.message); }
      });
    });
  } catch {
    health.notes = false;
    ul.innerHTML = '<li class="muted">Could not load notes.</li>';
  }
}

$('quick-todo-form')?.addEventListener('submit', async (e) => {
  e.preventDefault();
  const inp = $('quick-todo-input');
  const text = inp.value.trim();
  if (!text) return;
  try {
    const existing = cachedNotes.find((n) => n.note_type === 'checklist');
    if (existing) await postJSON(`/api/notes/${encodeURIComponent(existing.id)}/items`, { text });
    else await postJSON('/api/notes', { title: 'Libby Quick To-dos', note_type: 'checklist', content: `- [ ] ${text}` });
    inp.value = '';
    toast('To-do added');
    loadNotes();
  } catch (err) { toast(err.message); }
});

async function loadSummary() {
  try {
    const d = await getJSON('/api/libbyhd/home-summary');
    const recent = d.photos?.recent || [];
    $('photos-strip').innerHTML = recent.length
      ? recent.map((img) => `<a href="/gallery" title="${esc(img.title)}"><img src="${esc(img.url)}" alt="${esc(img.title)}" loading="lazy"></a>`).join('')
      : '<span class="muted" style="grid-column:1/-1;font-size:.82em;">No photos yet · Open Gallery</span>';

    const ratio = d.care_ratios?.ratios?.finnley_to_callum_total_care ?? d.care_ratios?.ratios?.finnley_to_callum_avg_feed;
    const rc = $('ratio-chip');
    if (rc && ratio !== null && ratio !== undefined) {
      rc.textContent = `Finnley:Callum ${ratio}x (7d)`;
      rc.hidden = false;
    }

    const wait = d.graph?.waiting_on || [];
    $('waiting-list').innerHTML = wait.length
      ? `<strong style="color:var(--gold);font-size:.82em;">WAITING ON</strong>${wait.slice(0, 2).map((w) => `<div>• ${esc(w.slice(0, 95))}</div>`).join('')}`
      : '';
  } catch {}
}

async function loadConnectionsAndInbox() {
  const safe = (p) => p.then((v) => v).catch(() => null);
  const [models, mail, gmedia, immich] = await Promise.all([
    safe(getJSON('/api/model-endpoints')),
    safe(getJSON('/api/email/accounts')),
    safe(getJSON('/api/gallery/google/status')),
    safe(getJSON('/api/gallery/immich/status')),
  ]);
  const eps = Array.isArray(models) ? models : (models && models.endpoints) || null;
  const accounts = mail ? (mail.accounts || []) : null;

  const row = (name, cls, text, fix) => `<li class="${cls}"><span class="dot"></span><span>${name} · <span class="muted">${esc(text)}</span></span>${fix ? `<a class="fix" href="${fix}">Set up</a>` : ''}</li>`;
  const rows = [];
  rows.push(eps === null ? row('AI', 'bad', 'offline', '') : (eps.length ? row('AI', 'ok', eps[0].name || 'ready', '') : row('AI', 'off', 'none', '/?libby=models')));
  rows.push(accounts === null ? row('Email', 'bad', 'offline', '') : (accounts.length ? row('Email', 'ok', `${accounts.length} linked`, '') : row('Email', 'off', 'not linked', '/email')));
  rows.push(gmedia === null ? row('Photos & Drive', 'bad', 'restart needed', '') : (gmedia.connected ? row('Photos & Drive', 'ok', gmedia.account_email || 'connected', '') : row('Photos & Drive', 'off', gmedia.configured ? 'ready' : 'setup', '/gallery')));
  if (immich?.configured) rows.push(row('Immich', 'ok', 'connected', ''));
  $('links-list').innerHTML = rows.join('');

  const inbox = $('inbox-body');
  if (accounts && accounts.length) {
    try {
      const st = await getJSON('/api/email/unread-state');
      inbox.innerHTML = `<strong style="font-family:var(--serif);font-size:1.8em;">${st.unread_count ?? 0}</strong> <span class="muted">unread</span>`;
    } catch { inbox.innerHTML = '<span class="muted">Could not load mail.</span>'; }
  } else {
    inbox.innerHTML = '<span class="muted">No mailbox connected yet.</span>';
  }
}

function updateMode() {
  const anyDown = Object.values(health).some((v) => v === false);
  const el = $('mode');
  const state = !navigator.onLine ? 'local' : (anyDown ? 'degraded' : 'online');
  el.dataset.state = state;
  $('mode-label').textContent = state === 'online' ? 'Online' : (state === 'local' ? 'Local' : 'Degraded');
  $('strip-health').textContent = `Updated ${fmtTime(new Date())}`;
}

async function refresh() {
  await loadRooms();
  await Promise.all([loadTriage(), loadCalendar(), loadNotes(), loadSummary(), loadConnectionsAndInbox()]);
  updateMode();
}

document.addEventListener('keydown', (e) => {
  if (e.key === 'Escape') {
    $('room-modal').hidden = true;
    $('sky-modal').hidden = true;
    $('handoff-modal').hidden = true;
  }
});

tick();
setInterval(tick, 15000);
refresh();
setInterval(refresh, 60000);
