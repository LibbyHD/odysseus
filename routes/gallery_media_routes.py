"""Gallery cloud integrations (Google Photos Picker, Google Drive, Google Takeout,
Immich), local OCR + semantic search indexing, and public/password-protected share links."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import html
import io
import json
import logging
import os
import re
import secrets
import uuid
import zipfile
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional

import bcrypt
from fastapi import APIRouter, HTTPException, Query, Request, Response
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse

from core.database import (
    GalleryAlbum,
    GalleryImage,
    GalleryShare,
    GoogleMediaConnection,
    SessionLocal,
)
from services.google_media import (
    GOOGLE_MEDIA_SCOPES,
    build_google_auth_url,
    create_picker_session,
    drive_import_files,
    drive_list_files,
    drive_upload_gallery_image,
    exchange_google_code,
    extract_ocr_text,
    get_gallery_dir,
    get_google_client_credentials,
    get_immich_config,
    get_picker_session,
    get_valid_google_access_token,
    immich_create_shared_link,
    immich_fetch_thumbnail,
    immich_import_assets,
    immich_ping,
    immich_search,
    import_picker_session,
    import_takeout_folder,
    import_takeout_zip,
    save_google_client_config,
    save_immich_config,
    update_image_search_embedding,
)
from src.auth_helpers import get_current_user, require_user, _auth_disabled

logger = logging.getLogger(__name__)

GOOGLE_MEDIA_STATE_COOKIE = "odysseus_gmedia_oauth_state"
_SHARE_COOKIE_PREFIX = "odysseus_gshare_"


def _public_base(request: Request) -> str:
    configured = os.getenv("LIBBY_PUBLIC_BASE_URL", "").strip()
    if configured:
        return configured.rstrip("/")
    return str(request.base_url).rstrip("/")


def _google_callback_uri(request: Request) -> str:
    return f"{_public_base(request)}/api/gallery/google/callback"


def _cookie_kwargs() -> Dict[str, Any]:
    return {
        "httponly": True,
        "samesite": "lax",
        "secure": os.getenv("SECURE_COOKIES", "false").lower() == "true",
        "path": "/",
    }


def _require_user(request: Request) -> str:
    """Return authenticated username, or '__local__' when AUTH_ENABLED=false."""
    user = require_user(request)
    return user if user else "__local__"


def _img_owner_filter(q, user: str):
    if user and user != "__local__":
        return q.filter(GalleryImage.owner == user)
    if _auth_disabled():
        return q
    return q.filter(GalleryImage.owner == user)


def _album_owner_filter(q, user: str):
    if user and user != "__local__":
        return q.filter(GalleryAlbum.owner == user)
    if _auth_disabled():
        return q
    return q.filter(GalleryAlbum.owner == user)


def _db_img_owner(user: str) -> Optional[str]:
    return None if (user == "__local__" and _auth_disabled()) else user


def _share_secret_key() -> bytes:
    # Derive an HMAC signing key from existing secret or process fallback
    seed = os.getenv("SESSION_SECRET") or os.getenv("ODYSSEUS_SECRET_KEY") or ""
    if not seed:
        key_file = Path("data/.app_key")
        if key_file.exists():
            seed = key_file.read_text(encoding="utf-8", errors="ignore").strip()
    if not seed:
        seed = "odysseus-gallery-share-default-key"
    return hashlib.sha256(seed.encode("utf-8")).digest()


def _sign_share_unlock(token: str, pw_hash: str) -> str:
    msg = f"{token}:{pw_hash}".encode("utf-8")
    return hmac.new(_share_secret_key(), msg, hashlib.sha256).hexdigest()


def _is_share_unlocked(request: Request, share: GalleryShare) -> bool:
    if not share.password_hash:
        return True
    cookie_name = f"{_SHARE_COOKIE_PREFIX}{share.id[:12]}"
    provided = request.cookies.get(cookie_name) or ""
    expected = _sign_share_unlock(share.token, share.password_hash)
    return bool(provided) and hmac.compare_digest(provided, expected)


def _load_active_share(db, token: str) -> GalleryShare:
    share = (
        db.query(GalleryShare)
        .filter(GalleryShare.token == token, GalleryShare.is_active == True)
        .first()
    )
    if not share:
        raise HTTPException(404, "Share link not found or revoked")
    if share.expires_at and share.expires_at < datetime.utcnow():
        raise HTTPException(410, "This share link has expired")
    return share


def _resolve_share_images(db, share: GalleryShare) -> List[GalleryImage]:
    if share.share_type == "album" and share.album_id:
        q = db.query(GalleryImage).filter(
            GalleryImage.album_id == share.album_id,
            GalleryImage.is_active == True,
        )
        q = _img_owner_filter(q, share.owner)
        return q.order_by(GalleryImage.taken_at.desc(), GalleryImage.created_at.desc()).all()
    try:
        ids = json.loads(share.image_ids or "[]")
    except Exception:
        ids = []
    if not ids:
        return []
    q = db.query(GalleryImage).filter(
        GalleryImage.id.in_(ids),
        GalleryImage.is_active == True,
    )
    rows = _img_owner_filter(q, share.owner).all()
    by_id = {r.id: r for r in rows}
    return [by_id[i] for i in ids if i in by_id]


def _share_to_dict(share: GalleryShare, base_url: str, item_count: int = 0) -> Dict[str, Any]:
    return {
        "id": share.id,
        "token": share.token,
        "url": f"{base_url}/share/gallery/{share.token}",
        "title": share.title,
        "description": share.description or "",
        "share_type": share.share_type,
        "album_id": share.album_id,
        "item_count": item_count,
        "has_password": bool(share.password_hash),
        "allow_download": bool(share.allow_download),
        "expires_at": share.expires_at.isoformat() if share.expires_at else None,
        "view_count": share.view_count or 0,
        "is_active": bool(share.is_active),
        "created_at": share.created_at.isoformat() if share.created_at else None,
    }


def _mime_for_filename(filename: str) -> str:
    ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    return {
        "png": "image/png",
        "jpg": "image/jpeg",
        "jpeg": "image/jpeg",
        "webp": "image/webp",
        "gif": "image/gif",
        "mp4": "video/mp4",
        "mov": "video/quicktime",
        "webm": "video/webm",
        "mkv": "video/x-matroska",
        "m4v": "video/mp4",
    }.get(ext, "application/octet-stream")


def _render_share_page(share: GalleryShare, unlocked: bool, images: List[GalleryImage]) -> str:
    safe_title = html.escape(share.title or "Shared Photos")
    safe_desc = html.escape(share.description or "")
    token = html.escape(share.token)
    allow_dl = bool(share.allow_download)

    if not unlocked:
        return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>{safe_title} — Protected Share</title>
<style>
  :root {{ color-scheme: dark light; }}
  body {{ margin:0; font-family: system-ui, -apple-system, Segoe UI, Roboto, sans-serif;
         background:#0f1115; color:#eef1f6; min-height:100vh; display:flex; align-items:center; justify-content:center; padding:20px; }}
  .card {{ width:100%; max-width:380px; background:#171b22; border:1px solid #2a3140; border-radius:14px; padding:24px; box-shadow:0 16px 40px rgba(0,0,0,.35); }}
  h1 {{ margin:0 0 8px; font-size:20px; }}
  p {{ margin:0 0 16px; color:#9aa4b5; font-size:14px; }}
  input {{ width:100%; box-sizing:border-box; padding:10px 12px; border-radius:8px; border:1px solid #323b4d; background:#0d1016; color:#fff; font-size:14px; margin-bottom:12px; }}
  button {{ width:100%; padding:10px 14px; border-radius:8px; border:none; background:#4f8cff; color:#fff; font-weight:600; cursor:pointer; font-size:14px; }}
  button:hover {{ background:#3d7cf2; }}
  .err {{ color:#ff6b7a; font-size:13px; margin-top:10px; min-height:18px; }}
</style>
</head>
<body>
  <div class="card">
    <h1>{safe_title}</h1>
    <p>This shared gallery is password-protected.</p>
    <form id="unlock-form">
      <input type="password" id="pw" placeholder="Enter share password" required autofocus />
      <button type="submit">Unlock Photos</button>
      <div class="err" id="err"></div>
    </form>
  </div>
  <script>
    document.getElementById('unlock-form').addEventListener('submit', async (e) => {{
      e.preventDefault();
      const err = document.getElementById('err');
      err.textContent = '';
      const res = await fetch('/api/share/gallery/{token}/unlock', {{
        method: 'POST',
        headers: {{ 'Content-Type': 'application/json' }},
        body: JSON.stringify({{ password: document.getElementById('pw').value }})
      }});
      if (res.ok) {{ window.location.reload(); }}
      else {{ const d = await res.json().catch(() => ({{}})); err.textContent = d.detail || 'Incorrect password'; }}
    }});
  </script>
</body>
</html>"""

    cards_html = []
    for img in images:
        media_url = f"/api/share/gallery/{token}/media/{html.escape(img.id)}"
        caption = html.escape((img.prompt or "").strip() or img.filename)
        is_vid = img.filename.rsplit(".", 1)[-1].lower() in ("mp4", "mov", "webm", "mkv", "m4v")
        date_str = (img.taken_at or img.created_at).strftime("%Y-%m-%d") if (img.taken_at or img.created_at) else ""
        media_tag = (
            f'<video src="{media_url}" controls preload="metadata" playsinline></video>'
            if is_vid
            else f'<img src="{media_url}" alt="{caption}" loading="lazy" onclick="openLightbox(\'{media_url}\', \'{caption}\')" />'
        )
        dl_link = (
            f'<a class="dl" href="{media_url}?download=1" download>Download</a>'
            if allow_dl
            else ""
        )
        cards_html.append(
            f'<div class="tile"><div class="media">{media_tag}</div>'
            f'<div class="meta"><div class="cap" title="{caption}">{caption}</div>'
            f'<div class="sub"><span>{html.escape(date_str)}</span>{dl_link}</div></div></div>'
        )

    zip_btn = (
        f'<a class="btn" href="/api/share/gallery/{token}/zip">Download All (.zip)</a>'
        if allow_dl and len(images) > 1
        else (
            f'<a class="btn" href="/api/share/gallery/{token}/media/{html.escape(images[0].id)}?download=1">Download</a>'
            if allow_dl and len(images) == 1
            else ""
        )
    )
    count_label = f"{len(images)} item{'s' if len(images) != 1 else ''}"
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>{safe_title}</title>
<style>
  :root {{ color-scheme: dark; }}
  body {{ margin:0; font-family: system-ui, -apple-system, Segoe UI, Roboto, sans-serif; background:#0d1016; color:#eef1f6; }}
  header {{ max-width:1200px; margin:0 auto; padding:24px 20px 12px; display:flex; flex-wrap:wrap; align-items:center; justify-content:space-between; gap:12px; border-bottom:1px solid #222938; }}
  h1 {{ margin:0; font-size:22px; }}
  .desc {{ color:#9aa4b5; font-size:14px; margin-top:4px; }}
  .btn {{ display:inline-flex; align-items:center; gap:6px; padding:9px 14px; border-radius:8px; background:#4f8cff; color:#fff; text-decoration:none; font-weight:600; font-size:13px; }}
  .btn:hover {{ background:#3b7bf2; }}
  main {{ max-width:1200px; margin:0 auto; padding:20px; display:grid; grid-template-columns:repeat(auto-fill, minmax(230px, 1fr)); gap:14px; }}
  .tile {{ background:#161b24; border:1px solid #232b3b; border-radius:10px; overflow:hidden; display:flex; flex-direction:column; }}
  .media {{ aspect-ratio:4/3; background:#0a0d12; display:flex; align-items:center; justify-content:center; overflow:hidden; }}
  .media img, .media video {{ width:100%; height:100%; object-fit:cover; cursor:pointer; }}
  .meta {{ padding:10px 12px; display:flex; flex-direction:column; gap:4px; }}
  .cap {{ font-size:13px; font-weight:500; white-space:nowrap; overflow:hidden; text-overflow:ellipsis; }}
  .sub {{ display:flex; justify-content:space-between; align-items:center; font-size:11px; color:#8f9bb0; }}
  .dl {{ color:#7db0ff; text-decoration:none; }}
  .dl:hover {{ text-decoration:underline; }}
  #lb {{ position:fixed; inset:0; background:rgba(0,0,0,.9); display:none; align-items:center; justify-content:center; flex-direction:column; padding:24px; z-index:999; }}
  #lb img {{ max-width:92vw; max-height:82vh; border-radius:8px; }}
  #lb-cap {{ margin-top:12px; color:#cfd6e4; font-size:14px; }}
</style>
</head>
<body>
  <header>
    <div>
      <h1>{safe_title}</h1>
      <div class="desc">{count_label}{(' · ' + safe_desc) if safe_desc else ''}</div>
    </div>
    {zip_btn}
  </header>
  <main>{''.join(cards_html) or '<p style="color:#8f9bb0;">No items in this share.</p>'}</main>
  <div id="lb" onclick="this.style.display='none'">
    <img id="lb-img" src="" alt="" />
    <div id="lb-cap"></div>
  </div>
  <script>
    function openLightbox(url, cap) {{
      document.getElementById('lb-img').src = url;
      document.getElementById('lb-cap').textContent = cap;
      document.getElementById('lb').style.display = 'flex';
    }}
    document.addEventListener('keydown', (e) => {{ if (e.key === 'Escape') document.getElementById('lb').style.display = 'none'; }});
  </script>
</body>
</html>"""


def setup_gallery_media_routes() -> APIRouter:
    router = APIRouter(tags=["gallery-media"])

    # ------------------------------------------------------------------
    # Google Account OAuth & Configuration (Picker API + Drive Bridge)
    # ------------------------------------------------------------------

    @router.get("/api/gallery/google/status")
    async def google_media_status(request: Request):
        user = _require_user(request)
        db = SessionLocal()
        try:
            cid, csec, cred_source = get_google_client_credentials(db, user)
            conn = (
                db.query(GoogleMediaConnection)
                .filter(
                    GoogleMediaConnection.owner == user,
                    GoogleMediaConnection.provider == "google",
                )
                .first()
            )
            cfg = {}
            if conn and conn.config_json:
                try:
                    cfg = json.loads(conn.config_json)
                except Exception:
                    cfg = {}
            connected = bool(conn and (conn.access_token or conn.refresh_token))
            return {
                "configured": bool(cid and csec),
                "credential_source": cred_source,
                "client_id_hint": (cid[:12] + "…" + cid[-10:]) if len(cid) > 26 else cid,
                "connected": connected,
                "account_email": conn.account_email if conn else None,
                "scopes": (conn.scopes or "").split() if conn else [],
                "default_drive_folder_id": cfg.get("default_drive_folder_id", ""),
                "redirect_uri": _google_callback_uri(request),
                "required_scopes": GOOGLE_MEDIA_SCOPES,
            }
        finally:
            db.close()

    @router.post("/api/gallery/google/config")
    async def google_media_save_config(request: Request):
        user = _require_user(request)
        data = await request.json()
        db = SessionLocal()
        try:
            save_google_client_config(
                db,
                user,
                client_id=data.get("client_id"),
                client_secret=data.get("client_secret"),
                default_drive_folder_id=data.get("default_drive_folder_id"),
            )
            cid, csec, source = get_google_client_credentials(db, user)
            return {
                "ok": True,
                "configured": bool(cid and csec),
                "credential_source": source,
                "redirect_uri": _google_callback_uri(request),
            }
        finally:
            db.close()

    @router.get("/api/gallery/google/connect")
    async def google_media_connect(request: Request):
        user = _require_user(request)
        db = SessionLocal()
        try:
            cid, csec, _ = get_google_client_credentials(db, user)
        finally:
            db.close()
        if not cid or not csec:
            raise HTTPException(
                400,
                "Google OAuth Client ID and Secret are not configured. "
                "Add them in Gallery → Cloud & Share or set GOOGLE_OAUTH_CLIENT_ID / GOOGLE_OAUTH_CLIENT_SECRET.",
            )
        state = secrets.token_urlsafe(32)
        auth_url = build_google_auth_url(cid, _google_callback_uri(request), state)
        res = RedirectResponse(auth_url)
        res.set_cookie(GOOGLE_MEDIA_STATE_COOKIE, state, max_age=600, **_cookie_kwargs())
        return res

    @router.get("/api/gallery/google/callback")
    async def google_media_callback(request: Request):
        try:
            user = _require_user(request)
        except HTTPException:
            return HTMLResponse("<h3>Please sign in to Odysseus first, then retry Google Connect.</h3>", status_code=401)

        err = request.query_params.get("error")
        if err:
            safe_err = html.escape(err)
            return HTMLResponse(
                f"<h3>Google authorization cancelled</h3><p>{safe_err}</p>"
                "<script>if(window.opener){window.opener.postMessage({type:'odysseus-google-media',ok:false},'*');}</script>",
                status_code=400,
            )

        code = request.query_params.get("code")
        state = request.query_params.get("state")
        expected = request.cookies.get(GOOGLE_MEDIA_STATE_COOKIE)
        if not code or not state or state != expected:
            raise HTTPException(400, "Invalid or expired Google OAuth state")

        db = SessionLocal()
        try:
            info = await exchange_google_code(db, user, code, _google_callback_uri(request))
        except Exception as exc:
            raise HTTPException(400, str(exc))
        finally:
            db.close()

        safe_email = html.escape(info.get("email") or "Google account")
        nonce = html.escape(str(getattr(request.state, "csp_nonce", "") or ""))
        email_js = json.dumps(info.get("email") or "")
        res = HTMLResponse(
            f"""<!DOCTYPE html><html><body style="font-family:system-ui;background:#0f1115;color:#eef1f6;padding:28px;text-align:center;">
            <h2>Google Connected</h2>
            <p>Connected as <strong>{safe_email}</strong> for Google Photos Picker &amp; Google Drive.</p>
            <p>Returning you to Libby…</p>
            <script nonce="{nonce}">
              const msg = {{ type: 'odysseus-google-media', ok: true, email: {email_js} }};
              try {{ if (window.opener) window.opener.postMessage(msg, '*'); }} catch (_) {{}}
              try {{ const bc = new BroadcastChannel('odysseus-google-media'); bc.postMessage(msg); bc.close(); }} catch (_) {{}}
              try {{ localStorage.setItem('odysseus_google_connected', String(Date.now())); }} catch (_) {{}}
              setTimeout(() => window.close(), 900);
            </script></body></html>"""
        )
        res.delete_cookie(GOOGLE_MEDIA_STATE_COOKIE, path="/")
        return res

    @router.post("/api/gallery/google/disconnect")
    async def google_media_disconnect(request: Request):
        user = _require_user(request)
        db = SessionLocal()
        try:
            conn = (
                db.query(GoogleMediaConnection)
                .filter(
                    GoogleMediaConnection.owner == user,
                    GoogleMediaConnection.provider == "google",
                )
                .first()
            )
            if conn:
                conn.access_token = None
                conn.refresh_token = None
                conn.token_expires_at = None
                conn.account_email = None
                conn.scopes = ""
                db.commit()
            return {"ok": True}
        finally:
            db.close()

    # ------------------------------------------------------------------
    # Pathway 1: Google Photos Picker API
    # ------------------------------------------------------------------

    @router.post("/api/gallery/google-photos/picker/session")
    async def google_photos_create_picker(request: Request):
        user = _require_user(request)
        try:
            body = await request.json()
        except Exception:
            body = {}
        max_items = body.get("max_item_count")
        db = SessionLocal()
        try:
            token = await get_valid_google_access_token(db, user)
            session = await create_picker_session(token, max_item_count=max_items)
            return {
                "ok": True,
                "session_id": session.get("id"),
                "picker_uri": session.get("pickerUri"),
                "polling_config": session.get("pollingConfig") or {},
                "expire_time": session.get("expireTime"),
            }
        except ValueError as exc:
            raise HTTPException(400, str(exc))
        finally:
            db.close()

    @router.get("/api/gallery/google-photos/picker/session/{session_id}")
    async def google_photos_poll_picker(request: Request, session_id: str):
        user = _require_user(request)
        db = SessionLocal()
        try:
            token = await get_valid_google_access_token(db, user)
            session = await get_picker_session(token, session_id)
            return {
                "ok": True,
                "session_id": session.get("id") or session_id,
                "media_items_set": bool(session.get("mediaItemsSet")),
                "polling_config": session.get("pollingConfig") or {},
                "expire_time": session.get("expireTime"),
            }
        except ValueError as exc:
            raise HTTPException(400, str(exc))
        finally:
            db.close()

    @router.post("/api/gallery/google-photos/picker/session/{session_id}/import")
    async def google_photos_import_picker(request: Request, session_id: str):
        user = _require_user(request)
        try:
            body = await request.json()
        except Exception:
            body = {}
        album_id = body.get("album_id") or None
        run_ocr = bool(body.get("run_ocr", True))
        run_embed = bool(body.get("run_embed", True))
        db = SessionLocal()
        try:
            token = await get_valid_google_access_token(db, user)
            return await import_picker_session(
                db,
                _db_img_owner(user),
                token,
                session_id,
                album_id=album_id,
                run_ocr=run_ocr,
                run_embed=run_embed,
            )
        except ValueError as exc:
            raise HTTPException(400, str(exc))
        finally:
            db.close()

    # ------------------------------------------------------------------
    # Pathway 2A: Google Takeout Importer (ZIP upload or Local Folder)
    # ------------------------------------------------------------------

    @router.post("/api/gallery/takeout/import-zip")
    async def gallery_takeout_import_zip(request: Request):
        user = _require_user(request)
        form = await request.form()
        file = form.get("file")
        if not file or not hasattr(file, "read"):
            raise HTTPException(400, "No Takeout .zip archive uploaded")
        zip_bytes = await file.read()
        album_id = form.get("album_id") or None
        auto_albums = str(form.get("auto_albums", "true")).lower() != "false"
        run_ocr = str(form.get("run_ocr", "false")).lower() == "true"
        run_embed = str(form.get("run_embed", "true")).lower() != "false"

        def _run():
            db = SessionLocal()
            try:
                return import_takeout_zip(
                    db,
                    _db_img_owner(user),
                    zip_bytes,
                    album_id=album_id,
                    auto_albums=auto_albums,
                    run_ocr=run_ocr,
                    run_embed=run_embed,
                )
            finally:
                db.close()

        try:
            return await asyncio.to_thread(_run)
        except zipfile.BadZipFile:
            raise HTTPException(400, "Uploaded file is not a valid .zip archive")
        except Exception as exc:
            raise HTTPException(400, str(exc))

    @router.post("/api/gallery/takeout/import-folder")
    async def gallery_takeout_import_folder(request: Request):
        user = _require_user(request)
        data = await request.json()
        folder_path = (data.get("folder_path") or "").strip()
        if not folder_path:
            raise HTTPException(400, "folder_path is required")
        album_id = data.get("album_id") or None
        auto_albums = bool(data.get("auto_albums", True))
        run_ocr = bool(data.get("run_ocr", False))
        run_embed = bool(data.get("run_embed", True))
        max_files = int(data.get("max_files") or 500)

        def _run():
            db = SessionLocal()
            try:
                return import_takeout_folder(
                    db,
                    _db_img_owner(user),
                    folder_path,
                    album_id=album_id,
                    auto_albums=auto_albums,
                    run_ocr=run_ocr,
                    run_embed=run_embed,
                    max_files=max_files,
                )
            finally:
                db.close()

        try:
            return await asyncio.to_thread(_run)
        except ValueError as exc:
            raise HTTPException(400, str(exc))

    # ------------------------------------------------------------------
    # Pathway 2B: Immich Connector (Full-Library Smart Search & Share)
    # ------------------------------------------------------------------

    @router.get("/api/gallery/immich/status")
    async def gallery_immich_status(request: Request):
        user = _require_user(request)
        db = SessionLocal()
        try:
            cfg = get_immich_config(db, user)
            return {
                "configured": cfg["configured"],
                "base_url": cfg["base_url"],
                "has_api_key": bool(cfg["api_key"]),
            }
        finally:
            db.close()

    @router.post("/api/gallery/immich/config")
    async def gallery_immich_save_config(request: Request):
        user = _require_user(request)
        data = await request.json()
        base_url = (data.get("base_url") or "").strip()
        api_key = data.get("api_key")
        if not base_url:
            raise HTTPException(400, "Immich base_url is required")
        db = SessionLocal()
        try:
            res = save_immich_config(db, user, base_url, api_key)
            return {"ok": True, **res}
        finally:
            db.close()

    @router.post("/api/gallery/immich/test")
    async def gallery_immich_test(request: Request):
        user = _require_user(request)
        db = SessionLocal()
        try:
            cfg = get_immich_config(db, user)
        finally:
            db.close()
        if not cfg["configured"]:
            raise HTTPException(400, "Immich URL and API key are not configured")
        try:
            return await immich_ping(cfg["base_url"], cfg["api_key"])
        except ValueError as exc:
            raise HTTPException(400, str(exc))

    @router.get("/api/gallery/immich/search")
    async def gallery_immich_search(
        request: Request,
        q: str = Query(""),
        size: int = Query(36, ge=1, le=100),
    ):
        user = _require_user(request)
        db = SessionLocal()
        try:
            cfg = get_immich_config(db, user)
        finally:
            db.close()
        if not cfg["configured"]:
            raise HTTPException(400, "Immich is not configured")
        try:
            items = await immich_search(cfg["base_url"], cfg["api_key"], query=q, size=size)
            return {"ok": True, "items": items}
        except ValueError as exc:
            raise HTTPException(400, str(exc))

    @router.get("/api/gallery/immich/thumbnail/{asset_id}")
    async def gallery_immich_thumbnail(request: Request, asset_id: str):
        user = _require_user(request)
        if not re.match(r"^[a-zA-Z0-9_-]{4,80}$", asset_id):
            raise HTTPException(400, "Invalid asset_id")
        db = SessionLocal()
        try:
            cfg = get_immich_config(db, user)
        finally:
            db.close()
        if not cfg["configured"]:
            raise HTTPException(400, "Immich is not configured")
        try:
            data, mime = await immich_fetch_thumbnail(cfg["base_url"], cfg["api_key"], asset_id)
            return Response(content=data, media_type=mime, headers={"Cache-Control": "private, max-age=3600"})
        except ValueError as exc:
            raise HTTPException(404, str(exc))

    @router.post("/api/gallery/immich/import")
    async def gallery_immich_import(request: Request):
        user = _require_user(request)
        data = await request.json()
        asset_ids = data.get("asset_ids") or []
        if not asset_ids:
            raise HTTPException(400, "asset_ids is required")
        album_id = data.get("album_id") or None
        run_ocr = bool(data.get("run_ocr", True))
        run_embed = bool(data.get("run_embed", True))
        db = SessionLocal()
        try:
            cfg = get_immich_config(db, user)
            if not cfg["configured"]:
                raise HTTPException(400, "Immich is not configured")
            return await immich_import_assets(
                db,
                _db_img_owner(user),
                cfg["base_url"],
                cfg["api_key"],
                asset_ids,
                album_id=album_id,
                run_ocr=run_ocr,
                run_embed=run_embed,
            )
        except ValueError as exc:
            raise HTTPException(400, str(exc))
        finally:
            db.close()

    @router.post("/api/gallery/immich/share")
    async def gallery_immich_share(request: Request):
        user = _require_user(request)
        data = await request.json()
        asset_ids = data.get("asset_ids") or []
        if not asset_ids:
            raise HTTPException(400, "asset_ids is required")
        db = SessionLocal()
        try:
            cfg = get_immich_config(db, user)
        finally:
            db.close()
        if not cfg["configured"]:
            raise HTTPException(400, "Immich is not configured")
        try:
            return await immich_create_shared_link(
                cfg["base_url"],
                cfg["api_key"],
                asset_ids,
                description=data.get("description") or "",
                expires_hours=data.get("expires_hours"),
                password=data.get("password") or None,
                allow_download=bool(data.get("allow_download", True)),
            )
        except ValueError as exc:
            raise HTTPException(400, str(exc))

    # ------------------------------------------------------------------
    # Pathway 3: Google Drive Bridge (Browse, Search, Import, Upload & Share)
    # ------------------------------------------------------------------

    @router.get("/api/gallery/drive/files")
    async def gallery_drive_files(
        request: Request,
        q: str = Query(""),
        folder_id: Optional[str] = Query(None),
        limit: int = Query(30, ge=1, le=100),
        media_only: bool = Query(True),
    ):
        user = _require_user(request)
        db = SessionLocal()
        try:
            token = await get_valid_google_access_token(db, user)
            files = await drive_list_files(
                token,
                query=q,
                folder_id=folder_id,
                page_size=limit,
                media_only=media_only,
            )
            return {"ok": True, "files": files}
        except ValueError as exc:
            raise HTTPException(400, str(exc))
        finally:
            db.close()

    @router.post("/api/gallery/drive/import")
    async def gallery_drive_import(request: Request):
        user = _require_user(request)
        data = await request.json()
        file_ids = data.get("file_ids") or []
        if not file_ids:
            raise HTTPException(400, "file_ids is required")
        album_id = data.get("album_id") or None
        run_ocr = bool(data.get("run_ocr", True))
        run_embed = bool(data.get("run_embed", True))
        db = SessionLocal()
        try:
            token = await get_valid_google_access_token(db, user)
            return await drive_import_files(
                db,
                _db_img_owner(user),
                token,
                file_ids,
                album_id=album_id,
                run_ocr=run_ocr,
                run_embed=run_embed,
            )
        except ValueError as exc:
            raise HTTPException(400, str(exc))
        finally:
            db.close()

    @router.post("/api/gallery/drive/upload")
    async def gallery_drive_upload(request: Request):
        user = _require_user(request)
        data = await request.json()
        image_ids = data.get("image_ids") or []
        if isinstance(image_ids, str):
            image_ids = [image_ids]
        if not image_ids:
            raise HTTPException(400, "image_ids is required")
        folder_id = data.get("folder_id") or None
        make_public = bool(data.get("make_public", True))

        db = SessionLocal()
        try:
            token = await get_valid_google_access_token(db, user)
            if not folder_id:
                conn = (
                    db.query(GoogleMediaConnection)
                    .filter(
                        GoogleMediaConnection.owner == user,
                        GoogleMediaConnection.provider == "google",
                    )
                    .first()
                )
                if conn and conn.config_json:
                    try:
                        folder_id = json.loads(conn.config_json).get("default_drive_folder_id") or None
                    except Exception:
                        pass

            imgs = _img_owner_filter(
                db.query(GalleryImage).filter(
                    GalleryImage.id.in_(image_ids),
                    GalleryImage.is_active == True,
                ),
                user,
            ).all()
            if not imgs:
                raise HTTPException(404, "No matching gallery images found")

            uploaded = []
            errors = []
            img_dir = get_gallery_dir()
            for img in imgs:
                path = img_dir / img.filename
                if not path.exists():
                    errors.append(f"{img.filename}: file missing on disk")
                    continue
                ext = Path(img.filename).suffix or ".jpg"
                clean_title = re.sub(r"[^\w\-. ]+", "", (img.prompt or "").strip())[:80].strip()
                drive_name = f"{clean_title}{ext}" if clean_title else img.filename
                try:
                    res = await drive_upload_gallery_image(
                        token,
                        drive_name,
                        path.read_bytes(),
                        _mime_for_filename(img.filename),
                        folder_id=folder_id,
                        make_public=make_public,
                    )
                    if res.get("web_view_link"):
                        img.external_url = res["web_view_link"]
                    uploaded.append({"image_id": img.id, **res})
                except Exception as exc:
                    errors.append(f"{drive_name}: {exc}")

            db.commit()
            return {"ok": True, "uploaded": uploaded, "errors": errors}
        except ValueError as exc:
            raise HTTPException(400, str(exc))
        finally:
            db.close()

    # ------------------------------------------------------------------
    # OCR & Semantic Search Index Maintenance
    # ------------------------------------------------------------------

    @router.post("/api/gallery/{image_id}/ocr")
    async def gallery_run_ocr(request: Request, image_id: str):
        user = _require_user(request)

        def _run():
            db = SessionLocal()
            try:
                img = _img_owner_filter(
                    db.query(GalleryImage).filter(
                        GalleryImage.id == image_id,
                        GalleryImage.is_active == True,
                    ),
                    user,
                ).first()
                if not img:
                    raise HTTPException(404, "Image not found")
                path = get_gallery_dir() / img.filename
                if not path.exists():
                    raise HTTPException(404, "Image file not found")
                text = extract_ocr_text(path.read_bytes())
                img.ocr_text = text
                embedded = update_image_search_embedding(img)
                db.commit()
                return {"ok": True, "id": img.id, "ocr_text": text, "embedded": embedded}
            finally:
                db.close()

        return await asyncio.to_thread(_run)

    @router.post("/api/gallery/ocr-batch")
    async def gallery_ocr_batch(
        request: Request,
        album_id: Optional[str] = Query(None),
        limit: int = Query(100, ge=1, le=500),
    ):
        user = _require_user(request)

        def _run():
            db = SessionLocal()
            try:
                q = _img_owner_filter(
                    db.query(GalleryImage).filter(
                        GalleryImage.is_active == True,
                        (GalleryImage.ocr_text == None) | (GalleryImage.ocr_text == ""),
                    ),
                    user,
                )
                if album_id:
                    q = q.filter(GalleryImage.album_id == album_id)
                imgs = q.limit(limit).all()
                processed = 0
                found_text = 0
                img_dir = get_gallery_dir()
                for img in imgs:
                    ext = img.filename.rsplit(".", 1)[-1].lower() if "." in img.filename else ""
                    if ext in ("mp4", "mov", "webm", "mkv", "m4v"):
                        continue
                    path = img_dir / img.filename
                    if not path.exists():
                        continue
                    text = extract_ocr_text(path.read_bytes())
                    img.ocr_text = text
                    update_image_search_embedding(img)
                    processed += 1
                    if text:
                        found_text += 1
                db.commit()
                return {"ok": True, "processed": processed, "with_text": found_text}
            finally:
                db.close()

        return await asyncio.to_thread(_run)

    @router.post("/api/gallery/reindex-search")
    async def gallery_reindex_search(
        request: Request,
        force: bool = Query(False),
        limit: int = Query(500, ge=1, le=2000),
    ):
        user = _require_user(request)

        def _run():
            db = SessionLocal()
            try:
                q = _img_owner_filter(
                    db.query(GalleryImage).filter(GalleryImage.is_active == True),
                    user,
                )
                if not force:
                    q = q.filter(
                        (GalleryImage.search_embedding == None) | (GalleryImage.search_embedding == "")
                    )
                imgs = q.limit(limit).all()
                indexed = 0
                for img in imgs:
                    if update_image_search_embedding(img):
                        indexed += 1
                db.commit()
                return {"ok": True, "checked": len(imgs), "indexed": indexed}
            finally:
                db.close()

        return await asyncio.to_thread(_run)

    # ------------------------------------------------------------------
    # Native Odysseus Share Links (Authenticated Management)
    # ------------------------------------------------------------------

    @router.get("/api/gallery/shares")
    async def list_gallery_shares(request: Request):
        user = _require_user(request)
        base_url = _public_base(request)
        db = SessionLocal()
        try:
            rows = (
                db.query(GalleryShare)
                .filter(GalleryShare.owner == user, GalleryShare.is_active == True)
                .order_by(GalleryShare.created_at.desc())
                .all()
            )
            out = []
            for s in rows:
                imgs = _resolve_share_images(db, s)
                out.append(_share_to_dict(s, base_url, item_count=len(imgs)))
            return {"ok": True, "shares": out}
        finally:
            db.close()

    @router.post("/api/gallery/shares")
    async def create_gallery_share(request: Request):
        user = _require_user(request)
        data = await request.json()
        album_id = data.get("album_id") or None
        image_ids = data.get("image_ids") or []
        if isinstance(image_ids, str):
            image_ids = [image_ids]
        title = (data.get("title") or "").strip()
        description = (data.get("description") or "").strip()
        allow_download = bool(data.get("allow_download", True))
        password = (data.get("password") or "").strip()
        expires_hours = data.get("expires_hours")

        db = SessionLocal()
        try:
            if album_id:
                alb = _album_owner_filter(
                    db.query(GalleryAlbum).filter(GalleryAlbum.id == album_id),
                    user,
                ).first()
                if not alb:
                    raise HTTPException(404, "Album not found")
                share_type = "album"
                if not title:
                    title = alb.name
                verified_ids: List[str] = []
                item_count = _img_owner_filter(
                    db.query(GalleryImage).filter(
                        GalleryImage.album_id == album_id,
                        GalleryImage.is_active == True,
                    ),
                    user,
                ).count()
            else:
                if not image_ids:
                    raise HTTPException(400, "Provide album_id or image_ids")
                owned = _img_owner_filter(
                    db.query(GalleryImage).filter(
                        GalleryImage.id.in_(image_ids),
                        GalleryImage.is_active == True,
                    ),
                    user,
                ).all()
                owned_map = {img.id: img for img in owned}
                verified_ids = [i for i in image_ids if i in owned_map]
                if not verified_ids:
                    raise HTTPException(404, "No matching photos found")
                share_type = "image" if len(verified_ids) == 1 else "selection"
                if not title:
                    if len(verified_ids) == 1:
                        title = (owned_map[verified_ids[0]].prompt or "").strip() or "Shared Photo"
                    else:
                        title = f"Shared Photos ({len(verified_ids)})"
                item_count = len(verified_ids)

            pw_hash = None
            if password:
                pw_hash = bcrypt.hashpw(password.encode("utf-8"), bcrypt.gensalt()).decode("utf-8")

            expires_at = None
            if expires_hours is not None and str(expires_hours).strip() != "":
                try:
                    hrs = float(expires_hours)
                    if hrs > 0:
                        expires_at = datetime.utcnow() + timedelta(hours=hrs)
                except (TypeError, ValueError):
                    raise HTTPException(400, "Invalid expires_hours")

            share = GalleryShare(
                id=str(uuid.uuid4()),
                token=secrets.token_urlsafe(24),
                owner=user,
                title=title[:200],
                description=description[:1000],
                share_type=share_type,
                album_id=album_id,
                image_ids=json.dumps(verified_ids),
                password_hash=pw_hash,
                allow_download=allow_download,
                expires_at=expires_at,
                is_active=True,
            )
            db.add(share)
            db.commit()
            return {"ok": True, "share": _share_to_dict(share, _public_base(request), item_count=item_count)}
        finally:
            db.close()

    @router.delete("/api/gallery/shares/{share_id}")
    async def revoke_gallery_share(request: Request, share_id: str):
        user = _require_user(request)
        db = SessionLocal()
        try:
            share = (
                db.query(GalleryShare)
                .filter(GalleryShare.id == share_id, GalleryShare.owner == user)
                .first()
            )
            if not share:
                raise HTTPException(404, "Share not found")
            share.is_active = False
            db.commit()
            return {"ok": True, "id": share_id}
        finally:
            db.close()

    # ------------------------------------------------------------------
    # Public Token-Gated Share Viewer & Media Streaming
    # ------------------------------------------------------------------

    @router.get("/share/gallery/{token}")
    async def public_gallery_share_page(request: Request, token: str):
        db = SessionLocal()
        try:
            share = _load_active_share(db, token)
            unlocked = _is_share_unlocked(request, share)
            images = _resolve_share_images(db, share) if unlocked else []
            if unlocked:
                share.view_count = (share.view_count or 0) + 1
                db.commit()
            return HTMLResponse(_render_share_page(share, unlocked, images))
        finally:
            db.close()

    @router.post("/api/share/gallery/{token}/unlock")
    async def public_gallery_share_unlock(request: Request, token: str):
        data = await request.json()
        password = (data.get("password") or "").encode("utf-8")
        db = SessionLocal()
        try:
            share = _load_active_share(db, token)
            if not share.password_hash:
                return {"ok": True}
            if not bcrypt.checkpw(password, share.password_hash.encode("utf-8")):
                raise HTTPException(403, "Incorrect password")
            sig = _sign_share_unlock(share.token, share.password_hash)
            res = Response(content=json.dumps({"ok": True}), media_type="application/json")
            res.set_cookie(
                f"{_SHARE_COOKIE_PREFIX}{share.id[:12]}",
                sig,
                max_age=60 * 60 * 12,
                **_cookie_kwargs(),
            )
            return res
        finally:
            db.close()

    @router.get("/api/share/gallery/{token}/data")
    async def public_gallery_share_data(request: Request, token: str):
        db = SessionLocal()
        try:
            share = _load_active_share(db, token)
            if not _is_share_unlocked(request, share):
                return {"locked": True, "title": share.title}
            images = _resolve_share_images(db, share)
            return {
                "locked": False,
                "title": share.title,
                "description": share.description or "",
                "allow_download": bool(share.allow_download),
                "expires_at": share.expires_at.isoformat() if share.expires_at else None,
                "items": [
                    {
                        "id": img.id,
                        "title": img.prompt or img.filename,
                        "url": f"/api/share/gallery/{token}/media/{img.id}",
                        "width": img.width,
                        "height": img.height,
                        "taken_at": img.taken_at.isoformat() if img.taken_at else None,
                    }
                    for img in images
                ],
            }
        finally:
            db.close()

    @router.get("/api/share/gallery/{token}/media/{image_id}")
    async def public_gallery_share_media(
        request: Request,
        token: str,
        image_id: str,
        download: bool = Query(False),
    ):
        db = SessionLocal()
        try:
            share = _load_active_share(db, token)
            if not _is_share_unlocked(request, share):
                raise HTTPException(403, "Share is password protected")
            if download and not share.allow_download:
                raise HTTPException(403, "Downloads are disabled for this share")
            images = _resolve_share_images(db, share)
            target = next((img for img in images if img.id == image_id), None)
            if not target:
                raise HTTPException(404, "Image not in this share")
            img_path = get_gallery_dir() / target.filename
            if not img_path.exists():
                raise HTTPException(404, "Image file not found")
            headers = {"Cache-Control": "private, max-age=3600"}
            if download:
                safe_name = re.sub(r"[^\w\-. ]+", "", (target.prompt or "").strip())[:60].strip()
                ext = Path(target.filename).suffix or ".jpg"
                dl_name = f"{safe_name}{ext}" if safe_name else target.filename
                headers["Content-Disposition"] = f'attachment; filename="{dl_name}"'
            return FileResponse(str(img_path), media_type=_mime_for_filename(target.filename), headers=headers)
        finally:
            db.close()

    @router.get("/api/share/gallery/{token}/zip")
    async def public_gallery_share_zip(request: Request, token: str):
        db = SessionLocal()
        try:
            share = _load_active_share(db, token)
            if not _is_share_unlocked(request, share):
                raise HTTPException(403, "Share is password protected")
            if not share.allow_download:
                raise HTTPException(403, "Downloads are disabled for this share")
            images = _resolve_share_images(db, share)
            if not images:
                raise HTTPException(404, "No images in share")
            buf = io.BytesIO()
            used = set()
            img_dir = get_gallery_dir()
            with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
                for img in images:
                    src = img_dir / img.filename
                    if not src.exists():
                        continue
                    ext = src.suffix or ".jpg"
                    base = re.sub(r"[^\w\-. ]+", "", (img.prompt or "").strip())[:60].strip() or img.id
                    name = f"{base}{ext}"
                    i = 1
                    while name in used:
                        name = f"{base}-{i}{ext}"
                        i += 1
                    used.add(name)
                    zf.write(str(src), arcname=name)
            if not used:
                raise HTTPException(404, "No files found on disk")
            zip_name = re.sub(r"[^\w\-. ]+", "", (share.title or "shared-photos").strip())[:50].strip() or "shared-photos"
            return Response(
                content=buf.getvalue(),
                media_type="application/zip",
                headers={"Content-Disposition": f'attachment; filename="{zip_name}.zip"'},
            )
        finally:
            db.close()

    return router
