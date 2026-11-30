// Libby Unified Workspace — Obsidian Vault + Google Drive + Persistent Agentic Chat & Hands-Free Voice

const $ = (id) => document.getElementById(id);

const state = {
  view: 'note', // note | graph | drive | triage | handoff | gallery | command
  vaultTree: [],
  vaultPath: null,
  noteRaw: '',
  editMode: false,
  driveRoot: 'local',
  drivePath: '',
  driveQuery: '',
  drivePreviewPath: null,
  handoffMode: 'matthew_advocacy',
  history: [],
  graphNodes: [],
  graphEdges: [],
  graphFocusId: null,
  graphHighlights: new Set(),
};

function esc(s) {
  return String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
}

function toast(msg) {
  const el = $('ws-toast');
  if (!el) return;
  el.textContent = msg;
  el.hidden = false;
  clearTimeout(toast._t);
  toast._t = setTimeout(() => { el.hidden = true; }, 3000);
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

function pushHistory() {
  state.history.push({
    view: state.view,
    vaultPath: state.vaultPath,
    drivePath: state.drivePath,
    drivePreviewPath: state.drivePreviewPath,
    handoffMode: state.handoffMode,
  });
  if (state.history.length > 40) state.history.shift();
}

function updateContextPill() {
  const el = $('chat-ctx-pill');
  if (!el) return;
  if (state.view === 'note' && state.vaultPath) el.textContent = `Obsidian: ${state.vaultPath}`;
  else if (state.view === 'drive' && state.drivePreviewPath) el.textContent = `Drive: ${state.drivePreviewPath}`;
  else if (state.view === 'drive') el.textContent = `Drive: /${state.drivePath}`;
  else if (state.view === 'graph') el.textContent = `Obsidian Graph${state.graphFocusId ? `: ${state.graphFocusId}` : ''}`;
  else el.textContent = `View: ${state.view}`;
}

function switchView(view, { skipHistory = false, commandTab = null, handoffMode = null } = {}) {
  if (!skipHistory && state.view !== view) pushHistory();
  state.view = view;
  document.querySelectorAll('.v-tab').forEach((b) => b.classList.toggle('active', b.dataset.view === view));
  document.querySelectorAll('.center-view').forEach((s) => { s.hidden = s.id !== `view-${view}`; });

  const acts = $('center-actions');
  if (acts) acts.innerHTML = '';

  if (view === 'note') {
    $('center-crumb').textContent = state.vaultPath || 'Obsidian Vault';
    renderNoteToolbar();
  } else if (view === 'graph') {
    $('center-crumb').textContent = 'Obsidian Knowledge Graph (Live [[Wikilinks]])';
    loadObsidianGraph(state.graphFocusId);
  } else if (view === 'drive') {
    $('center-crumb').textContent = `Google Drive / ${state.drivePath || ''}`;
    loadDriveMain(state.drivePath, state.driveQuery);
  } else if (view === 'triage') {
    $('center-crumb').textContent = 'Triage Queue · Proposed Actions';
    loadTriageView();
  } else if (view === 'handoff') {
    $('center-crumb').textContent = 'Nonverbal Handoff Mode';
    if (handoffMode) state.handoffMode = handoffMode;
    loadHandoff(state.handoffMode);
  } else if (view === 'gallery') {
    $('center-crumb').textContent = 'Photos & Cloud Gallery';
    const f = $('frame-gallery');
    if (f && f.src === 'about:blank') f.src = '/gallery';
  } else if (view === 'command') {
    $('center-crumb').textContent = 'LibbyHD Command Center';
    const f = $('frame-command');
    const target = commandTab ? `/libbyhd#${commandTab}` : '/libbyhd';
    if (f && (f.src === 'about:blank' || commandTab)) f.src = target;
  }
  updateContextPill();
}

/* ---------- Lightweight Markdown + [[Wikilinks]] Renderer ---------- */
function renderMarkdown(md) {
  const lines = String(md || '').replace(/\r\n/g, '\n').split('\n');
  let html = '';
  let inList = false;
  let inCode = false;
  let tableRows = [];

  const inline = (s) => {
    let out = esc(s);
    // [[wikilinks]]
    out = out.replace(/\[\[([^\]|#]+)(?:#[^\]|]+)?(?:\|([^\]]+))?\]\]/g, (_, target, label) => {
      const disp = label || target;
      return `<a class="wikilink" data-wikilink="${esc(target)}">${esc(disp)}</a>`;
    });
    out = out.replace(/`([^`]+)`/g, '<code>$1</code>');
    out = out.replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>');
    out = out.replace(/\*([^*]+)\*/g, '<em>$1</em>');
    out = out.replace(/\[([^\]]+)\]\((https?:\/\/[^)]+)\)/g, '<a href="$2" target="_blank" rel="noopener" style="color:var(--teal);text-decoration:underline;">$1</a>');
    return out;
  };

  const flushTable = () => {
    if (!tableRows.length) return;
    const head = tableRows[0];
    const body = tableRows.slice(2);
    html += `<table><thead><tr>${head.map((c) => `<th>${inline(c)}</th>`).join('')}</tr></thead><tbody>`;
    html += body.map((r) => `<tr>${r.map((c) => `<td>${inline(c)}</td>`).join('')}</tr>`).join('');
    html += '</tbody></table>';
    tableRows = [];
  };

  const closeList = () => { if (inList) { html += '</ul>'; inList = false; } };

  for (const rawLine of lines) {
    const line = rawLine;
    if (line.trim().startsWith('```')) {
      flushTable(); closeList();
      if (!inCode) { html += '<pre><code>'; inCode = true; }
      else { html += '</code></pre>'; inCode = false; }
      continue;
    }
    if (inCode) { html += `${esc(line)}\n`; continue; }

    if (line.trim().startsWith('|') && line.trim().endsWith('|')) {
      closeList();
      const cells = line.trim().slice(1, -1).split('|').map((c) => c.trim());
      tableRows.push(cells);
      continue;
    } else {
      flushTable();
    }

    const hMatch = line.match(/^(#{1,4})\s+(.+)$/);
    if (hMatch) {
      closeList();
      const lvl = hMatch[1].length;
      html += `<h${lvl}>${inline(hMatch[2])}</h${lvl}>`;
      continue;
    }
    const liMatch = line.match(/^\s*[-*]\s+(.+)$/);
    if (liMatch) {
      if (!inList) { html += '<ul>'; inList = true; }
      html += `<li>${inline(liMatch[1])}</li>`;
      continue;
    }
    closeList();
    if (line.trim().startsWith('>')) {
      html += `<blockquote>${inline(line.replace(/^\s*>\s?/, ''))}</blockquote>`;
    } else if (line.trim() === '---') {
      html += '<hr style="border:none;border-top:1px solid var(--line);margin:16px 0;">';
    } else if (line.trim()) {
      html += `<p>${inline(line)}</p>`;
    }
  }
  flushTable();
  closeList();
  if (inCode) html += '</code></pre>';
  return html;
}

/* ---------- 1. Obsidian Vault Tree & Note Viewer/Editor ---------- */
async function loadVaultTree() {
  try {
    const res = await api('/api/workspace/vault/tree');
    if (!res.available) {
      $('vault-meta').textContent = 'Vault not detected';
      return;
    }
    state.vaultTree = res.tree || [];
    $('vault-meta').textContent = `${res.vault_name} · ${res.total_notes} notes`;
    renderVaultTree(state.vaultTree, '');
    if (!state.vaultPath) {
      // Open NOW.md or DASHBOARD.md by default
      openNote('00_HOME/NOW.md', { silentFallback: true });
    }
  } catch (err) {
    $('vault-meta').textContent = err.message;
  }
}

function renderVaultTree(nodes, filter) {
  const f = (filter || '').trim().toLowerCase();
  const build = (list) => list.map((n) => {
    if (n.type === 'dir') {
      const inner = build(n.children || []);
      if (f && !inner) return '';
      const openByDefault = f || ['00_HOME', '01_PEOPLE', '02_CASES'].includes(n.name);
      return `<div class="tree-dir">
        <div class="tree-dir-head" data-dir="${esc(n.path)}">
          <span class="tree-dot" style="background:${esc(n.color || '#8a857c')}"></span>
          <span>${esc(n.name)}</span>
        </div>
        <div class="tree-children ${openByDefault ? '' : 'collapsed'}">${inner}</div>
      </div>`;
    }
    if (f && !n.name.toLowerCase().includes(f) && !n.path.toLowerCase().includes(f)) return '';
    const active = state.vaultPath === n.path ? 'active' : '';
    return `<div class="tree-file ${active}" data-note="${esc(n.path)}" title="${esc(n.path)}">📄 ${esc(n.name)}</div>`;
  }).join('');

  $('vault-tree').innerHTML = build(nodes) || '<div class="muted" style="padding:10px;">No matching notes.</div>';
  $('vault-tree').querySelectorAll('.tree-dir-head').forEach((el) => {
    el.addEventListener('click', () => el.nextElementSibling?.classList.toggle('collapsed'));
  });
  $('vault-tree').querySelectorAll('.tree-file').forEach((el) => {
    el.addEventListener('click', () => openNote(el.dataset.note));
  });
}

function renderNoteToolbar() {
  const acts = $('center-actions');
  if (!acts || state.view !== 'note' || !state.vaultPath) return;
  acts.innerHTML = `
    <button id="btn-toggle-edit" class="mini-btn">${state.editMode ? '👁 Read' : '✎ Edit'}</button>
    ${state.editMode ? '<button id="btn-save-note" class="mini-btn primary">Save</button>' : ''}
    <button id="btn-note-graph" class="mini-btn">✦ Graph</button>
  `;
  $('btn-toggle-edit')?.addEventListener('click', () => {
    state.editMode = !state.editMode;
    $('note-rendered').hidden = state.editMode;
    $('note-editor-wrap').hidden = !state.editMode;
    if (state.editMode) $('note-editor').value = state.noteRaw;
    renderNoteToolbar();
  });
  $('btn-save-note')?.addEventListener('click', saveCurrentNote);
  $('btn-note-graph')?.addEventListener('click', () => {
    state.graphFocusId = state.vaultPath;
    switchView('graph');
  });
}

async function openNote(path, { silentFallback = false, skipHistory = false } = {}) {
  try {
    const note = await api(`/api/workspace/vault/note?path=${encodeURIComponent(path)}`);
    if (!skipHistory && (state.view !== 'note' || state.vaultPath !== note.path)) pushHistory();
    state.vaultPath = note.path;
    state.noteRaw = note.raw;
    state.editMode = false;

    switchView('note', { skipHistory: true });
    $('center-crumb').textContent = note.path;
    renderNoteToolbar();

    // Frontmatter chips
    const fmEntries = Object.entries(note.frontmatter || {});
    const fmEl = $('note-frontmatter');
    if (fmEntries.length) {
      fmEl.innerHTML = fmEntries.map(([k, v]) => `<span class="fm-chip"><strong>${esc(k)}:</strong> ${esc(v)}</span>`).join('');
      fmEl.hidden = false;
    } else {
      fmEl.hidden = true;
    }

    $('note-rendered').innerHTML = renderMarkdown(note.body);
    $('note-rendered').hidden = false;
    $('note-editor-wrap').hidden = true;
    $('note-editor').value = note.raw;

    $('note-rendered').querySelectorAll('.wikilink').forEach((a) => {
      a.addEventListener('click', () => openNote(a.dataset.wikilink));
    });

    // Backlinks
    const bl = note.backlinks || [];
    const blBox = $('note-backlinks');
    if (bl.length) {
      $('note-backlinks-list').innerHTML = bl.map((b) => `
        <div class="bl-item" data-note="${esc(b.path)}">
          <strong>${esc(b.title)} <span class="muted">(${esc(b.path)})</span></strong>
          <span>${esc(b.snippet)}</span>
        </div>`).join('');
      blBox.hidden = false;
      blBox.querySelectorAll('.bl-item').forEach((el) => el.addEventListener('click', () => openNote(el.dataset.note)));
    } else {
      blBox.hidden = true;
    }

    renderVaultTree(state.vaultTree, $('vault-filter')?.value || '');
    updateContextPill();
  } catch (err) {
    if (silentFallback) {
      // Try first note in tree
      const firstFile = document.querySelector('#vault-tree .tree-file');
      if (firstFile) openNote(firstFile.dataset.note);
    } else {
      toast(err.message);
    }
  }
}

async function saveCurrentNote() {
  if (!state.vaultPath) return;
  try {
    const content = $('note-editor').value;
    await api('/api/workspace/vault/note', {
      method: 'PUT',
      body: JSON.stringify({ path: state.vaultPath, content }),
    });
    toast(`Saved ${state.vaultPath}`);
    await openNote(state.vaultPath, { skipHistory: true });
  } catch (err) {
    toast(err.message);
  }
}

$('note-editor')?.addEventListener('keydown', (e) => {
  if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 's') {
    e.preventDefault();
    saveCurrentNote();
  }
});

$('vault-filter')?.addEventListener('input', (e) => renderVaultTree(state.vaultTree, e.target.value));

$('new-note-btn')?.addEventListener('click', async () => {
  const name = prompt('New Obsidian note path (e.g. 02_CASES/New Note or 00_HOME/Scratch):');
  if (!name || !name.trim()) return;
  try {
    const title = name.trim().split('/').pop().replace(/\.md$/i, '');
    const res = await api('/api/workspace/vault/note', {
      method: 'PUT',
      body: JSON.stringify({ path: name.trim(), content: `# ${title}\n\n`, create_only: true }),
    });
    await loadVaultTree();
    await openNote(res.path);
    toast(`Created ${res.path}`);
  } catch (err) {
    toast(err.message);
  }
});

/* ---------- 2. Real Obsidian [[Wikilink]] Graph ---------- */
async function loadObsidianGraph(focus = null) {
  try {
    const qs = focus ? `?focus=${encodeURIComponent(focus)}` : '';
    const g = await api(`/api/workspace/vault/graph${qs}`);
    state.graphNodes = g.nodes || [];
    state.graphEdges = g.edges || [];
    state.graphFocusId = g.focus_id || null;
    state.graphHighlights = new Set(g.highlight_ids || []);
    if ($('graph-stats')) {
      $('graph-stats').textContent = `${state.graphNodes.length} notes · ${state.graphEdges.length} links`;
    }
    drawObsidianGraph();
    updateContextPill();
  } catch (err) {
    toast(err.message);
  }
}

function drawObsidianGraph() {
  const canvas = $('obsidian-graph-canvas');
  if (!canvas) return;
  const rect = canvas.parentElement.getBoundingClientRect();
  const W = Math.max(360, rect.width);
  const H = Math.max(360, rect.height);
  const dpr = Math.min(2, window.devicePixelRatio || 1);
  canvas.width = W * dpr;
  canvas.height = H * dpr;
  const ctx = canvas.getContext('2d');
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);

  const cx = W / 2, cy = H / 2;
  const nodes = state.graphNodes.map((n, i) => ({ ...n, idx: i }));
  const byId = new Map(nodes.map((n) => [n.id, n]));

  // Position nodes in clean concentric / cluster layout (focused node at center!)
  const folders = [...new Set(nodes.map((n) => n.folder))];
  const folderAngles = new Map(folders.map((f, i) => [f, (i / Math.max(1, folders.length)) * Math.PI * 2]));

  nodes.forEach((n, i) => {
    if (state.graphFocusId && n.id === state.graphFocusId) {
      n.x = cx; n.y = cy;
    } else if (state.graphFocusId && state.graphHighlights.has(n.id)) {
      const hList = [...state.graphHighlights].filter((id) => id !== state.graphFocusId);
      const hi = hList.indexOf(n.id);
      const ang = (hi / Math.max(1, hList.length)) * Math.PI * 2;
      const rad = Math.min(W, H) * 0.23;
      n.x = cx + Math.cos(ang) * rad;
      n.y = cy + Math.sin(ang) * rad;
    } else {
      const baseAng = folderAngles.get(n.folder) || 0;
      const jitter = ((i * 37) % 100) / 100;
      const ang = baseAng + (jitter - 0.5) * 0.55;
      const ring = state.graphFocusId ? Math.min(W, H) * (0.36 + (i % 5) * 0.03) : Math.min(W, H) * (0.14 + (i % 7) * 0.052);
      n.x = cx + Math.cos(ang) * ring;
      n.y = cy + Math.sin(ang) * ring;
    }
    n.r = Math.min(18, 5 + Math.sqrt(n.degree || 0) * 2.8);
  });

  // Draw edges
  const hasFocus = !!state.graphFocusId;
  for (const e of state.graphEdges) {
    const a = byId.get(e.from), b = byId.get(e.to);
    if (!a || !b) continue;
    const isHi = !hasFocus || (state.graphHighlights.has(a.id) && state.graphHighlights.has(b.id));
    ctx.beginPath();
    ctx.moveTo(a.x, a.y);
    ctx.lineTo(b.x, b.y);
    ctx.strokeStyle = isHi ? 'rgba(232,178,92,0.34)' : 'rgba(130,140,160,0.06)';
    ctx.lineWidth = isHi ? 1.3 : 0.7;
    ctx.stroke();
  }

  // Draw nodes
  for (const n of nodes) {
    const isHi = !hasFocus || state.graphHighlights.has(n.id);
    const isCenter = state.graphFocusId && n.id === state.graphFocusId;
    ctx.beginPath();
    ctx.arc(n.x, n.y, isCenter ? n.r + 5 : n.r, 0, Math.PI * 2);
    ctx.fillStyle = n.color || '#b9b3a9';
    ctx.globalAlpha = isHi ? 0.95 : 0.18;
    ctx.fill();
    if (isCenter) {
      ctx.lineWidth = 2.5;
      ctx.strokeStyle = '#fff';
      ctx.stroke();
    }
    if (isHi && (n.degree >= 2 || isCenter || nodes.length < 40 || state.graphHighlights.size <= 18)) {
      ctx.font = isCenter ? '600 12px Inter, sans-serif' : '500 10.5px Inter, sans-serif';
      ctx.fillStyle = '#eee9e1';
      ctx.textAlign = 'center';
      ctx.fillText(n.label.slice(0, 26), n.x, n.y + (isCenter ? n.r + 17 : n.r + 13));
    }
    ctx.globalAlpha = 1;
  }

  const tip = $('graph-tooltip');
  canvas.onmousemove = (ev) => {
    const r = canvas.getBoundingClientRect();
    const mx = ev.clientX - r.left, my = ev.clientY - r.top;
    const hit = nodes.find((n) => Math.hypot(n.x - mx, n.y - my) <= n.r + 5);
    canvas.style.cursor = hit ? 'pointer' : 'default';
    if (hit && tip) {
      tip.innerHTML = `<strong>${esc(hit.label)}</strong><div class="muted">${esc(hit.id)} · ${hit.degree} link(s)</div>`;
      tip.style.left = `${Math.min(W - 220, mx + 12)}px`;
      tip.style.top = `${Math.max(8, my - 10)}px`;
      tip.hidden = false;
    } else if (tip) {
      tip.hidden = true;
    }
  };
  canvas.onclick = (ev) => {
    const r = canvas.getBoundingClientRect();
    const mx = ev.clientX - r.left, my = ev.clientY - r.top;
    const hit = nodes.find((n) => Math.hypot(n.x - mx, n.y - my) <= n.r + 6);
    if (hit) openNote(hit.id);
  };
}

$('graph-focus-btn')?.addEventListener('click', () => loadObsidianGraph($('graph-focus-input').value.trim()));
$('graph-focus-input')?.addEventListener('keydown', (e) => { if (e.key === 'Enter') loadObsidianGraph($('graph-focus-input').value.trim()); });
$('graph-reset-btn')?.addEventListener('click', () => { $('graph-focus-input').value = ''; state.graphFocusId = null; loadObsidianGraph(null); });

/* ---------- 3. Google Drive Browser & In-Pane File Preview ---------- */
function iconForKind(kind) {
  return { dir: '📁', markdown: '📝', pdf: '📕', docx: '📘', image: '🖼', audio: '🎧', video: '🎬', text: '📄' }[kind] || '📎';
}

function fmtSize(bytes) {
  if (!bytes) return '';
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

async function loadDriveSidebar(path = '', query = '') {
  try {
    const qs = new URLSearchParams({ root: state.driveRoot, path, q: query });
    const res = await api(`/api/workspace/drive/list?${qs}`);
    if (state.driveRoot === 'cloud' && !res.connected) {
      $('drive-sidebar-meta').textContent = 'Google Drive OAuth not connected yet';
      $('drive-sidebar-list').innerHTML = `<div class="muted" style="padding:10px;line-height:1.5;">${esc(res.message)}<br><br><button class="mini-btn primary" id="open-gal-oauth">Open Photos &amp; Cloud →</button></div>`;
      $('open-gal-oauth')?.addEventListener('click', () => switchView('gallery'));
      return;
    }
    const items = res.items || [];
    $('drive-sidebar-meta').textContent = query ? `Search “${query}” (${items.length})` : `/${path || 'MyDrive_docs'} (${items.length})`;
    $('drive-sidebar-list').innerHTML = items.map((it) => `
      <div class="tree-file" data-dpath="${esc(it.path || it.id)}" data-dtype="${esc(it.type || 'file')}" title="${esc(it.path || it.name)}">
        ${iconForKind(it.kind || 'other')} ${esc(it.name)}
      </div>`).join('') || '<div class="muted" style="padding:10px;">Empty folder.</div>';

    $('drive-sidebar-list').querySelectorAll('.tree-file').forEach((el) => {
      el.addEventListener('click', () => {
        if (state.driveRoot === 'cloud') {
          toast('Cloud file — open Photos & Cloud to import');
          return;
        }
        state.driveQuery = '';
        if (el.dataset.dtype === 'dir') {
          state.drivePath = el.dataset.dpath;
          loadDriveSidebar(state.drivePath);
          switchView('drive');
        } else {
          state.drivePreviewPath = el.dataset.dpath;
          switchView('drive');
          previewDriveFile(el.dataset.dpath);
        }
      });
    });
  } catch (err) {
    $('drive-sidebar-meta').textContent = err.message;
  }
}

async function loadDriveMain(path = '', query = '') {
  try {
    const qs = new URLSearchParams({ root: state.driveRoot, path, q: query });
    const res = await api(`/api/workspace/drive/list?${qs}`);
    $('drive-current-path').textContent = query ? `Search: “${query}”` : `/${path || 'MyDrive_docs'}`;
    const items = res.items || [];
    $('drive-main-list').innerHTML = items.map((it) => `
      <div class="drive-row ${state.drivePreviewPath === it.path ? 'active' : ''}" data-dpath="${esc(it.path || it.id)}" data-dtype="${esc(it.type || 'file')}">
        <span>${iconForKind(it.kind || 'other')}</span>
        <span class="d-name">${esc(it.name)}</span>
        <span class="d-meta">${it.type === 'dir' ? 'folder' : fmtSize(it.size)}</span>
      </div>`).join('') || '<div class="muted" style="padding:12px;">No files found.</div>';

    $('drive-main-list').querySelectorAll('.drive-row').forEach((el) => {
      el.addEventListener('click', () => {
        if (el.dataset.dtype === 'dir') {
          state.drivePath = el.dataset.dpath;
          state.driveQuery = '';
          loadDriveMain(state.drivePath);
          loadDriveSidebar(state.drivePath);
        } else {
          previewDriveFile(el.dataset.dpath);
        }
      });
    });
  } catch (err) {
    toast(err.message);
  }
}

async function previewDriveFile(path) {
  try {
    state.drivePreviewPath = path;
    const pv = await api(`/api/workspace/drive/preview?path=${encodeURIComponent(path)}`);
    const box = $('drive-preview');
    const shaChip = pv.sha256 ? ` · sha256:${pv.sha256.slice(0, 12)}` : '';
    const obsBtn = pv.vault_path ? `<button class="mini-btn primary" id="pv-open-obs">Open in Obsidian →</button>` : '';
    let bodyHtml = '';
    if (pv.kind === 'pdf') {
      bodyHtml = `<iframe class="pv-pdf" src="${esc(pv.raw_url)}" title="${esc(pv.name)}"></iframe>`;
    } else if (pv.kind === 'image') {
      bodyHtml = `<img class="pv-img" src="${esc(pv.raw_url)}" alt="${esc(pv.name)}">`;
    } else if (pv.kind === 'audio') {
      bodyHtml = `<audio class="pv-audio" controls src="${esc(pv.raw_url)}"></audio><div class="muted">Original preserved audio file (read-only).</div>`;
    } else if (pv.kind === 'markdown') {
      bodyHtml = `<div class="md-doc" style="padding:0;margin:0;">${renderMarkdown(pv.text || '')}</div>`;
    } else if (pv.text != null) {
      bodyHtml = `<div class="pv-text">${esc(pv.text)}</div>`;
    } else {
      bodyHtml = `<div class="muted">Binary file (${esc(pv.mime)}). <a href="${esc(pv.raw_url)}" target="_blank" style="color:var(--gold);text-decoration:underline;">Download / Open raw</a></div>`;
    }

    box.innerHTML = `
      <div class="pv-head">
        <div>
          <h3>${esc(pv.name)}</h3>
          <div class="pv-meta">${esc(pv.path)} · ${fmtSize(pv.size)}${shaChip}</div>
        </div>
        <div style="display:flex;gap:6px;">
          ${obsBtn}
          <a class="mini-btn" href="${esc(pv.raw_url)}" target="_blank">Open Raw ↗</a>
        </div>
      </div>
      ${bodyHtml}
    `;
    $('pv-open-obs')?.addEventListener('click', () => openNote(pv.vault_path));
    updateContextPill();
  } catch (err) {
    toast(err.message);
  }
}

$('drive-up-btn')?.addEventListener('click', () => {
  if (state.driveQuery) { state.driveQuery = ''; loadDriveMain(state.drivePath); return; }
  if (!state.drivePath) return;
  const parts = state.drivePath.split('/');
  parts.pop();
  state.drivePath = parts.join('/');
  loadDriveMain(state.drivePath);
  loadDriveSidebar(state.drivePath);
});

$('drive-search-btn')?.addEventListener('click', () => {
  state.driveQuery = $('drive-search').value.trim();
  loadDriveSidebar('', state.driveQuery);
  switchView('drive');
});
$('drive-search')?.addEventListener('keydown', (e) => {
  if (e.key === 'Enter') $('drive-search-btn').click();
});

document.querySelectorAll('.src-chip').forEach((b) => {
  b.addEventListener('click', () => {
    document.querySelectorAll('.src-chip').forEach((x) => x.classList.toggle('active', x === b));
    state.driveRoot = b.dataset.droot;
    loadDriveSidebar(state.drivePath, state.driveQuery);
  });
});

/* ---------- 4. Triage Queue & Nonverbal Handoff ---------- */
async function refreshTriageBadge() {
  try {
    const res = await api('/api/libbyhd/triage?status=pending');
    const n = (res.items || []).length;
    const b = $('tb-triage-badge');
    if (b) { b.textContent = String(n); b.hidden = n === 0; }
    return res.items || [];
  } catch { return []; }
}

async function loadTriageView() {
  const items = await refreshTriageBadge();
  const box = $('triage-cards');
  if (!items.length) {
    box.innerHTML = '<div class="muted">No pending items in Triage. Tell Libby in Chat (or drop a screenshot there) to capture something.</div>';
    return;
  }
  box.innerHTML = items.map((it) => `
    <div class="trg-card">
      <div class="trg-top">
        <strong>${esc(it.triage_id)}</strong>
        <span class="trg-pill" style="border-color:${esc(it.room_accent)};color:${esc(it.room_accent)}">${esc(it.room_name)}</span>
        <span class="trg-pill">${esc(it.person_name)}</span>
        <span class="trg-pill">${esc(it.inferred_case_id)}</span>
        <span class="trg-pill">${esc(it.confidence)}</span>
      </div>
      <div>${esc(it.raw_text || it.attachment_name || '')}</div>
      ${(it.uncertainty_notes || []).length ? `<div class="trg-unc">${it.uncertainty_notes.map(esc).join(' · ')}</div>` : ''}
      <div class="trg-actions">
        <button class="mini-btn primary trg-conf" data-id="${esc(it.triage_id)}">✓ Confirm into Ledger</button>
        <button class="mini-btn trg-dis" data-id="${esc(it.triage_id)}">Keep Raw Only</button>
      </div>
    </div>`).join('');

  box.querySelectorAll('.trg-conf').forEach((btn) => {
    btn.addEventListener('click', async () => {
      try {
        const res = await api(`/api/libbyhd/triage/${encodeURIComponent(btn.dataset.id)}/confirm`, { method: 'POST', body: '{}' });
        toast(`Confirmed ${res.event.event_id}`);
        loadTriageView();
      } catch (err) { toast(err.message); }
    });
  });
  box.querySelectorAll('.trg-dis').forEach((btn) => {
    btn.addEventListener('click', async () => {
      try {
        await api(`/api/libbyhd/triage/${encodeURIComponent(btn.dataset.id)}/dismiss`, { method: 'POST', body: '{}' });
        toast('Kept raw only');
        loadTriageView();
      } catch (err) { toast(err.message); }
    });
  });
}

async function loadHandoff(mode) {
  state.handoffMode = mode;
  document.querySelectorAll('.hf-tab').forEach((b) => b.classList.toggle('active', b.dataset.hmode === mode));
  try {
    const d = await api(`/api/libbyhd/handoff?mode=${encodeURIComponent(mode)}`);
    $('handoff-card').innerHTML = `
      <div style="font-size:.78em;font-weight:700;letter-spacing:.1em;color:${esc(d.accent)}">${esc(d.badge)}</div>
      <h1>${esc(d.title)}</h1>
      <div class="hf-alert">${esc(d.alert)}</div>
      <ul style="margin:0;padding-left:20px;line-height:1.65;">${(d.bullets || []).map((b) => `<li>${esc(b)}</li>`).join('')}</ul>
      ${(d.recent_observations || []).length ? `
        <div style="border-top:1px solid var(--line);padding-top:12px;">
          <strong style="font-size:.82em;color:var(--gold);text-transform:uppercase;letter-spacing:.08em;">Recent Logged Observations</strong>
          <ul style="margin:8px 0 0;padding-left:20px;">${d.recent_observations.map((o) => `<li><strong>${esc(o.when)}</strong> — ${esc(o.summary)}${o.quote ? ` <em>“${esc(o.quote)}”</em>` : ''} <span class="muted">[${esc(o.status)}]</span></li>`).join('')}</ul>
        </div>` : ''}
    `;
  } catch (err) {
    toast(err.message);
  }
}

document.querySelectorAll('.hf-tab').forEach((b) => b.addEventListener('click', () => loadHandoff(b.dataset.hmode)));
$('print-handoff-btn')?.addEventListener('click', () => window.print());

/* ---------- 5. Persistent Agentic Chat Controller (Executes UI Actions!) ---------- */
function appendChatMessage(role, html, actions = []) {
  const wrap = $('chat-messages');
  const div = document.createElement('div');
  div.className = `msg msg-${role}`;
  div.innerHTML = `<div class="msg-body">${html}</div>`;
  if (actions.length) {
    const bar = document.createElement('div');
    bar.className = 'msg-actions';
    actions.forEach((a) => {
      const btn = document.createElement('button');
      btn.className = 'act-chip';
      btn.textContent = a.label || a.type;
      btn.addEventListener('click', () => executeAction(a));
      bar.appendChild(btn);
    });
    div.appendChild(bar);
  }
  wrap.appendChild(div);
  wrap.scrollTop = wrap.scrollHeight;
}

async function executeAction(action) {
  if (!action || !action.type) return;
  switch (action.type) {
    case 'open_note':
      await openNote(action.path);
      break;
    case 'open_graph':
      state.graphFocusId = action.focus || null;
      if ($('graph-focus-input')) $('graph-focus-input').value = action.focus || '';
      switchView('graph');
      break;
    case 'open_drive':
      state.drivePath = action.path || '';
      state.driveQuery = action.query || '';
      if ($('drive-search')) $('drive-search').value = state.driveQuery;
      document.querySelector('.exp-tab[data-exp="drive"]')?.click();
      switchView('drive');
      break;
    case 'preview_drive_file':
      switchView('drive');
      await previewDriveFile(action.path);
      break;
    case 'open_view':
      switchView(action.view, { commandTab: action.tab || null, handoffMode: action.mode || null });
      break;
    case 'refresh_triage':
      await refreshTriageBadge();
      if (state.view === 'triage') loadTriageView();
      break;
    case 'go_back':
      goBack();
      break;
    default:
      break;
  }
}

async function sendChat(message, { speak = false } = {}) {
  const text = (message || '').trim();
  if (!text) return;
  appendChatMessage('user', esc(text));
  try {
    const res = await api('/api/workspace/chat', {
      method: 'POST',
      body: JSON.stringify({
        message: text,
        active_context: {
          view: state.view,
          vault_path: state.vaultPath,
          drive_path: state.drivePreviewPath || state.drivePath,
        },
      }),
    });
    appendChatMessage('bot', renderMarkdown(res.reply || ''), res.actions || []);
    // Auto-execute returned navigation/control actions!
    for (const act of (res.actions || [])) {
      if (act.auto === false) continue;
      await executeAction(act);
    }
    await refreshTriageBadge();
    if (speak && res.spoken_reply) {
      await speakBack(res.spoken_reply);
    }
  } catch (err) {
    appendChatMessage('bot', `<span style="color:var(--rose)">${esc(err.message)}</span>`);
    if (speak) await speakBack('Sorry, something went wrong.');
  }
}

$('chat-form')?.addEventListener('submit', async (e) => {
  e.preventDefault();
  const inp = $('chat-input');
  const txt = inp.value.trim();
  if (!txt) return;
  inp.value = '';
  await sendChat(txt, { speak: handsFree.active });
});
$('chat-input')?.addEventListener('keydown', (e) => {
  if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); $('chat-form').requestSubmit(); }
});
$('chat-clear-btn')?.addEventListener('click', () => { $('chat-messages').innerHTML = ''; });
document.querySelectorAll('.qp').forEach((b) => b.addEventListener('click', () => sendChat(b.dataset.q)));

// File drop / attach onto Chat routes straight into Triage!
async function uploadFileToTriage(file) {
  if (!file) return;
  const note = $('chat-input').value.trim();
  appendChatMessage('user', `📎 Dropped <strong>${esc(file.name)}</strong>${note ? ` — ${esc(note)}` : ''}`);
  const fd = new FormData();
  fd.append('text', note);
  fd.append('channel', 'workspace_drop');
  fd.append('file', file);
  try {
    const r = await fetch('/api/libbyhd/intake', { method: 'POST', credentials: 'same-origin', body: fd });
    const data = await r.json();
    if (!r.ok) throw new Error(data.detail || 'Upload failed');
    $('chat-input').value = '';
    const it = data.item;
    appendChatMessage(
      'bot',
      `Preserved <code>${esc(file.name)}</code> (SHA-256 hashed) → routed to <strong>${esc(it.room_name)}</strong> (${esc(it.triage_id)}). Say <strong>confirm</strong> to promote to your Ledger.`,
      [{ type: 'open_view', view: 'triage', label: `📥 Open Triage (${it.triage_id})` }],
    );
    await refreshTriageBadge();
  } catch (err) {
    toast(err.message);
  }
}
$('chat-file-input')?.addEventListener('change', (e) => {
  if (e.target.files?.[0]) uploadFileToTriage(e.target.files[0]);
  e.target.value = '';
});
const chatFormEl = $('chat-form');
chatFormEl?.addEventListener('dragover', (e) => { e.preventDefault(); chatFormEl.classList.add('drag-over'); $('chat-drop-hint').hidden = false; });
chatFormEl?.addEventListener('dragleave', () => { chatFormEl.classList.remove('drag-over'); $('chat-drop-hint').hidden = true; });
chatFormEl?.addEventListener('drop', (e) => {
  e.preventDefault();
  chatFormEl.classList.remove('drag-over');
  $('chat-drop-hint').hidden = true;
  if (e.dataTransfer?.files?.[0]) uploadFileToTriage(e.dataTransfer.files[0]);
});

/* ---------- 6. Continuous Hands-Free Voice Mode ---------- */
const handsFree = { active: false, rec: null, speaking: false, timer: null };

function speakBack(text) {
  if (!('speechSynthesis' in window) || !text) return Promise.resolve();
  return new Promise((resolve) => {
    handsFree.speaking = true;
    try { handsFree.rec?.stop(); } catch {}
    window.speechSynthesis.cancel();
    const u = new SpeechSynthesisUtterance(text);
    u.lang = 'en-CA';
    u.rate = 1.03;
    const done = () => {
      handsFree.speaking = false;
      resolve();
      if (handsFree.active) scheduleHf(260);
    };
    u.onend = done;
    u.onerror = done;
    window.speechSynthesis.speak(u);
  });
}

function scheduleHf(ms = 320) {
  clearTimeout(handsFree.timer);
  handsFree.timer = setTimeout(() => {
    if (handsFree.active && !handsFree.speaking) startHfRec();
  }, ms);
}

function startHfRec() {
  const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
  if (!SR) { toast('Hands-free requires Chrome or Edge'); stopHandsFree(); return; }
  const rec = new SR();
  rec.lang = 'en-CA';
  rec.continuous = false;
  rec.interimResults = true;
  handsFree.rec = rec;
  rec.onresult = (ev) => {
    let interim = '', finalTxt = '';
    for (let i = ev.resultIndex; i < ev.results.length; i++) {
      const t = ev.results[i][0]?.transcript || '';
      if (ev.results[i].isFinal) finalTxt += t; else interim += t;
    }
    if (interim) $('hf-live-text').textContent = `Hearing: ${interim}…`;
    if (finalTxt.trim()) {
      const low = finalTxt.trim().toLowerCase().replace(/[.!?]+$/, '');
      if (['stop listening', 'hands free off', 'turn off hands free'].includes(low)) {
        stopHandsFree('Hands-free off.');
        return;
      }
      $('hf-live-text').textContent = `Running: “${finalTxt.trim()}”`;
      sendChat(finalTxt.trim(), { speak: true });
    }
  };
  rec.onerror = (ev) => {
    if (ev.error === 'not-allowed') { toast('Mic permission blocked'); stopHandsFree(); }
    else if (handsFree.active && !handsFree.speaking) scheduleHf(600);
  };
  rec.onend = () => { if (handsFree.active && !handsFree.speaking) scheduleHf(320); };
  try { rec.start(); } catch { scheduleHf(500); }
}

function startHandsFree() {
  handsFree.active = true;
  const b = $('hf-btn');
  b.classList.add('active'); b.setAttribute('aria-pressed', 'true'); b.textContent = '🎙 Hands-Free: ON';
  $('hf-live-bar').hidden = false;
  $('hf-live-text').textContent = 'Listening hands-free — speak any note, Drive search, or command…';
  speakBack('Hands-free workspace ready. Tell me where to go.');
}

function stopHandsFree(say) {
  handsFree.active = false;
  clearTimeout(handsFree.timer);
  try { handsFree.rec?.stop(); } catch {}
  handsFree.rec = null;
  const b = $('hf-btn');
  b.classList.remove('active'); b.setAttribute('aria-pressed', 'false'); b.textContent = '🎙 Hands-Free: Off';
  $('hf-live-bar').hidden = true;
  if (say && 'speechSynthesis' in window) {
    window.speechSynthesis.cancel();
    window.speechSynthesis.speak(new SpeechSynthesisUtterance(say));
  }
}

$('hf-btn')?.addEventListener('click', () => handsFree.active ? stopHandsFree('Hands-free off.') : startHandsFree());

$('chat-mic-btn')?.addEventListener('click', () => {
  const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
  if (!SR) { toast('Voice dictation requires Chrome/Edge'); return; }
  const rec = new SR();
  rec.lang = 'en-CA';
  rec.onresult = (ev) => {
    const t = ev.results?.[0]?.[0]?.transcript || '';
    if (t) { $('chat-input').value = t; $('chat-form').requestSubmit(); }
  };
  rec.start();
});

/* ---------- Navigation & Shell Wiring ---------- */
function goBack() {
  const prev = state.history.pop();
  if (!prev) { toast('At start of navigation history'); return; }
  if (prev.view === 'note' && prev.vaultPath) openNote(prev.vaultPath, { skipHistory: true });
  else {
    state.drivePath = prev.drivePath || '';
    state.drivePreviewPath = prev.drivePreviewPath || null;
    switchView(prev.view, { skipHistory: true, handoffMode: prev.handoffMode });
    if (prev.view === 'drive' && prev.drivePreviewPath) previewDriveFile(prev.drivePreviewPath);
  }
}

$('nav-back-btn')?.addEventListener('click', goBack);
$('toggle-left-btn')?.addEventListener('click', () => $('workspace-grid')?.classList.toggle('hide-left'));

document.querySelectorAll('.v-tab').forEach((b) => {
  b.addEventListener('click', () => switchView(b.dataset.view));
});

document.querySelectorAll('.exp-tab').forEach((b) => {
  b.addEventListener('click', () => {
    document.querySelectorAll('.exp-tab').forEach((x) => x.classList.toggle('active', x === b));
    const isObs = b.dataset.exp === 'obsidian';
    $('exp-obsidian').hidden = !isObs;
    $('exp-drive').hidden = isObs;
    if (!isObs) loadDriveSidebar(state.drivePath, state.driveQuery);
  });
});

window.addEventListener('resize', () => { if (state.view === 'graph') drawObsidianGraph(); });

/* ---------- Boot ---------- */
loadVaultTree();
refreshTriageBadge();
