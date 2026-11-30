// Libby Floating Chat Widget + On-Screen Agent Control + Flag Button
// Shared across all Libby pages via serve_html_with_nonce().
// Reuses the existing Odysseus chat backend (/api/chat_stream, /api/history, /api/sessions,
// /api/session, /api/upload, /api/chat/stop) and currentSessionId.

(() => {
  'use strict';

  if (window.__libbyChatWidgetMounted) return;
  if (window.self !== window.top) return;
  window.__libbyChatWidgetMounted = true;

  const STATE_KEY = 'libby-chat-widget-state-v1';
  const SESSION_KEY = 'currentSessionId';
  const TOGGLES_KEY = 'odysseus-toggles';
  const DEFAULT_CHAT_KEY = 'odysseus-default-chat-cache';
  const SELECTED_MODEL_KEY = 'odysseus-selected-model';
  const HTML2CANVAS_CDN = 'https://cdn.jsdelivr.net/npm/html2canvas@1.4.1/dist/html2canvas.min.js';

  const DOCK_W = 56;
  const DOCK_H = 108; // 42px flag + 10px gap + 56px chat icon
  const EDGE_MARGIN = 16;
  const DEFAULT_W = 380;
  const DEFAULT_H = 560;
  const MIN_W = 320;
  const MIN_H = 400;
  const PHONE_BP = 640;
  const DRAG_THRESHOLD = 6;

  const TOOL_MODAL_IDS = [
    'doclib-modal',
    'gallery-modal',
    'notes-modal',
    'calendar-modal',
    'email-lib-modal',
    'tasks-modal',
    'memory-modal',
    'cookbook-modal',
  ];

  const SECRET_FIELD_RE = /password|passwd|api[-_ ]?key|secret|token|passphrase|credential|auth[-_ ]?key|client[-_ ]?secret/i;
  const SECRET_VALUE_RE = /^(?:sk-|sk-ant-|GOCSPX-|AIza[0-9A-Za-z_-]{10,}|ghp_|gho_|xoxb-|xoxp-)/;
  const RISKY_ACTION_RE = /\b(delete|remove|trash|purge|erase|send|email|mail|export|share|publish|settings|approved folders|confirm|approve|commit)\b/i;

  /* ---------- Safe localStorage Helpers ---------- */
  function lsGet(key, fallback = null) {
    try {
      const val = window.localStorage.getItem(key);
      return val === null ? fallback : val;
    } catch (_) {
      return fallback;
    }
  }
  function lsSet(key, val) {
    try { window.localStorage.setItem(key, val); } catch (_) {}
  }
  function lsGetJSON(key, fallback) {
    try {
      const raw = window.localStorage.getItem(key);
      return raw === null ? fallback : JSON.parse(raw);
    } catch (_) {
      return fallback;
    }
  }
  function lsSetJSON(key, obj) {
    try { window.localStorage.setItem(key, JSON.stringify(obj)); } catch (_) {}
  }

  function esc(str) {
    return String(str ?? '').replace(/[&<>"']/g, (c) => (
      { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]
    ));
  }

  function clamp(n, min, max) { return Math.max(min, Math.min(max, n)); }
  function isPhone() { return window.innerWidth < PHONE_BP; }
  function sleep(ms) { return new Promise((r) => setTimeout(r, ms)); }

  /* ---------- Visibility: Hide Chat Icon on Full Chat Page (`/`), Keep Flag Everywhere ---------- */
  function isToolModalVisible() {
    for (const id of TOOL_MODAL_IDS) {
      const el = document.getElementById(id);
      if (!el || el.hidden) continue;
      const st = window.getComputedStyle(el);
      if (st.display !== 'none' && st.visibility !== 'hidden' && Number(st.opacity) > 0) return true;
    }
    return false;
  }

  function isFullChatPage() {
    const path = (window.location.pathname || '/').replace(/\/+$/, '') || '/';
    return (path === '/' || path === '/chat') && !isToolModalVisible();
  }

  function isExcludedPage() {
    const path = (window.location.pathname || '/').replace(/\/+$/, '') || '/';
    return path === '/login' || path.startsWith('/share/');
  }

  /* ---------- State ---------- */
  function loadState() {
    const saved = lsGetJSON(STATE_KEY, {}) || {};
    return {
      open: Boolean(saved.open),
      iconX: typeof saved.iconX === 'number' ? saved.iconX : null,
      iconY: typeof saved.iconY === 'number' ? saved.iconY : null,
      iconSide: saved.iconSide === 'left' ? 'left' : 'right',
      winX: typeof saved.winX === 'number' ? saved.winX : null,
      winY: typeof saved.winY === 'number' ? saved.winY : null,
      winW: typeof saved.winW === 'number' ? saved.winW : DEFAULT_W,
      winH: typeof saved.winH === 'number' ? saved.winH : DEFAULT_H,
      unread: Boolean(saved.unread),
      fast: Boolean(saved.fast),
    };
  }

  const state = loadState();
  let sessionId = null;
  let sessionModel = '';
  let sessionName = '';
  let messages = [];
  let pendingFiles = [];
  let streaming = false;
  let activeAbort = null;
  let historyLoadedFor = null;
  let agentRunning = false;
  let agentStopRequested = false;

  function persistState() {
    lsSetJSON(STATE_KEY, {
      open: state.open,
      iconX: state.iconX,
      iconY: state.iconY,
      iconSide: state.iconSide,
      winX: state.winX,
      winY: state.winY,
      winW: state.winW,
      winH: state.winH,
      unread: state.unread,
      fast: state.fast,
    });
  }

  /* ---------- Lightweight Markdown Renderer ---------- */
  function renderContent(text) {
    const clean = String(text || '')
      .replace(/<think>[\s\S]*?<\/think>/gi, '')
      .replace(/```libby-actions[\s\S]*?```/gi, '')
      .trim();
    if (!clean) return '';
    const lines = clean.replace(/\r\n/g, '\n').split('\n');
    let html = '';
    let inCode = false;
    let inList = false;

    const inline = (s) => {
      let out = esc(s);
      out = out.replace(/`([^`]+)`/g, '<code>$1</code>');
      out = out.replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>');
      out = out.replace(/\*([^*]+)\*/g, '<em>$1</em>');
      out = out.replace(
        /\[([^\]]+)\]\((https?:\/\/[^)\s]+)\)/g,
        '<a href="$2" target="_blank" rel="noopener noreferrer" style="color:var(--lw-teal);text-decoration:underline;">$1</a>',
      );
      return out;
    };
    const closeList = () => { if (inList) { html += '</ul>'; inList = false; } };

    for (const line of lines) {
      if (line.trim().startsWith('```')) {
        closeList();
        if (!inCode) { html += '<pre><code>'; inCode = true; }
        else { html += '</code></pre>'; inCode = false; }
        continue;
      }
      if (inCode) { html += `${esc(line)}\n`; continue; }
      const li = line.match(/^\s*[-*]\s+(.+)$/);
      if (li) {
        if (!inList) { html += '<ul>'; inList = true; }
        html += `<li>${inline(li[1])}</li>`;
        continue;
      }
      closeList();
      if (line.trim()) html += `<p>${inline(line)}</p>`;
    }
    closeList();
    if (inCode) html += '</code></pre>';
    return html;
  }

  function extractTextFromContent(content) {
    if (typeof content === 'string') return content;
    if (Array.isArray(content)) {
      return content.map((p) => (p && typeof p.text === 'string' ? p.text : '')).filter(Boolean).join('\n');
    }
    return '';
  }

  /* ---------- Build Shared Overlay DOM ---------- */
  const root = document.createElement('div');
  root.className = 'libby-cw-root';
  root.id = 'libby-chat-widget-root';
  root.innerHTML = `
    <div class="libby-cw-dock" id="libby-cw-dock">
      <button type="button" class="libby-cw-flag-btn" id="libby-cw-flag-btn" aria-label="Flag bug or change" title="Flag a bug, change, or idea (Ctrl+Shift+F)">🚩</button>
      <button type="button" class="libby-cw-fab" id="libby-cw-fab" aria-label="Open Libby chat" aria-expanded="false" aria-controls="libby-cw-win">
        <img src="/static/libby/libby-mark.svg" alt="" width="34" height="34">
        <span class="libby-cw-unread" id="libby-cw-unread" aria-label="Unread reply" hidden></span>
      </button>
    </div>

    <section class="libby-cw-win" id="libby-cw-win" role="dialog" aria-label="Libby chat" aria-modal="false" hidden>
      <div class="libby-cw-sheet-handle" id="libby-cw-sheet-handle" aria-hidden="true">
        <span class="libby-cw-sheet-pill"></span>
      </div>
      <header class="libby-cw-header" id="libby-cw-header">
        <div class="libby-cw-brand">
          <img src="/static/libby/libby-mark.svg" alt="" width="28" height="28">
          <div class="libby-cw-title-wrap">
            <span class="libby-cw-title">Libby</span>
            <span class="libby-cw-sub" id="libby-cw-sub"></span>
          </div>
        </div>
        <div class="libby-cw-controls">
          <button type="button" class="libby-cw-fast-btn" id="libby-cw-fast" aria-pressed="false" title="Toggle fast on-screen agent actions">Fast</button>
          <a class="libby-cw-ctrl-btn" href="/chat" title="Open full chat page" aria-label="Open full chat page">↗</a>
          <button type="button" class="libby-cw-ctrl-btn" id="libby-cw-collapse" title="Collapse chat (Esc)" aria-label="Collapse chat">&minus;</button>
          <button type="button" class="libby-cw-ctrl-btn" id="libby-cw-close" title="Close to icon (Esc)" aria-label="Close to icon">&times;</button>
        </div>
      </header>

      <div class="libby-cw-messages" id="libby-cw-messages" aria-live="polite"></div>

      <div class="libby-cw-drop-banner" id="libby-cw-drop-banner" hidden>Drop file to attach to Libby chat</div>
      <div class="libby-cw-files" id="libby-cw-files"></div>

      <form class="libby-cw-composer" id="libby-cw-form">
        <textarea class="libby-cw-input" id="libby-cw-input" rows="2" placeholder="Message Libby…"></textarea>
        <div class="libby-cw-bar">
          <div class="libby-cw-bar-left">
            <button type="button" class="libby-cw-tool-btn" id="libby-cw-voice" title="Hands-free voice input" aria-pressed="false">🎙</button>
            <button type="button" class="libby-cw-tool-btn" id="libby-cw-proof" title="Find primary source proof">Proof</button>
            <label class="libby-cw-attach-btn" title="Attach file">
              Attach
              <input type="file" id="libby-cw-file-input" multiple hidden>
            </label>
          </div>
          <button type="submit" class="libby-cw-send-btn" id="libby-cw-send">Send</button>
        </div>
      </form>
      <div class="libby-cw-resize" id="libby-cw-resize" title="Drag to resize" aria-hidden="true"></div>
    </section>

    <!-- Part 2: Animated On-Screen Libby Pointer, Highlight Ring & Caption -->
    <div class="libby-cw-pointer" id="libby-cw-pointer" hidden aria-hidden="true">
      <svg viewBox="0 0 28 28" width="28" height="28" fill="none">
        <path d="M4 3L23 12L14 15L11 24L4 3Z" fill="#e8b25c" stroke="#11141b" stroke-width="2" stroke-linejoin="round"/>
      </svg>
    </div>
    <div class="libby-cw-ring" id="libby-cw-ring" hidden aria-hidden="true"></div>
    <div class="libby-cw-caption" id="libby-cw-caption" hidden aria-live="polite"></div>

    <!-- Part 3: Flag Mode Overlay -->
    <div class="libby-cw-flag-bar" id="libby-cw-flag-bar" hidden role="region" aria-label="Flag picker">
      <span>🚩 Click any element to flag it</span>
      <button type="button" class="libby-cw-btn-confirm" id="libby-cw-flag-whole">Whole page</button>
      <button type="button" class="libby-cw-btn-cancel" id="libby-cw-flag-cancel">Cancel</button>
    </div>
    <div class="libby-cw-flag-hover" id="libby-cw-flag-hover" hidden aria-hidden="true"></div>
    <div class="libby-cw-flag-popover" id="libby-cw-flag-popover" hidden role="dialog" aria-label="Save feedback flag">
      <div class="libby-cw-flag-pop-head">
        <strong>Flag for Claude &amp; Gemini</strong>
        <button type="button" class="libby-cw-ctrl-btn" id="libby-cw-flag-pop-close" aria-label="Close">&times;</button>
      </div>
      <div class="libby-cw-flag-target" id="libby-cw-flag-target">Whole page</div>
      <div class="libby-cw-kind-row" role="radiogroup" aria-label="Flag kind">
        <button type="button" class="libby-cw-kind-btn active" data-kind="Bug">Bug</button>
        <button type="button" class="libby-cw-kind-btn" data-kind="Change">Change</button>
        <button type="button" class="libby-cw-kind-btn" data-kind="Idea">Idea</button>
      </div>
      <textarea class="libby-cw-flag-note" id="libby-cw-flag-note" placeholder="What should be fixed, changed, or improved here?"></textarea>
      <div class="libby-cw-confirm-btns">
        <button type="button" class="libby-cw-btn-confirm" id="libby-cw-flag-save">Save Flag</button>
        <button type="button" class="libby-cw-btn-cancel" id="libby-cw-flag-pop-cancel">Cancel</button>
      </div>
    </div>
    <div class="libby-cw-flag-marker" id="libby-cw-flag-marker" hidden role="status"></div>
  `;

  const dock = root.querySelector('#libby-cw-dock');
  const flagBtn = root.querySelector('#libby-cw-flag-btn');
  const fab = root.querySelector('#libby-cw-fab');
  const unreadDot = root.querySelector('#libby-cw-unread');
  const win = root.querySelector('#libby-cw-win');
  const sheetHandle = root.querySelector('#libby-cw-sheet-handle');
  const header = root.querySelector('#libby-cw-header');
  const subEl = root.querySelector('#libby-cw-sub');
  const fastBtn = root.querySelector('#libby-cw-fast');
  const collapseBtn = root.querySelector('#libby-cw-collapse');
  const closeBtn = root.querySelector('#libby-cw-close');
  const msgListEl = root.querySelector('#libby-cw-messages');
  const dropBanner = root.querySelector('#libby-cw-drop-banner');
  const filesEl = root.querySelector('#libby-cw-files');
  const form = root.querySelector('#libby-cw-form');
  const input = root.querySelector('#libby-cw-input');
  const fileInput = root.querySelector('#libby-cw-file-input');
  const voiceBtn = root.querySelector('#libby-cw-voice');
  const proofBtn = root.querySelector('#libby-cw-proof');
  const sendBtn = root.querySelector('#libby-cw-send');
  const resizeHandle = root.querySelector('#libby-cw-resize');

  const pointerEl = root.querySelector('#libby-cw-pointer');
  const ringEl = root.querySelector('#libby-cw-ring');
  const captionEl = root.querySelector('#libby-cw-caption');

  const flagBar = root.querySelector('#libby-cw-flag-bar');
  const flagWholeBtn = root.querySelector('#libby-cw-flag-whole');
  const flagCancelBtn = root.querySelector('#libby-cw-flag-cancel');
  const flagHoverEl = root.querySelector('#libby-cw-flag-hover');
  const flagPopover = root.querySelector('#libby-cw-flag-popover');
  const flagTargetEl = root.querySelector('#libby-cw-flag-target');
  const flagNoteEl = root.querySelector('#libby-cw-flag-note');
  const flagSaveBtn = root.querySelector('#libby-cw-flag-save');
  const flagPopClose = root.querySelector('#libby-cw-flag-pop-close');
  const flagPopCancel = root.querySelector('#libby-cw-flag-pop-cancel');
  const flagMarkerEl = root.querySelector('#libby-cw-flag-marker');

  /* ---------- Geometry & Clamping ---------- */
  function applyDockPosition({ snap = false } = {}) {
    const vw = window.innerWidth;
    const vh = window.innerHeight;
    let x = state.iconX;
    let y = state.iconY;
    if (x === null || y === null) {
      x = state.iconSide === 'left' ? EDGE_MARGIN : vw - DOCK_W - EDGE_MARGIN;
      y = vh - DOCK_H - EDGE_MARGIN - 4;
    } else if (snap) {
      const center = x + DOCK_W / 2;
      state.iconSide = center < vw / 2 ? 'left' : 'right';
      x = state.iconSide === 'left' ? EDGE_MARGIN : vw - DOCK_W - EDGE_MARGIN;
    }
    x = clamp(x, EDGE_MARGIN, Math.max(EDGE_MARGIN, vw - DOCK_W - EDGE_MARGIN));
    y = clamp(y, EDGE_MARGIN, Math.max(EDGE_MARGIN, vh - DOCK_H - EDGE_MARGIN));
    state.iconX = x;
    state.iconY = y;

    dock.classList.toggle('libby-cw-snapping', snap);
    dock.style.left = `${Math.round(x)}px`;
    dock.style.top = `${Math.round(y)}px`;
  }

  function applyWindowGeometry() {
    if (isPhone()) {
      win.style.left = '';
      win.style.top = '';
      win.style.width = '';
      win.style.height = '';
      return;
    }
    const vw = window.innerWidth;
    const vh = window.innerHeight;
    const w = clamp(state.winW || DEFAULT_W, MIN_W, Math.max(MIN_W, vw - EDGE_MARGIN * 2));
    const h = clamp(state.winH || DEFAULT_H, MIN_H, Math.max(MIN_H, vh - EDGE_MARGIN * 2));
    let x = state.winX;
    let y = state.winY;
    if (x === null || y === null) {
      x = vw - w - EDGE_MARGIN;
      y = vh - h - EDGE_MARGIN;
    }
    x = clamp(x, 8, Math.max(8, vw - w - 8));
    y = clamp(y, 8, Math.max(8, vh - h - 8));
    state.winW = w;
    state.winH = h;
    state.winX = x;
    state.winY = y;

    win.style.width = `${Math.round(w)}px`;
    win.style.height = `${Math.round(h)}px`;
    win.style.left = `${Math.round(x)}px`;
    win.style.top = `${Math.round(y)}px`;
  }

  function renderUnread() {
    unreadDot.hidden = !state.unread || state.open;
  }

  function renderFast() {
    fastBtn.classList.toggle('active', state.fast);
    fastBtn.setAttribute('aria-pressed', state.fast ? 'true' : 'false');
    pointerEl.classList.toggle('fast', state.fast);
  }

  function setOpen(nextOpen, { focusInput = false } = {}) {
    if (nextOpen && isFullChatPage()) return;
    state.open = Boolean(nextOpen);
    if (state.open) {
      state.unread = false;
      applyWindowGeometry();
    } else {
      applyDockPosition({ snap: true });
    }
    win.hidden = !state.open;
    fab.hidden = state.open || isFullChatPage();
    fab.setAttribute('aria-expanded', state.open ? 'true' : 'false');
    renderUnread();
    persistState();

    if (state.open) {
      ensureSessionAndHistory();
      if (focusInput) requestAnimationFrame(() => input.focus());
    }
  }

  /* ---------- Dragging: Stacked Dock (Flag + Chat Icon Move Together & Snap to Side Edge) ---------- */
  (function wireDockDrag() {
    let pointerId = null;
    let downTarget = null;
    let startX = 0;
    let startY = 0;
    let origX = 0;
    let origY = 0;
    let moved = false;

    dock.addEventListener('pointerdown', (e) => {
      if (e.button !== undefined && e.button !== 0) return;
      pointerId = e.pointerId;
      downTarget = e.target.closest('button');
      startX = e.clientX;
      startY = e.clientY;
      origX = state.iconX ?? dock.getBoundingClientRect().left;
      origY = state.iconY ?? dock.getBoundingClientRect().top;
      moved = false;
      dock.classList.remove('libby-cw-snapping');
      try { dock.setPointerCapture(pointerId); } catch (_) {}
    });

    dock.addEventListener('pointermove', (e) => {
      if (pointerId === null || e.pointerId !== pointerId) return;
      const dx = e.clientX - startX;
      const dy = e.clientY - startY;
      if (!moved && Math.hypot(dx, dy) >= DRAG_THRESHOLD) {
        moved = true;
        dock.classList.add('libby-cw-dragging');
      }
      if (!moved) return;
      const vw = window.innerWidth;
      const vh = window.innerHeight;
      state.iconX = clamp(origX + dx, 8, Math.max(8, vw - DOCK_W - 8));
      state.iconY = clamp(origY + dy, 8, Math.max(8, vh - DOCK_H - 8));
      dock.style.left = `${Math.round(state.iconX)}px`;
      dock.style.top = `${Math.round(state.iconY)}px`;
    });

    function endDockDrag(e) {
      if (pointerId === null || e.pointerId !== pointerId) return;
      const wasMoved = moved;
      const targetBtn = downTarget;
      pointerId = null;
      downTarget = null;
      moved = false;
      dock.classList.remove('libby-cw-dragging');
      try { dock.releasePointerCapture(e.pointerId); } catch (_) {}
      if (wasMoved) {
        applyDockPosition({ snap: true });
        persistState();
      } else if (targetBtn === fab) {
        setOpen(true, { focusInput: true });
      } else if (targetBtn === flagBtn) {
        toggleFlagPicker();
      }
    }

    dock.addEventListener('pointerup', endDockDrag);
    dock.addEventListener('pointercancel', endDockDrag);
    fab.addEventListener('keydown', (e) => {
      if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); setOpen(true, { focusInput: true }); }
    });
    flagBtn.addEventListener('keydown', (e) => {
      if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); toggleFlagPicker(); }
    });
  })();

  /* ---------- Dragging: Open Desktop Window Header ---------- */
  (function wireHeaderDrag() {
    let pointerId = null;
    let startX = 0;
    let startY = 0;
    let origX = 0;
    let origY = 0;

    header.addEventListener('pointerdown', (e) => {
      if (isPhone() || e.target.closest('button, a')) return;
      if (e.button !== undefined && e.button !== 0) return;
      pointerId = e.pointerId;
      startX = e.clientX;
      startY = e.clientY;
      const rect = win.getBoundingClientRect();
      origX = rect.left;
      origY = rect.top;
      win.classList.add('libby-cw-dragging');
      try { header.setPointerCapture(pointerId); } catch (_) {}
    });

    header.addEventListener('pointermove', (e) => {
      if (pointerId === null || e.pointerId !== pointerId) return;
      const rect = win.getBoundingClientRect();
      state.winX = clamp(origX + (e.clientX - startX), 8, Math.max(8, window.innerWidth - rect.width - 8));
      state.winY = clamp(origY + (e.clientY - startY), 8, Math.max(8, window.innerHeight - rect.height - 8));
      win.style.left = `${Math.round(state.winX)}px`;
      win.style.top = `${Math.round(state.winY)}px`;
    });

    function endHeader(e) {
      if (pointerId === null || e.pointerId !== pointerId) return;
      pointerId = null;
      win.classList.remove('libby-cw-dragging');
      try { header.releasePointerCapture(e.pointerId); } catch (_) {}
      persistState();
    }
    header.addEventListener('pointerup', endHeader);
    header.addEventListener('pointercancel', endHeader);
  })();

  /* ---------- Phone Bottom-Sheet Swipe Handle ---------- */
  (function wireSheetSwipe() {
    let pointerId = null;
    let startY = 0;
    let deltaY = 0;

    sheetHandle.addEventListener('pointerdown', (e) => {
      if (!isPhone()) return;
      pointerId = e.pointerId;
      startY = e.clientY;
      deltaY = 0;
      try { sheetHandle.setPointerCapture(pointerId); } catch (_) {}
    });
    sheetHandle.addEventListener('pointermove', (e) => {
      if (pointerId === null || e.pointerId !== pointerId) return;
      deltaY = Math.max(0, e.clientY - startY);
      win.style.transform = `translateY(${deltaY}px)`;
    });
    function endSheet(e) {
      if (pointerId === null || e.pointerId !== pointerId) return;
      pointerId = null;
      try { sheetHandle.releasePointerCapture(e.pointerId); } catch (_) {}
      win.style.transform = '';
      if (deltaY > 90) setOpen(false);
    }
    sheetHandle.addEventListener('pointerup', endSheet);
    sheetHandle.addEventListener('pointercancel', endSheet);
  })();

  /* ---------- Corner Resize Grip (Min 320 x 400) ---------- */
  (function wireResize() {
    let pointerId = null;
    let startX = 0;
    let startY = 0;
    let origW = DEFAULT_W;
    let origH = DEFAULT_H;

    resizeHandle.addEventListener('pointerdown', (e) => {
      if (isPhone() || (e.button !== undefined && e.button !== 0)) return;
      e.stopPropagation();
      pointerId = e.pointerId;
      startX = e.clientX;
      startY = e.clientY;
      const rect = win.getBoundingClientRect();
      origW = rect.width;
      origH = rect.height;
      try { resizeHandle.setPointerCapture(pointerId); } catch (_) {}
    });
    resizeHandle.addEventListener('pointermove', (e) => {
      if (pointerId === null || e.pointerId !== pointerId) return;
      const rect = win.getBoundingClientRect();
      state.winW = clamp(origW + (e.clientX - startX), MIN_W, Math.max(MIN_W, window.innerWidth - rect.left - 8));
      state.winH = clamp(origH + (e.clientY - startY), MIN_H, Math.max(MIN_H, window.innerHeight - rect.top - 8));
      win.style.width = `${Math.round(state.winW)}px`;
      win.style.height = `${Math.round(state.winH)}px`;
    });
    function endResize(e) {
      if (pointerId === null || e.pointerId !== pointerId) return;
      pointerId = null;
      try { resizeHandle.releasePointerCapture(e.pointerId); } catch (_) {}
      persistState();
    }
    resizeHandle.addEventListener('pointerup', endResize);
    resizeHandle.addEventListener('pointercancel', endResize);
  })();

  /* ---------- Header Controls & Keyboard Shortcuts ---------- */
  fastBtn.addEventListener('click', () => {
    state.fast = !state.fast;
    renderFast();
    persistState();
  });
  collapseBtn.addEventListener('click', () => { setOpen(false); fab.focus(); });
  closeBtn.addEventListener('click', () => { setOpen(false); fab.focus(); });

  document.addEventListener('keydown', (e) => {
    if (root.hidden) return;
    if (e.key === 'Escape') {
      if (flagState.picking || !flagPopover.hidden) {
        e.preventDefault();
        closeFlagUI();
        return;
      }
      if (state.open) {
        e.preventDefault();
        setOpen(false);
        fab.focus();
        return;
      }
    }
    if ((e.ctrlKey || e.metaKey) && e.shiftKey && e.key.toLowerCase() === 'f') {
      e.preventDefault();
      toggleFlagPicker();
      return;
    }
    if ((e.ctrlKey || e.metaKey) && e.key === '/') {
      if (isFullChatPage()) return;
      e.preventDefault();
      if (!state.open) setOpen(true, { focusInput: true });
      else input.focus();
    }
  });

  /* ---------- Part 2: On-Screen Watchable Agent Tools (Inside Libby Only) ---------- */
  function isWidgetElement(el) {
    return !!(el && root.contains(el));
  }

  function isElementVisible(el) {
    if (!el || isWidgetElement(el)) return false;
    const rect = el.getBoundingClientRect();
    if (rect.width <= 0 || rect.height <= 0) return false;
    const st = window.getComputedStyle(el);
    return st.display !== 'none' && st.visibility !== 'hidden' && Number(st.opacity) > 0;
  }

  function getAccessibleName(el) {
    if (!el) return '';
    return (
      el.getAttribute('aria-label')
      || el.getAttribute('title')
      || el.getAttribute('placeholder')
      || (el.innerText || el.textContent || '').replace(/\s+/g, ' ').trim()
    ).slice(0, 120);
  }

  function isSecretField(el) {
    if (!el) return false;
    if (String(el.type || '').toLowerCase() === 'password') return true;
    const hint = [
      el.name,
      el.id,
      el.getAttribute('aria-label'),
      el.getAttribute('placeholder'),
      el.getAttribute('autocomplete'),
      el.getAttribute('data-libby-id'),
    ].filter(Boolean).join(' ');
    return SECRET_FIELD_RE.test(hint);
  }

  function findTargetElement(target) {
    const q = String(target || '').trim();
    if (!q) return null;
    // 1. Exact data-libby-id match
    const byId = document.querySelector(`[data-libby-id="${CSS.escape(q)}"]`);
    if (byId && isElementVisible(byId)) return byId;

    // 2. Exact or partial accessible name match among visible interactive elements
    const qLow = q.toLowerCase();
    const candidates = Array.from(document.querySelectorAll('button, a, input, textarea, select, [role="button"], [role="tab"], [data-libby-id]'))
      .filter(isElementVisible);
    const exact = candidates.find((el) => getAccessibleName(el).toLowerCase() === qLow);
    if (exact) return exact;
    return candidates.find((el) => getAccessibleName(el).toLowerCase().includes(qLow)) || null;
  }

  function readPageSnapshot() {
    const elements = Array.from(document.querySelectorAll('button, a, input, textarea, select, [role="button"], [role="tab"], [data-libby-id]'))
      .filter(isElementVisible)
      .slice(0, 80)
      .map((el) => ({
        libby_id: el.getAttribute('data-libby-id') || '',
        name: getAccessibleName(el),
        tag: el.tagName.toLowerCase(),
        role: el.getAttribute('role') || '',
        type: el.type || '',
        is_secret: isSecretField(el),
      }));
    const bodyClone = document.body ? document.body.innerText : '';
    const visibleText = String(bodyClone || '').replace(/\s+/g, ' ').trim().slice(0, 2400);
    return {
      route: window.location.pathname + window.location.hash,
      title: document.title,
      visible_text: visibleText,
      elements,
    };
  }

  function appendActionLine(text, { warn = false } = {}) {
    const row = document.createElement('div');
    row.className = `libby-cw-action-line${warn ? ' warn' : ''}`;
    row.textContent = text;
    msgListEl.appendChild(row);
    msgListEl.scrollTop = msgListEl.scrollHeight;
  }

  function askRiskyConfirmation(description) {
    return new Promise((resolve) => {
      const card = document.createElement('div');
      card.className = 'libby-cw-confirm-card';
      card.innerHTML = `
        <div class="libby-cw-confirm-title">Confirm Action</div>
        <div class="libby-cw-confirm-desc">${esc(description)}</div>
        <div class="libby-cw-confirm-btns">
          <button type="button" class="libby-cw-btn-confirm">Confirm</button>
          <button type="button" class="libby-cw-btn-cancel">Cancel</button>
        </div>
      `;
      const finish = (ok) => {
        card.remove();
        resolve(ok);
      };
      card.querySelector('.libby-cw-btn-confirm').addEventListener('click', () => finish(true));
      card.querySelector('.libby-cw-btn-cancel').addEventListener('click', () => finish(false));
      msgListEl.appendChild(card);
      msgListEl.scrollTop = msgListEl.scrollHeight;
    });
  }

  async function logAgentActionRemote(action, target, result) {
    try {
      await fetch('/api/libbyhd/agent-actions/log', {
        method: 'POST',
        credentials: 'same-origin',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          page: window.location.pathname + window.location.hash,
          action,
          target: String(target || ''),
          result: String(result || 'ok'),
        }),
      });
    } catch (_) {}
  }

  async function animatePointerTo(el, caption) {
    if (!el) return;
    el.scrollIntoView({ behavior: state.fast ? 'auto' : 'smooth', block: 'center', inline: 'nearest' });
    await sleep(state.fast ? 80 : 220);
    const rect = el.getBoundingClientRect();
    const cx = rect.left + rect.width / 2;
    const cy = rect.top + rect.height / 2;

    pointerEl.hidden = false;
    pointerEl.style.transform = `translate(${Math.round(cx)}px, ${Math.round(cy)}px)`;

    ringEl.hidden = false;
    ringEl.style.left = `${Math.round(rect.left - 4)}px`;
    ringEl.style.top = `${Math.round(rect.top - 4)}px`;
    ringEl.style.width = `${Math.round(rect.width + 8)}px`;
    ringEl.style.height = `${Math.round(rect.height + 8)}px`;

    captionEl.textContent = caption || '';
    captionEl.hidden = !caption;
    captionEl.style.left = `${Math.round(clamp(rect.left, 12, Math.max(12, window.innerWidth - 260)))}px`;
    captionEl.style.top = `${Math.round(Math.max(12, rect.top - 42))}px`;

    await sleep(state.fast ? 170 : 600);
  }

  function hidePointerOverlay() {
    pointerEl.hidden = true;
    ringEl.hidden = true;
    captionEl.hidden = true;
  }

  function isRiskyStep(step) {
    if (!step) return false;
    if (step.action === 'read_page' || step.action === 'scroll' || step.action === 'navigate') {
      // Navigating to settings isn't destructive, only mutating settings/deleting/sending/exporting/confirming
      return false;
    }
    const blob = `${step.action || ''} ${step.target || ''} ${step.caption || ''} ${step.text || ''}`;
    return RISKY_ACTION_RE.test(blob);
  }

  async function runSingleAgentStep(step) {
    if (agentStopRequested) return { ok: false, stopped: true };
    const action = String(step.action || '').toLowerCase();
    const target = step.target || step.route || '';

    if (action === 'read_page') {
      const snap = readPageSnapshot();
      appendActionLine(`Read page (${snap.elements.length} controls visible)`);
      await logAgentActionRemote('read_page', snap.route, `read ${snap.elements.length} controls`);
      return { ok: true, snapshot: snap };
    }

    if (action === 'navigate') {
      const route = String(step.route || step.target || '').trim();
      if (!route.startsWith('/') || route.startsWith('//')) {
        appendActionLine(`Blocked navigation outside Libby: ${route}`, { warn: true });
        await logAgentActionRemote('navigate', route, 'blocked: outside Libby');
        return { ok: false, error: 'External navigation blocked' };
      }
      const cap = step.caption || `Opening ${route}`;
      captionEl.textContent = cap;
      captionEl.hidden = false;
      captionEl.style.left = `${Math.round(window.innerWidth / 2 - 90)}px`;
      captionEl.style.top = '20px';
      appendActionLine(cap);
      await logAgentActionRemote('navigate', route, 'navigated');
      await sleep(state.fast ? 160 : 500);
      hidePointerOverlay();
      window.location.assign(route);
      return { ok: true };
    }

    if (action === 'scroll') {
      const dir = String(step.direction || step.target || 'down').toLowerCase();
      if (dir === 'up' || dir === 'down' || dir === 'top' || dir === 'bottom') {
        const y = dir === 'top' ? 0 : (dir === 'bottom' ? document.body.scrollHeight : (dir === 'up' ? -420 : 420));
        if (dir === 'top' || dir === 'bottom') window.scrollTo({ top: y, behavior: 'smooth' });
        else window.scrollBy({ top: y, behavior: 'smooth' });
        appendActionLine(`Scrolled ${dir}`);
        await logAgentActionRemote('scroll', dir, 'scrolled');
        await sleep(state.fast ? 150 : 400);
        return { ok: true };
      }
      const el = findTargetElement(target);
      if (!el) {
        appendActionLine(`Could not find “${target}” to scroll to`, { warn: true });
        await logAgentActionRemote('scroll', target, 'not found');
        return { ok: false, error: 'Element not found' };
      }
      await animatePointerTo(el, step.caption || `Scrolling to ${getAccessibleName(el) || target}`);
      hidePointerOverlay();
      appendActionLine(`Scrolled to ${getAccessibleName(el) || target}`);
      await logAgentActionRemote('scroll', target, 'scrolled');
      return { ok: true };
    }

    const el = findTargetElement(target);
    if (!el) {
      appendActionLine(`Could not find “${target}” on this page`, { warn: true });
      await logAgentActionRemote(action, target, 'not found');
      return { ok: false, error: 'Element not found' };
    }
    const label = getAccessibleName(el) || target;

    // Never type passwords, API keys, or secrets!
    if (action === 'fill') {
      const val = String(step.text ?? '');
      if (isSecretField(el) || SECRET_VALUE_RE.test(val.trim())) {
        await animatePointerTo(el, 'Your turn: enter it here');
        el.focus();
        appendActionLine(`Your turn: enter it here (${label}) — Libby never types passwords or API keys.`, { warn: true });
        await logAgentActionRemote('fill', label, 'handed to user (secret field)');
        setTimeout(hidePointerOverlay, 2400);
        return { ok: false, handed_to_user: true };
      }
    }

    // Confirm risky actions before executing
    if (isRiskyStep(step) || RISKY_ACTION_RE.test(label)) {
      const ok = await askRiskyConfirmation(`Allow Libby to ${action} “${label}”?`);
      if (!ok || agentStopRequested) {
        appendActionLine(`Cancelled ${action} on ${label}`, { warn: true });
        await logAgentActionRemote(action, label, 'cancelled by user');
        return { ok: false, cancelled: true };
      }
    }

    if (action === 'click') {
      await animatePointerTo(el, step.caption || `Clicking ${label}`);
      if (agentStopRequested) { hidePointerOverlay(); return { ok: false, stopped: true }; }
      el.click();
      hidePointerOverlay();
      appendActionLine(`Clicked ${label}`);
      await logAgentActionRemote('click', label, 'clicked');
      return { ok: true };
    }

    if (action === 'fill') {
      const val = String(step.text ?? '');
      await animatePointerTo(el, step.caption || `Filling ${label}`);
      if (agentStopRequested) { hidePointerOverlay(); return { ok: false, stopped: true }; }
      el.focus();
      el.value = val;
      el.dispatchEvent(new Event('input', { bubbles: true }));
      el.dispatchEvent(new Event('change', { bubbles: true }));
      hidePointerOverlay();
      appendActionLine(`Filled ${label}`);
      await logAgentActionRemote('fill', label, `filled (${val.length} chars)`);
      return { ok: true };
    }

    if (action === 'select') {
      const opt = String(step.option ?? '');
      await animatePointerTo(el, step.caption || `Selecting ${opt}`);
      if (agentStopRequested) { hidePointerOverlay(); return { ok: false, stopped: true }; }
      if (el.tagName.toLowerCase() === 'select') {
        const match = Array.from(el.options).find(
          (o) => o.value.toLowerCase() === opt.toLowerCase() || o.text.toLowerCase().includes(opt.toLowerCase()),
        );
        if (match) {
          el.value = match.value;
          el.dispatchEvent(new Event('change', { bubbles: true }));
        }
      }
      hidePointerOverlay();
      appendActionLine(`Selected ${opt} in ${label}`);
      await logAgentActionRemote('select', label, `selected ${opt}`);
      return { ok: true };
    }

    return { ok: false, error: `Unknown action: ${action}` };
  }

  async function runAgentPlan(steps) {
    if (!Array.isArray(steps) || !steps.length) return [];
    agentRunning = true;
    agentStopRequested = false;
    setBusyUI(true);
    const results = [];
    try {
      for (const step of steps) {
        if (agentStopRequested) break;
        const r = await runSingleAgentStep(step);
        results.push(r);
        if (r.stopped || r.handed_to_user) break;
      }
    } finally {
      hidePointerOverlay();
      agentRunning = false;
      agentStopRequested = false;
      setBusyUI(streaming);
    }
    return results;
  }

  function extractLibbyActionBlocks(text) {
    const actions = [];
    const re = /```libby-actions\s*([\s\S]*?)```/gi;
    let m;
    while ((m = re.exec(String(text || ''))) !== null) {
      try {
        const parsed = JSON.parse(m[1].trim());
        if (Array.isArray(parsed)) actions.push(...parsed);
        else if (parsed && typeof parsed === 'object') actions.push(parsed);
      } catch (_) {}
    }
    return actions;
  }

  // Expose clean in-page agent API for chat & automated/manual testing
  window.LibbyPageAgent = {
    navigate: (route, caption) => runAgentPlan([{ action: 'navigate', route, caption }]),
    scroll: (targetOrDir) => runAgentPlan([{ action: 'scroll', target: targetOrDir }]),
    click: (target, caption) => runAgentPlan([{ action: 'click', target, caption }]),
    fill: (target, text, caption) => runAgentPlan([{ action: 'fill', target, text, caption }]),
    select: (target, option, caption) => runAgentPlan([{ action: 'select', target, option, caption }]),
    read_page: readPageSnapshot,
    runPlan: runAgentPlan,
    stop: () => { agentStopRequested = true; hidePointerOverlay(); },
  };

  /* ---------- Part 3: Flag Button (Element Picker, Whole Page, html2canvas Screenshot & Marker) ---------- */
  const flagState = {
    picking: false,
    hoveredEl: null,
    selectedEl: null,
    wholePage: false,
    kind: 'Bug',
  };

  function buildCssSelector(el) {
    if (!el || el === document.body) return 'body';
    const libbyId = el.getAttribute('data-libby-id');
    if (libbyId) return `[data-libby-id="${libbyId}"]`;
    if (el.id) return `#${el.id}`;
    const parts = [];
    let cur = el;
    for (let depth = 0; cur && cur !== document.body && depth < 4; depth++) {
      let seg = cur.tagName.toLowerCase();
      if (cur.id) { parts.unshift(`#${cur.id}`); break; }
      const cls = Array.from(cur.classList || []).filter((c) => !c.startsWith('libby-cw-')).slice(0, 2);
      if (cls.length) seg += `.${cls.join('.')}`;
      parts.unshift(seg);
      cur = cur.parentElement;
    }
    return parts.join(' > ') || el.tagName.toLowerCase();
  }

  function loadHtml2Canvas() {
    if (window.html2canvas) return Promise.resolve(window.html2canvas);
    return new Promise((resolve) => {
      const existing = document.querySelector(`script[src="${HTML2CANVAS_CDN}"]`);
      if (existing) {
        existing.addEventListener('load', () => resolve(window.html2canvas || null), { once: true });
        existing.addEventListener('error', () => resolve(null), { once: true });
        return;
      }
      const s = document.createElement('script');
      s.src = HTML2CANVAS_CDN;
      s.async = true;
      s.onload = () => resolve(window.html2canvas || null);
      s.onerror = () => resolve(null);
      document.head.appendChild(s);
    });
  }

  async function capturePageScreenshot() {
    try {
      const h2c = await Promise.race([loadHtml2Canvas(), sleep(3500).then(() => null)]);
      if (!h2c) return null;
      // Temporarily hide popover so screenshot cleanly shows the page + highlight
      const prevPop = flagPopover.hidden;
      const prevBar = flagBar.hidden;
      flagPopover.hidden = true;
      flagBar.hidden = true;
      const canvas = await h2c(document.body, {
        logging: false,
        useCORS: true,
        scale: Math.min(1, window.devicePixelRatio || 1),
        windowWidth: window.innerWidth,
        windowHeight: window.innerHeight,
        width: window.innerWidth,
        height: window.innerHeight,
        x: window.scrollX,
        y: window.scrollY,
        ignoreElements: (el) => el === root,
      });
      flagPopover.hidden = prevPop;
      flagBar.hidden = prevBar;
      return canvas.toDataURL('image/png');
    } catch (_) {
      return null;
    }
  }

  function onFlagMouseMove(e) {
    if (!flagState.picking) return;
    const el = document.elementFromPoint(e.clientX, e.clientY);
    if (!el || isWidgetElement(el)) {
      flagHoverEl.hidden = true;
      flagState.hoveredEl = null;
      return;
    }
    flagState.hoveredEl = el;
    const r = el.getBoundingClientRect();
    flagHoverEl.hidden = false;
    flagHoverEl.style.left = `${Math.round(r.left)}px`;
    flagHoverEl.style.top = `${Math.round(r.top)}px`;
    flagHoverEl.style.width = `${Math.round(r.width)}px`;
    flagHoverEl.style.height = `${Math.round(r.height)}px`;
  }

  function onFlagClickCapture(e) {
    if (!flagState.picking) return;
    if (isWidgetElement(e.target)) return;
    e.preventDefault();
    e.stopPropagation();
    openFlagNotePopover(e.target, false);
  }

  function startFlagPicker() {
    flagState.picking = true;
    flagState.selectedEl = null;
    flagState.wholePage = false;
    flagBtn.classList.add('active');
    flagBar.hidden = false;
    flagPopover.hidden = true;
    document.addEventListener('mousemove', onFlagMouseMove, true);
    document.addEventListener('click', onFlagClickCapture, true);
  }

  function stopFlagPicker() {
    flagState.picking = false;
    flagHoverEl.hidden = true;
    flagBar.hidden = true;
    document.removeEventListener('mousemove', onFlagMouseMove, true);
    document.removeEventListener('click', onFlagClickCapture, true);
  }

  function closeFlagUI() {
    stopFlagPicker();
    flagPopover.hidden = true;
    ringEl.hidden = true;
    flagBtn.classList.remove('active');
    flagState.selectedEl = null;
  }

  function toggleFlagPicker() {
    if (flagState.picking || !flagPopover.hidden) closeFlagUI();
    else startFlagPicker();
  }

  function openFlagNotePopover(targetEl, wholePage) {
    stopFlagPicker();
    flagState.selectedEl = wholePage ? null : targetEl;
    flagState.wholePage = Boolean(wholePage);
    flagNoteEl.value = '';
    flagSaveBtn.disabled = false;
    flagSaveBtn.textContent = 'Save Flag';

    if (wholePage || !targetEl) {
      flagTargetEl.textContent = `Whole page · ${window.location.pathname + window.location.hash}`;
      ringEl.hidden = true;
      flagPopover.style.left = `${Math.round(Math.max(12, (window.innerWidth - 350) / 2))}px`;
      flagPopover.style.top = '88px';
    } else {
      const r = targetEl.getBoundingClientRect();
      ringEl.hidden = false;
      ringEl.style.left = `${Math.round(r.left - 3)}px`;
      ringEl.style.top = `${Math.round(r.top - 3)}px`;
      ringEl.style.width = `${Math.round(r.width + 6)}px`;
      ringEl.style.height = `${Math.round(r.height + 6)}px`;
      const sel = buildCssSelector(targetEl);
      flagTargetEl.textContent = sel;
      const popX = clamp(r.left, 12, Math.max(12, window.innerWidth - 364));
      const popY = r.bottom + 260 < window.innerHeight ? r.bottom + 10 : Math.max(12, r.top - 250);
      flagPopover.style.left = `${Math.round(popX)}px`;
      flagPopover.style.top = `${Math.round(popY)}px`;
    }

    flagPopover.hidden = false;
    requestAnimationFrame(() => flagNoteEl.focus());
  }

  flagWholeBtn.addEventListener('click', () => openFlagNotePopover(null, true));
  flagCancelBtn.addEventListener('click', closeFlagUI);
  flagPopClose.addEventListener('click', closeFlagUI);
  flagPopCancel.addEventListener('click', closeFlagUI);

  flagPopover.querySelectorAll('.libby-cw-kind-btn').forEach((btn) => {
    btn.addEventListener('click', () => {
      flagState.kind = btn.dataset.kind || 'Bug';
      flagPopover.querySelectorAll('.libby-cw-kind-btn').forEach((b) => b.classList.toggle('active', b === btn));
    });
  });

  flagSaveBtn.addEventListener('click', async () => {
    const note = flagNoteEl.value.trim();
    if (!note) { flagNoteEl.focus(); return; }
    flagSaveBtn.disabled = true;
    flagSaveBtn.textContent = 'Saving…';
    try {
      const el = flagState.selectedEl;
      const screenshotDataUrl = await capturePageScreenshot();
      const payload = {
        page_route: window.location.pathname + window.location.hash,
        selector: el ? buildCssSelector(el) : '',
        libby_id: el ? (el.getAttribute('data-libby-id') || '') : '',
        element_text: el ? getAccessibleName(el) : 'Whole page',
        viewport: `${window.innerWidth}x${window.innerHeight}`,
        note,
        kind: flagState.kind,
        screenshot_data_url: screenshotDataUrl,
      };
      const res = await fetch('/api/libbyhd/feedback', {
        method: 'POST',
        credentials: 'same-origin',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      });
      if (!res.ok) throw new Error(`Save failed (${res.status})`);
      const data = await res.json();
      closeFlagUI();
      captionEl.textContent = `🚩 Flag saved (${data.item?.id || 'Open'})`;
      captionEl.hidden = false;
      captionEl.style.left = `${Math.round(Math.max(12, window.innerWidth / 2 - 100))}px`;
      captionEl.style.top = '18px';
      setTimeout(() => { captionEl.hidden = true; }, 2600);
    } catch (err) {
      flagSaveBtn.disabled = false;
      flagSaveBtn.textContent = 'Save Flag';
      flagTargetEl.textContent = err?.message || 'Could not save flag';
    }
  });

  async function checkFlagHighlightParam() {
    const fid = new URLSearchParams(window.location.search).get('libby_flag');
    if (!fid) return;
    try {
      const res = await fetch('/api/libbyhd/feedback?status=all', { credentials: 'same-origin' });
      if (!res.ok) return;
      const data = await res.json();
      const item = (data.items || []).find((x) => x.id === fid);
      if (!item) return;

      let el = null;
      if (item.libby_id) el = document.querySelector(`[data-libby-id="${CSS.escape(item.libby_id)}"]`);
      if (!el && item.selector) {
        try { el = document.querySelector(item.selector); } catch (_) {}
      }

      if (el) {
        el.scrollIntoView({ behavior: 'smooth', block: 'center' });
        await sleep(350);
        const r = el.getBoundingClientRect();
        ringEl.hidden = false;
        ringEl.style.left = `${Math.round(r.left - 4)}px`;
        ringEl.style.top = `${Math.round(r.top - 4)}px`;
        ringEl.style.width = `${Math.round(r.width + 8)}px`;
        ringEl.style.height = `${Math.round(r.height + 8)}px`;
        flagMarkerEl.style.left = `${Math.round(clamp(r.left, 12, Math.max(12, window.innerWidth - 350)))}px`;
        flagMarkerEl.style.top = `${Math.round(Math.min(window.innerHeight - 160, r.bottom + 12))}px`;
      } else {
        flagMarkerEl.style.left = '20px';
        flagMarkerEl.style.top = '72px';
      }

      flagMarkerEl.innerHTML = `
        <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;">
          <strong style="color:var(--lw-gold);">🚩 [${esc(item.kind)}] ${esc(item.id)} · ${esc(item.status)}</strong>
          <button type="button" class="libby-cw-ctrl-btn" id="libby-cw-marker-close" aria-label="Dismiss marker">&times;</button>
        </div>
        <div>${esc(item.note)}</div>
        <div style="font-size:11.5px;color:var(--lw-ink-3);">${esc(item.element_text || item.selector || 'Whole page')}</div>
      `;
      flagMarkerEl.hidden = false;
      flagMarkerEl.querySelector('#libby-cw-marker-close')?.addEventListener('click', () => {
        flagMarkerEl.hidden = true;
        ringEl.hidden = true;
      });
    } catch (_) {}
  }

  /* ---------- File Drop & Attachment Picker ---------- */
  function renderFiles() {
    filesEl.innerHTML = '';
    pendingFiles.forEach((item, idx) => {
      const chip = document.createElement('span');
      chip.className = 'libby-cw-file-chip';
      chip.innerHTML = `<span>${esc(item.name)}</span><button type="button" aria-label="Remove ${esc(item.name)}">&times;</button>`;
      chip.querySelector('button').addEventListener('click', () => { pendingFiles.splice(idx, 1); renderFiles(); });
      filesEl.appendChild(chip);
    });
  }

  function addFiles(fileList) {
    for (const f of Array.from(fileList || [])) {
      if (f) pendingFiles.push({ file: f, name: f.name });
    }
    renderFiles();
  }

  fileInput.addEventListener('change', (e) => { addFiles(e.target.files); fileInput.value = ''; });

  let dragDepth = 0;
  win.addEventListener('dragenter', (e) => {
    if (!e.dataTransfer?.types?.includes('Files')) return;
    e.preventDefault();
    dragDepth += 1;
    win.classList.add('libby-cw-drag-over');
    dropBanner.hidden = false;
  });
  win.addEventListener('dragover', (e) => {
    if (e.dataTransfer?.types?.includes('Files')) e.preventDefault();
  });
  win.addEventListener('dragleave', () => {
    dragDepth = Math.max(0, dragDepth - 1);
    if (dragDepth === 0) { win.classList.remove('libby-cw-drag-over'); dropBanner.hidden = true; }
  });
  win.addEventListener('drop', (e) => {
    e.preventDefault();
    dragDepth = 0;
    win.classList.remove('libby-cw-drag-over');
    dropBanner.hidden = true;
    if (e.dataTransfer?.files?.length) addFiles(e.dataTransfer.files);
  });

  /* ---------- Session & History Sync (Same Odysseus Backend & Session) ---------- */
  function getActiveSessionId() {
    try {
      const modId = window.sessionModule?.getCurrentSessionId?.();
      if (modId) return String(modId).trim();
    } catch (_) {}
    const saved = lsGet(SESSION_KEY, '');
    return saved ? String(saved).trim() : '';
  }

  function setActiveSessionId(id) {
    if (!id) return;
    sessionId = String(id).trim();
    lsSet(SESSION_KEY, sessionId);
    try {
      if (window.sessionModule?.setCurrentSessionId && window.sessionModule.getCurrentSessionId?.() !== sessionId) {
        window.sessionModule.setCurrentSessionId(sessionId);
      }
    } catch (_) {}
  }

  function updateSubtitle() {
    const parts = [];
    if (sessionName && sessionName !== 'New Chat') parts.push(sessionName);
    if (sessionModel) parts.push(sessionModel);
    subEl.textContent = parts.join(' · ');
  }

  function renderMessages() {
    msgListEl.innerHTML = '';
    if (!messages.length) {
      const empty = document.createElement('div');
      empty.className = 'libby-cw-empty';
      empty.textContent = 'Message Libby or drop a file here.';
      msgListEl.appendChild(empty);
      return;
    }
    for (const m of messages) {
      const role = m.role === 'user' ? 'user' : 'assistant';
      const wrap = document.createElement('div');
      wrap.className = `libby-cw-msg libby-cw-msg-${role}`;
      const bodyHtml = m.error
        ? `<span class="libby-cw-error">${esc(m.error)}</span>`
        : (role === 'user' ? esc(m.text).replace(/\n/g, '<br>') : renderContent(m.text));
      wrap.innerHTML = `
        <div class="libby-cw-role">${role === 'user' ? 'You' : 'Libby'}</div>
        <div class="libby-cw-bubble">${bodyHtml || (m.status ? '' : '&nbsp;')}</div>
        ${m.status ? `<div class="libby-cw-status">${esc(m.status)}</div>` : ''}
      `;
      msgListEl.appendChild(wrap);
    }
    msgListEl.scrollTop = msgListEl.scrollHeight;
  }

  async function resolveOrCreateSession({ createIfMissing = false } = {}) {
    let sid = getActiveSessionId() || sessionId;
    if (!sid) {
      try {
        const res = await fetch('/api/sessions', { credentials: 'same-origin' });
        if (res.ok) {
          const list = await res.json();
          if (Array.isArray(list) && list.length > 0 && list[0]?.id) {
            sid = String(list[0].id);
            sessionName = list[0].name || '';
            sessionModel = list[0].model || '';
            setActiveSessionId(sid);
          }
        }
      } catch (_) {}
    }

    if (!sid && createIfMissing) {
      const fd = new FormData();
      fd.append('name', 'Libby');
      const dc = lsGetJSON(DEFAULT_CHAT_KEY, null);
      const selectedModel = (dc && dc.model) || lsGet(SELECTED_MODEL_KEY, '') || '';
      if (selectedModel) fd.append('model', selectedModel);
      if (dc && dc.endpoint_url) fd.append('endpoint_url', dc.endpoint_url);
      if (dc && dc.endpoint_id) fd.append('endpoint_id', dc.endpoint_id);
      const res = await fetch('/api/session', { method: 'POST', credentials: 'same-origin', body: fd });
      if (!res.ok) throw new Error(`Could not create chat session (${res.status})`);
      const created = await res.json();
      sid = String(created.id || created.session_id || '');
      sessionName = created.name || 'Libby';
      sessionModel = created.model || selectedModel;
      setActiveSessionId(sid);
    }
    return sid || '';
  }

  async function loadHistory(sid) {
    if (!sid) return;
    try {
      const res = await fetch(`/api/history/${encodeURIComponent(sid)}?limit=60`, { credentials: 'same-origin' });
      if (res.status === 404) {
        lsSet(SESSION_KEY, '');
        sessionId = null;
        historyLoadedFor = null;
        const fresh = await resolveOrCreateSession({ createIfMissing: false });
        if (fresh && fresh !== sid) return loadHistory(fresh);
        messages = [];
        renderMessages();
        return;
      }
      if (!res.ok) return;
      const data = await res.json();
      historyLoadedFor = sid;
      if (data.model) sessionModel = data.model;
      if (data.name) sessionName = data.name;
      updateSubtitle();

      const rawHistory = Array.isArray(data.history) ? data.history : [];
      messages = rawHistory
        .filter((m) => m && (m.role === 'user' || m.role === 'assistant'))
        .map((m) => ({ role: m.role, text: extractTextFromContent(m.content) }))
        .filter((m) => m.text.trim().length > 0);
      renderMessages();
    } catch (_) {}
  }

  async function ensureSessionAndHistory({ force = false } = {}) {
    const sid = await resolveOrCreateSession({ createIfMissing: false });
    if (sid && (force || historyLoadedFor !== sid)) {
      sessionId = sid;
      await loadHistory(sid);
    } else if (!sid) {
      updateSubtitle();
      renderMessages();
    }
  }

  /* ---------- Send Message via Existing /api/chat_stream + Watchable Actions ---------- */
  function setBusyUI(isBusy) {
    sendBtn.textContent = isBusy ? 'Stop' : 'Send';
    sendBtn.classList.toggle('libby-cw-stop', isBusy);
  }

  async function stopAll() {
    agentStopRequested = true;
    hidePointerOverlay();
    if (activeAbort) {
      try { activeAbort.abort(); } catch (_) {}
      activeAbort = null;
    }
    if (sessionId) {
      fetch(`/api/chat/stop/${encodeURIComponent(sessionId)}`, { method: 'POST', credentials: 'same-origin' }).catch(() => {});
    }
    streaming = false;
    setBusyUI(false);
  }

  async function uploadPendingFiles() {
    const ids = [];
    for (const item of pendingFiles) {
      const fd = new FormData();
      fd.append('files', item.file);
      const res = await fetch('/api/upload', { method: 'POST', credentials: 'same-origin', body: fd });
      if (!res.ok) throw new Error(`File upload failed (${res.status})`);
      const data = await res.json();
      const fid = data?.files?.[0]?.id || data?.id;
      if (fid) ids.push(fid);
    }
    return ids;
  }

  async function recordChatTranscript(entry) {
    try {
      await fetch('/api/libbyhd/chat-transcript', {
        method: 'POST',
        credentials: 'same-origin',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          page_route: window.location.pathname + window.location.hash,
          session_id: sessionId || '',
          model: sessionModel || '',
          ...entry,
        }),
      });
    } catch (_) {}
  }

  async function sendMessage(rawText) {
    const text = (rawText || '').trim();
    if (!text && !pendingFiles.length) return;
    if (streaming || agentRunning) {
      await stopAll();
      return;
    }

    const startedAt = Date.now();
    const attachedNames = pendingFiles.map((f) => f.name);
    const displayText = text || `Attached: ${attachedNames.join(', ')}`;
    messages.push({ role: 'user', text: displayText });
    const assistantMsg = { role: 'assistant', text: '', status: 'Thinking…' };
    messages.push(assistantMsg);
    renderMessages();
    streaming = true;
    setBusyUI(true);

    try {
      const sid = await resolveOrCreateSession({ createIfMissing: true });
      sessionId = sid;
      const attachmentIds = await uploadPendingFiles();
      pendingFiles = [];
      renderFiles();

      const fd = new FormData();
      fd.append('message', text || `Please inspect the attached file(s): ${attachedNames.join(', ')}`);
      fd.append('session', sid);
      if (attachmentIds.length) fd.append('attachments', JSON.stringify(attachmentIds));

      const toggles = lsGetJSON(TOGGLES_KEY, {}) || {};
      fd.append('mode', toggles.mode === 'agent' ? 'agent' : 'chat');
      if (toggles.plan_mode) fd.append('plan_mode', 'true');

      const tzOffset = -new Date().getTimezoneOffset();
      let tzName = '';
      try { tzName = Intl.DateTimeFormat().resolvedOptions().timeZone || ''; } catch (_) {}

      activeAbort = new AbortController();
      const res = await fetch('/api/chat_stream', {
        method: 'POST',
        credentials: 'same-origin',
        headers: { 'X-Tz-Offset': String(tzOffset), 'X-Tz-Name': tzName },
        body: fd,
        signal: activeAbort.signal,
      });

      if (!res.ok) {
        let errText = `Chat error (${res.status})`;
        try {
          const body = await res.text();
          const m = body.match(/"(?:detail|message|error)"\s*:\s*"([^"]+)"/);
          if (m) errText = m[1];
        } catch (_) {}
        assistantMsg.status = '';
        assistantMsg.error = errText;
        renderMessages();
        recordChatTranscript({ user_message: displayText, status: 'error', error: errText, latency_ms: Date.now() - startedAt });
        return;
      }

      const reader = res.body.getReader();
      const decoder = new TextDecoder();
      let buf = '';
      let sawText = false;
      let nextIsError = false;

      while (true) {
        const { done, value } = await reader.read();
        if (done) break;
        buf += decoder.decode(value, { stream: true });
        const lines = buf.split('\n');
        buf = lines.pop() || '';
        for (const rawLine of lines) {
          const line = rawLine.trim();
          if (line.startsWith('event:')) {
            nextIsError = line.slice(6).trim() === 'error';
            continue;
          }
          if (!line.startsWith('data: ')) continue;
          const payload = line.slice(6).trim();
          if (payload === '[DONE]') break;
          let parsed = null;
          try { parsed = JSON.parse(payload); } catch (_) {
            if (nextIsError || payload) {
              assistantMsg.error = payload;
              assistantMsg.status = '';
              renderMessages();
            }
            nextIsError = false;
            continue;
          }
          if (!parsed || typeof parsed !== 'object') continue;

          if (nextIsError || parsed.error || parsed.type === 'error') {
            assistantMsg.error = typeof parsed.error === 'string'
              ? parsed.error
              : (parsed.error?.message || parsed.message || 'Model returned an error');
            assistantMsg.status = '';
            nextIsError = false;
            renderMessages();
            continue;
          }
          if (parsed.type === 'tool_start' && parsed.tool) {
            assistantMsg.status = `Using ${parsed.tool}…`;
            renderMessages();
            continue;
          }
          if (parsed.type === 'final_response' && typeof parsed.content === 'string') {
            assistantMsg.text = parsed.content;
            assistantMsg.status = '';
            sawText = true;
            renderMessages();
            continue;
          }
          if (typeof parsed.delta === 'string' && !parsed.thinking) {
            assistantMsg.text += parsed.delta;
            assistantMsg.status = '';
            sawText = true;
            renderMessages();
            continue;
          }
          if (typeof parsed.content === 'string' && !parsed.thinking && !parsed.type) {
            assistantMsg.text += parsed.content;
            assistantMsg.status = '';
            sawText = true;
            renderMessages();
          }
        }
      }

      assistantMsg.status = '';
      if (!sawText && !assistantMsg.error && sid) {
        await loadHistory(sid);
        const last = messages[messages.length - 1];
        if (!last || last.role !== 'assistant' || !last.text.trim()) {
          assistantMsg.error = 'No AI reply received. Check Connectors (Ollama or /setup gemini).';
          messages.push(assistantMsg);
          renderMessages();
        } else {
          assistantMsg.text = last.text;
        }
      } else {
        renderMessages();
      }

      recordChatTranscript({
        user_message: displayText,
        assistant_reply: assistantMsg.text || '',
        status: assistantMsg.error ? 'error' : 'ok',
        error: assistantMsg.error || '',
        latency_ms: Date.now() - startedAt,
      });

      // Execute any structured ```libby-actions``` plan emitted by the model visibly on screen!
      const actionPlan = extractLibbyActionBlocks(assistantMsg.text);
      if (actionPlan.length) {
        await runAgentPlan(actionPlan);
      }

      if (!state.open && !assistantMsg.error) {
        state.unread = true;
        renderUnread();
        persistState();
      }
    } catch (err) {
      if (err?.name !== 'AbortError') {
        assistantMsg.status = '';
        assistantMsg.error = err?.message || 'Unable to reach Libby chat.';
        renderMessages();
        recordChatTranscript({ user_message: displayText, status: 'error', error: assistantMsg.error, latency_ms: Date.now() - startedAt });
      } else {
        assistantMsg.status = '';
        if (!assistantMsg.text) assistantMsg.text = '(Stopped)';
        renderMessages();
      }
    } finally {
      activeAbort = null;
      streaming = false;
      setBusyUI(agentRunning);
    }
  }

  /* ---------- Instant Proof Lookup & Hands-Free Voice inside Floating Chat ---------- */
  async function runWidgetProofLookup(rawQuery) {
    const q = String(rawQuery || '').trim();
    if (!q) { input.focus(); return; }
    appendActionLine(`🔍 Pulling verified proof for “${q}”…`);
    try {
      const res = await fetch(`/api/libbyhd/proof?q=${encodeURIComponent(q)}&advocate_safe=true&limit=5`, { credentials: 'same-origin' });
      if (!res.ok) throw new Error(`Proof search failed (${res.status})`);
      const data = await res.json();
      const proofs = data.proofs || [];
      if (!proofs.length) {
        appendActionLine(`No primary proof matched “${q}” (required_to_confirm).`, { warn: true });
        return;
      }
      for (const p of proofs.slice(0, 5)) {
        const card = document.createElement('div');
        card.className = 'libby-cw-proof-card';
        card.innerHTML = `
          <strong>${esc(p.title)}</strong>
          <span>${esc(p.snippet || '')} · <em>[${esc(p.source_status)}]</em></span>
          <button type="button">Open Proof →</button>
        `;
        card.querySelector('button').addEventListener('click', () => {
          if (typeof window.__libbyWorkspaceRunAction === 'function' && p.open_action) {
            window.__libbyWorkspaceRunAction(p.open_action);
          } else {
            window.location.assign('/home');
          }
        });
        msgListEl.appendChild(card);
      }
      msgListEl.scrollTop = msgListEl.scrollHeight;
    } catch (err) {
      appendActionLine(err?.message || 'Proof lookup failed', { warn: true });
    }
  }

  proofBtn?.addEventListener('click', () => {
    const q = input.value.trim();
    if (!q) {
      input.value = '/proof ';
      input.focus();
      return;
    }
    input.value = '';
    runWidgetProofLookup(q.replace(/^\/proof\s*/i, ''));
  });

  let voiceRec = null;
  let voiceListening = false;
  voiceBtn?.addEventListener('click', () => {
    const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
    if (!SR) {
      appendActionLine('Voice dictation requires Chrome or Edge.', { warn: true });
      return;
    }
    if (voiceListening && voiceRec) {
      voiceListening = false;
      try { voiceRec.stop(); } catch (_) {}
      voiceBtn.classList.remove('active');
      voiceBtn.setAttribute('aria-pressed', 'false');
      return;
    }
    voiceRec = new SR();
    voiceRec.lang = 'en-CA';
    voiceRec.interimResults = false;
    voiceListening = true;
    voiceBtn.classList.add('active');
    voiceBtn.setAttribute('aria-pressed', 'true');
    voiceRec.onresult = (ev) => {
      const spoken = (ev.results?.[0]?.[0]?.transcript || '').trim();
      if (!spoken) return;
      if (/^(?:find proof|proof|show proof)\s+/i.test(spoken)) {
        runWidgetProofLookup(spoken.replace(/^(?:find proof|proof|show proof)\s+/i, ''));
      } else {
        sendMessage(spoken);
      }
    };
    const cleanup = () => {
      voiceListening = false;
      voiceBtn.classList.remove('active');
      voiceBtn.setAttribute('aria-pressed', 'false');
    };
    voiceRec.onend = cleanup;
    voiceRec.onerror = cleanup;
    try { voiceRec.start(); } catch (_) { cleanup(); }
  });

  form.addEventListener('submit', (e) => {
    e.preventDefault();
    if (streaming || agentRunning) { stopAll(); return; }
    const text = input.value;
    if (!text.trim() && !pendingFiles.length) return;
    input.value = '';
    if (/^\/proof\s+/i.test(text.trim())) {
      runWidgetProofLookup(text.trim().replace(/^\/proof\s+/i, ''));
      return;
    }
    sendMessage(text);
  });

  input.addEventListener('keydown', (e) => {
    if (e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault();
      form.requestSubmit();
    }
  });

  /* ---------- Cross-Page / SPA Visibility & Session Sync ---------- */
  function syncVisibility() {
    if (isExcludedPage()) {
      root.hidden = true;
      return;
    }
    root.hidden = false;
    const onFullChat = isFullChatPage();
    if (onFullChat) {
      // Hide floating chat window & chat icon on the full chat page, while keeping the Flag button!
      win.hidden = true;
      fab.hidden = true;
    } else {
      win.hidden = !state.open;
      fab.hidden = state.open;
      if (state.open) applyWindowGeometry();
    }
    applyDockPosition({ snap: false });
    renderUnread();
  }

  const origPush = window.history.pushState;
  const origReplace = window.history.replaceState;
  window.history.pushState = function (...args) {
    const ret = origPush.apply(this, args);
    syncVisibility();
    return ret;
  };
  window.history.replaceState = function (...args) {
    const ret = origReplace.apply(this, args);
    syncVisibility();
    return ret;
  };
  window.addEventListener('popstate', syncVisibility);

  window.addEventListener('odysseus:session-changed', () => {
    const sid = getActiveSessionId();
    if (sid && sid !== sessionId) {
      sessionId = sid;
      if (state.open) loadHistory(sid);
      else historyLoadedFor = null;
    }
  });

  window.addEventListener('storage', (e) => {
    if (e.key === SESSION_KEY && e.newValue && e.newValue !== sessionId) {
      sessionId = e.newValue;
      historyLoadedFor = null;
      if (state.open) loadHistory(sessionId);
    }
  });

  window.addEventListener('resize', () => {
    if (root.hidden) return;
    applyDockPosition({ snap: false });
    if (state.open && !isFullChatPage()) applyWindowGeometry();
  });

  /* ---------- Mount ---------- */
  function mount() {
    if (!document.body) return;
    document.body.appendChild(root);

    if ((window.location.pathname || '/') === '/' || TOOL_MODAL_IDS.some((id) => document.getElementById(id))) {
      const mo = new MutationObserver(() => syncVisibility());
      mo.observe(document.body, { attributes: true, subtree: true, attributeFilter: ['style', 'class', 'hidden'] });
    }

    renderFast();
    applyDockPosition({ snap: false });
    if (state.open && !isFullChatPage()) {
      applyWindowGeometry();
      ensureSessionAndHistory();
    }
    syncVisibility();
    checkFlagHighlightParam();
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', mount, { once: true });
  } else {
    mount();
  }
})();

/* ---------- Global Background-Job Progress Bar (OCR + audio transcription) ---------- */
(function () {
  'use strict';
  if (window.__libbyJobBar) return;
  window.__libbyJobBar = true;
  var path = location.pathname || '/';
  if (path === '/login' || path.indexOf('/login') === 0) return;

  var bar = null;
  var timer = null;
  var collapsed = false;
  try { collapsed = localStorage.getItem('libby.jobbar.collapsed') === '1'; } catch (e) {}

  function css() {
    var s = document.createElement('style');
    s.textContent =
      '#libby-jobbar{position:fixed;left:50%;top:8px;transform:translateX(-50%);z-index:2147482000;' +
      'min-width:280px;max-width:min(560px,94vw);background:rgba(20,24,33,.96);color:#f0ece4;' +
      'border:1px solid #2c3445;border-radius:12px;padding:7px 11px;font:12.5px/1.35 system-ui,sans-serif;' +
      'box-shadow:0 8px 24px rgba(0,0,0,.45);cursor:pointer}' +
      '#libby-jobbar .jb-row{margin:3px 0}' +
      '#libby-jobbar .jb-top{display:flex;justify-content:space-between;gap:10px}' +
      '#libby-jobbar .jb-track{height:6px;background:#2a3140;border-radius:99px;overflow:hidden;margin-top:3px}' +
      '#libby-jobbar .jb-fill{height:100%;background:linear-gradient(90deg,#5cc8b0,#e8b25c);width:0;transition:width .6s}' +
      '#libby-jobbar .jb-sub{color:#9aa4b2;font-size:11px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}' +
      '#libby-jobbar.jb-min .jb-detail{display:none}';
    document.head.appendChild(s);
  }

  function fmtEta(m) {
    if (m == null) return '';
    if (m < 90) return ' · ~' + m + ' min left';
    if (m < 60 * 36) return ' · ~' + Math.round(m / 60) + ' h left';
    return ' · ~' + Math.round(m / 1440) + ' d left';
  }

  function render(data) {
    var jobs = (data && data.jobs || []).filter(function (j) { return j.running; });
    if (!jobs.length) { if (bar) bar.style.display = 'none'; return; }
    if (!bar) {
      css();
      bar = document.createElement('div');
      bar.id = 'libby-jobbar';
      bar.setAttribute('role', 'status');
      bar.setAttribute('aria-live', 'polite');
      bar.title = 'Click to collapse/expand';
      bar.addEventListener('click', function () {
        collapsed = !collapsed;
        try { localStorage.setItem('libby.jobbar.collapsed', collapsed ? '1' : '0'); } catch (e) {}
        bar.classList.toggle('jb-min', collapsed);
      });
      document.body.appendChild(bar);
    }
    bar.style.display = '';
    bar.classList.toggle('jb-min', collapsed);
    bar.innerHTML = jobs.map(function (j) {
      var pct = Math.min(100, j.percent || 0);
      return '<div class="jb-row"><div class="jb-top"><strong>' + j.label + '</strong><span>' +
        (j.done || 0).toLocaleString() + ' / ' + (j.total || 0).toLocaleString() + ' (' + pct + '%)' + fmtEta(j.eta_minutes) +
        '</span></div><div class="jb-track"><div class="jb-fill" style="width:' + pct + '%"></div></div>' +
        '<div class="jb-sub jb-detail">' + (j.last_file ? 'Now: ' + String(j.last_file).replace(/[<>&]/g, '') : '') +
        (j.errors ? ' · ' + j.errors + ' errors' : '') + '</div></div>';
    }).join('');
  }

  function poll() {
    fetch('/api/libbyhd/jobs/progress', { credentials: 'same-origin' })
      .then(function (r) { return r.ok ? r.json() : null; })
      .then(function (d) { if (d) render(d); })
      .catch(function () {})
      .then(function () { timer = setTimeout(poll, (bar && bar.style.display !== 'none') ? 8000 : 30000); });
  }

  function start() { poll(); }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', start, { once: true });
  else start();
})();
