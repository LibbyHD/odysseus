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
  selectedNodeId: null,
  // High-Rise Building & SME_Taxonomy_Archivist state
  highriseData: null,
  hrMode: 'floors', // floors | toc | clusters
  hrTypeFilter: 'all',
  hrQuery: '',
  hrSelectedSpaceId: null,
  tocOffset: 0,
  tocLimit: 60,
  tocSpaceId: '',
  clusterSelected: '',
  clusterMode: 'unique_only',
  clusterQuery: '',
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
  } else if (view === 'highrise') {
    $('center-crumb').textContent = 'LibbyHD High-Rise Building · Floors, Offices, Boardrooms, Cabinets & SME Archivist';
    loadHighRise();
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

/* ---------- 1. Clean Structured Concentric Mind Map + Curved Arcs + Node Inspector ---------- */
let dragNode = null;
let panning = false;
let panStartX = 0, panStartY = 0, panOrigX = 0, panOrigY = 0;
let downScreenX = 0, downScreenY = 0;
let lastClickTime = 0, lastClickId = null;

function layoutMindMapClean(nodes, edges) {
  const byId = new Map(nodes.map((n) => [n.id, n]));
  const ring0 = nodes.filter((n) => (n.ring ?? 3) === 0 || n.kind === 'hub');
  const ring1 = nodes.filter((n) => n.kind === 'person');
  const ring2 = nodes.filter((n) => ['room', 'folder', 'drive'].includes(n.kind));
  const ring3 = nodes.filter((n) => n.kind === 'note');

  // Ring 0: LibbyHD center
  ring0.forEach((n) => { n.x = 0; n.y = 0; n.r = 26; });

  // Ring 1: 4 People at crisp cardinal diagonals (plenty of room!)
  const r1 = 175;
  ring1.forEach((n, i) => {
    const a = (i / Math.max(1, ring1.length)) * Math.PI * 2 - Math.PI / 4;
    n.angle = a;
    n.x = Math.cos(a) * r1;
    n.y = Math.sin(a) * r1;
    n.r = 18;
  });

  // Sort Ring 2 nodes by kind & parent person angle so connected edges stay short and untangled!
  const parentAngle = new Map();
  for (const e of edges) {
    const a = byId.get(e.from);
    const b = byId.get(e.to);
    if (a?.kind === 'person' && b && b.kind !== 'hub') parentAngle.set(b.id, a.angle);
    else if (b?.kind === 'person' && a && a.kind !== 'hub') parentAngle.set(a.id, b.angle);
  }
  const kindOrder = { room: 0, folder: 1, drive: 2 };
  ring2.sort((a, b) => {
    const pa = parentAngle.has(a.id) ? parentAngle.get(a.id) : (kindOrder[a.kind] ?? 3) * 2.1;
    const pb = parentAngle.has(b.id) ? parentAngle.get(b.id) : (kindOrder[b.kind] ?? 3) * 2.1;
    return pa - pb || a.label.localeCompare(b.label);
  });

  const r2 = Math.max(335, ring2.length * 16.5);
  ring2.forEach((n, i) => {
    const a = (i / Math.max(1, ring2.length)) * Math.PI * 2 - Math.PI / 2;
    n.angle = a;
    n.x = Math.cos(a) * r2;
    n.y = Math.sin(a) * r2;
    n.r = n.kind === 'room' ? 13 : 11;
  });

  // Sort Ring 3 (Obsidian notes) by their parent Ring 2 / Ring 1 node's angle so each branch fans cleanly!
  const noteParentAngle = new Map();
  for (const e of edges) {
    const a = byId.get(e.from);
    const b = byId.get(e.to);
    if (a && b) {
      if (a.kind === 'note' && typeof b.angle === 'number' && !noteParentAngle.has(a.id)) noteParentAngle.set(a.id, b.angle);
      if (b.kind === 'note' && typeof a.angle === 'number' && !noteParentAngle.has(b.id)) noteParentAngle.set(b.id, a.angle);
    }
  }
  ring3.sort((a, b) => (noteParentAngle.get(a.id) ?? 0) - (noteParentAngle.get(b.id) ?? 0) || a.label.localeCompare(b.label));

  // Place Ring 3 on 1 or 2 spacious outer orbits so labels NEVER collide!
  const perOrbit = 32;
  ring3.forEach((n, i) => {
    const orbitIdx = Math.floor(i / perOrbit);
    const inOrbit = Math.min(perOrbit, ring3.length - orbitIdx * perOrbit);
    const posInOrbit = i % perOrbit;
    const baseR = r2 + 175 + orbitIdx * 115;
    const a = (posInOrbit / Math.max(1, inOrbit)) * Math.PI * 2 - Math.PI / 2 + orbitIdx * 0.11;
    n.angle = a;
    n.x = Math.cos(a) * baseR;
    n.y = Math.sin(a) * baseR;
    n.r = Math.min(11, 6 + Math.sqrt(n.degree || 0) * 1.4);
  });
}

function visibleMindMapNodes() {
  if (state.mapKindFilter === 'all') return state.mapNodes;
  if (state.mapKindFilter === 'core') return state.mapNodes.filter((n) => ['hub', 'person', 'room', 'folder'].includes(n.kind));
  return state.mapNodes.filter((n) => n.kind === state.mapKindFilter || n.kind === 'hub' || n.kind === 'person');
}

function drawPillLabel(ctx, text, x, y, font, textColor, bgColor) {
  ctx.font = font;
  const tw = ctx.measureText(text).width;
  const padX = 6, padY = 3, h = 16;
  ctx.fillStyle = bgColor;
  ctx.beginPath();
  ctx.roundRect(x - tw / 2 - padX, y - h / 2 - padY + 1, tw + padX * 2, h + padY, 6);
  ctx.fill();
  ctx.fillStyle = textColor;
  ctx.textAlign = 'center';
  ctx.textBaseline = 'middle';
  ctx.fillText(text, x, y + 1);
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

  const activeCenter = state.hoverNodeId || state.selectedNodeId || state.mapFocusId;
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

  // Subtle concentric guide rings
  for (const rad of [175, 345, 520]) {
    ctx.beginPath();
    ctx.arc(0, 0, rad, 0, Math.PI * 2);
    ctx.strokeStyle = 'rgba(140, 160, 200, 0.06)';
    ctx.lineWidth = 1 / Math.max(0.5, state.camZoom);
    ctx.stroke();
  }

  // Smooth curved Bézier edges
  for (const e of state.mapEdges) {
    const a = byId.get(e.from);
    const b = byId.get(e.to);
    if (!a || !b) continue;
    const isHi = !activeSet || (activeSet.has(a.id) && activeSet.has(b.id));
    const mx = (a.x + b.x) / 2;
    const my = (a.y + b.y) / 2;
    const cpx = mx * 0.88;
    const cpy = my * 0.88;
    ctx.beginPath();
    ctx.moveTo(a.x, a.y);
    ctx.quadraticCurveTo(cpx, cpy, b.x, b.y);
    ctx.strokeStyle = isHi ? 'rgba(232,178,92,0.36)' : 'rgba(130,145,175,0.06)';
    ctx.lineWidth = (isHi ? 1.5 : 0.7) / Math.max(0.6, state.camZoom);
    ctx.stroke();
  }

  // Draw Nodes + Crisp Pill Labels
  for (const n of nodes) {
    const isHi = !activeSet || activeSet.has(n.id);
    const isCenter = activeCenter && n.id === activeCenter;
    ctx.save();
    ctx.globalAlpha = isHi ? 1 : 0.16;

    if (isCenter || n.kind === 'hub' || n.kind === 'person') {
      ctx.beginPath();
      ctx.arc(n.x, n.y, n.r + 7, 0, Math.PI * 2);
      ctx.fillStyle = n.color || '#e8b25c';
      ctx.globalAlpha = isHi ? 0.16 : 0.03;
      ctx.fill();
      ctx.globalAlpha = isHi ? 1 : 0.16;
    }

    ctx.beginPath();
    ctx.arc(n.x, n.y, isCenter ? n.r + 3 : n.r, 0, Math.PI * 2);
    ctx.fillStyle = n.color || '#b9b3a9';
    ctx.fill();
    ctx.lineWidth = (isCenter ? 2.5 : 1.5) / Math.max(0.6, state.camZoom);
    ctx.strokeStyle = isCenter ? '#ffffff' : 'rgba(13,16,22,0.85)';
    ctx.stroke();

    const showLabel = isCenter
      || n.kind === 'hub'
      || n.kind === 'person'
      || (isHi && (n.kind !== 'note' || nodes.length <= 65 || state.camZoom >= 0.95 || (activeSet && activeSet.size <= 25)));
    if (showLabel) {
      const fSize = n.kind === 'hub' ? 13 : (n.kind === 'person' ? 12 : 10.5);
      const font = `${(n.kind === 'hub' || n.kind === 'person' || isCenter) ? '600' : '500'} ${fSize}px Inter, sans-serif`;
      drawPillLabel(ctx, n.label.slice(0, 26), n.x, n.y + n.r + 14, font, '#f2ede4', 'rgba(13,16,22,0.82)');
    }
    ctx.restore();
  }

  ctx.restore();
}

function openNodeInspector(node) {
  const box = $('node-inspector');
  if (!box || !node) return;
  state.selectedNodeId = node.id;
  $('ni-kind').textContent = `${node.kind.toUpperCase()} · ${node.folder}`;
  $('ni-title').textContent = node.full_label || node.label;
  $('ni-sub').textContent = node.subtitle || '';

  const acts = $('ni-actions');
  acts.innerHTML = '';
  if (node.drill_query) {
    const bDrill = document.createElement('button');
    bDrill.className = 'mini-btn primary';
    bDrill.textContent = '✦ Expand Cluster';
    bDrill.addEventListener('click', () => {
      if ($('graph-focus-input')) $('graph-focus-input').value = node.drill_query;
      loadConnectedMindMap(node.drill_query);
    });
    acts.appendChild(bDrill);
  }
  if (node.open_action) {
    const bOpen = document.createElement('button');
    bOpen.className = 'mini-btn';
    bOpen.textContent = node.kind === 'note' ? 'Open Note →' : (node.kind === 'drive' ? 'Open Folder →' : 'Open View →');
    bOpen.addEventListener('click', () => runOpenAction(node.open_action));
    acts.appendChild(bOpen);
  }

  const byId = new Map(state.mapNodes.map((n) => [n.id, n]));
  const nbrIds = new Set();
  for (const e of state.mapEdges) {
    if (e.from === node.id) nbrIds.add(e.to);
    else if (e.to === node.id) nbrIds.add(e.from);
  }
  const nbrs = [...nbrIds].map((id) => byId.get(id)).filter(Boolean).slice(0, 14);
  $('ni-neighbors').innerHTML = nbrs.length
    ? nbrs.map((nb) => `<button type="button" class="ni-nbr" data-nid="${esc(nb.id)}">${esc(nb.label)} <span class="muted">(${esc(nb.kind)})</span></button>`).join('')
    : '<div class="muted" style="font-size:.82em;">Click Expand Cluster to load linked vault notes.</div>';
  $('ni-neighbors').querySelectorAll('.ni-nbr').forEach((btn) => {
    btn.addEventListener('click', () => {
      const target = byId.get(btn.dataset.nid);
      if (target) {
        openNodeInspector(target);
        drawMindMap();
      }
    });
  });

  box.hidden = false;
  drawMindMap();
}

$('ni-close')?.addEventListener('click', () => {
  state.selectedNodeId = null;
  if ($('node-inspector')) $('node-inspector').hidden = true;
  drawMindMap();
});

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
    if (Math.hypot(n.x - wx, n.y - wy) <= n.r + 8 / state.camZoom) return n;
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
    state.camZoom = Math.max(0.28, Math.min(3.2, state.camZoom * factor));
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
      tip.innerHTML = `<strong>${esc(hit.full_label || hit.label)}</strong><div class="muted">${esc(hit.subtitle || hit.folder)}</div><div style="font-size:.82em;color:var(--gold);margin-top:3px;">Click to inspect · Double-click to open</div>`;
      tip.style.left = `${Math.min(pt.W - 280, pt.sx + 14)}px`;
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
    if (clickedNode) {
      const now = Date.now();
      if (lastClickId === clickedNode.id && (now - lastClickTime) < 380) {
        lastClickId = null;
        if (clickedNode.open_action) runOpenAction(clickedNode.open_action);
      } else {
        lastClickId = clickedNode.id;
        lastClickTime = now;
        openNodeInspector(clickedNode);
      }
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
    state.selectedNodeId = g.focus_id || null;
    state.mapHighlights = new Set(g.highlight_ids || []);
    layoutMindMapClean(state.mapNodes, state.mapEdges);

    // Auto-fit zoom cleanly to viewport so nothing is cramped or clipped
    const canvas = $('obsidian-graph-canvas');
    const r = canvas?.parentElement?.getBoundingClientRect();
    const minDim = Math.min(r?.width || 900, r?.height || 620);
    state.camZoom = Math.max(0.55, Math.min(0.95, minDim / 1120));
    state.camX = 0;
    state.camY = 0;

    if (state.mapFocusId) {
      const focusNode = state.mapNodes.find((n) => n.id === state.mapFocusId);
      if (focusNode) openNodeInspector(focusNode);
    } else if ($('node-inspector')) {
      $('node-inspector').hidden = true;
    }

    const st = g.stats || {};
    if ($('graph-stats')) {
      $('graph-stats').textContent = `${st.shown_nodes || state.mapNodes.length} visible · ${st.total_vault_notes || 0} Obsidian notes · ${st.total_vault_links || 0} wikilinks`;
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

/* ---------- 6B. High-Rise Building & SME_Taxonomy_Archivist ---------- */
const SPACE_TYPE_META = {
  office: { icon: '🏢', label: 'Office' },
  boardroom: { icon: '🏛', label: 'Boardroom' },
  conference: { icon: '🤝', label: 'Conference' },
  cabinet: { icon: '🗄', label: 'File Cabinet' },
};

async function loadHighRise(force = false) {
  const stack = $('hr-floors-stack');
  if (stack && !state.highriseData) stack.innerHTML = '<p class="muted">Auditing floors &amp; cabinets with SME_Taxonomy_Archivist…</p>';
  try {
    if (force || !state.highriseData) {
      state.highriseData = await api('/api/libbyhd/highrise');
    }
    renderHighRise();
  } catch (err) {
    if (stack) stack.innerHTML = `<p class="muted">${esc(err.message)}</p>`;
  }
}

function renderHighRise() {
  const data = state.highriseData;
  if (!data) return;
  const st = data.stats || {};
  const strip = $('hr-stats-strip');
  if (strip) {
    strip.innerHTML = [
      `<span class="hr-stat-pill good"><strong>${(st.total_indexed ?? 0).toLocaleString()}</strong> total indexed</span>`,
      `<span class="hr-stat-pill"><strong>${(st.total_drive_files ?? 0).toLocaleString()}</strong> Drive files</span>`,
      `<span class="hr-stat-pill"><strong>${(st.total_drive_folders ?? 0).toLocaleString()}</strong> folders</span>`,
      `<span class="hr-stat-pill"><strong>${(st.total_notes ?? 0).toLocaleString()}</strong> Obsidian</span>`,
      `<span class="hr-stat-pill good"><strong>${(st.total_photos ?? 0).toLocaleString()}</strong> photos/scans</span>`,
      `<span class="hr-stat-pill good"><strong>${(st.total_audio ?? 0).toLocaleString()}</strong> audio/Otter</span>`,
      `<span class="hr-stat-pill"><strong>${(st.total_videos ?? 0).toLocaleString()}</strong> videos (B2)</span>`,
      `<span class="hr-stat-pill warn"><strong>${(st.basement_total ?? 0).toLocaleString()}</strong> in B1/B2</span>`,
      `<span class="hr-stat-pill"><strong>${st.ai_team_skills_count ?? 0}</strong> AI Team SMEs</span>`,
      data.toc_markdown_path ? `<button class="hr-stat-pill good" id="hr-open-toc-md-btn" style="cursor:pointer;">📖 MASTER_TOC.md →</button>` : '',
      data.blueprint_path ? `<button class="hr-stat-pill good" id="hr-open-bp-btn" style="cursor:pointer;">📐 Blueprint →</button>` : '',
    ].join('');
    $('hr-open-bp-btn')?.addEventListener('click', () => openNote(data.blueprint_path));
    $('hr-open-toc-md-btn')?.addEventListener('click', () => openNote(data.toc_markdown_path));
  }

  const q = (state.hrQuery || '').trim().toLowerCase();
  const stype = state.hrTypeFilter || 'all';
  const stack = $('hr-floors-stack');
  if (!stack) return;

  let firstVisible = null;
  let selectedMatch = null;
  const floorHtml = [];

  for (const fl of (data.floors || [])) {
    const spaces = (fl.spaces || []).filter((sp) => {
      if (stype !== 'all' && sp.type !== stype) return false;
      if (!q) return true;
      const hay = [
        fl.code, fl.name, fl.ecosystem,
        sp.name, sp.subtitle, sp.type,
        ...(sp.tags || []),
        ...(sp.notes || []).map((n) => n.title),
        ...(sp.drive_items || []).map((d) => d.name),
      ].join(' ').toLowerCase();
      return hay.includes(q);
    });
    if (!spaces.length) continue;

    for (const sp of spaces) {
      if (!firstVisible) firstVisible = { fl, sp };
      if (sp.id === state.hrSelectedSpaceId) selectedMatch = { fl, sp };
    }

    const cards = spaces.map((sp) => {
      const m = SPACE_TYPE_META[sp.type] || { icon: '📁', label: sp.type };
      const cnt = sp.counts || {};
      const selCls = sp.id === state.hrSelectedSpaceId ? ' selected' : '';
      const mediaBadge = (cnt.photos || 0) + (cnt.audio || 0) + (cnt.videos || 0) > 0 ? ` · ${((cnt.photos || 0) + (cnt.audio || 0) + (cnt.videos || 0)).toLocaleString()} media` : '';
      return `<button class="hr-space-card${selCls}" data-space-id="${esc(sp.id)}" data-floor-id="${esc(fl.id)}" data-libby-id="hr-space-${esc(sp.id)}">
        <div class="hr-space-top">
          <span class="hr-stype ${esc(sp.type)}">${m.icon} ${esc(m.label)}</span>
          <span class="hr-space-cnt">${(cnt.notes || 0).toLocaleString()} notes · ${(cnt.drive || 0).toLocaleString()} drive${mediaBadge}</span>
        </div>
        <strong>${esc(sp.name)}</strong>
        <div class="hr-space-sub">${esc(sp.subtitle)}</div>
      </button>`;
    }).join('');

    floorHtml.push(`<section class="hr-floor" style="border-left-color:${esc(fl.accent || '#e8b25c')}">
      <div class="hr-floor-head">
        <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;">
          <span class="hr-floor-code">${esc(fl.code)}</span>
          <h3>${esc(fl.name)}</h3>
        </div>
        <span class="hr-floor-eco">${esc(fl.ecosystem)} · <strong>${fl.total_items}</strong> items</span>
      </div>
      <div class="hr-spaces-grid">${cards}</div>
    </section>`);
  }

  stack.innerHTML = floorHtml.length
    ? floorHtml.join('')
    : '<p class="muted">No floors or spaces matched that filter.</p>';

  stack.querySelectorAll('.hr-space-card').forEach((card) => {
    card.addEventListener('click', () => {
      const fl = (data.floors || []).find((f) => f.id === card.dataset.floorId);
      const sp = fl?.spaces?.find((s) => s.id === card.dataset.spaceId);
      if (fl && sp) {
        state.hrSelectedSpaceId = sp.id;
        stack.querySelectorAll('.hr-space-card').forEach((c) => c.classList.toggle('selected', c === card));
        renderHighRiseDrawer(fl, sp);
      }
    });
  });

  if (selectedMatch) {
    renderHighRiseDrawer(selectedMatch.fl, selectedMatch.sp);
  } else if (firstVisible && !state.hrSelectedSpaceId) {
    state.hrSelectedSpaceId = firstVisible.sp.id;
    renderHighRiseDrawer(firstVisible.fl, firstVisible.sp);
  }
}

function renderHighRiseDrawer(fl, sp) {
  const drawer = $('hr-space-drawer');
  if (!drawer) return;
  const m = SPACE_TYPE_META[sp.type] || { icon: '📁', label: sp.type };
  const cnt = sp.counts || {};

  const notesHtml = (sp.notes || []).length
    ? sp.notes.map((n) => `
      <div class="hr-item-row">
        <div class="hr-item-main hr-open-note" data-path="${esc(n.path)}">
          <strong>📝 ${esc(n.title)}</strong>
          <div class="hr-item-meta">${esc(n.path)} · ${n.degree || 0} links</div>
        </div>
        <button class="mini-btn hr-tag-note" data-path="${esc(n.path)}" title="Write SME_Taxonomy_Archivist frontmatter tags to this note">🏷 Tag</button>
      </div>`).join('')
    : '<div class="muted" style="font-size:.82em;">No Obsidian notes filed in this space yet.</div>';

  const driveHtml = (sp.drive_items || []).length
    ? sp.drive_items.map((d) => `
      <div class="hr-item-row">
        <div class="hr-item-main hr-open-drive" data-path="${esc(d.path)}" data-type="${esc(d.type)}">
          <strong>${d.type === 'dir' ? '📁' : '📄'} ${esc(d.name)}</strong>
          <div class="hr-item-meta">${(d.tags || []).map((t) => `#${t}`).join(' ')}</div>
        </div>
      </div>`).join('')
    : '<div class="muted" style="font-size:.82em;">No Drive folders or files matched this space yet.</div>';

  const eventsHtml = (sp.events || []).length
    ? sp.events.map((ev) => `
      <div class="hr-item-row">
        <div class="hr-item-main">
          <strong>${esc(ev.event_id)} · ${esc(ev.person_id)}</strong>
          <div class="hr-item-meta">${esc(ev.summary)} (${esc(ev.source_status)})</div>
        </div>
      </div>`).join('')
    : '';

  drawer.innerHTML = `
    <div class="hr-drawer-head">
      <div style="display:flex;align-items:center;gap:6px;flex-wrap:wrap;">
        <span class="hr-floor-code">${esc(fl.code)}</span>
        <span class="hr-stype ${esc(sp.type)}">${m.icon} ${esc(m.label)}</span>
      </div>
      <h3>${esc(sp.name)}</h3>
      <div class="muted" style="font-size:.84em;">${esc(sp.subtitle)}</div>
    </div>
    <div class="hr-privacy-box"><strong>Privacy &amp; Filing Boundary:</strong> ${esc(sp.privacy)}</div>
    <div style="display:flex;flex-wrap:wrap;gap:4px;">${(sp.tags || []).map((t) => `<span class="hr-tag">#${esc(t)}</span>`).join('')}</div>
    <div class="hr-drawer-actions">
      <button class="mini-btn primary" id="hr-drawer-toc">📖 View All in Front Desk TOC</button>
      ${sp.drill_query ? `<button class="mini-btn" id="hr-drawer-mindmap">✦ Focus in Mind Map</button>` : ''}
      ${sp.open_action ? `<button class="mini-btn" id="hr-drawer-open">Open Workspace →</button>` : ''}
    </div>
    <div class="hr-sec-label">Obsidian Notes Filed Here (${(cnt.notes || 0).toLocaleString()})</div>
    <div class="hr-item-list">${notesHtml}</div>
    <div class="hr-sec-label">Google Drive Files &amp; Folders (${(cnt.drive || 0).toLocaleString()})</div>
    <div class="hr-item-list">${driveHtml}</div>
    ${(sp.media_items || []).length ? `<div class="hr-sec-label">Audio, Photos, Screenshots &amp; Scans (${((cnt.photos || 0) + (cnt.audio || 0) + (cnt.videos || 0)).toLocaleString()})</div>
      <div class="hr-item-list">${sp.media_items.map((mi) => `
        <div class="hr-item-row">
          <div class="hr-item-main hr-open-media" data-path="${esc(mi.path)}" data-src="${esc(mi.source)}">
            <strong>${mi.source === 'audio' ? '🎙' : mi.source === 'video' ? '🎬' : '📸'} ${esc(mi.name)}</strong>
            <div class="hr-item-meta">${esc(mi.modified_at || '')} · ${(mi.tags || []).map((t) => `#${t}`).join(' ')}</div>
          </div>
        </div>`).join('')}</div>` : ''}
    ${sp.id === 'f1_ai_team_office' && (state.highriseData?.ai_team_skills || []).length ? `<div class="hr-sec-label">Authored 06_AI_TEAM SME Skills (${state.highriseData.ai_team_skills.length})</div>
      <div class="hr-item-list">${state.highriseData.ai_team_skills.map((sk) => `
        <div class="hr-item-row">
          <div class="hr-item-main hr-open-drive" data-path="${esc(sk.path)}" data-type="${sk.has_doc ? 'file' : 'dir'}">
            <strong>🧠 ${esc(sk.name)}</strong>
            <div class="hr-item-meta">${esc(sk.path)}</div>
          </div>
        </div>`).join('')}</div>` : ''}
    ${eventsHtml ? `<div class="hr-sec-label">Event Ledger (${cnt.events || 0})</div><div class="hr-item-list">${eventsHtml}</div>` : ''}
  `;

  $('hr-drawer-toc')?.addEventListener('click', () => {
    state.tocSpaceId = sp.id === 'f1_master_toc' ? '' : sp.id;
    state.tocOffset = 0;
    if ($('toc-floor')) $('toc-floor').value = sp.id === 'f1_master_toc' ? 'ALL' : fl.id;
    if ($('toc-basement')) $('toc-basement').value = (fl.id === 'B1' || fl.id === 'B2') ? 'only' : 'all';
    switchHighRiseMode('toc');
  });
  drawer.querySelectorAll('.hr-open-media').forEach((el) => el.addEventListener('click', () => {
    if (el.dataset.src === 'video') {
      toast('Video lives in Cold Storage B2 (E:\\ / Takeout) — kept off-USB for speed.');
    } else {
      window.open(`/api/libbyhd/media/preview?path=${encodeURIComponent(el.dataset.path)}`, '_blank', 'noopener');
    }
  }));
  $('hr-drawer-mindmap')?.addEventListener('click', () => {
    const inp = $('graph-focus-input');
    if (inp) inp.value = sp.drill_query || '';
    state.mapFocusId = sp.drill_query || null;
    switchView('graph');
  });
  $('hr-drawer-open')?.addEventListener('click', () => runOpenAction(sp.open_action));
  drawer.querySelectorAll('.hr-open-note').forEach((el) => el.addEventListener('click', () => openNote(el.dataset.path)));
  drawer.querySelectorAll('.hr-open-drive').forEach((el) => el.addEventListener('click', () => {
    if (el.dataset.type === 'dir') {
      runOpenAction({ type: 'open_drive', path: el.dataset.path, query: '' });
    } else {
      runOpenAction({ type: 'preview_drive_file', path: el.dataset.path });
    }
  }));
  drawer.querySelectorAll('.hr-tag-note').forEach((btn) => btn.addEventListener('click', async () => {
    btn.disabled = true;
    try {
      const res = await api('/api/libbyhd/taxonomy/tag-note', {
        method: 'POST',
        body: JSON.stringify({ path: btn.dataset.path }),
      });
      toast(`Tagged ${res.path} → ${res.classification.floor_code} (${res.classification.tags.slice(0, 3).join(', ')})`);
      btn.textContent = '✓ Tagged';
    } catch (err) {
      toast(err.message);
      btn.disabled = false;
    }
  }));
}

$('hr-classify-form')?.addEventListener('submit', async (e) => {
  e.preventDefault();
  const inp = $('hr-classify-input');
  const box = $('hr-classify-result');
  const val = (inp?.value || '').trim();
  if (!val || !box) return;
  try {
    const res = await api('/api/libbyhd/taxonomy/classify', {
      method: 'POST',
      body: JSON.stringify({ text: val, filename: val }),
    });
    const flags = (res.privacy_flags || []).map((f) => `<span class="hr-flag">⚠ ${esc(f)}</span>`).join('');
    const tags = (res.tags || []).map((t) => `<span class="hr-tag">#${esc(t)}</span>`).join('');
    box.innerHTML = `
      <div style="display:flex;align-items:center;justify-content:space-between;gap:8px;flex-wrap:wrap;">
        <strong>🏷 SME_Taxonomy_Archivist → ${esc(res.floor_code)} · ${esc(res.space_name)} (${esc(res.space_type)})</strong>
        <button class="mini-btn" id="hr-jump-classified">Open Space →</button>
      </div>
      <div>${esc(res.reason)}</div>
      <div>${flags}${tags}</div>
    `;
    box.hidden = false;
    $('hr-jump-classified')?.addEventListener('click', () => {
      state.hrSelectedSpaceId = res.space_id;
      state.hrTypeFilter = 'all';
      state.hrQuery = '';
      if ($('hr-search-input')) $('hr-search-input').value = '';
      document.querySelectorAll('.hr-chip').forEach((c) => c.classList.toggle('active', c.dataset.stype === 'all'));
      renderHighRise();
    });
  } catch (err) {
    toast(err.message);
  }
});

$('hr-search-input')?.addEventListener('input', (e) => {
  state.hrQuery = e.target.value || '';
  renderHighRise();
});
document.querySelectorAll('.hr-chip').forEach((btn) => btn.addEventListener('click', () => {
  document.querySelectorAll('.hr-chip').forEach((x) => x.classList.toggle('active', x === btn));
  state.hrTypeFilter = btn.dataset.stype || 'all';
  renderHighRise();
}));
$('hr-refresh-btn')?.addEventListener('click', () => { state.highriseData = null; loadHighRise(true); toast('High-Rise re-audited'); });
$('hr-blueprint-toggle')?.addEventListener('click', () => {
  const b = $('hr-blueprint-box');
  if (b) b.hidden = !b.hidden;
});
$('hr-blueprint-cancel')?.addEventListener('click', () => { if ($('hr-blueprint-box')) $('hr-blueprint-box').hidden = true; });
$('hr-blueprint-save')?.addEventListener('click', async () => {
  const ta = $('hr-blueprint-text');
  const content = (ta?.value || '').trim();
  if (!content) { toast('Paste your High-Rise blueprint text first'); return; }
  try {
    const res = await api('/api/libbyhd/highrise/blueprint', {
      method: 'POST',
      body: JSON.stringify({ content }),
    });
    if ($('hr-blueprint-box')) $('hr-blueprint-box').hidden = true;
    toast(`Saved to Obsidian: ${res.path}`);
    state.highriseData = null;
    loadVaultTree();
    loadHighRise(true);
  } catch (err) {
    toast(err.message);
  }
});

/* ---------- High-Rise Sub-Modes: Front Desk Master TOC & Surgical Cluster Condenser ---------- */
function switchHighRiseMode(mode) {
  state.hrMode = mode;
  document.querySelectorAll('.hr-mode-tab').forEach((b) => b.classList.toggle('active', b.dataset.hrmode === mode));
  if ($('hr-panel-floors')) $('hr-panel-floors').hidden = mode !== 'floors';
  if ($('hr-panel-toc')) $('hr-panel-toc').hidden = mode !== 'toc';
  if ($('hr-panel-clusters')) $('hr-panel-clusters').hidden = mode !== 'clusters';
  if (mode === 'toc') loadMasterToc();
  else if (mode === 'clusters') loadClusterAudit();
  else if (!state.highriseData) loadHighRise();
}

document.querySelectorAll('.hr-mode-tab').forEach((btn) => btn.addEventListener('click', () => {
  if (btn.dataset.hrmode === 'toc') {
    state.tocSpaceId = '';
    state.tocOffset = 0;
  }
  switchHighRiseMode(btn.dataset.hrmode);
}));

async function loadMasterToc() {
  const wrap = $('toc-table-wrap');
  const meta = $('toc-meta');
  if (meta) meta.textContent = 'Querying Front Desk Master TOC…';
  const params = new URLSearchParams({
    q: ($('toc-search')?.value || '').trim(),
    floor_id: $('toc-floor')?.value || 'ALL',
    space_id: state.tocSpaceId || '',
    source: $('toc-source')?.value || 'all',
    basement: $('toc-basement')?.value || 'all',
    bucket: $('toc-bucket')?.value || '',
    limit: String(state.tocLimit),
    offset: String(state.tocOffset),
  });
  try {
    const res = await api(`/api/libbyhd/toc?${params.toString()}`);
    const s = res.summary || {};

    // Populate Drive Cluster dropdown once
    const bSel = $('toc-bucket');
    if (bSel && bSel.options.length <= 1 && (res.top_buckets || []).length) {
      for (const b of res.top_buckets) {
        const opt = document.createElement('option');
        opt.value = b.name;
        opt.textContent = `${b.name} (${b.count.toLocaleString()})`;
        bSel.appendChild(opt);
      }
    }

    if (meta) {
      meta.innerHTML = `Showing <strong>${(res.items || []).length}</strong> of <strong>${(s.filtered_total ?? 0).toLocaleString()}</strong> matches · Total Master TOC: <strong>${(s.total_items ?? 0).toLocaleString()}</strong> (${(s.drive_files ?? 0).toLocaleString()} Drive files, ${(s.drive_folders ?? 0).toLocaleString()} folders, ${(s.obsidian_notes ?? 0).toLocaleString()} Obsidian notes · ${(s.basement_count ?? 0).toLocaleString()} in Basement B1)${state.tocSpaceId ? ` · <button class="mini-btn" id="toc-clear-space" style="padding:2px 7px;">Clear Space Filter ×</button>` : ''}`;
      $('toc-clear-space')?.addEventListener('click', () => { state.tocSpaceId = ''; state.tocOffset = 0; loadMasterToc(); });
    }

    const fmtSize = (b) => (b > 1048576 ? `${(b / 1048576).toFixed(1)} MB` : b > 0 ? `${Math.max(1, Math.round(b / 1024))} KB` : '—');
    const iconFor = (src) => (src === 'obsidian_note' ? '📝' : src === 'drive_folder' ? '📁' : src === 'audio' ? '🎙' : src === 'photo' ? '📸' : src === 'video' ? '🎬' : '📄');

    if (wrap) {
      const rowsHtml = (res.items || []).map((it) => `
        <tr>
          <td><strong>${iconFor(it.source)} ${esc(it.name)}</strong><div class="toc-path" title="${esc(it.path)}">${esc(it.path)}</div></td>
          <td><span class="hr-floor-code">${esc(it.floor_code)}</span> <span class="muted">${esc(it.space_name)}</span></td>
          <td><code>${esc(it.ext || it.source)}</code></td>
          <td>${fmtSize(it.size_bytes)}</td>
          <td>${(it.tags || []).slice(0, 3).map((t) => `<span class="hr-tag">#${esc(t)}</span>`).join('')}</td>
          <td><button class="mini-btn toc-open-btn" data-src="${esc(it.source)}" data-path="${esc(it.path)}">${it.source === 'audio' ? '▶ Play' : 'Open'}</button></td>
        </tr>`).join('');
      wrap.innerHTML = `<table class="toc-table">
        <thead><tr><th>File / Folder / Note / Audio / Photo</th><th>Floor &amp; Space</th><th>Type</th><th>Size</th><th>Tags</th><th></th></tr></thead>
        <tbody>${rowsHtml || '<tr><td colspan="6" class="muted">No items matched that filter.</td></tr>'}</tbody>
      </table>`;
      wrap.querySelectorAll('.toc-open-btn').forEach((btn) => btn.addEventListener('click', () => {
        if (btn.dataset.src === 'obsidian_note') openNote(btn.dataset.path);
        else if (btn.dataset.src === 'drive_folder') runOpenAction({ type: 'open_drive', path: btn.dataset.path, query: '' });
        else if (btn.dataset.src === 'photo' || btn.dataset.src === 'audio') window.open(`/api/libbyhd/media/preview?path=${encodeURIComponent(btn.dataset.path)}`, '_blank', 'noopener');
        else if (btn.dataset.src === 'video') toast('Video archived in Cold Storage B2 (off-USB).');
        else runOpenAction({ type: 'preview_drive_file', path: btn.dataset.path });
      }));
    }

    const pInfo = $('toc-page-info');
    const total = s.filtered_total || 0;
    const start = total ? state.tocOffset + 1 : 0;
    const end = Math.min(total, state.tocOffset + (res.items || []).length);
    if (pInfo) pInfo.textContent = `${start.toLocaleString()}–${end.toLocaleString()} of ${total.toLocaleString()}`;
    if ($('toc-prev')) $('toc-prev').disabled = state.tocOffset <= 0;
    if ($('toc-next')) $('toc-next').disabled = end >= total;
  } catch (err) {
    if (meta) meta.textContent = err.message;
  }
}

let _tocDebounce = null;
$('toc-search')?.addEventListener('input', () => {
  clearTimeout(_tocDebounce);
  _tocDebounce = setTimeout(() => { state.tocOffset = 0; loadMasterToc(); }, 220);
});
['toc-floor', 'toc-source', 'toc-basement', 'toc-bucket'].forEach((id) => {
  $(id)?.addEventListener('change', () => { state.tocOffset = 0; loadMasterToc(); });
});
$('toc-prev')?.addEventListener('click', () => { state.tocOffset = Math.max(0, state.tocOffset - state.tocLimit); loadMasterToc(); });
$('toc-next')?.addEventListener('click', () => { state.tocOffset += state.tocLimit; loadMasterToc(); });
$('toc-open-md')?.addEventListener('click', () => openNote('00_HOME/MASTER_TOC.md'));

async function loadClusterAudit() {
  const hero = $('cl-usb-hero');
  const listEl = $('cl-clusters-list');
  const filesEl = $('cl-files-list');
  if (filesEl) filesEl.innerHTML = '<p class="muted">Running exact SHA-256 deduplication across pre-existing clusters…</p>';
  const params = new URLSearchParams({
    cluster: state.clusterSelected || '',
    mode: state.clusterMode || 'unique_only',
    q: (state.clusterQuery || '').trim(),
    limit: '120',
  });
  try {
    const res = await api(`/api/libbyhd/highrise/clusters?${params.toString()}`);
    state.clusterSelected = res.selected_cluster || '';
    const s = res.summary || {};

    if (hero) {
      hero.innerHTML = `
        <div><strong>💾 USB-Ready Condensation Audit:</strong> Raw Drive = <strong>${s.raw_mb} MB</strong> (${(s.total_drive_files || 0).toLocaleString()} files) → Deduplicated Unique Footprint = <strong style="color:var(--teal)">${s.unique_usb_mb} MB</strong> (${(s.unique_content_files || 0).toLocaleString()} unique files)</div>
        <div><span class="hr-stat-pill good"><strong>${s.saved_mb} MB (${s.compression_pct}%)</strong> exact duplicate noise eliminated</span></div>
      `;
    }

    if (listEl) {
      listEl.innerHTML = (res.clusters || []).map((c) => `
        <button class="cl-card${c.name === state.clusterSelected ? ' selected' : ''}" data-cname="${esc(c.name)}">
          <div style="display:flex;justify-content:space-between;gap:6px;align-items:center;">
            <strong>${c.is_basement ? '🗄' : '📁'} ${esc(c.name)}</strong>
            <span class="hr-space-cnt">${c.raw_mb} MB</span>
          </div>
          <div class="cl-card-meta">
            <span style="color:var(--teal)">💎 ${c.unique_only_files.toLocaleString()} unique (${c.unique_only_mb} MB)</span>
            <span>♻ ${c.duplicate_files.toLocaleString()} dupes (${c.duplicate_mb} MB)</span>
          </div>
        </button>`).join('');
      listEl.querySelectorAll('.cl-card').forEach((btn) => btn.addEventListener('click', () => {
        state.clusterSelected = btn.dataset.cname;
        loadClusterAudit();
      }));
    }

    if ($('cl-selected-title')) {
      $('cl-selected-title').textContent = `${state.clusterSelected || 'All Clusters'} (${(res.total_matched || 0).toLocaleString()} shown)`;
    }

    if (filesEl) {
      const items = res.items || [];
      filesEl.innerHTML = items.length ? items.map((it) => `
        <div class="cl-file-row">
          <div class="cl-file-main">
            <strong>${it.is_unique ? '💎' : '♻'} ${esc(it.name)} <span class="muted" style="font-weight:400;">(${it.size_kb} KB · ${esc(it.ext)})</span></strong>
            <div class="toc-path" title="${esc(it.path)}">${esc(it.path)}</div>
            <div style="margin-top:4px;font-size:.82em;">
              Currently: <span class="hr-floor-code">${esc(it.current_floor)}</span>
              → Suggested High-Rise: <strong style="color:var(--teal)">${esc(it.suggested_floor_code)} · ${esc(it.suggested_space_name)}</strong>
              ${it.copy_count > 1 ? `<span class="hr-flag">${it.copy_count} identical copies</span>` : '<span class="hr-tag">unique gem</span>'}
              ${it.promoted ? '<span class="hr-tag">#usb-canonical ✓</span>' : ''}
            </div>
          </div>
          <div class="cl-file-actions">
            <button class="mini-btn cl-preview-btn" data-path="${esc(it.path)}">👁 Preview</button>
            <button class="mini-btn primary cl-promote-btn" data-id="${it.id}" data-floor="${esc(it.suggested_floor_id)}" data-space="${esc(it.suggested_space_id)}"${it.promoted ? ' disabled' : ''}>${it.promoted ? '✓ On Upper Floor' : '⬆ Promote to High-Rise'}</button>
          </div>
        </div>`).join('')
        : '<p class="muted">No files matched in this cluster view.</p>';

      filesEl.querySelectorAll('.cl-preview-btn').forEach((btn) => btn.addEventListener('click', () => {
        runOpenAction({ type: 'preview_drive_file', path: btn.dataset.path });
      }));
      filesEl.querySelectorAll('.cl-promote-btn').forEach((btn) => btn.addEventListener('click', async () => {
        btn.disabled = true;
        try {
          const pr = await api('/api/libbyhd/highrise/promote', {
            method: 'POST',
            body: JSON.stringify({ id: Number(btn.dataset.id), floor_id: btn.dataset.floor, space_id: btn.dataset.space }),
          });
          btn.textContent = `✓ ${pr.floor_code}`;
          toast(`Promoted ${pr.name} → ${pr.floor_code} · ${pr.space_name} (#usb-canonical)`);
          state.highriseData = null;
        } catch (err) {
          toast(err.message);
          btn.disabled = false;
        }
      }));
    }
  } catch (err) {
    if (filesEl) filesEl.innerHTML = `<p class="muted">${esc(err.message)}</p>`;
  }
}

document.querySelectorAll('.cl-mode-chip').forEach((btn) => btn.addEventListener('click', () => {
  document.querySelectorAll('.cl-mode-chip').forEach((x) => x.classList.toggle('active', x === btn));
  state.clusterMode = btn.dataset.clmode || 'unique_only';
  loadClusterAudit();
}));
let _clDebounce = null;
$('cl-file-search')?.addEventListener('input', (e) => {
  state.clusterQuery = e.target.value || '';
  clearTimeout(_clDebounce);
  _clDebounce = setTimeout(loadClusterAudit, 220);
});

$('hr-ingest-btn')?.addEventListener('click', async () => {
  const btn = $('hr-ingest-btn');
  if (btn) { btn.disabled = true; btn.textContent = '⏳ Ingesting All Drive & Vault…'; }
  try {
    const res = await api('/api/libbyhd/highrise/ingest?vector_sync=true', { method: 'POST' });
    const c = res.counts || {};
    toast(`Indexed ${(c.total_items || 0).toLocaleString()} items (${(c.drive_files || 0).toLocaleString()} Drive files, ${(c.drive_folders || 0).toLocaleString()} folders) in ${res.elapsed_seconds}s!`);
    state.highriseData = null;
    loadVaultTree();
    await loadHighRise(true);
    if (state.hrMode === 'toc') loadMasterToc();
    else if (state.hrMode === 'clusters') loadClusterAudit();
  } catch (err) {
    toast(err.message);
  } finally {
    if (btn) { btn.disabled = false; btn.textContent = '⚡ Re-Ingest Drive + Photos'; }
  }
});

$('hr-stage-ocr-btn')?.addEventListener('click', async () => {
  const btn = $('hr-stage-ocr-btn');
  if (btn) btn.disabled = true;
  try {
    const res = await api('/api/libbyhd/highrise/photos/stage-ocr?batch=150', { method: 'POST' });
    toast(`Started staging & RapidOCR for ${res.total_target || 150} screenshots onto ${res.vault_root}!`);
  } catch (err) {
    toast(err.message);
  } finally {
    if (btn) btn.disabled = false;
  }
});

async function runUsbExport(dryRun) {
  const msg = $('usb-result-msg');
  const excl = $('usb-exclude-kellsie')?.checked !== false;
  if (msg) msg.textContent = dryRun ? 'Calculating Tier-1 USB bundle…' : 'Exporting clean deduplicated USB bundle to E:\\…';
  try {
    const res = await api('/api/libbyhd/highrise/export-usb', {
      method: 'POST',
      body: JSON.stringify({ include_kellsie_private: !excl, dry_run: dryRun }),
    });
    if (msg) {
      msg.innerHTML = dryRun
        ? `Preview: <strong>${res.file_count.toLocaleString()} files (${res.total_mb} MB)</strong> · Skipped ${res.excluded_duplicates.toLocaleString()} dupes, ${res.excluded_kellsie_private.toLocaleString()} Kellsie Private, ${res.excluded_basement.toLocaleString()} Basement`
        : `✓ Exported <strong>${res.file_count.toLocaleString()} files (${res.total_mb} MB)</strong> to <code>${esc(res.output_dir)}</code>`;
    }
    toast(dryRun ? `Tier-1 USB preview: ${res.total_mb} MB (${res.file_count} files)` : `USB Bundle exported to ${res.output_dir}`);
  } catch (err) {
    if (msg) msg.textContent = err.message;
  }
}
$('usb-preview-btn')?.addEventListener('click', () => runUsbExport(true));
$('usb-build-btn')?.addEventListener('click', () => runUsbExport(false));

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
