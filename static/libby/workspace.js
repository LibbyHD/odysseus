// LibbyHD Unified Workspace — Interactive Connected Obsidian Mind Map + Vault + Drive + Advocate + Connectors

const $ = (id) => document.getElementById(id);

const state = {
  view: 'graph', // graph | note | drive | advocate | triage | connectors | gallery | command
  vaultTree: [],
  vaultPath: null,
  noteRaw: '',
  editMode: false,
  driveRoot: 'local',
  drivePath: '',
  driveQuery: '',
  drivePreviewPath: null,
  handoffMode: 'matthew_advocacy',
  lastHandoffData: null,
  history: [],
  // Interactive Connected Mind Map state
  mapNodes: [],
  mapEdges: [],
  mapFocusId: null,
  mapHighlights: new Set(),
  mapKindFilter: 'all',
  mapIncludeAll: false,
  camX: 0,
  camY: 0,
  camZoom: 1,
  hoverNodeId: null,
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

function switchView(view, { skipHistory = false, commandTab = null, handoffMode = null } = {}) {
  if (!skipHistory && state.view !== view) pushHistory();
  state.view = view;
  document.querySelectorAll('.v-tab').forEach((b) => b.classList.toggle('active', b.dataset.view === view));
  document.querySelectorAll('.center-view').forEach((s) => { s.hidden = s.id !== `view-${view}`; });

  const acts = $('center-actions');
  if (acts) acts.innerHTML = '';

  if (view === 'graph') {
    $('center-crumb').textContent = 'LibbyHD Connected Mind Map (Obsidian + People + Rooms + Drive)';
    loadConnectedMindMap(state.mapFocusId);
  } else if (view === 'note') {
    $('center-crumb').textContent = state.vaultPath || 'Obsidian Vault';
    if (!state.vaultPath) openNote('00_HOME/NOW.md', { silentFallback: true, skipHistory: true });
    else renderNoteToolbar();
  } else if (view === 'drive') {
    $('center-crumb').textContent = `Google Drive / ${state.drivePath || ''}`;
    loadDriveMain(state.drivePath, state.driveQuery);
  } else if (view === 'advocate') {
    $('center-crumb').textContent = 'Beside-Me Advocate Presenter · Instant Proof';
    if (handoffMode) state.handoffMode = handoffMode;
    loadHandoff(state.handoffMode);
  } else if (view === 'triage') {
    $('center-crumb').textContent = 'Triage Queue · Capture First, Confirm Later';
    loadTriageView();
  } else if (view === 'connectors') {
    $('center-crumb').textContent = 'Connectors & Integrations Status';
    loadConnectors();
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
}

async function runOpenAction(action) {
  if (!action || !action.type) return;
  if (action.type === 'open_note' && action.path) await openNote(action.path);
  else if (action.type === 'open_drive') {
    state.drivePath = action.path || '';
    state.driveQuery = action.query || '';
    document.querySelector('.exp-tab[data-exp="drive"]')?.click();
    switchView('drive');
  } else if (action.type === 'preview_drive_file' && action.path) {
    switchView('drive');
    await previewDriveFile(action.path);
  } else if (action.type === 'open_view' && action.view) {
    switchView(action.view, { commandTab: action.tab || null, handoffMode: action.mode || null });
  }
}

// Expose action hook so the floating Libby Chat widget can jump directly into any note/file/view on /home!
window.__libbyWorkspaceRunAction = runOpenAction;

/* ---------- Lightweight Markdown + [[Wikilinks]] Renderer ---------- */
function renderMarkdown(md) {
  const lines = String(md || '').replace(/\r\n/g, '\n').split('\n');
  let html = '';
  let inList = false;
  let inCode = false;
  let tableRows = [];

  const inline = (s) => {
    let out = esc(s);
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

  for (const line of lines) {
    if (line.trim().startsWith('```')) {
      flushTable(); closeList();
      if (!inCode) { html += '<pre><code>'; inCode = true; } else { html += '</code></pre>'; inCode = false; }
      continue;
    }
    if (inCode) { html += `${esc(line)}\n`; continue; }
    if (line.trim().startsWith('|') && line.trim().endsWith('|')) {
      closeList();
      tableRows.push(line.trim().slice(1, -1).split('|').map((c) => c.trim()));
      continue;
    }
    flushTable();
    const hMatch = line.match(/^(#{1,4})\s+(.+)$/);
    if (hMatch) { closeList(); html += `<h${hMatch[1].length}>${inline(hMatch[2])}</h${hMatch[1].length}>`; continue; }
    const liMatch = line.match(/^\s*[-*]\s+(.+)$/);
    if (liMatch) { if (!inList) { html += '<ul>'; inList = true; } html += `<li>${inline(liMatch[1])}</li>`; continue; }
    closeList();
    if (line.trim().startsWith('>')) html += `<blockquote>${inline(line.replace(/^\s*>\s?/, ''))}</blockquote>`;
    else if (line.trim() === '---') html += '<hr style="border:none;border-top:1px solid var(--line);margin:16px 0;">';
    else if (line.trim()) html += `<p>${inline(line)}</p>`;
  }
  flushTable(); closeList();
  if (inCode) html += '</code></pre>';
  return html;
}

/* ---------- 1. Complete Interactive Connected Obsidian Mind Map (Force + Pan + Zoom + Drag) ---------- */
let mindmapRaf = null;
let dragNode = null;
let panning = false;
let panStartX = 0, panStartY = 0, panOrigX = 0, panOrigY = 0;
let downScreenX = 0, downScreenY = 0;

function layoutMindMapPhysics(nodes, edges) {
  const byId = new Map(nodes.map((n) => [n.id, n]));
  // Deterministic initial placement by kind ring so layout settles fast & cleanly
  const byKind = { hub: [], person: [], room: [], drive: [], note: [] };
  nodes.forEach((n) => (byKind[n.kind] || byKind.note).push(n));

  byKind.hub.forEach((n) => { n.x = 0; n.y = 0; n.vx = 0; n.vy = 0; n.r = 22; });
  byKind.person.forEach((n, i) => {
    const a = (i / Math.max(1, byKind.person.length)) * Math.PI * 2 - Math.PI / 4;
    n.x = Math.cos(a) * 140; n.y = Math.sin(a) * 140; n.vx = 0; n.vy = 0; n.r = 16;
  });
  byKind.room.forEach((n, i) => {
    const a = (i / Math.max(1, byKind.room.length)) * Math.PI * 2;
    n.x = Math.cos(a) * 240; n.y = Math.sin(a) * 240; n.vx = 0; n.vy = 0; n.r = 13;
  });
  byKind.drive.forEach((n, i) => {
    const a = (i / Math.max(1, byKind.drive.length)) * Math.PI * 2 + 0.2;
    n.x = Math.cos(a) * 330; n.y = Math.sin(a) * 330; n.vx = 0; n.vy = 0; n.r = 10;
  });
  byKind.note.forEach((n, i) => {
    const a = (i / Math.max(1, byKind.note.length)) * Math.PI * 2 * 3;
    const rad = 290 + (i % 7) * 44;
    n.x = Math.cos(a) * rad; n.y = Math.sin(a) * rad; n.vx = 0; n.vy = 0;
    n.r = Math.min(14, 5 + Math.sqrt(n.degree || 0) * 2.1);
  });

  // Fast bounded spring-repulsion iterations (smooth Obsidian organic clustering!)
  const iters = nodes.length > 300 ? 22 : 65;
  const repulse = nodes.length > 300 ? 1200 : 2800;
  for (let step = 0; step < iters; step++) {
    // Repulsion (sampled for large graphs to keep instant load)
    const stride = nodes.length > 260 ? 3 : 1;
    for (let i = 0; i < nodes.length; i++) {
      const a = nodes[i];
      for (let j = i + 1; j < nodes.length; j += stride) {
        const b = nodes[j];
        const dx = a.x - b.x || 0.5;
        const dy = a.y - b.y || 0.5;
        const d2 = dx * dx + dy * dy + 80;
        const f = repulse / d2;
        const fx = (dx / Math.sqrt(d2)) * f;
        const fy = (dy / Math.sqrt(d2)) * f;
        a.vx += fx; a.vy += fy;
        b.vx -= fx; b.vy -= fy;
      }
    }
    // Edge attraction
    for (const e of edges) {
      const a = byId.get(e.from);
      const b = byId.get(e.to);
      if (!a || !b) continue;
      const dx = b.x - a.x;
      const dy = b.y - a.y;
      const dist = Math.hypot(dx, dy) || 1;
      const desired = (a.kind === 'hub' || b.kind === 'hub') ? 160 : 105;
      const pull = (dist - desired) * 0.028;
      const fx = (dx / dist) * pull;
      const fy = (dy / dist) * pull;
      a.vx += fx; a.vy += fy;
      b.vx -= fx; b.vy -= fy;
    }
    // Mild gravity & damping
    for (const n of nodes) {
      if (n.kind === 'hub') { n.x = 0; n.y = 0; n.vx = 0; n.vy = 0; continue; }
      n.vx = (n.vx - n.x * 0.004) * 0.72;
      n.vy = (n.vy - n.y * 0.004) * 0.72;
      n.x += Math.max(-28, Math.min(28, n.vx));
      n.y += Math.max(-28, Math.min(28, n.vy));
    }
  }
}

function visibleMindMapNodes() {
  if (state.mapKindFilter === 'all') return state.mapNodes;
  if (state.mapKindFilter === 'core') return state.mapNodes.filter((n) => ['hub', 'person', 'room'].includes(n.kind));
  return state.mapNodes.filter((n) => n.kind === state.mapKindFilter || n.kind === 'hub' || n.kind === 'person');
}

function drawMindMap() {
  const canvas = $('obsidian-graph-canvas');
  if (!canvas || state.view !== 'graph') return;
  const rect = canvas.parentElement.getBoundingClientRect();
  const W = Math.max(360, rect.width);
  const H = Math.max(360, rect.height);
  const dpr = Math.min(2, window.devicePixelRatio || 1);
  if (canvas.width !== Math.round(W * dpr) || canvas.height !== Math.round(H * dpr)) {
    canvas.width = Math.round(W * dpr);
    canvas.height = Math.round(H * dpr);
  }
  const ctx = canvas.getContext('2d');
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.clearRect(0, 0, W, H);

  const nodes = visibleMindMapNodes();
  const byId = new Map(nodes.map((n) => [n.id, n]));

  // Active highlight neighborhood (either explicit search focus OR live hovered node!)
  const activeCenter = state.hoverNodeId || state.mapFocusId;
  let activeSet = null;
  if (activeCenter) {
    activeSet = new Set([activeCenter]);
    for (const e of state.mapEdges) {
      if (e.from === activeCenter) activeSet.add(e.to);
      else if (e.to === activeCenter) activeSet.add(e.from);
    }
  }

  ctx.save();
  ctx.translate(W / 2 + state.camX, H / 2 + state.camY);
  ctx.scale(state.camZoom, state.camZoom);

  // Edges
  for (const e of state.mapEdges) {
    const a = byId.get(e.from);
    const b = byId.get(e.to);
    if (!a || !b) continue;
    const isHi = !activeSet || (activeSet.has(a.id) && activeSet.has(b.id));
    ctx.beginPath();
    ctx.moveTo(a.x, a.y);
    ctx.lineTo(b.x, b.y);
    ctx.strokeStyle = isHi ? 'rgba(232,178,92,0.34)' : 'rgba(130,140,160,0.06)';
    ctx.lineWidth = (isHi ? 1.4 : 0.7) / Math.max(0.6, state.camZoom);
    ctx.stroke();
  }

  // Nodes
  for (const n of nodes) {
    const isHi = !activeSet || activeSet.has(n.id);
    const isCenter = activeCenter && n.id === activeCenter;
    ctx.beginPath();
    ctx.arc(n.x, n.y, isCenter ? n.r + 3.5 : n.r, 0, Math.PI * 2);
    ctx.fillStyle = n.color || '#b9b3a9';
    ctx.globalAlpha = isHi ? 0.96 : 0.16;
    ctx.fill();
    if (isCenter || n.kind === 'hub' || n.kind === 'person') {
      ctx.lineWidth = (isCenter ? 2.5 : 1.4) / Math.max(0.6, state.camZoom);
      ctx.strokeStyle = isCenter ? '#ffffff' : 'rgba(255,255,255,0.45)';
      ctx.stroke();
    }

    const showLabel = isCenter
      || (isHi && (n.kind !== 'note' || n.degree >= 4 || state.camZoom >= 1.15 || (activeSet && activeSet.size <= 24)));
    if (showLabel) {
      ctx.font = `${n.kind === 'hub' || n.kind === 'person' || isCenter ? '600' : '500'} ${Math.max(9.5, 11.5 / Math.sqrt(Math.max(0.5, state.camZoom)))}px Inter, sans-serif`;
      ctx.fillStyle = isHi ? '#f0ebe3' : 'rgba(240,235,227,0.3)';
      ctx.textAlign = 'center';
      ctx.fillText(n.label.slice(0, 28), n.x, n.y + n.r + 13);
    }
    ctx.globalAlpha = 1;
  }

  ctx.restore();
}

function screenToWorld(canvas, clientX, clientY) {
  const r = canvas.getBoundingClientRect();
  return {
    x: (clientX - r.left - r.width / 2 - state.camX) / state.camZoom,
    y: (clientY - r.top - r.height / 2 - state.camY) / state.camZoom,
    sx: clientX - r.left,
    sy: clientY - r.top,
    W: r.width,
  };
}

function hitTestNode(wx, wy) {
  const nodes = visibleMindMapNodes();
  for (let i = nodes.length - 1; i >= 0; i--) {
    const n = nodes[i];
    if (Math.hypot(n.x - wx, n.y - wy) <= n.r + 6 / state.camZoom) return n;
  }
  return null;
}

function wireMindMapEvents() {
  const canvas = $('obsidian-graph-canvas');
  if (!canvas || canvas._wired) return;
  canvas._wired = true;
  const tip = $('graph-tooltip');

  canvas.addEventListener('wheel', (e) => {
    e.preventDefault();
    const factor = e.deltaY < 0 ? 1.14 : 0.88;
    state.camZoom = Math.max(0.28, Math.min(3.5, state.camZoom * factor));
    drawMindMap();
  }, { passive: false });

  canvas.addEventListener('pointerdown', (e) => {
    const pt = screenToWorld(canvas, e.clientX, e.clientY);
    downScreenX = e.clientX; downScreenY = e.clientY;
    const hit = hitTestNode(pt.x, pt.y);
    if (hit) {
      dragNode = hit;
    } else {
      panning = true;
      panStartX = e.clientX; panStartY = e.clientY;
      panOrigX = state.camX; panOrigY = state.camY;
    }
    try { canvas.setPointerCapture(e.pointerId); } catch {}
  });

  canvas.addEventListener('pointermove', (e) => {
    const pt = screenToWorld(canvas, e.clientX, e.clientY);
    if (dragNode) {
      dragNode.x = pt.x; dragNode.y = pt.y;
      drawMindMap();
      return;
    }
    if (panning) {
      state.camX = panOrigX + (e.clientX - panStartX);
      state.camY = panOrigY + (e.clientY - panStartY);
      drawMindMap();
      return;
    }
    const hit = hitTestNode(pt.x, pt.y);
    const nextHover = hit ? hit.id : null;
    if (nextHover !== state.hoverNodeId) {
      state.hoverNodeId = nextHover;
      drawMindMap();
    }
    canvas.style.cursor = hit ? 'pointer' : 'grab';
    if (hit && tip) {
      tip.innerHTML = `<strong>${esc(hit.label)}</strong><div class="muted">${esc(hit.subtitle || hit.folder)}</div><div style="font-size:.82em;color:var(--gold);margin-top:3px;">Click to open →</div>`;
      tip.style.left = `${Math.min(pt.W - 260, pt.sx + 14)}px`;
      tip.style.top = `${Math.max(8, pt.sy - 12)}px`;
      tip.hidden = false;
    } else if (tip) {
      tip.hidden = true;
    }
  });

  canvas.addEventListener('pointerup', (e) => {
    const moved = Math.hypot(e.clientX - downScreenX, e.clientY - downScreenY);
    const clickedNode = moved < 6 ? dragNode : null;
    dragNode = null;
    panning = false;
    try { canvas.releasePointerCapture(e.pointerId); } catch {}
    if (clickedNode && clickedNode.open_action) {
      runOpenAction(clickedNode.open_action);
    }
  });
}

async function loadConnectedMindMap(focus = null) {
  try {
    const params = new URLSearchParams();
    if (focus) params.set('focus', focus);
    if (state.mapIncludeAll) params.set('include_all', 'true');
    const g = await api(`/api/workspace/mindmap?${params}`);
    state.mapNodes = g.nodes || [];
    state.mapEdges = g.edges || [];
    state.mapFocusId = g.focus_id || null;
    state.mapHighlights = new Set(g.highlight_ids || []);
    layoutMindMapPhysics(state.mapNodes, state.mapEdges);

    // Center camera on focus node if present
    const focusNode = state.mapFocusId ? state.mapNodes.find((n) => n.id === state.mapFocusId) : null;
    if (focusNode) {
      state.camZoom = 1.25;
      state.camX = -focusNode.x * state.camZoom;
      state.camY = -focusNode.y * state.camZoom;
    } else {
      state.camX = 0; state.camY = 0; state.camZoom = 0.85;
    }

    const st = g.stats || {};
    if ($('graph-stats')) {
      $('graph-stats').textContent = `${st.shown_nodes || state.mapNodes.length} nodes · ${st.shown_edges || state.mapEdges.length} links (${st.total_vault_notes || 0} vault notes)`;
    }
    wireMindMapEvents();
    drawMindMap();
  } catch (err) {
    toast(err.message);
  }
}

$('graph-focus-btn')?.addEventListener('click', () => loadConnectedMindMap($('graph-focus-input').value.trim()));
$('graph-focus-input')?.addEventListener('keydown', (e) => { if (e.key === 'Enter') loadConnectedMindMap($('graph-focus-input').value.trim()); });
$('graph-reset-btn')?.addEventListener('click', () => {
  $('graph-focus-input').value = '';
  state.mapFocusId = null;
  state.mapKindFilter = 'all';
  document.querySelectorAll('.g-chip[data-gkind]').forEach((c) => c.classList.toggle('active', c.dataset.gkind === 'all'));
  loadConnectedMindMap(null);
});
document.querySelectorAll('.g-chip[data-gkind]').forEach((btn) => {
  btn.addEventListener('click', () => {
    document.querySelectorAll('.g-chip[data-gkind]').forEach((b) => b.classList.toggle('active', b === btn));
    state.mapKindFilter = btn.dataset.gkind;
    drawMindMap();
  });
});
$('graph-all-toggle')?.addEventListener('click', () => {
  state.mapIncludeAll = !state.mapIncludeAll;
  $('graph-all-toggle').classList.toggle('active', state.mapIncludeAll);
  loadConnectedMindMap(state.mapFocusId);
});

/* ---------- 2. Obsidian Vault Tree & Note Viewer/Editor ---------- */
async function loadVaultTree() {
  try {
    const res = await api('/api/workspace/vault/tree');
    if (!res.available) { $('vault-meta').textContent = 'Vault not detected'; return; }
    state.vaultTree = res.tree || [];
    $('vault-meta').textContent = `${res.vault_name} · ${res.total_notes} notes`;
    renderVaultTree(state.vaultTree, '');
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
        <div class="tree-dir-head"><span class="tree-dot" style="background:${esc(n.color || '#8a857c')}"></span><span>${esc(n.name)}</span></div>
        <div class="tree-children ${openByDefault ? '' : 'collapsed'}">${inner}</div>
      </div>`;
    }
    if (f && !n.name.toLowerCase().includes(f) && !n.path.toLowerCase().includes(f)) return '';
    return `<div class="tree-file ${state.vaultPath === n.path ? 'active' : ''}" data-note="${esc(n.path)}" title="${esc(n.path)}">📄 ${esc(n.name)}</div>`;
  }).join('');

  $('vault-tree').innerHTML = build(nodes) || '<div class="muted" style="padding:10px;">No matching notes.</div>';
  $('vault-tree').querySelectorAll('.tree-dir-head').forEach((el) => el.addEventListener('click', () => el.nextElementSibling?.classList.toggle('collapsed')));
  $('vault-tree').querySelectorAll('.tree-file').forEach((el) => el.addEventListener('click', () => openNote(el.dataset.note)));
}

function renderNoteToolbar() {
  const acts = $('center-actions');
  if (!acts || state.view !== 'note' || !state.vaultPath) return;
  acts.innerHTML = `
    <button id="btn-toggle-edit" class="mini-btn">${state.editMode ? '👁 Read' : '✎ Edit'}</button>
    ${state.editMode ? '<button id="btn-save-note" class="mini-btn primary">Save</button>' : ''}
    <button id="btn-note-graph" class="mini-btn">✦ Focus in Mind Map</button>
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
    state.mapFocusId = state.vaultPath;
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

    const fmEntries = Object.entries(note.frontmatter || {});
    const fmEl = $('note-frontmatter');
    if (fmEntries.length) {
      fmEl.innerHTML = fmEntries.map(([k, v]) => `<span class="fm-chip"><strong>${esc(k)}:</strong> ${esc(v)}</span>`).join('');
      fmEl.hidden = false;
    } else fmEl.hidden = true;

    $('note-rendered').innerHTML = renderMarkdown(note.body);
    $('note-rendered').hidden = false;
    $('note-editor-wrap').hidden = true;
    $('note-editor').value = note.raw;
    $('note-rendered').querySelectorAll('.wikilink').forEach((a) => a.addEventListener('click', () => openNote(a.dataset.wikilink)));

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
    } else blBox.hidden = true;

    renderVaultTree(state.vaultTree, $('vault-filter')?.value || '');
  } catch (err) {
    if (silentFallback) {
      const firstFile = document.querySelector('#vault-tree .tree-file');
      if (firstFile) openNote(firstFile.dataset.note, { skipHistory: true });
    } else toast(err.message);
  }
}

async function saveCurrentNote() {
  if (!state.vaultPath) return;
  try {
    await api('/api/workspace/vault/note', { method: 'PUT', body: JSON.stringify({ path: state.vaultPath, content: $('note-editor').value }) });
    toast(`Saved ${state.vaultPath}`);
    await openNote(state.vaultPath, { skipHistory: true });
  } catch (err) { toast(err.message); }
}

$('note-editor')?.addEventListener('keydown', (e) => {
  if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 's') { e.preventDefault(); saveCurrentNote(); }
});
$('vault-filter')?.addEventListener('input', (e) => renderVaultTree(state.vaultTree, e.target.value));
$('new-note-btn')?.addEventListener('click', async () => {
  const name = prompt('New Obsidian note path (e.g. 02_CASES/New Note):');
  if (!name || !name.trim()) return;
  try {
    const title = name.trim().split('/').pop().replace(/\.md$/i, '');
    const res = await api('/api/workspace/vault/note', { method: 'PUT', body: JSON.stringify({ path: name.trim(), content: `# ${title}\n\n`, create_only: true }) });
    await loadVaultTree();
    await openNote(res.path);
    toast(`Created ${res.path}`);
  } catch (err) { toast(err.message); }
});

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
    const res = await api(`/api/workspace/drive/list?${new URLSearchParams({ root: state.driveRoot, path, q: query })}`);
    if (state.driveRoot === 'cloud' && !res.connected) {
      $('drive-sidebar-meta').textContent = 'Google Drive OAuth not connected yet';
      $('drive-sidebar-list').innerHTML = `<div class="muted" style="padding:10px;line-height:1.5;">${esc(res.message)}<br><br><button class="mini-btn primary" id="open-gal-oauth">Connect in Photos →</button></div>`;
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
        if (state.driveRoot === 'cloud') { toast('Open Photos & Cloud to import cloud files'); return; }
        state.driveQuery = '';
        if (el.dataset.dtype === 'dir') { state.drivePath = el.dataset.dpath; loadDriveSidebar(state.drivePath); switchView('drive'); }
        else { state.drivePreviewPath = el.dataset.dpath; switchView('drive'); previewDriveFile(el.dataset.dpath); }
      });
    });
  } catch (err) { $('drive-sidebar-meta').textContent = err.message; }
}

async function loadDriveMain(path = '', query = '') {
  try {
    const res = await api(`/api/workspace/drive/list?${new URLSearchParams({ root: state.driveRoot, path, q: query })}`);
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
        if (el.dataset.dtype === 'dir') { state.drivePath = el.dataset.dpath; state.driveQuery = ''; loadDriveMain(state.drivePath); loadDriveSidebar(state.drivePath); }
        else previewDriveFile(el.dataset.dpath);
      });
    });
  } catch (err) { toast(err.message); }
}

async function previewDriveFile(path) {
  try {
    state.drivePreviewPath = path;
    const pv = await api(`/api/workspace/drive/preview?path=${encodeURIComponent(path)}`);
    const box = $('drive-preview');
    const shaChip = pv.sha256 ? ` · sha256:${pv.sha256.slice(0, 12)}` : '';
    const obsBtn = pv.vault_path ? `<button class="mini-btn primary" id="pv-open-obs">Open in Obsidian →</button>` : '';
    let bodyHtml = '';
    if (pv.kind === 'pdf') bodyHtml = `<iframe class="pv-pdf" src="${esc(pv.raw_url)}" title="${esc(pv.name)}"></iframe>`;
    else if (pv.kind === 'image') bodyHtml = `<img class="pv-img" src="${esc(pv.raw_url)}" alt="${esc(pv.name)}">`;
    else if (pv.kind === 'audio') bodyHtml = `<audio class="pv-audio" controls src="${esc(pv.raw_url)}"></audio><div class="muted">Original preserved audio file (read-only).</div>`;
    else if (pv.kind === 'markdown') bodyHtml = `<div class="md-doc" style="padding:0;margin:0;">${renderMarkdown(pv.text || '')}</div>`;
    else if (pv.text != null) bodyHtml = `<div class="pv-text">${esc(pv.text)}</div>`;
    else bodyHtml = `<div class="muted">Binary file (${esc(pv.mime)}). <a href="${esc(pv.raw_url)}" target="_blank" style="color:var(--gold);text-decoration:underline;">Open raw</a></div>`;

    box.innerHTML = `
      <div class="pv-head">
        <div><h3>${esc(pv.name)}</h3><div class="pv-meta">${esc(pv.path)} · ${fmtSize(pv.size)}${shaChip}</div></div>
        <div style="display:flex;gap:6px;">${obsBtn}<a class="mini-btn" href="${esc(pv.raw_url)}" target="_blank">Open Raw ↗</a></div>
      </div>
      ${bodyHtml}
    `;
    $('pv-open-obs')?.addEventListener('click', () => openNote(pv.vault_path));
  } catch (err) { toast(err.message); }
}

$('drive-up-btn')?.addEventListener('click', () => {
  if (state.driveQuery) { state.driveQuery = ''; loadDriveMain(state.drivePath); return; }
  if (!state.drivePath) return;
  const parts = state.drivePath.split('/'); parts.pop();
  state.drivePath = parts.join('/');
  loadDriveMain(state.drivePath); loadDriveSidebar(state.drivePath);
});
$('drive-search-btn')?.addEventListener('click', () => { state.driveQuery = $('drive-search').value.trim(); loadDriveSidebar('', state.driveQuery); switchView('drive'); });
$('drive-search')?.addEventListener('keydown', (e) => { if (e.key === 'Enter') $('drive-search-btn').click(); });
document.querySelectorAll('.src-chip').forEach((b) => b.addEventListener('click', () => {
  document.querySelectorAll('.src-chip').forEach((x) => x.classList.toggle('active', x === b));
  state.driveRoot = b.dataset.droot;
  loadDriveSidebar(state.drivePath, state.driveQuery);
}));

/* ---------- 4. Beside-Me Advocate Presenter + Speak-for-Me + Instant Proof ---------- */
async function loadHandoff(mode) {
  state.handoffMode = mode;
  document.querySelectorAll('.hf-tab').forEach((b) => b.classList.toggle('active', b.dataset.hmode === mode));
  try {
    const d = await api(`/api/libbyhd/handoff?mode=${encodeURIComponent(mode)}`);
    state.lastHandoffData = d;
    $('handoff-card').innerHTML = `
      <div style="font-size:.8em;font-weight:700;letter-spacing:.1em;color:${esc(d.accent)}">${esc(d.badge)}</div>
      <h1>${esc(d.title)}</h1>
      <div class="hf-alert">${esc(d.alert)}</div>
      <ul style="margin:0;padding-left:20px;line-height:1.68;">${(d.bullets || []).map((b) => `<li>${esc(b)}</li>`).join('')}</ul>
      ${(d.recent_observations || []).length ? `
        <div style="border-top:1px solid var(--line);padding-top:12px;">
          <strong style="font-size:.82em;color:var(--gold);text-transform:uppercase;letter-spacing:.08em;">Verified Recent Observations</strong>
          <ul style="margin:8px 0 0;padding-left:20px;">${d.recent_observations.map((o) => `<li><strong>${esc(o.when)}</strong> — ${esc(o.summary)}${o.quote ? ` <em>“${esc(o.quote)}”</em>` : ''} <span class="muted">[${esc(o.status)}]</span></li>`).join('')}</ul>
        </div>` : ''}
    `;
  } catch (err) { toast(err.message); }
}

$('adv-speak-btn')?.addEventListener('click', () => {
  if (!('speechSynthesis' in window)) { toast('Speech synthesis unavailable in this browser'); return; }
  if (window.speechSynthesis.speaking) {
    window.speechSynthesis.cancel();
    $('adv-speak-btn').textContent = '🔊 Speak for Me';
    return;
  }
  const d = state.lastHandoffData;
  if (!d) return;
  const script = `${d.title}. ${d.alert} ${(d.bullets || []).join('. ')}`;
  const u = new SpeechSynthesisUtterance(script);
  u.lang = 'en-CA';
  u.rate = 0.96;
  $('adv-speak-btn').textContent = '⏹ Stop Speaking';
  u.onend = () => { $('adv-speak-btn').textContent = '🔊 Speak for Me'; };
  u.onerror = () => { $('adv-speak-btn').textContent = '🔊 Speak for Me'; };
  window.speechSynthesis.speak(u);
});

async function runProofSearch(q) {
  const query = (q || '').trim();
  const box = $('proof-results');
  if (!query || !box) return;
  box.innerHTML = '<div class="muted">Searching Obsidian, Drive artifacts, Event Ledger &amp; OCR Photos…</div>';
  try {
    const res = await api(`/api/libbyhd/proof?q=${encodeURIComponent(query)}&advocate_safe=true`);
    const items = res.proofs || [];
    if (!items.length) {
      box.innerHTML = '<div class="muted">No matching primary proof found yet (marked required_to_confirm).</div>';
      return;
    }
    box.innerHTML = items.map((p, idx) => {
      const warn = p.source_status !== 'source_supported';
      return `<div class="proof-item">
        <div>
          <strong>${esc(p.title)}</strong>
          <div class="p-snip">${esc(p.snippet)}</div>
        </div>
        <div style="display:flex;flex-direction:column;align-items:flex-end;gap:6px;">
          <span class="proof-badge ${warn ? 'warn' : ''}">${esc(p.source_status)}</span>
          <button class="mini-btn primary proof-open-btn" data-idx="${idx}">Open Artifact →</button>
        </div>
      </div>`;
    }).join('');
    box.querySelectorAll('.proof-open-btn').forEach((btn) => {
      btn.addEventListener('click', () => runOpenAction(items[Number(btn.dataset.idx)].open_action));
    });
  } catch (err) {
    box.innerHTML = `<div class="muted">${esc(err.message)}</div>`;
  }
}

document.querySelectorAll('.hf-tab').forEach((b) => b.addEventListener('click', () => loadHandoff(b.dataset.hmode)));
$('print-handoff-btn')?.addEventListener('click', () => window.print());
$('proof-search-btn')?.addEventListener('click', () => runProofSearch($('proof-query').value));
$('proof-query')?.addEventListener('keydown', (e) => { if (e.key === 'Enter') runProofSearch($('proof-query').value); });
document.querySelectorAll('.pq-chip').forEach((b) => b.addEventListener('click', () => { $('proof-query').value = b.dataset.pq; runProofSearch(b.dataset.pq); }));

/* ---------- 5. Triage Queue ---------- */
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
    box.innerHTML = '<div class="muted">No pending items in Triage. Drop a note above or use the floating Libby chat.</div>';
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

  box.querySelectorAll('.trg-conf').forEach((btn) => btn.addEventListener('click', async () => {
    try {
      const res = await api(`/api/libbyhd/triage/${encodeURIComponent(btn.dataset.id)}/confirm`, { method: 'POST', body: '{}' });
      toast(`Confirmed ${res.event.event_id}`);
      loadTriageView();
    } catch (err) { toast(err.message); }
  }));
  box.querySelectorAll('.trg-dis').forEach((btn) => btn.addEventListener('click', async () => {
    try {
      await api(`/api/libbyhd/triage/${encodeURIComponent(btn.dataset.id)}/dismiss`, { method: 'POST', body: '{}' });
      toast('Kept raw only');
      loadTriageView();
    } catch (err) { toast(err.message); }
  }));
}

$('quick-triage-form')?.addEventListener('submit', async (e) => {
  e.preventDefault();
  const inp = $('quick-triage-input');
  const txt = (inp?.value || '').trim();
  if (!txt) return;
  try {
    const res = await api('/api/libbyhd/intake', { method: 'POST', body: JSON.stringify({ text: txt, channel: 'workspace' }) });
    inp.value = '';
    toast(`Routed ${res.item.triage_id} → ${res.item.room_name}`);
    loadTriageView();
  } catch (err) { toast(err.message); }
});

/* ---------- 6. Live Connectors & Integrations Panel ---------- */
async function loadConnectors() {
  const box = $('connectors-grid');
  try {
    const res = await api('/api/libbyhd/connectors');
    const sum = res.summary || {};
    const badge = $('tb-conn-badge');
    if (badge && sum.total) {
      badge.textContent = `${sum.connected}/${sum.total}`;
      badge.hidden = false;
    }
    if (!box) return;
    box.innerHTML = (res.connectors || []).map((c) => {
      let actHtml = '';
      if (c.action_view) {
        actHtml = `<button class="mini-btn primary conn-view-btn" data-view="${esc(c.action_view)}">${esc(c.action_label || 'Open')}</button>`;
      } else if (c.action_url) {
        const tgt = c.external ? ' target="_blank" rel="noopener"' : '';
        actHtml = `<a class="mini-btn primary" href="${esc(c.action_url)}"${tgt}>${esc(c.action_label || 'Open')}</a>`;
      }
      return `<div class="conn-card">
        <div class="conn-head">
          <strong>${esc(c.name)}</strong>
          <span class="conn-pill ${esc(c.status)}">${esc(c.status.replace('_', ' '))}</span>
        </div>
        <div class="conn-detail">${esc(c.detail || '')}</div>
        ${actHtml ? `<div class="conn-act">${actHtml}</div>` : ''}
      </div>`;
    }).join('');
    box.querySelectorAll('.conn-view-btn').forEach((btn) => btn.addEventListener('click', () => switchView(btn.dataset.view)));
  } catch (err) {
    if (box) box.innerHTML = `<p class="muted">${esc(err.message)}</p>`;
  }
}
$('refresh-connectors-btn')?.addEventListener('click', loadConnectors);

/* ---------- Shell Navigation & Boot ---------- */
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
$('toggle-left-btn')?.addEventListener('click', () => {
  const grid = $('workspace-grid');
  if (window.innerWidth <= 900) grid?.classList.toggle('show-left-mobile');
  else grid?.classList.toggle('hide-left');
  if (state.view === 'graph') setTimeout(drawMindMap, 60);
});
document.querySelectorAll('.v-tab').forEach((b) => b.addEventListener('click', () => switchView(b.dataset.view)));
document.querySelectorAll('.exp-tab').forEach((b) => b.addEventListener('click', () => {
  document.querySelectorAll('.exp-tab').forEach((x) => x.classList.toggle('active', x === b));
  const isObs = b.dataset.exp === 'obsidian';
  $('exp-obsidian').hidden = !isObs;
  $('exp-drive').hidden = isObs;
  if (!isObs) loadDriveSidebar(state.drivePath, state.driveQuery);
}));
window.addEventListener('resize', () => { if (state.view === 'graph') drawMindMap(); });

/* ---------- Boot ---------- */
loadVaultTree();
loadConnectedMindMap(null);
refreshTriageBadge();
loadConnectors();
