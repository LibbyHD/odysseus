// LibbyHD Command Center — Queues, Callum vs. Finnley Care Ratios, Event/Cost Ledger & Rule 6 Packet Builder.

const $ = (id) => document.getElementById(id);

function esc(s) {
  return String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
}

function toast(msg) {
  const el = $('cmd-toast');
  if (!el) return;
  el.textContent = msg;
  el.hidden = false;
  clearTimeout(toast._t);
  toast._t = setTimeout(() => { el.hidden = true; }, 3200);
}

async function api(url, opts = {}) {
  const res = await fetch(url, {
    credentials: 'same-origin',
    headers: { 'Content-Type': 'application/json', Accept: 'application/json', ...(opts.headers || {}) },
    ...opts,
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.detail || data.error || `HTTP ${res.status}`);
  return data;
}

/* ---------- Tabs ---------- */
function showTab(name) {
  document.querySelectorAll('.tab').forEach((t) => t.classList.toggle('active', t.dataset.tab === name));
  document.querySelectorAll('.panel').forEach((p) => { p.hidden = p.id !== `panel-${name}`; });
  if (name === 'care') loadCareTab();
  if (name === 'ledger') loadLedger();
  if (name === 'witnesses') { loadWitnessesTab(); loadApprovedFolders(); }
  if (name === 'feedback') loadFeedbackTab();
}
document.querySelectorAll('.tab').forEach((t) => {
  t.addEventListener('click', () => {
    history.replaceState(null, '', `#${t.dataset.tab}`);
    showTab(t.dataset.tab);
  });
});

/* ---------- Tab 1: FamilyOS Knowledge Graph Queues & Cases ---------- */
async function loadGraph() {
  try {
    const g = await api('/api/libbyhd/graph');
    const tag = $('kg-source-tag');
    if (!g.available) {
      if (tag) tag.textContent = 'Graph folder not found';
      $('now-table-wrap').innerHTML = '<p class="muted">FAMILYOS_KNOWLEDGE_GRAPH not detected in personal_docs yet.</p>';
      return;
    }
    if (tag) tag.textContent = `${(g.cases || []).length} cases synced`;

    // NOW table
    const nowRows = g.queues?.now?.table || [];
    if (nowRows.length) {
      $('now-table-wrap').innerHTML = `<table>
        <thead><tr><th>Priority</th><th>Task</th><th>Case</th><th>Owner</th><th>Waiting On</th></tr></thead>
        <tbody>${nowRows.map((r) => {
          const p = (r.priority || '').toUpperCase();
          const cls = p === 'URGENT' ? 'prio-urgent' : (p === 'HIGH' ? 'prio-high' : '');
          return `<tr>
            <td class="${cls}">${esc(r.priority)}</td>
            <td><code>${esc(r.task)}</code></td>
            <td>${esc(r.case)}</td>
            <td>${esc(r.owner)}</td>
            <td>${esc(r.waiting_on)}</td>
          </tr>`;
        }).join('')}</tbody>
      </table>`;
    } else {
      $('now-table-wrap').innerHTML = '<p class="muted">No items in NOW.md.</p>';
    }

    const renderBullets = (elId, items, emptyMsg) => {
      const el = $(elId);
      if (!el) return;
      el.innerHTML = items.length
        ? items.map((b) => `<li>${esc(b)}</li>`).join('')
        : `<li class="muted">${esc(emptyMsg)}</li>`;
    };

    renderBullets('waiting-list', g.queues?.waiting_on?.bullets || [], 'Nothing in WAITING ON.md.');
    const reviewItems = [
      ...(g.queues?.review_queue?.bullets || []),
      ...(g.queues?.clinical_loops?.bullets || []).slice(0, 4),
      ...(g.queues?.money_outstanding?.bullets || []).slice(0, 3),
    ];
    renderBullets('review-list', reviewItems, 'No review items.');
    renderBullets('matthew-dash', g.dashboards?.['USER-001']?.bullets || [], 'Matthew dashboard not found.');
    renderBullets('kellsie-dash', g.dashboards?.['USER-002']?.bullets || [], 'Kellsie dashboard not found.');

    const cases = g.cases || [];
    $('cases-grid').innerHTML = cases.length
      ? cases.map((c) => `
          <div class="case-card">
            <h4>${esc(c.title)}</h4>
            <p>${esc(c.preview || '')}</p>
            <div class="case-actions">
              <a href="/?ask=${encodeURIComponent(`Review the ${c.title} case from my FamilyOS Knowledge Graph and summarize current status, source gaps, and next steps.`)}">Ask Libby →</a>
            </div>
          </div>`).join('')
      : '<p class="muted">No cases found in 02_CASES.</p>';
  } catch (err) {
    $('now-table-wrap').innerHTML = `<p class="muted">Could not load graph: ${esc(err.message)}</p>`;
  }
}

async function runUnifiedSearch(q) {
  const box = $('kg-search-results');
  if (!q.trim()) { box.hidden = true; return; }
  try {
    const d = await api(`/api/libbyhd/search?q=${encodeURIComponent(q)}&limit=12`);
    const sections = [];
    if (d.graph?.length) {
      sections.push(`<div><strong>Knowledge Graph (${d.graph.length})</strong><ul class="bullets">${d.graph.map((m) => `<li><code>${esc(m.path)}</code> — ${esc(m.snippet)}</li>`).join('')}</ul></div>`);
    }
    if (d.events?.length) {
      sections.push(`<div><strong>Event Ledger (${d.events.length})</strong><ul class="bullets">${d.events.map((e) => `<li><code>${esc(e.event_id)}</code> (${esc(e.person_name)}): ${esc(e.summary)}</li>`).join('')}</ul></div>`);
    }
    if (d.photos?.length) {
      sections.push(`<div><strong>Photos &amp; OCR (${d.photos.length})</strong><ul class="bullets">${d.photos.map((p) => `<li><a href="/gallery">${esc(p.title)}</a> — ${esc(p.ocr_snippet || p.source)}</li>`).join('')}</ul></div>`);
    }
    box.innerHTML = sections.length ? sections.join('') : '<p class="muted">No results matched.</p>';
    box.hidden = false;
  } catch (err) {
    toast(err.message);
  }
}

$('kg-search-btn')?.addEventListener('click', () => runUnifiedSearch($('kg-search').value));
$('kg-search')?.addEventListener('keydown', (e) => { if (e.key === 'Enter') runUnifiedSearch($('kg-search').value); });

/* ---------- Tab 2: Callum vs Finnley Separate Care & Ratios ---------- */
const timers = { a: { start: null, iv: null }, b: { start: null, iv: null } };
function toggleTimer(key, readoutId, btnId, formId, label) {
  const t = timers[key];
  const btn = $(btnId);
  const out = $(readoutId);
  if (!t.start) {
    t.start = Date.now();
    btn.textContent = `Stop & Fill ${label} Duration`;
    t.iv = setInterval(() => {
      const s = Math.floor((Date.now() - t.start) / 1000);
      out.textContent = `${String(Math.floor(s / 60)).padStart(2, '0')}:${String(s % 60).padStart(2, '0')}`;
    }, 500);
  } else {
    const mins = Math.max(1, Math.round((Date.now() - t.start) / 60000));
    clearInterval(t.iv);
    t.start = null;
    t.iv = null;
    btn.textContent = `Start ${label} Feed Timer`;
    const form = $(formId);
    const durIn = form?.querySelector('[name="duration_minutes"]');
    if (durIn) durIn.value = String(mins);
    toast(`${label} feed duration set to ${mins} min — submit to save`);
  }
}
$('timer-a-btn')?.addEventListener('click', () => toggleTimer('a', 'timer-a', 'timer-a-btn', 'form-callum', 'Callum'));
$('timer-b-btn')?.addEventListener('click', () => toggleTimer('b', 'timer-b', 'timer-b-btn', 'form-finnley', 'Finnley'));

async function loadCareTab() {
  const days = Number($('ratio-window')?.value || 7);
  try {
    const [r, cEv, fEv] = await Promise.all([
      api(`/api/libbyhd/care/ratios?days=${days}`),
      api('/api/libbyhd/events?person_id=USER-003&limit=8'),
      api('/api/libbyhd/events?person_id=USER-004&limit=8'),
    ]);
    const c = r.callum, f = r.finnley, rt = r.ratios, cov = r.coverage;
    $('ratio-metrics').innerHTML = `
      <div class="metric"><div class="m-k">Callum Feeds / Min</div><div class="m-v" style="color:var(--kid-a)">${c.feed_count} / ${c.feed_minutes}m</div><div class="muted">Avg ${c.avg_feed_minutes}m</div></div>
      <div class="metric"><div class="m-k">Finnley Feeds / Min</div><div class="m-v" style="color:var(--kid-b)">${f.feed_count} / ${f.feed_minutes}m</div><div class="muted">Avg ${f.avg_feed_minutes}m</div></div>
      <div class="metric"><div class="m-k">Finnley : Callum Feed Ratio</div><div class="m-v" style="color:var(--gold)">${rt.finnley_to_callum_avg_feed !== null ? `${rt.finnley_to_callum_avg_feed}x` : '—'}</div><div class="muted">Total care: ${rt.finnley_to_callum_total_care !== null ? `${rt.finnley_to_callum_total_care}x` : '—'}</div></div>
      <div class="metric"><div class="m-k">Finnley Choking / SVT</div><div class="m-v" style="color:var(--rose)">${f.choking_or_regurg_count} / ${f.svt_check_count}</div><div class="muted">Parent-reported</div></div>
      <div class="metric"><div class="m-k">Trained Coverage Logged</div><div class="m-v" style="color:var(--teal)">${cov.hours}h</div><div class="muted">${cov.sessions} session(s)</div></div>
    `;
    const renderMini = (elId, list) => {
      $(elId).innerHTML = list.length
        ? list.map((e) => `<div class="mini-log-item"><strong>${esc(e.event_type)}</strong>${e.duration_minutes ? ` · ${e.duration_minutes}m` : ''} — ${esc(e.summary)} <span class="muted">(${new Date(e.occurred_at).toLocaleString()})</span></div>`).join('')
        : '<div class="muted">No entries logged yet.</div>';
    };
    renderMini('callum-recent', cEv.events || []);
    renderMini('finnley-recent', fEv.events || []);
  } catch (err) {
    toast(err.message);
  }
}

$('ratio-window')?.addEventListener('change', loadCareTab);

$('form-callum')?.addEventListener('submit', async (e) => {
  e.preventDefault();
  const fd = new FormData(e.target);
  try {
    const res = await api('/api/libbyhd/events', {
      method: 'POST',
      body: JSON.stringify({
        person_id: 'USER-003',
        case_id: 'CALLUM',
        event_type: fd.get('event_type'),
        duration_minutes: fd.get('duration_minutes') || null,
        summary: fd.get('summary'),
        verbatim_quote: fd.get('verbatim_quote') || '',
        source_status: 'intake_reported',
      }),
    });
    e.target.reset();
    toast(`Logged ${res.event.event_id} for Callum`);
    loadCareTab();
  } catch (err) { toast(err.message); }
});

$('form-finnley')?.addEventListener('submit', async (e) => {
  e.preventDefault();
  const fd = new FormData(e.target);
  try {
    const res = await api('/api/libbyhd/events', {
      method: 'POST',
      body: JSON.stringify({
        person_id: 'USER-004',
        case_id: fd.get('svt_check') ? 'FINNLEY_SVT' : 'FINNLEY_CARE',
        event_type: fd.get('event_type'),
        duration_minutes: fd.get('duration_minutes') || null,
        summary: fd.get('summary'),
        verbatim_quote: fd.get('verbatim_quote') || '',
        care_flags: { choking: !!fd.get('choking'), svt_check: !!fd.get('svt_check') },
        source_status: 'intake_reported',
      }),
    });
    e.target.reset();
    toast(`Logged ${res.event.event_id} for Finnley`);
    loadCareTab();
  } catch (err) { toast(err.message); }
});

$('form-coverage')?.addEventListener('submit', async (e) => {
  e.preventDefault();
  const fd = new FormData(e.target);
  try {
    const res = await api('/api/libbyhd/events', {
      method: 'POST',
      body: JSON.stringify({
        person_id: 'USER-002',
        case_id: 'KELLSIE',
        event_type: 'coverage',
        contact: fd.get('contact'),
        duration_minutes: fd.get('duration_minutes'),
        summary: fd.get('summary'),
        source_status: 'intake_reported',
      }),
    });
    e.target.reset();
    toast(`Logged coverage block ${res.event.event_id}`);
    loadCareTab();
  } catch (err) { toast(err.message); }
});

/* ---------- Tab 3: Event & Cost Ledger ---------- */
async function loadLedger() {
  const params = new URLSearchParams();
  if ($('f-person')?.value) params.set('person_id', $('f-person').value);
  if ($('f-case')?.value) params.set('case_id', $('f-case').value);
  if ($('f-review')?.value) params.set('review_status', $('f-review').value);

  try {
    const [evRes, audRes] = await Promise.all([
      api(`/api/libbyhd/events?${params}`),
      api('/api/libbyhd/audit?limit=30'),
    ]);
    const list = evRes.events || [];
    $('ledger-list').innerHTML = list.length
      ? list.map((e) => {
          const c = e.cost;
          const money = c && c.money_amount !== null ? `$${Number(c.money_amount).toFixed(2)}` : 'required_to_confirm';
          const mins = c && c.time_minutes !== null ? `${c.time_minutes}m` : 'required_to_confirm';
          return `<div class="ev-card">
            <div class="ev-head">
              <span class="ev-id">${esc(e.event_id)}</span>
              <span class="tag" style="border-color:${esc(e.person_accent)};color:${esc(e.person_accent)}">${esc(e.person_name)} · ${esc(e.person_id)}</span>
              <span class="tag">${esc(e.case_id)}</span>
              <span class="tag">${esc(e.event_type)}</span>
              <span class="tag ${e.source_status === 'do_not_send' ? 'private' : ''}">${esc(e.source_status)}</span>
              <span class="tag ${e.review_status === 'approved' ? 'approved' : (e.review_status === 'reviewed' ? 'reviewed' : '')}">${esc(e.review_status)}</span>
              <span class="muted" style="margin-left:auto;font-size:.82em;">${e.occurred_at ? new Date(e.occurred_at).toLocaleString() : ''}</span>
            </div>
            <div>${esc(e.summary)}</div>
            ${e.verbatim_quote ? `<blockquote class="quote">“${esc(e.verbatim_quote)}”</blockquote>` : ''}
            ${c ? `<div class="cost-line"><strong>${esc(c.cost_id)}</strong> · money: <code>${esc(money)}</code> · time: <code>${esc(mins)}</code> · pain: <code>${esc(c.pain_impact)}</code> · fatigue: <code>${esc(c.fatigue_impact)}</code> · proof: <code>${esc(c.proof_status)}</code></div>` : ''}
            <div class="ev-actions">
              <button class="btn ev-rev-btn" data-id="${esc(e.event_id)}" data-status="reviewed">Mark Reviewed</button>
              <button class="btn ev-rev-btn" data-id="${esc(e.event_id)}" data-status="approved">Approve</button>
              ${c ? `<button class="btn ev-cost-btn" data-cost-id="${esc(c.cost_id)}">Update Cost/Burden</button>` : ''}
            </div>
          </div>`;
        }).join('')
      : '<p class="muted">No events logged yet. Use Quick Capture on /home or the Care tab.</p>';

    document.querySelectorAll('.ev-rev-btn').forEach((b) => {
      b.addEventListener('click', async () => {
        try {
          await api(`/api/libbyhd/events/${encodeURIComponent(b.dataset.id)}/review`, {
            method: 'POST',
            body: JSON.stringify({ review_status: b.dataset.status }),
          });
          toast(`${b.dataset.id} → ${b.dataset.status}`);
          loadLedger();
        } catch (err) { toast(err.message); }
      });
    });

    document.querySelectorAll('.ev-cost-btn').forEach((b) => {
      b.addEventListener('click', async () => {
        const money = prompt('Direct dollar cost (leave blank if unknown / required_to_confirm):');
        if (money === null) return;
        const mins = prompt('Time burden in minutes (leave blank to keep):');
        if (mins === null) return;
        const payload = {};
        if (money.trim() !== '') { payload.money_amount = Number(money); payload.proof_status = 'receipt_needed'; }
        if (mins.trim() !== '') payload.time_minutes = Number(mins);
        try {
          await api(`/api/libbyhd/costs/${encodeURIComponent(b.dataset.costId)}`, {
            method: 'PATCH',
            body: JSON.stringify(payload),
          });
          toast(`Updated ${b.dataset.costId}`);
          loadLedger();
        } catch (err) { toast(err.message); }
      });
    });

    const entries = audRes.entries || [];
    $('audit-list').innerHTML = entries.length
      ? entries.map((a) => `<div class="audit-row"><code>${esc(a.target_id)}</code><strong>${esc(a.action)}</strong><span>by ${esc(a.actor)}</span><span class="muted">${esc(a.reason)}</span><span class="muted" style="margin-left:auto;">${a.created_at ? new Date(a.created_at).toLocaleString() : ''}</span></div>`).join('')
      : '<p class="muted">No audit entries yet.</p>';
  } catch (err) {
    toast(err.message);
  }
}

$('f-refresh')?.addEventListener('click', loadLedger);
['f-person', 'f-case', 'f-review'].forEach((id) => $(id)?.addEventListener('change', loadLedger));

/* ---------- Tab 4: Gated Packet Builder (Rule 6) ---------- */
let lastPacketMd = '';
async function generatePacket(mode) {
  const payload = {
    mode,
    title: $('pkt-title').value.trim(),
    recipient: $('pkt-recipient').value.trim(),
    person_id: $('pkt-person').value || null,
    case_id: $('pkt-case').value || null,
    gates: {
      sme_reviewed: $('g-sme').checked,
      sources_verified: $('g-src').checked,
      approver_signed: $('g-app').checked,
      redaction_checked: $('g-red').checked,
      consent_granted: $('g-con').checked,
    },
  };
  try {
    const res = await api('/api/libbyhd/packets/export', { method: 'POST', body: JSON.stringify(payload) });
    lastPacketMd = res.markdown || '';
    const out = $('pkt-output');
    out.textContent = lastPacketMd;
    out.hidden = false;
    $('pkt-copy-btn').style.display = '';
    if (mode === 'final_export') {
      const blob = new Blob([lastPacketMd], { type: 'text/markdown;charset=utf-8' });
      const a = document.createElement('a');
      a.href = URL.createObjectURL(blob);
      a.download = `${(payload.title || 'libbyhd-packet').replace(/[^a-z0-9-_]+/gi, '_')}.md`;
      a.click();
      toast(`Approved packet exported & audited (${res.included_count} records)`);
    } else {
      toast(`Draft preview generated (${res.included_count} records, ${res.excluded_do_not_send} private excluded)`);
    }
  } catch (err) {
    toast(err.message);
  }
}
$('pkt-preview-btn')?.addEventListener('click', () => generatePacket('draft_preview'));
$('pkt-final-btn')?.addEventListener('click', () => generatePacket('final_export'));
$('pkt-copy-btn')?.addEventListener('click', async () => {
  if (!lastPacketMd) return;
  try { await navigator.clipboard.writeText(lastPacketMd); toast('Packet Markdown copied'); }
  catch { window.prompt('Copy:', lastPacketMd); }
});

/* ---------- Tab 5: Witness Bench & Self-Learning Rules ---------- */
async function loadWitnessesTab() {
  try {
    const [wRes, rRes] = await Promise.all([
      api('/api/libbyhd/witnesses'),
      api('/api/libbyhd/rules'),
    ]);
    const witnesses = wRes.witnesses || [];
    $('witness-grid').innerHTML = witnesses.length
      ? witnesses.map((w) => `
          <div class="witness-card">
            <div class="witness-head">
              <div>
                <h3>${esc(w.name)}</h3>
                <div class="witness-role">${esc(w.role)}</div>
              </div>
              <span class="pill">${esc(w.assigned_count ?? 0)} records</span>
            </div>
            <div class="witness-rooms">
              <span class="tag">${esc(w.sme_id)}</span>
              ${(w.rooms || []).slice(0, 6).map((rm) => `<span class="tag">${esc(rm)}</span>`).join('')}
            </div>
            <div class="witness-cols">
              <div class="witness-box can">
                <strong>Can Testify</strong>
                <ul>${(w.can_testify || []).map((x) => `<li>${esc(x)}</li>`).join('')}</ul>
              </div>
              <div class="witness-box cannot">
                <strong>Cannot Testify</strong>
                <ul>${(w.cannot_testify || []).map((x) => `<li>${esc(x)}</li>`).join('')}</ul>
              </div>
            </div>
          </div>`).join('')
      : '<p class="muted">No witnesses configured.</p>';

    const rules = rRes.rules || [];
    $('rules-list').innerHTML = rules.length
      ? `<table>
          <thead><tr><th>Trigger Phrase</th><th>Target Room</th><th>Person / Case</th><th>Applied</th><th>Reason</th><th></th></tr></thead>
          <tbody>${rules.map((r) => `
            <tr>
              <td><code>${esc(r.trigger_phrase)}</code></td>
              <td>${esc(r.target_room || '—')}</td>
              <td>${esc(r.target_person_id || '—')} / ${esc(r.target_case_id || '—')}</td>
              <td>${esc(r.times_applied || 0)}×</td>
              <td class="muted">${esc(r.reason || '')}</td>
              <td><button class="btn btn-danger del-rule-btn" data-id="${esc(r.id)}">Remove</button></td>
            </tr>`).join('')}</tbody>
        </table>`
      : '<p class="muted">No learned rules yet. Correct a Triage item on the Front Door and enter a phrase to teach Libby.</p>';

    document.querySelectorAll('.del-rule-btn').forEach((btn) => {
      btn.addEventListener('click', async () => {
        try {
          await api(`/api/libbyhd/rules/${encodeURIComponent(btn.dataset.id)}`, { method: 'DELETE' });
          toast('Routing rule removed');
          loadWitnessesTab();
        } catch (err) { toast(err.message); }
      });
    });
  } catch (err) {
    toast(err.message);
  }
}

/* ---------- Settings: Approved Folders ---------- */
let cachedApprovedFolders = [];
async function loadApprovedFolders() {
  const box = $('approved-folders-list');
  if (!box) return;
  try {
    const res = await api('/api/libbyhd/approved-folders');
    cachedApprovedFolders = res.folders || [];
    box.innerHTML = cachedApprovedFolders.length
      ? cachedApprovedFolders.map((f, idx) => `
          <div class="folder-row">
            <code>${esc(f)}</code>
            <button class="btn btn-danger rm-folder-btn" data-idx="${idx}">Remove</button>
          </div>`).join('')
      : '<p class="muted">No approved folders configured.</p>';

    box.querySelectorAll('.rm-folder-btn').forEach((btn) => {
      btn.addEventListener('click', async () => {
        const next = cachedApprovedFolders.filter((_, i) => i !== Number(btn.dataset.idx));
        try {
          await api('/api/libbyhd/approved-folders', { method: 'PUT', body: JSON.stringify({ folders: next }) });
          toast('Approved folders updated');
          loadApprovedFolders();
        } catch (err) { toast(err.message); }
      });
    });
  } catch (err) {
    box.innerHTML = `<p class="muted">${esc(err.message)}</p>`;
  }
}

$('approved-folder-add-btn')?.addEventListener('click', async () => {
  const inp = $('approved-folder-input');
  const val = (inp?.value || '').trim();
  if (!val) return;
  try {
    await api('/api/libbyhd/approved-folders', {
      method: 'PUT',
      body: JSON.stringify({ folders: [...cachedApprovedFolders, val] }),
    });
    inp.value = '';
    toast('Approved folder added');
    loadApprovedFolders();
  } catch (err) { toast(err.message); }
});

/* ---------- Tab 6: Feedback Flags (/libbyhd#feedback) ---------- */
function buildFlagOpenUrl(item) {
  const raw = item.page_route || '/home';
  const [pathPart, hashPart] = raw.split('#');
  const sep = pathPart.includes('?') ? '&' : '?';
  return `${pathPart}${sep}libby_flag=${encodeURIComponent(item.id)}${hashPart ? `#${hashPart}` : ''}`;
}

async function loadFeedbackTab() {
  const box = $('feedback-list');
  if (!box) return;
  const status = $('fb-status-filter')?.value || 'open';
  try {
    const res = await api(`/api/libbyhd/feedback?status=${encodeURIComponent(status)}`);
    const items = res.items || [];
    if (!items.length) {
      box.innerHTML = '<p class="muted">No flags match this status. Press the floating 🚩 Flag button (or Ctrl+Shift+F) on any page to create one.</p>';
      return;
    }
    box.innerHTML = items.map((it) => {
      const kCls = (it.kind || '').toLowerCase();
      const openUrl = buildFlagOpenUrl(it);
      return `<div class="fb-card" data-fb-id="${esc(it.id)}">
        <div class="fb-head">
          <span class="ev-id">${esc(it.id)}</span>
          <span class="fb-kind ${esc(kCls)}">${esc(it.kind)}</span>
          <span class="tag">${esc(it.status)}</span>
          <a class="nav-pill" style="margin-left:auto;padding:4px 9px;font-size:.78em;" href="${esc(openUrl)}">Open on Page ↗</a>
        </div>
        ${it.screenshot_url ? `<a href="${esc(it.screenshot_url)}" target="_blank"><img class="fb-thumb" src="${esc(it.screenshot_url)}" alt="Screenshot for ${esc(it.id)}" loading="lazy"></a>` : ''}
        <div class="fb-note">${esc(it.note)}</div>
        <div class="fb-meta">
          route: ${esc(it.page_route)} · viewport: ${esc(it.viewport || '—')}<br>
          ${it.libby_id ? `data-libby-id: ${esc(it.libby_id)} · ` : ''}${it.selector ? `selector: ${esc(it.selector)}` : 'Whole page'}
          ${it.element_text ? `<br>element: ${esc(it.element_text)}` : ''}
        </div>
        <div class="fb-controls">
          <select class="fb-status-sel">
            ${['Open', 'In progress', 'Done', "Won't do"].map((s) => `<option value="${esc(s)}" ${it.status === s ? 'selected' : ''}>${esc(s)}</option>`).join('')}
          </select>
          <input type="text" class="fb-resolved-in" placeholder="resolved_by note (e.g. Claude / commit)" value="${esc(it.resolved_by || '')}">
          <button class="btn fb-save-btn">Save</button>
        </div>
      </div>`;
    }).join('');

    box.querySelectorAll('.fb-save-btn').forEach((btn) => {
      btn.addEventListener('click', async () => {
        const card = btn.closest('.fb-card');
        const id = card?.dataset.fbId;
        const nextStatus = card?.querySelector('.fb-status-sel')?.value;
        const resolvedBy = card?.querySelector('.fb-resolved-in')?.value || '';
        try {
          await api(`/api/libbyhd/feedback/${encodeURIComponent(id)}`, {
            method: 'PATCH',
            body: JSON.stringify({ status: nextStatus, resolved_by: resolvedBy }),
          });
          toast(`Updated ${id} → ${nextStatus}`);
          loadFeedbackTab();
        } catch (err) { toast(err.message); }
      });
    });
  } catch (err) {
    box.innerHTML = `<p class="muted">${esc(err.message)}</p>`;
  }
}

$('fb-status-filter')?.addEventListener('change', loadFeedbackTab);

/* ---------- Init ---------- */
const hash = (location.hash || '').replace('#', '');
if (['queues', 'care', 'ledger', 'packets', 'witnesses', 'feedback'].includes(hash)) showTab(hash);
const urlSearch = new URLSearchParams(location.search).get('search');
if (urlSearch) {
  $('kg-search').value = urlSearch;
  runUnifiedSearch(urlSearch);
}
loadGraph();
