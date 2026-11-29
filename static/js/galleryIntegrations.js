/**
 * Gallery Cloud Integrations (Google Photos Picker, Google Drive, Google Takeout,
 * Immich), Local OCR / Semantic Search Indexing, and Share Link Manager.
 */

import uiModule from './ui.js?v=20260916largetoolscroll1';

const API_BASE = window.location.origin;

function _esc(s) {
  return String(s ?? '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;');
}

async function _copyText(text, label = 'Link copied') {
  try {
    await navigator.clipboard.writeText(text);
    uiModule.showToast(label);
  } catch (_) {
    window.prompt('Copy link:', text);
  }
}

export async function runSingleOcr(imageId) {
  try {
    const res = await fetch(`${API_BASE}/api/gallery/${encodeURIComponent(imageId)}/ocr`, {
      method: 'POST',
      credentials: 'same-origin',
    });
    const data = await res.json();
    if (!res.ok || !data.ok) {
      uiModule.showError(data.detail || data.error || 'OCR failed');
      return null;
    }
    const chars = (data.ocr_text || '').length;
    uiModule.showToast(chars ? `OCR extracted ${chars} chars` : 'No text detected in photo');
    return data;
  } catch (e) {
    uiModule.showError(`OCR failed: ${e.message || e}`);
    return null;
  }
}

export async function uploadImagesToDrive(imageIds, { makePublic = true } = {}) {
  if (!imageIds || !imageIds.length) return null;
  uiModule.showToast(`Uploading ${imageIds.length} photo${imageIds.length > 1 ? 's' : ''} to Google Drive…`);
  try {
    const res = await fetch(`${API_BASE}/api/gallery/drive/upload`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      credentials: 'same-origin',
      body: JSON.stringify({ image_ids: imageIds, make_public: makePublic }),
    });
    const data = await res.json();
    if (!res.ok || !data.ok) {
      uiModule.showError(data.detail || data.error || 'Google Drive upload failed');
      return null;
    }
    const uploaded = data.uploaded || [];
    if (uploaded.length === 1 && uploaded[0].web_view_link) {
      await _copyText(uploaded[0].web_view_link, 'Uploaded to Drive & link copied');
    } else if (uploaded.length > 1) {
      const links = uploaded.map(u => u.web_view_link).filter(Boolean).join('\n');
      if (links) await _copyText(links, `Uploaded ${uploaded.length} photos to Drive & copied links`);
      else uiModule.showToast(`Uploaded ${uploaded.length} photos to Google Drive`);
    } else if (data.errors?.length) {
      uiModule.showError(data.errors[0]);
    }
    return data;
  } catch (e) {
    uiModule.showError(`Drive upload failed: ${e.message || e}`);
    return null;
  }
}

export function openShareDialog({ imageIds = [], albumId = null, defaultTitle = '', onCreated = null } = {}) {
  document.getElementById('gallery-share-dialog')?.remove();

  const overlay = document.createElement('div');
  overlay.id = 'gallery-share-dialog';
  overlay.style.cssText = 'position:fixed;inset:0;z-index:10200;background:rgba(0,0,0,0.6);display:flex;align-items:center;justify-content:center;padding:16px;';
  const countLabel = albumId
    ? 'Entire album'
    : `${imageIds.length} photo${imageIds.length === 1 ? '' : 's'}`;

  overlay.innerHTML = `
    <div style="width:100%;max-width:440px;background:var(--panel,var(--bg));border:1px solid var(--border);border-radius:12px;padding:18px;box-shadow:0 16px 48px rgba(0,0,0,0.45);color:var(--text);">
      <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:12px;">
        <h3 style="margin:0;font-size:15px;">Share ${countLabel}</h3>
        <button id="gshare-close" class="modal-close" style="position:static;">&times;</button>
      </div>
      <div style="display:flex;flex-direction:column;gap:10px;font-size:12px;">
        <label style="display:flex;flex-direction:column;gap:4px;">
          <span style="opacity:0.75;">Title</span>
          <input id="gshare-title" type="text" class="gallery-tag-input" value="${_esc(defaultTitle)}" placeholder="Shared Photos" />
        </label>
        <label style="display:flex;flex-direction:column;gap:4px;">
          <span style="opacity:0.75;">Description (optional)</span>
          <input id="gshare-desc" type="text" class="gallery-tag-input" placeholder="Notes for recipients..." />
        </label>
        <div style="display:grid;grid-template-columns:1fr 1fr;gap:8px;">
          <label style="display:flex;flex-direction:column;gap:4px;">
            <span style="opacity:0.75;">Password (optional)</span>
            <input id="gshare-pw" type="password" class="gallery-tag-input" placeholder="Leave blank for public" />
          </label>
          <label style="display:flex;flex-direction:column;gap:4px;">
            <span style="opacity:0.75;">Expires in (hours)</span>
            <input id="gshare-exp" type="number" min="1" class="gallery-tag-input" placeholder="Never" />
          </label>
        </div>
        <label style="display:flex;align-items:center;gap:6px;cursor:pointer;">
          <input id="gshare-dl" type="checkbox" checked />
          <span>Allow downloads (.zip / original files)</span>
        </label>
        <div id="gshare-result" style="display:none;padding:10px;border-radius:8px;background:var(--bg);border:1px solid var(--border);">
          <div style="font-size:11px;opacity:0.7;margin-bottom:4px;">Share Link Ready</div>
          <div style="display:flex;gap:6px;align-items:center;">
            <input id="gshare-url" type="text" readonly class="gallery-tag-input" style="flex:1;font-family:monospace;font-size:11px;" />
            <button id="gshare-copy" class="memory-toolbar-btn">Copy</button>
          </div>
        </div>
        <div style="display:flex;gap:8px;justify-content:flex-end;margin-top:6px;flex-wrap:wrap;">
          ${!albumId && imageIds.length ? `<button id="gshare-drive-btn" class="memory-toolbar-btn" title="Upload to Google Drive & create anyone-with-link URL">Share via Google Drive</button>` : ''}
          <button id="gshare-create-btn" class="memory-toolbar-btn" style="font-weight:600;">Create Share Link</button>
        </div>
      </div>
    </div>
  `;

  document.body.appendChild(overlay);
  const close = () => overlay.remove();
  overlay.addEventListener('click', (e) => { if (e.target === overlay) close(); });
  overlay.querySelector('#gshare-close')?.addEventListener('click', close);

  overlay.querySelector('#gshare-drive-btn')?.addEventListener('click', async (e) => {
    const btn = e.currentTarget;
    btn.disabled = true;
    const res = await uploadImagesToDrive(imageIds, { makePublic: true });
    btn.disabled = false;
    if (res?.uploaded?.[0]?.web_view_link) {
      const box = overlay.querySelector('#gshare-result');
      const urlInput = overlay.querySelector('#gshare-url');
      if (box && urlInput) {
        urlInput.value = res.uploaded[0].web_view_link;
        box.style.display = '';
      }
    }
  });

  overlay.querySelector('#gshare-create-btn')?.addEventListener('click', async (e) => {
    const btn = e.currentTarget;
    btn.disabled = true;
    btn.textContent = 'Creating…';
    try {
      const payload = {
        title: overlay.querySelector('#gshare-title')?.value?.trim() || '',
        description: overlay.querySelector('#gshare-desc')?.value?.trim() || '',
        password: overlay.querySelector('#gshare-pw')?.value || '',
        expires_hours: overlay.querySelector('#gshare-exp')?.value || null,
        allow_download: !!overlay.querySelector('#gshare-dl')?.checked,
      };
      if (albumId) payload.album_id = albumId;
      else payload.image_ids = imageIds;

      const res = await fetch(`${API_BASE}/api/gallery/shares`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        credentials: 'same-origin',
        body: JSON.stringify(payload),
      });
      const data = await res.json();
      if (!res.ok || !data.ok) {
        uiModule.showError(data.detail || 'Failed to create share link');
      } else {
        const url = data.share.url;
        const box = overlay.querySelector('#gshare-result');
        const urlInput = overlay.querySelector('#gshare-url');
        if (box && urlInput) {
          urlInput.value = url;
          box.style.display = '';
        }
        await _copyText(url, 'Share link created & copied');
        if (onCreated) onCreated(data.share);
      }
    } catch (err) {
      uiModule.showError(`Share error: ${err.message || err}`);
    } finally {
      btn.disabled = false;
      btn.textContent = 'Create Share Link';
    }
  });

  overlay.querySelector('#gshare-copy')?.addEventListener('click', () => {
    const u = overlay.querySelector('#gshare-url')?.value;
    if (u) _copyText(u, 'Share link copied');
  });
}

export async function renderCloudSharePanel(container, { albums = [], onLibraryChanged = null } = {}) {
  if (!container) return;

  const albumOptions = `<option value="">No album (or auto from folders)</option>` +
    albums.map(a => `<option value="${_esc(a.id)}">${_esc(a.name)}</option>`).join('');

  container.innerHTML = `
    <div style="display:flex;flex-direction:column;gap:14px;padding:4px 0 20px;">
      <!-- 1. Google OAuth Account -->
      <div class="admin-card">
        <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap;">
          <h2 style="margin:0;">Google Account <span id="gm-google-badge" class="memory-count" style="font-size:0.65em;opacity:0.7;font-weight:normal;">Checking…</span></h2>
          <div style="display:flex;gap:6px;">
            <button class="memory-toolbar-btn" id="gm-google-connect-btn">Connect Google</button>
            <button class="memory-toolbar-btn" id="gm-google-disconnect-btn" style="display:none;">Disconnect</button>
          </div>
        </div>
        <p class="memory-desc doclib-desc" style="margin-top:6px;">
          Connect Google once to enable both <strong>Google Photos Picker</strong> and <strong>Google Drive Bridge</strong>.
          Add this Redirect URI in Google Cloud Console: <code id="gm-redirect-uri" style="font-size:11px;">…</code>
        </p>
        <details style="margin-top:8px;font-size:12px;">
          <summary style="cursor:pointer;opacity:0.8;">Configure OAuth Client ID / Secret &amp; Default Drive Folder</summary>
          <div style="display:grid;grid-template-columns:1fr 1fr;gap:8px;margin-top:8px;">
            <input id="gm-client-id" type="text" class="gallery-tag-input" placeholder="Google OAuth Client ID" />
            <input id="gm-client-secret" type="password" class="gallery-tag-input" placeholder="Google OAuth Client Secret (leave blank to keep)" />
          </div>
          <div style="display:flex;gap:8px;margin-top:8px;align-items:center;">
            <input id="gm-drive-folder" type="text" class="gallery-tag-input" style="flex:1;" placeholder="Default Google Drive Folder ID for uploads (optional)" />
            <button class="memory-toolbar-btn" id="gm-save-google-cfg">Save Config</button>
          </div>
        </details>
      </div>

      <!-- 2. Google Photos Picker API -->
      <div class="admin-card">
        <h2 style="margin:0;">1. Google Photos Picker</h2>
        <p class="memory-desc doclib-desc" style="margin-top:4px;">
          Opens Google's official Photo Picker so you can search/select photos and videos from Google Photos and import them directly into Odysseus with OCR &amp; semantic search.
        </p>
        <div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap;margin-top:10px;">
          <select id="gm-picker-album" class="gallery-tag-input" style="max-width:220px;">${albumOptions}</select>
          <label style="font-size:11px;display:inline-flex;align-items:center;gap:4px;"><input type="checkbox" id="gm-picker-ocr" checked /> Run OCR</label>
          <label style="font-size:11px;display:inline-flex;align-items:center;gap:4px;"><input type="checkbox" id="gm-picker-embed" checked /> Semantic index</label>
          <button class="memory-toolbar-btn" id="gm-picker-start-btn" style="font-weight:600;">Pick from Google Photos</button>
          <button class="memory-toolbar-btn" id="gm-picker-import-now-btn" style="display:none;">Import Selected Now</button>
        </div>
        <div id="gm-picker-status" style="font-size:11px;opacity:0.75;margin-top:8px;"></div>
      </div>

      <!-- 3. Google Drive Bridge -->
      <div class="admin-card">
        <h2 style="margin:0;">2. Google Drive Bridge (Search, Import &amp; Share)</h2>
        <p class="memory-desc doclib-desc" style="margin-top:4px;">
          Search photos/videos in Google Drive and import them into Odysseus, or share any Odysseus photo to Google Drive from its photo detail / bulk actions menu.
        </p>
        <div style="display:flex;gap:6px;flex-wrap:wrap;margin-top:10px;">
          <input id="gm-drive-q" type="text" class="gallery-tag-input" style="flex:1;min-width:160px;" placeholder="Search Google Drive media (filename or text)…" />
          <input id="gm-drive-search-folder" type="text" class="gallery-tag-input" style="width:160px;" placeholder="Folder ID (optional)" />
          <button class="memory-toolbar-btn" id="gm-drive-search-btn">Search Drive</button>
          <button class="memory-toolbar-btn" id="gm-drive-import-btn" style="display:none;font-weight:600;">Import Selected</button>
        </div>
        <div id="gm-drive-results" style="margin-top:10px;display:grid;grid-template-columns:repeat(auto-fill,minmax(160px,1fr));gap:8px;"></div>
      </div>

      <!-- 4. Full Library: Google Takeout + Immich -->
      <div class="admin-card">
        <h2 style="margin:0;">3A. Google Takeout Full-Library Import</h2>
        <p class="memory-desc doclib-desc" style="margin-top:4px;">
          Import a Google Takeout <code>.zip</code> or extracted local folder (preserves JSON sidecar dates, GPS, descriptions, people tags, and album folders).
        </p>
        <div style="display:flex;gap:8px;flex-wrap:wrap;align-items:center;margin-top:10px;">
          <input id="gm-takeout-folder" type="text" class="gallery-tag-input" style="flex:1;min-width:200px;" placeholder="Local Takeout folder path (e.g. E:\\Takeout\\Google Photos)" />
          <button class="memory-toolbar-btn" id="gm-takeout-folder-btn">Import Folder</button>
          <label class="memory-toolbar-btn" style="cursor:pointer;">
            Upload Takeout .zip
            <input id="gm-takeout-zip-input" type="file" accept=".zip" style="display:none;" />
          </label>
        </div>
        <div style="display:flex;gap:12px;margin-top:6px;font-size:11px;flex-wrap:wrap;">
          <label style="display:inline-flex;align-items:center;gap:4px;"><input type="checkbox" id="gm-takeout-albums" checked /> Auto-create albums from folders</label>
          <label style="display:inline-flex;align-items:center;gap:4px;"><input type="checkbox" id="gm-takeout-ocr" /> Run OCR (slower on huge batches)</label>
          <label style="display:inline-flex;align-items:center;gap:4px;"><input type="checkbox" id="gm-takeout-embed" checked /> Semantic index</label>
        </div>
        <div id="gm-takeout-status" style="font-size:11px;opacity:0.75;margin-top:6px;"></div>
      </div>

      <div class="admin-card">
        <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap;">
          <h2 style="margin:0;">3B. Immich Full-Library Connector <span id="gm-immich-badge" class="memory-count" style="font-size:0.65em;opacity:0.7;font-weight:normal;"></span></h2>
          <button class="memory-toolbar-btn" id="gm-immich-test-btn">Test Connection</button>
        </div>
        <p class="memory-desc doclib-desc" style="margin-top:4px;">
          Search your entire Immich library via CLIP smart search, import picks into Odysseus, or create native Immich share links.
        </p>
        <div style="display:grid;grid-template-columns:1fr 1fr auto;gap:6px;margin-top:8px;">
          <input id="gm-immich-url" type="text" class="gallery-tag-input" placeholder="Immich URL (e.g. http://localhost:2283)" />
          <input id="gm-immich-key" type="password" class="gallery-tag-input" placeholder="Immich API Key" />
          <button class="memory-toolbar-btn" id="gm-immich-save-btn">Save</button>
        </div>
        <div style="display:flex;gap:6px;margin-top:10px;flex-wrap:wrap;">
          <input id="gm-immich-q" type="text" class="gallery-tag-input" style="flex:1;min-width:160px;" placeholder="CLIP smart search Immich (e.g. 'beach sunset', 'receipt')…" />
          <button class="memory-toolbar-btn" id="gm-immich-search-btn">Search Immich</button>
          <button class="memory-toolbar-btn" id="gm-immich-import-btn" style="display:none;">Import Selected</button>
          <button class="memory-toolbar-btn" id="gm-immich-share-btn" style="display:none;">Immich Share Link</button>
        </div>
        <div id="gm-immich-results" style="margin-top:10px;display:grid;grid-template-columns:repeat(auto-fill,minmax(130px,1fr));gap:8px;"></div>
      </div>

      <!-- 5. OCR & Semantic Search Index -->
      <div class="admin-card">
        <h2 style="margin:0;">Search Indexing (Local OCR &amp; Semantic Vectors)</h2>
        <p class="memory-desc doclib-desc" style="margin-top:4px;">
          Extract text from screenshots/scans via local RapidOCR and build semantic search embeddings so natural-language queries find matching photos instantly.
        </p>
        <div style="display:flex;gap:8px;flex-wrap:wrap;margin-top:10px;">
          <button class="memory-toolbar-btn" id="gm-ocr-batch-btn">Run OCR on Unindexed Photos</button>
          <button class="memory-toolbar-btn" id="gm-reindex-btn">Build Semantic Search Index</button>
        </div>
        <div id="gm-index-status" style="font-size:11px;opacity:0.75;margin-top:6px;"></div>
      </div>

      <!-- 6. Active Share Links -->
      <div class="admin-card">
        <div style="display:flex;justify-content:space-between;align-items:center;">
          <h2 style="margin:0;">Active Share Links</h2>
          <button class="memory-toolbar-btn" id="gm-shares-refresh-btn">Refresh</button>
        </div>
        <div id="gm-shares-list" style="margin-top:10px;display:flex;flex-direction:column;gap:8px;"></div>
      </div>
    </div>
  `;

  // ---- Wire Google status & OAuth ----
  async function _loadGoogleStatus() {
    try {
      const res = await fetch(`${API_BASE}/api/gallery/google/status`, { credentials: 'same-origin' });
      const d = await res.json();
      const badge = container.querySelector('#gm-google-badge');
      const redir = container.querySelector('#gm-redirect-uri');
      const connBtn = container.querySelector('#gm-google-connect-btn');
      const discBtn = container.querySelector('#gm-google-disconnect-btn');
      const folderIn = container.querySelector('#gm-drive-folder');
      if (redir) redir.textContent = d.redirect_uri || '';
      if (folderIn && d.default_drive_folder_id) folderIn.value = d.default_drive_folder_id;
      if (d.connected) {
        if (badge) badge.textContent = `Connected (${d.account_email || 'Google'})`;
        if (connBtn) connBtn.textContent = 'Reconnect';
        if (discBtn) discBtn.style.display = '';
      } else if (d.configured) {
        if (badge) badge.textContent = `Ready (${d.credential_source})`;
        if (connBtn) connBtn.textContent = 'Connect Google';
        if (discBtn) discBtn.style.display = 'none';
      } else {
        if (badge) badge.textContent = 'Not configured';
        if (connBtn) connBtn.textContent = 'Connect Google';
        if (discBtn) discBtn.style.display = 'none';
      }
    } catch (_) {}
  }

  const _onOAuthMessage = (ev) => {
    if (ev?.data?.type === 'odysseus-google-media') {
      if (ev.data.ok) {
        uiModule.showToast(`Connected Google (${ev.data.email || 'OK'})`);
        _loadGoogleStatus();
      }
    }
  };
  window.addEventListener('message', _onOAuthMessage);

  container.querySelector('#gm-save-google-cfg')?.addEventListener('click', async () => {
    const client_id = container.querySelector('#gm-client-id')?.value || undefined;
    const client_secret = container.querySelector('#gm-client-secret')?.value || undefined;
    const default_drive_folder_id = container.querySelector('#gm-drive-folder')?.value ?? '';
    const payload = { default_drive_folder_id };
    if (client_id) payload.client_id = client_id;
    if (client_secret) payload.client_secret = client_secret;
    const res = await fetch(`${API_BASE}/api/gallery/google/config`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      credentials: 'same-origin',
      body: JSON.stringify(payload),
    });
    const d = await res.json();
    if (res.ok && d.ok) {
      uiModule.showToast('Google media config saved');
      _loadGoogleStatus();
    } else {
      uiModule.showError(d.detail || 'Save failed');
    }
  });

  container.querySelector('#gm-google-connect-btn')?.addEventListener('click', () => {
    window.open(`${API_BASE}/api/gallery/google/connect`, 'odysseus-google-connect', 'width=560,height=680');
  });

  container.querySelector('#gm-google-disconnect-btn')?.addEventListener('click', async () => {
    await fetch(`${API_BASE}/api/gallery/google/disconnect`, { method: 'POST', credentials: 'same-origin' });
    uiModule.showToast('Google disconnected');
    _loadGoogleStatus();
  });

  // ---- Wire Google Photos Picker ----
  let _activePickerSessionId = null;
  let _pickerPollTimer = null;

  async function _runPickerImport(sessionId) {
    const st = container.querySelector('#gm-picker-status');
    const importNowBtn = container.querySelector('#gm-picker-import-now-btn');
    if (_pickerPollTimer) { clearInterval(_pickerPollTimer); _pickerPollTimer = null; }
    if (st) st.textContent = 'Downloading & indexing selected photos from Google Photos…';
    try {
      const res = await fetch(`${API_BASE}/api/gallery/google-photos/picker/session/${encodeURIComponent(sessionId)}/import`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        credentials: 'same-origin',
        body: JSON.stringify({
          album_id: container.querySelector('#gm-picker-album')?.value || null,
          run_ocr: !!container.querySelector('#gm-picker-ocr')?.checked,
          run_embed: !!container.querySelector('#gm-picker-embed')?.checked,
        }),
      });
      const d = await res.json();
      if (!res.ok || !d.ok) {
        if (st) st.textContent = d.detail || 'Import failed';
        uiModule.showError(d.detail || 'Google Photos import failed');
      } else {
        const msg = `Imported ${d.imported} photo${d.imported === 1 ? '' : 's'}${d.duplicates ? ` (${d.duplicates} duplicates skipped)` : ''}`;
        if (st) st.textContent = msg;
        uiModule.showToast(msg);
        if (importNowBtn) importNowBtn.style.display = 'none';
        _activePickerSessionId = null;
        if (onLibraryChanged) onLibraryChanged();
      }
    } catch (e) {
      if (st) st.textContent = `Error: ${e.message || e}`;
    }
  }

  container.querySelector('#gm-picker-start-btn')?.addEventListener('click', async () => {
    const st = container.querySelector('#gm-picker-status');
    const importNowBtn = container.querySelector('#gm-picker-import-now-btn');
    if (st) st.textContent = 'Starting Google Photos Picker session…';
    try {
      const res = await fetch(`${API_BASE}/api/gallery/google-photos/picker/session`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        credentials: 'same-origin',
        body: JSON.stringify({}),
      });
      const d = await res.json();
      if (!res.ok || !d.ok) {
        if (st) st.textContent = d.detail || 'Could not start Picker';
        uiModule.showError(d.detail || 'Could not start Google Photos Picker');
        return;
      }
      _activePickerSessionId = d.session_id;
      if (importNowBtn) importNowBtn.style.display = '';
      window.open(d.picker_uri, 'odysseus-google-photos-picker', 'width=980,height=760');
      if (st) st.textContent = 'Waiting for you to finish selecting photos in the Google Photos window…';

      if (_pickerPollTimer) clearInterval(_pickerPollTimer);
      let attempts = 0;
      _pickerPollTimer = setInterval(async () => {
        attempts++;
        if (attempts > 180 || !_activePickerSessionId) {
          clearInterval(_pickerPollTimer);
          _pickerPollTimer = null;
          return;
        }
        try {
          const pr = await fetch(`${API_BASE}/api/gallery/google-photos/picker/session/${encodeURIComponent(_activePickerSessionId)}`, {
            credentials: 'same-origin',
          });
          const pd = await pr.json();
          if (pd.media_items_set) {
            await _runPickerImport(_activePickerSessionId);
          }
        } catch (_) {}
      }, 3000);
    } catch (e) {
      if (st) st.textContent = `Error: ${e.message || e}`;
    }
  });

  container.querySelector('#gm-picker-import-now-btn')?.addEventListener('click', () => {
    if (_activePickerSessionId) _runPickerImport(_activePickerSessionId);
  });

  // ---- Wire Google Drive Bridge ----
  const _driveSelected = new Set();
  container.querySelector('#gm-drive-search-btn')?.addEventListener('click', async () => {
    const q = container.querySelector('#gm-drive-q')?.value || '';
    const folderId = container.querySelector('#gm-drive-search-folder')?.value?.trim() || '';
    const out = container.querySelector('#gm-drive-results');
    const impBtn = container.querySelector('#gm-drive-import-btn');
    _driveSelected.clear();
    if (out) out.innerHTML = '<div style="font-size:11px;opacity:0.6;">Searching Google Drive…</div>';
    const params = new URLSearchParams({ q, limit: '30' });
    if (folderId) params.set('folder_id', folderId);
    try {
      const res = await fetch(`${API_BASE}/api/gallery/drive/files?${params}`, { credentials: 'same-origin' });
      const d = await res.json();
      if (!res.ok || !d.ok) {
        if (out) out.innerHTML = `<div style="font-size:11px;color:var(--red,#e55);">${_esc(d.detail || 'Search failed')}</div>`;
        return;
      }
      const files = d.files || [];
      if (!files.length) {
        if (out) out.innerHTML = '<div style="font-size:11px;opacity:0.6;">No matching Drive media files found.</div>';
        if (impBtn) impBtn.style.display = 'none';
        return;
      }
      if (impBtn) impBtn.style.display = '';
      out.innerHTML = files.map(f => `
        <label style="border:1px solid var(--border);border-radius:8px;padding:6px;display:flex;flex-direction:column;gap:4px;cursor:pointer;font-size:11px;background:var(--bg);">
          <div style="display:flex;align-items:center;gap:6px;">
            <input type="checkbox" class="gm-drive-chk" value="${_esc(f.id)}" />
            <span style="white-space:nowrap;overflow:hidden;text-overflow:ellipsis;flex:1;" title="${_esc(f.name)}">${_esc(f.name)}</span>
          </div>
          ${f.thumbnailLink ? `<img src="${_esc(f.thumbnailLink)}" alt="" style="width:100%;height:88px;object-fit:cover;border-radius:5px;" referrerpolicy="no-referrer" />` : ''}
          ${f.webViewLink ? `<a href="${_esc(f.webViewLink)}" target="_blank" rel="noopener" style="font-size:10px;opacity:0.7;">Open in Drive ↗</a>` : ''}
        </label>
      `).join('');
      out.querySelectorAll('.gm-drive-chk').forEach(chk => {
        chk.addEventListener('change', () => {
          if (chk.checked) _driveSelected.add(chk.value);
          else _driveSelected.delete(chk.value);
        });
      });
    } catch (e) {
      if (out) out.innerHTML = `<div style="font-size:11px;color:var(--red,#e55);">${_esc(e.message || e)}</div>`;
    }
  });

  container.querySelector('#gm-drive-import-btn')?.addEventListener('click', async (e) => {
    const ids = [..._driveSelected];
    if (!ids.length) { uiModule.showToast('Select Drive files first'); return; }
    const btn = e.currentTarget;
    btn.disabled = true;
    btn.textContent = 'Importing…';
    try {
      const res = await fetch(`${API_BASE}/api/gallery/drive/import`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        credentials: 'same-origin',
        body: JSON.stringify({
          file_ids: ids,
          album_id: container.querySelector('#gm-picker-album')?.value || null,
          run_ocr: true,
          run_embed: true,
        }),
      });
      const d = await res.json();
      if (res.ok && d.ok) {
        uiModule.showToast(`Imported ${d.imported} from Drive${d.duplicates ? ` (${d.duplicates} dupes)` : ''}`);
        if (onLibraryChanged) onLibraryChanged();
      } else {
        uiModule.showError(d.detail || 'Drive import failed');
      }
    } finally {
      btn.disabled = false;
      btn.textContent = 'Import Selected';
    }
  });

  // ---- Wire Google Takeout ----
  container.querySelector('#gm-takeout-folder-btn')?.addEventListener('click', async () => {
    const folder_path = container.querySelector('#gm-takeout-folder')?.value?.trim();
    const st = container.querySelector('#gm-takeout-status');
    if (!folder_path) { uiModule.showToast('Enter a Takeout folder path first'); return; }
    if (st) st.textContent = 'Importing Takeout folder & parsing sidecar JSONs…';
    try {
      const res = await fetch(`${API_BASE}/api/gallery/takeout/import-folder`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        credentials: 'same-origin',
        body: JSON.stringify({
          folder_path,
          auto_albums: !!container.querySelector('#gm-takeout-albums')?.checked,
          run_ocr: !!container.querySelector('#gm-takeout-ocr')?.checked,
          run_embed: !!container.querySelector('#gm-takeout-embed')?.checked,
        }),
      });
      const d = await res.json();
      if (!res.ok || !d.ok) {
        if (st) st.textContent = d.detail || 'Takeout import failed';
        uiModule.showError(d.detail || 'Takeout import failed');
      } else {
        const msg = `Imported ${d.imported}/${d.found} files (${d.duplicates} dupes, ${d.albums_created} albums created)`;
        if (st) st.textContent = msg;
        uiModule.showToast(msg);
        if (onLibraryChanged) onLibraryChanged();
      }
    } catch (e) {
      if (st) st.textContent = `Error: ${e.message || e}`;
    }
  });

  container.querySelector('#gm-takeout-zip-input')?.addEventListener('change', async (e) => {
    const file = e.target.files?.[0];
    if (!file) return;
    const st = container.querySelector('#gm-takeout-status');
    if (st) st.textContent = `Uploading & importing ${file.name}…`;
    const fd = new FormData();
    fd.append('file', file);
    fd.append('auto_albums', container.querySelector('#gm-takeout-albums')?.checked ? 'true' : 'false');
    fd.append('run_ocr', container.querySelector('#gm-takeout-ocr')?.checked ? 'true' : 'false');
    fd.append('run_embed', container.querySelector('#gm-takeout-embed')?.checked ? 'true' : 'false');
    try {
      const res = await fetch(`${API_BASE}/api/gallery/takeout/import-zip`, {
        method: 'POST',
        body: fd,
        credentials: 'same-origin',
      });
      const d = await res.json();
      if (!res.ok || !d.ok) {
        if (st) st.textContent = d.detail || 'Zip import failed';
        uiModule.showError(d.detail || 'Takeout zip import failed');
      } else {
        const msg = `Imported ${d.imported}/${d.found} files (${d.duplicates} dupes, ${d.albums_created} albums created)`;
        if (st) st.textContent = msg;
        uiModule.showToast(msg);
        if (onLibraryChanged) onLibraryChanged();
      }
    } catch (err) {
      if (st) st.textContent = `Error: ${err.message || err}`;
    }
    e.target.value = '';
  });

  // ---- Wire Immich Connector ----
  const _immichSelected = new Set();
  async function _loadImmichStatus() {
    try {
      const res = await fetch(`${API_BASE}/api/gallery/immich/status`, { credentials: 'same-origin' });
      const d = await res.json();
      const urlEl = container.querySelector('#gm-immich-url');
      const badge = container.querySelector('#gm-immich-badge');
      if (urlEl && d.base_url) urlEl.value = d.base_url;
      if (badge) badge.textContent = d.configured ? 'Configured' : 'Not configured';
    } catch (_) {}
  }

  container.querySelector('#gm-immich-save-btn')?.addEventListener('click', async () => {
    const base_url = container.querySelector('#gm-immich-url')?.value?.trim();
    const api_key = container.querySelector('#gm-immich-key')?.value?.trim() || undefined;
    if (!base_url) { uiModule.showToast('Enter Immich URL'); return; }
    const res = await fetch(`${API_BASE}/api/gallery/immich/config`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      credentials: 'same-origin',
      body: JSON.stringify({ base_url, api_key }),
    });
    const d = await res.json();
    if (res.ok && d.ok) { uiModule.showToast('Immich config saved'); _loadImmichStatus(); }
    else uiModule.showError(d.detail || 'Save failed');
  });

  container.querySelector('#gm-immich-test-btn')?.addEventListener('click', async () => {
    const res = await fetch(`${API_BASE}/api/gallery/immich/test`, { method: 'POST', credentials: 'same-origin' });
    const d = await res.json();
    if (res.ok && d.ok) uiModule.showToast(`Immich connected (${d.user_email || d.user_name || 'OK'})`);
    else uiModule.showError(d.detail || 'Immich test failed');
  });

  container.querySelector('#gm-immich-search-btn')?.addEventListener('click', async () => {
    const q = container.querySelector('#gm-immich-q')?.value || '';
    const out = container.querySelector('#gm-immich-results');
    const impBtn = container.querySelector('#gm-immich-import-btn');
    const shareBtn = container.querySelector('#gm-immich-share-btn');
    _immichSelected.clear();
    if (out) out.innerHTML = '<div style="font-size:11px;opacity:0.6;">Searching Immich…</div>';
    try {
      const res = await fetch(`${API_BASE}/api/gallery/immich/search?q=${encodeURIComponent(q)}&size=36`, { credentials: 'same-origin' });
      const d = await res.json();
      if (!res.ok || !d.ok) {
        if (out) out.innerHTML = `<div style="font-size:11px;color:var(--red,#e55);">${_esc(d.detail || 'Search failed')}</div>`;
        return;
      }
      const items = d.items || [];
      if (!items.length) {
        if (out) out.innerHTML = '<div style="font-size:11px;opacity:0.6;">No Immich assets matched.</div>';
        if (impBtn) impBtn.style.display = 'none';
        if (shareBtn) shareBtn.style.display = 'none';
        return;
      }
      if (impBtn) impBtn.style.display = '';
      if (shareBtn) shareBtn.style.display = '';
      out.innerHTML = items.map(it => `
        <label style="border:1px solid var(--border);border-radius:8px;padding:5px;display:flex;flex-direction:column;gap:4px;cursor:pointer;font-size:10px;background:var(--bg);">
          <div style="display:flex;align-items:center;gap:4px;">
            <input type="checkbox" class="gm-immich-chk" value="${_esc(it.id)}" />
            <span style="white-space:nowrap;overflow:hidden;text-overflow:ellipsis;flex:1;" title="${_esc(it.filename)}">${_esc(it.filename)}</span>
          </div>
          <img src="${_esc(it.thumbnail_url)}" alt="" loading="lazy" style="width:100%;height:90px;object-fit:cover;border-radius:5px;" />
        </label>
      `).join('');
      out.querySelectorAll('.gm-immich-chk').forEach(chk => {
        chk.addEventListener('change', () => {
          if (chk.checked) _immichSelected.add(chk.value);
          else _immichSelected.delete(chk.value);
        });
      });
    } catch (e) {
      if (out) out.innerHTML = `<div style="font-size:11px;color:var(--red,#e55);">${_esc(e.message || e)}</div>`;
    }
  });

  container.querySelector('#gm-immich-import-btn')?.addEventListener('click', async (e) => {
    const ids = [..._immichSelected];
    if (!ids.length) { uiModule.showToast('Select Immich photos first'); return; }
    const btn = e.currentTarget;
    btn.disabled = true;
    try {
      const res = await fetch(`${API_BASE}/api/gallery/immich/import`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        credentials: 'same-origin',
        body: JSON.stringify({ asset_ids: ids, run_ocr: true, run_embed: true }),
      });
      const d = await res.json();
      if (res.ok && d.ok) {
        uiModule.showToast(`Imported ${d.imported} from Immich`);
        if (onLibraryChanged) onLibraryChanged();
      } else uiModule.showError(d.detail || 'Immich import failed');
    } finally {
      btn.disabled = false;
    }
  });

  container.querySelector('#gm-immich-share-btn')?.addEventListener('click', async () => {
    const ids = [..._immichSelected];
    if (!ids.length) { uiModule.showToast('Select Immich photos first'); return; }
    const res = await fetch(`${API_BASE}/api/gallery/immich/share`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      credentials: 'same-origin',
      body: JSON.stringify({ asset_ids: ids, description: 'Shared via Odysseus' }),
    });
    const d = await res.json();
    if (res.ok && d.ok && d.url) await _copyText(d.url, 'Immich share link created & copied');
    else uiModule.showError(d.detail || 'Immich share failed');
  });

  // ---- Wire OCR & Semantic Reindex ----
  container.querySelector('#gm-ocr-batch-btn')?.addEventListener('click', async (e) => {
    const btn = e.currentTarget;
    const st = container.querySelector('#gm-index-status');
    btn.disabled = true;
    if (st) st.textContent = 'Running local OCR on unindexed photos…';
    try {
      const res = await fetch(`${API_BASE}/api/gallery/ocr-batch`, { method: 'POST', credentials: 'same-origin' });
      const d = await res.json();
      if (res.ok && d.ok) {
        const msg = `OCR scanned ${d.processed} photo(s); extracted text from ${d.with_text}.`;
        if (st) st.textContent = msg;
        uiModule.showToast(msg);
        if (onLibraryChanged) onLibraryChanged();
      } else uiModule.showError(d.detail || 'OCR batch failed');
    } finally {
      btn.disabled = false;
    }
  });

  container.querySelector('#gm-reindex-btn')?.addEventListener('click', async (e) => {
    const btn = e.currentTarget;
    const st = container.querySelector('#gm-index-status');
    btn.disabled = true;
    if (st) st.textContent = 'Building semantic search vectors…';
    try {
      const res = await fetch(`${API_BASE}/api/gallery/reindex-search`, { method: 'POST', credentials: 'same-origin' });
      const d = await res.json();
      if (res.ok && d.ok) {
        const msg = `Indexed ${d.indexed}/${d.checked} photos for semantic search.`;
        if (st) st.textContent = msg;
        uiModule.showToast(msg);
      } else uiModule.showError(d.detail || 'Reindex failed');
    } finally {
      btn.disabled = false;
    }
  });

  // ---- Wire Active Share Links ----
  async function _loadShares() {
    const list = container.querySelector('#gm-shares-list');
    if (!list) return;
    try {
      const res = await fetch(`${API_BASE}/api/gallery/shares`, { credentials: 'same-origin' });
      const d = await res.json();
      const shares = d.shares || [];
      if (!shares.length) {
        list.innerHTML = '<div style="font-size:11px;opacity:0.6;">No active share links yet. Select photos or open a photo/album to create one.</div>';
        return;
      }
      list.innerHTML = shares.map(s => `
        <div style="display:flex;align-items:center;justify-content:space-between;gap:8px;padding:8px 10px;border:1px solid var(--border);border-radius:8px;font-size:12px;flex-wrap:wrap;">
          <div style="min-width:160px;flex:1;">
            <div style="font-weight:600;">${_esc(s.title)} <span style="opacity:0.6;font-weight:normal;font-size:11px;">(${s.item_count} item${s.item_count === 1 ? '' : 's'} · ${s.view_count} view${s.view_count === 1 ? '' : 's'})</span></div>
            <div style="font-size:10px;opacity:0.65;margin-top:2px;">
              ${s.has_password ? '🔒 Password' : '🌐 Link'}${s.expires_at ? ` · Expires ${new Date(s.expires_at).toLocaleDateString()}` : ''}${!s.allow_download ? ' · View-only' : ''}
            </div>
          </div>
          <div style="display:flex;gap:6px;">
            <button class="memory-toolbar-btn gm-share-copy" data-url="${_esc(s.url)}">Copy</button>
            <a class="memory-toolbar-btn" href="${_esc(s.url)}" target="_blank" rel="noopener" style="text-decoration:none;">Open</a>
            <button class="memory-toolbar-btn gm-share-revoke" data-id="${_esc(s.id)}" style="color:var(--red,#e55);">Revoke</button>
          </div>
        </div>
      `).join('');
      list.querySelectorAll('.gm-share-copy').forEach(b => {
        b.addEventListener('click', () => _copyText(b.dataset.url, 'Share link copied'));
      });
      list.querySelectorAll('.gm-share-revoke').forEach(b => {
        b.addEventListener('click', async () => {
          const r = await fetch(`${API_BASE}/api/gallery/shares/${encodeURIComponent(b.dataset.id)}`, {
            method: 'DELETE',
            credentials: 'same-origin',
          });
          if (r.ok) { uiModule.showToast('Share link revoked'); _loadShares(); }
        });
      });
    } catch (_) {}
  }

  container.querySelector('#gm-shares-refresh-btn')?.addEventListener('click', _loadShares);

  await Promise.all([_loadGoogleStatus(), _loadImmichStatus(), _loadShares()]);
}
