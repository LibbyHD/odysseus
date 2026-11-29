"""Unified Google Photos Picker, Google Drive, Google Takeout, Immich, OCR & semantic search service."""

from __future__ import annotations

import hashlib
import io
import json
import logging
import mimetypes
import os
import re
import threading
import uuid
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlencode

import httpx
import numpy as np

from core.database import GalleryAlbum, GalleryImage, GoogleMediaConnection
from routes.gallery_helpers import _extract_exif

logger = logging.getLogger(__name__)

# Supported gallery media extensions
IMAGE_EXTS = {"png", "jpg", "jpeg", "webp", "gif"}
VIDEO_EXTS = {"mp4", "mov", "webm", "mkv", "m4v"}
SUPPORTED_MEDIA_EXTS = IMAGE_EXTS | VIDEO_EXTS

GOOGLE_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
GOOGLE_USERINFO_URL = "https://www.googleapis.com/oauth2/v3/userinfo"
GOOGLE_PICKER_API = "https://photospicker.googleapis.com/v1"
GOOGLE_DRIVE_API = "https://www.googleapis.com/drive/v3"
GOOGLE_DRIVE_UPLOAD_API = "https://www.googleapis.com/upload/drive/v3"

GOOGLE_MEDIA_SCOPES = [
    "openid",
    "email",
    "https://www.googleapis.com/auth/photospicker.mediaitems.readonly",
    "https://www.googleapis.com/auth/drive.readonly",
    "https://www.googleapis.com/auth/drive.file",
]

_ocr_engine = None
_ocr_lock = threading.Lock()
_ocr_unavailable = False


def get_gallery_dir() -> Path:
    try:
        from src.constants import GENERATED_IMAGES_DIR
        img_dir = Path(GENERATED_IMAGES_DIR)
    except Exception:
        img_dir = Path("data/generated_images")
    img_dir.mkdir(parents=True, exist_ok=True)
    return img_dir


# ---------------------------------------------------------------------------
# Local OCR (RapidOCR) & Semantic Embeddings
# ---------------------------------------------------------------------------

def extract_ocr_text(content: bytes) -> str:
    """Extract readable text from an image using local RapidOCR if installed."""
    global _ocr_engine, _ocr_unavailable
    if _ocr_unavailable or not content:
        return ""
    try:
        with _ocr_lock:
            if _ocr_engine is None and not _ocr_unavailable:
                try:
                    from rapidocr_onnxruntime import RapidOCR
                    _ocr_engine = RapidOCR()
                except Exception as exc:
                    logger.info(f"RapidOCR unavailable for gallery OCR: {exc}")
                    _ocr_unavailable = True
                    return ""
        if _ocr_engine is None:
            return ""
        from PIL import Image
        im = Image.open(io.BytesIO(content)).convert("RGB")
        # Downscale huge photos for fast OCR while keeping document text legible
        max_side = 2000
        if max(im.size) > max_side:
            im.thumbnail((max_side, max_side))
        arr = np.array(im)
        result, _ = _ocr_engine(arr)
        if not result:
            return ""
        lines: List[str] = []
        for item in result:
            if isinstance(item, (list, tuple)) and len(item) >= 2:
                txt = str(item[1]).strip()
                if txt:
                    lines.append(txt)
        return "\n".join(lines)[:8000]
    except Exception as exc:
        logger.debug(f"Gallery OCR failed: {exc}")
        return ""


def build_searchable_text(img: GalleryImage) -> str:
    """Combine all human-searchable metadata on a GalleryImage into one string."""
    parts = [
        img.prompt or "",
        img.tags or "",
        img.ai_tags or "",
        getattr(img, "ocr_text", None) or "",
        img.camera_make or "",
        img.camera_model or "",
        getattr(img, "source", None) or "",
    ]
    return " | ".join(p.strip() for p in parts if p and p.strip())


def compute_text_embedding(text: str) -> Optional[List[float]]:
    """Compute a normalized float embedding via Odysseus's shared embedding client."""
    clean = (text or "").strip()
    if not clean:
        return None
    try:
        from src.embeddings import get_embedding_client
        client = get_embedding_client()
        if client is None:
            return None
        vecs = client.encode([clean[:2000]], normalize_embeddings=True)
        if vecs is None or len(vecs) == 0:
            return None
        vec = vecs[0]
        return [round(float(x), 6) for x in vec.tolist()]
    except Exception as exc:
        logger.debug(f"Gallery embedding skipped: {exc}")
        return None


def update_image_search_embedding(img: GalleryImage) -> bool:
    """Recompute and store `search_embedding` JSON on `img`."""
    text = build_searchable_text(img)
    vec = compute_text_embedding(text)
    if vec is None:
        return False
    img.search_embedding = json.dumps(vec)
    return True


def semantic_rank_images(
    query: str,
    images: List[GalleryImage],
    min_score: float = 0.22,
) -> Dict[str, float]:
    """Return {image_id: cosine_score} for images whose search_embedding matches query."""
    q_vec = compute_text_embedding(query)
    if not q_vec:
        return {}
    q_arr = np.asarray(q_vec, dtype=np.float32)
    q_norm = float(np.linalg.norm(q_arr))
    if q_norm == 0:
        return {}
    q_arr = q_arr / q_norm

    scores: Dict[str, float] = {}
    for img in images:
        raw = getattr(img, "search_embedding", None)
        if not raw:
            continue
        try:
            vec = np.asarray(json.loads(raw), dtype=np.float32)
            if vec.shape != q_arr.shape:
                continue
            denom = float(np.linalg.norm(vec))
            if denom == 0:
                continue
            sim = float(np.dot(q_arr, vec / denom))
            if sim >= min_score:
                scores[img.id] = sim
        except Exception:
            continue
    return scores


# ---------------------------------------------------------------------------
# Shared Ingestion Pipeline
# ---------------------------------------------------------------------------

def _guess_extension(filename: str, mime_type: Optional[str] = None) -> str:
    ext = ""
    if filename and "." in filename:
        ext = filename.rsplit(".", 1)[-1].lower().strip()
    if ext in SUPPORTED_MEDIA_EXTS:
        return ext
    if mime_type:
        guessed = mimetypes.guess_extension(mime_type.split(";")[0].strip())
        if guessed:
            ext = guessed.lstrip(".").lower()
            if ext == "jpe":
                ext = "jpg"
            if ext in SUPPORTED_MEDIA_EXTS:
                return ext
    return "jpg"


def _ensure_album(db, owner: str, album_name: str, description: str = "") -> Optional[str]:
    clean = (album_name or "").strip()
    if not clean:
        return None
    aq = db.query(GalleryAlbum).filter(GalleryAlbum.name == clean)
    if owner:
        aq = aq.filter(GalleryAlbum.owner == owner)
    existing = aq.first()
    if existing:
        return existing.id
    album = GalleryAlbum(
        id=str(uuid.uuid4()),
        name=clean[:200],
        description=description,
        owner=(owner or None),
    )
    db.add(album)
    db.flush()
    return album.id


def ingest_gallery_bytes(
    db,
    owner: str,
    content: bytes,
    original_filename: str,
    *,
    source: str = "local",
    model_label: Optional[str] = None,
    mime_type: Optional[str] = None,
    album_id: Optional[str] = None,
    prompt_override: Optional[str] = None,
    tags: Optional[str] = None,
    taken_at: Optional[datetime] = None,
    gps_lat: Optional[str] = None,
    gps_lng: Optional[str] = None,
    external_id: Optional[str] = None,
    external_url: Optional[str] = None,
    run_ocr: bool = False,
    run_embed: bool = False,
) -> Dict[str, Any]:
    """Deduplicate, store, extract EXIF/OCR/embedding, and insert a GalleryImage."""
    if not content:
        return {"ok": False, "error": "Empty media payload"}

    file_hash = hashlib.sha256(content).hexdigest()
    dup_q = db.query(GalleryImage).filter(GalleryImage.is_active == True)
    if owner:
        dup_q = dup_q.filter(GalleryImage.owner == owner)
    existing = dup_q.filter(GalleryImage.file_hash == file_hash).first()
    if not existing and external_id:
        existing = dup_q.filter(
            GalleryImage.source == source,
            GalleryImage.external_id == external_id,
        ).first()
    if existing:
        return {
            "ok": False,
            "duplicate": True,
            "id": existing.id,
            "filename": existing.filename,
        }

    ext = _guess_extension(original_filename, mime_type)
    if ext not in SUPPORTED_MEDIA_EXTS:
        return {"ok": False, "error": f"Unsupported media type: .{ext}"}

    is_video = ext in VIDEO_EXTS
    stored_name = f"{uuid.uuid4().hex[:12]}.{ext}"
    img_dir = get_gallery_dir()
    (img_dir / stored_name).write_bytes(content)

    exif = {} if is_video else _extract_exif(content)
    base_title = (
        (prompt_override or "").strip()
        or (original_filename.rsplit(".", 1)[0] if "." in (original_filename or "") else (original_filename or "Photo"))
    )

    ocr_text = ""
    if run_ocr and not is_video:
        ocr_text = extract_ocr_text(content)

    img = GalleryImage(
        id=str(uuid.uuid4()),
        filename=stored_name,
        prompt=base_title[:500],
        model=model_label or source,
        source=source,
        external_id=external_id,
        external_url=external_url,
        tags=(tags or "").strip(),
        ocr_text=ocr_text,
        owner=(owner or None),
        file_hash=file_hash,
        file_size=len(content),
        width=exif.get("width"),
        height=exif.get("height"),
        taken_at=taken_at or exif.get("taken_at"),
        camera_make=exif.get("camera_make"),
        camera_model=exif.get("camera_model"),
        gps_lat=gps_lat or exif.get("gps_lat"),
        gps_lng=gps_lng or exif.get("gps_lng"),
        album_id=album_id,
    )
    if run_embed:
        update_image_search_embedding(img)

    db.add(img)
    db.flush()
    return {
        "ok": True,
        "id": img.id,
        "filename": stored_name,
        "ocr_chars": len(ocr_text),
        "embedded": bool(img.search_embedding),
    }


# ---------------------------------------------------------------------------
# Per-User External Media Connections (Google & Immich)
# ---------------------------------------------------------------------------

def _get_connection(db, owner: str, provider: str) -> Optional[GoogleMediaConnection]:
    return (
        db.query(GoogleMediaConnection)
        .filter(
            GoogleMediaConnection.owner == owner,
            GoogleMediaConnection.provider == provider,
        )
        .first()
    )


def _load_conn_config(conn: Optional[GoogleMediaConnection]) -> Dict[str, Any]:
    if not conn or not conn.config_json:
        return {}
    try:
        data = json.loads(conn.config_json)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def get_google_client_credentials(db, owner: str) -> Tuple[str, str, str]:
    """Return (client_id, client_secret, source_label) from per-user config or env."""
    conn = _get_connection(db, owner, "google")
    cfg = _load_conn_config(conn)
    cid = (cfg.get("client_id") or "").strip()
    csec = (cfg.get("client_secret") or "").strip()
    if cid and csec:
        return cid, csec, "saved"
    env_cid = (os.getenv("GOOGLE_MEDIA_CLIENT_ID") or os.getenv("GOOGLE_OAUTH_CLIENT_ID") or "").strip()
    env_csec = (os.getenv("GOOGLE_MEDIA_CLIENT_SECRET") or os.getenv("GOOGLE_OAUTH_CLIENT_SECRET") or "").strip()
    if env_cid and env_csec:
        return env_cid, env_csec, "env"
    return cid or env_cid, csec or env_csec, "none"


def save_google_client_config(
    db,
    owner: str,
    client_id: Optional[str] = None,
    client_secret: Optional[str] = None,
    default_drive_folder_id: Optional[str] = None,
) -> GoogleMediaConnection:
    conn = _get_connection(db, owner, "google")
    if not conn:
        conn = GoogleMediaConnection(
            id=str(uuid.uuid4()),
            owner=(owner or None),
            provider="google",
        )
        db.add(conn)
    cfg = _load_conn_config(conn)
    if client_id is not None:
        cfg["client_id"] = client_id.strip()
    if client_secret is not None and client_secret.strip():
        cfg["client_secret"] = client_secret.strip()
    if default_drive_folder_id is not None:
        cfg["default_drive_folder_id"] = default_drive_folder_id.strip()
    conn.config_json = json.dumps(cfg)
    db.commit()
    return conn


def build_google_auth_url(client_id: str, redirect_uri: str, state: str) -> str:
    params = {
        "client_id": client_id,
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "scope": " ".join(GOOGLE_MEDIA_SCOPES),
        "access_type": "offline",
        "include_granted_scopes": "true",
        "prompt": "consent",
        "state": state,
    }
    return f"{GOOGLE_AUTH_URL}?{urlencode(params)}"


async def exchange_google_code(
    db,
    owner: str,
    code: str,
    redirect_uri: str,
) -> Dict[str, Any]:
    client_id, client_secret, _ = get_google_client_credentials(db, owner)
    if not client_id or not client_secret:
        raise ValueError("Google OAuth Client ID and Secret are not configured")

    async with httpx.AsyncClient(timeout=20.0) as client:
        res = await client.post(
            GOOGLE_TOKEN_URL,
            data={
                "client_id": client_id,
                "client_secret": client_secret,
                "code": code,
                "grant_type": "authorization_code",
                "redirect_uri": redirect_uri,
            },
            headers={"Content-Type": "application/x-www-form-urlencoded"},
        )
        if not res.is_success:
            raise ValueError(f"Google token exchange failed ({res.status_code}): {res.text[:250]}")
        token_data = res.json()

        access_token = token_data.get("access_token")
        refresh_token = token_data.get("refresh_token")
        expires_in = int(token_data.get("expires_in") or 3500)
        scopes = token_data.get("scope") or " ".join(GOOGLE_MEDIA_SCOPES)

        account_email = None
        if access_token:
            try:
                ui = await client.get(
                    GOOGLE_USERINFO_URL,
                    headers={"Authorization": f"Bearer {access_token}"},
                )
                if ui.is_success:
                    account_email = ui.json().get("email")
            except Exception:
                pass

    conn = _get_connection(db, owner, "google")
    if not conn:
        conn = GoogleMediaConnection(
            id=str(uuid.uuid4()),
            owner=(owner or None),
            provider="google",
        )
        db.add(conn)
    conn.access_token = access_token
    if refresh_token:
        conn.refresh_token = refresh_token
    conn.token_expires_at = datetime.utcnow() + timedelta(seconds=max(60, expires_in - 60))
    conn.scopes = scopes
    if account_email:
        conn.account_email = account_email
    db.commit()
    return {"connected": True, "email": conn.account_email, "scopes": scopes}


async def get_valid_google_access_token(db, owner: str) -> str:
    """Return a valid Google OAuth access token for `owner`, refreshing if expired."""
    conn = _get_connection(db, owner, "google")
    if not conn or (not conn.access_token and not conn.refresh_token):
        raise ValueError("Google account is not connected. Connect Google in Gallery → Cloud & Share.")

    now = datetime.utcnow()
    if conn.access_token and conn.token_expires_at and conn.token_expires_at > now + timedelta(seconds=30):
        return conn.access_token

    if not conn.refresh_token:
        if conn.access_token:
            return conn.access_token
        raise ValueError("Google token expired and no refresh token is stored. Reconnect Google.")

    client_id, client_secret, _ = get_google_client_credentials(db, owner)
    if not client_id or not client_secret:
        raise ValueError("Google OAuth Client ID/Secret missing for token refresh")

    async with httpx.AsyncClient(timeout=20.0) as client:
        res = await client.post(
            GOOGLE_TOKEN_URL,
            data={
                "client_id": client_id,
                "client_secret": client_secret,
                "refresh_token": conn.refresh_token,
                "grant_type": "refresh_token",
            },
            headers={"Content-Type": "application/x-www-form-urlencoded"},
        )
    if not res.is_success:
        raise ValueError(f"Google token refresh failed ({res.status_code}): {res.text[:200]}")

    data = res.json()
    conn.access_token = data.get("access_token")
    expires_in = int(data.get("expires_in") or 3500)
    conn.token_expires_at = datetime.utcnow() + timedelta(seconds=max(60, expires_in - 60))
    if data.get("scope"):
        conn.scopes = data["scope"]
    db.commit()
    return conn.access_token


# ---------------------------------------------------------------------------
# Pathway 1: Google Photos Picker API
# ---------------------------------------------------------------------------

async def create_picker_session(access_token: str, max_item_count: Optional[int] = None) -> Dict[str, Any]:
    body: Dict[str, Any] = {}
    if max_item_count and max_item_count > 0:
        body["pickingConfig"] = {"maxItemCount": str(int(max_item_count))}
    async with httpx.AsyncClient(timeout=20.0) as client:
        res = await client.post(
            f"{GOOGLE_PICKER_API}/sessions",
            headers={"Authorization": f"Bearer {access_token}"},
            json=body,
        )
    if not res.is_success:
        raise ValueError(f"Google Photos Picker session failed ({res.status_code}): {res.text[:300]}")
    return res.json()


async def get_picker_session(access_token: str, session_id: str) -> Dict[str, Any]:
    async with httpx.AsyncClient(timeout=20.0) as client:
        res = await client.get(
            f"{GOOGLE_PICKER_API}/sessions/{session_id}",
            headers={"Authorization": f"Bearer {access_token}"},
        )
    if not res.is_success:
        raise ValueError(f"Google Photos Picker status failed ({res.status_code}): {res.text[:300]}")
    return res.json()


async def delete_picker_session(access_token: str, session_id: str) -> None:
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            await client.delete(
                f"{GOOGLE_PICKER_API}/sessions/{session_id}",
                headers={"Authorization": f"Bearer {access_token}"},
            )
    except Exception:
        pass


async def list_picker_media_items(access_token: str, session_id: str) -> List[Dict[str, Any]]:
    items: List[Dict[str, Any]] = []
    page_token: Optional[str] = None
    async with httpx.AsyncClient(timeout=30.0) as client:
        while True:
            params: Dict[str, Any] = {"sessionId": session_id, "pageSize": 100}
            if page_token:
                params["pageToken"] = page_token
            res = await client.get(
                f"{GOOGLE_PICKER_API}/mediaItems",
                headers={"Authorization": f"Bearer {access_token}"},
                params=params,
            )
            if not res.is_success:
                raise ValueError(f"Google Photos Picker mediaItems failed ({res.status_code}): {res.text[:300]}")
            payload = res.json()
            items.extend(payload.get("mediaItems") or [])
            page_token = payload.get("nextPageToken")
            if not page_token:
                break
    return items


async def import_picker_session(
    db,
    owner: str,
    access_token: str,
    session_id: str,
    *,
    album_id: Optional[str] = None,
    run_ocr: bool = True,
    run_embed: bool = True,
) -> Dict[str, Any]:
    media_items = await list_picker_media_items(access_token, session_id)
    imported = 0
    duplicates = 0
    errors: List[str] = []
    imported_ids: List[str] = []

    async with httpx.AsyncClient(timeout=60.0, follow_redirects=True) as client:
        for item in media_items:
            media_file = item.get("mediaFile") or {}
            base_url = media_file.get("baseUrl")
            if not base_url:
                errors.append(f"Missing baseUrl for item {item.get('id')}")
                continue
            mime_type = media_file.get("mimeType") or ""
            item_type = (item.get("type") or "").upper()
            is_video = item_type == "VIDEO" or mime_type.startswith("video/")
            dl_url = f"{base_url}=dv" if is_video else f"{base_url}=d"
            filename = media_file.get("filename") or f"gphoto_{item.get('id', 'item')}.jpg"

            taken_at = None
            create_time = item.get("createTime")
            if create_time:
                try:
                    taken_at = datetime.fromisoformat(create_time.replace("Z", "+00:00")).replace(tzinfo=None)
                except Exception:
                    pass

            try:
                dl = await client.get(dl_url, headers={"Authorization": f"Bearer {access_token}"})
                if not dl.is_success:
                    errors.append(f"{filename}: HTTP {dl.status_code}")
                    continue
                res = ingest_gallery_bytes(
                    db,
                    owner,
                    dl.content,
                    filename,
                    source="google_photos",
                    model_label="google_photos",
                    mime_type=mime_type,
                    album_id=album_id,
                    taken_at=taken_at,
                    external_id=item.get("id"),
                    run_ocr=run_ocr,
                    run_embed=run_embed,
                )
                if res.get("ok"):
                    imported += 1
                    imported_ids.append(res["id"])
                elif res.get("duplicate"):
                    duplicates += 1
                else:
                    errors.append(f"{filename}: {res.get('error', 'failed')}")
            except Exception as exc:
                errors.append(f"{filename}: {exc}")

    db.commit()
    await delete_picker_session(access_token, session_id)
    return {
        "ok": True,
        "total_selected": len(media_items),
        "imported": imported,
        "duplicates": duplicates,
        "errors": errors[:20],
        "image_ids": imported_ids,
    }


# ---------------------------------------------------------------------------
# Pathway 2A: Google Takeout Importer (ZIP or Local Folder with JSON sidecars)
# ---------------------------------------------------------------------------

def _parse_takeout_sidecar(raw_bytes: bytes) -> Dict[str, Any]:
    """Parse a Google Takeout .json sidecar for taken_at, GPS, description, and people tags."""
    out: Dict[str, Any] = {}
    try:
        meta = json.loads(raw_bytes.decode("utf-8", errors="replace"))
    except Exception:
        return out
    if not isinstance(meta, dict):
        return out

    title = (meta.get("title") or "").strip()
    desc = (meta.get("description") or "").strip()
    if desc:
        out["prompt"] = f"{title} — {desc}" if title and desc.lower() not in title.lower() else desc
    elif title:
        out["prompt"] = title.rsplit(".", 1)[0] if "." in title else title

    ts_obj = meta.get("photoTakenTime") or meta.get("creationTime") or {}
    ts_str = ts_obj.get("timestamp")
    if ts_str:
        try:
            out["taken_at"] = datetime.fromtimestamp(int(ts_str), tz=timezone.utc).replace(tzinfo=None)
        except Exception:
            pass

    geo = meta.get("geoDataExif") or meta.get("geoData") or {}
    lat = geo.get("latitude")
    lng = geo.get("longitude")
    if isinstance(lat, (int, float)) and isinstance(lng, (int, float)) and (lat != 0.0 or lng != 0.0):
        out["gps_lat"] = f"{lat:.6f}"
        out["gps_lng"] = f"{lng:.6f}"

    tags: List[str] = []
    for p in meta.get("people") or []:
        name = (p.get("name") or "").strip()
        if name:
            tags.append(name)
    if tags:
        out["tags"] = ", ".join(dict.fromkeys(tags))
    return out


def _match_sidecar_name(media_rel_path: str, json_lookup: Dict[str, Any]) -> Optional[Any]:
    """Match Google Takeout JSON sidecar naming variants for a given media path."""
    norm = media_rel_path.replace("\\", "/")
    folder = norm.rsplit("/", 1)[0] + "/" if "/" in norm else ""
    fname = norm.rsplit("/", 1)[-1]
    stem = fname.rsplit(".", 1)[0] if "." in fname else fname
    candidates = [
        f"{norm}.json",
        f"{norm}.supplemental-metadata.json",
        f"{norm}.supplemental-metadat.json",
        f"{norm}.suppl.json",
        f"{folder}{fname[:46]}.json",
        f"{folder}{stem}.json",
    ]
    for cand in candidates:
        if cand.lower() in json_lookup:
            return json_lookup[cand.lower()]
    return None


def _takeout_album_from_path(rel_path: str) -> Optional[str]:
    parts = [p for p in rel_path.replace("\\", "/").split("/") if p]
    if len(parts) < 2:
        return None
    parent = parts[-2]
    if parent.lower() in ("takeout", "google photos", "photos", "."):
        return None
    return parent


def import_takeout_zip(
    db,
    owner: str,
    zip_bytes: bytes,
    *,
    album_id: Optional[str] = None,
    auto_albums: bool = True,
    run_ocr: bool = False,
    run_embed: bool = True,
    max_files: int = 500,
) -> Dict[str, Any]:
    imported = 0
    duplicates = 0
    errors: List[str] = []
    imported_ids: List[str] = []
    albums_created = 0

    with zipfile.ZipFile(io.BytesIO(zip_bytes), "r") as zf:
        entries = [i for i in zf.infolist() if not i.is_dir()]
        json_lookup: Dict[str, zipfile.ZipInfo] = {}
        media_entries: List[zipfile.ZipInfo] = []
        for info in entries:
            name_norm = info.filename.replace("\\", "/")
            lower = name_norm.lower()
            if lower.endswith(".json"):
                json_lookup[lower] = info
            else:
                ext = lower.rsplit(".", 1)[-1] if "." in lower else ""
                if ext in SUPPORTED_MEDIA_EXTS:
                    media_entries.append(info)

        album_cache: Dict[str, str] = {}
        for info in media_entries[:max(1, min(max_files, 2000))]:
            fname = info.filename.replace("\\", "/").rsplit("/", 1)[-1]
            try:
                content = zf.read(info)
                sidecar_info = _match_sidecar_name(info.filename, json_lookup)
                meta = _parse_takeout_sidecar(zf.read(sidecar_info)) if sidecar_info else {}

                target_album = album_id
                if not target_album and auto_albums:
                    alb_name = _takeout_album_from_path(info.filename)
                    if alb_name:
                        if alb_name not in album_cache:
                            pre = db.query(GalleryAlbum).filter(
                                GalleryAlbum.owner == owner, GalleryAlbum.name == alb_name
                            ).first()
                            aid = _ensure_album(db, owner, alb_name, description="Imported from Google Takeout")
                            if aid:
                                album_cache[alb_name] = aid
                                if not pre:
                                    albums_created += 1
                        target_album = album_cache.get(alb_name)

                res = ingest_gallery_bytes(
                    db,
                    owner,
                    content,
                    fname,
                    source="google_takeout",
                    model_label="google_takeout",
                    album_id=target_album,
                    prompt_override=meta.get("prompt"),
                    tags=meta.get("tags"),
                    taken_at=meta.get("taken_at"),
                    gps_lat=meta.get("gps_lat"),
                    gps_lng=meta.get("gps_lng"),
                    run_ocr=run_ocr,
                    run_embed=run_embed,
                )
                if res.get("ok"):
                    imported += 1
                    imported_ids.append(res["id"])
                elif res.get("duplicate"):
                    duplicates += 1
                else:
                    errors.append(f"{fname}: {res.get('error', 'failed')}")
            except Exception as exc:
                errors.append(f"{fname}: {exc}")

    db.commit()
    return {
        "ok": True,
        "found": len(media_entries),
        "imported": imported,
        "duplicates": duplicates,
        "albums_created": albums_created,
        "errors": errors[:25],
        "image_ids": imported_ids,
    }


def import_takeout_folder(
    db,
    owner: str,
    folder_path: str,
    *,
    album_id: Optional[str] = None,
    auto_albums: bool = True,
    run_ocr: bool = False,
    run_embed: bool = True,
    max_files: int = 500,
) -> Dict[str, Any]:
    root = Path(folder_path).expanduser().resolve()
    if not root.exists() or not root.is_dir():
        raise ValueError(f"Folder not found: {folder_path}")

    json_lookup: Dict[str, Path] = {}
    media_files: List[Tuple[str, Path]] = []
    for p in root.rglob("*"):
        if not p.is_file():
            continue
        rel = p.relative_to(root).as_posix()
        lower = rel.lower()
        if lower.endswith(".json"):
            json_lookup[lower] = p
        else:
            ext = p.suffix.lstrip(".").lower()
            if ext in SUPPORTED_MEDIA_EXTS:
                media_files.append((rel, p))

    imported = 0
    duplicates = 0
    errors: List[str] = []
    imported_ids: List[str] = []
    albums_created = 0
    album_cache: Dict[str, str] = {}

    for rel, path in media_files[:max(1, min(max_files, 2000))]:
        try:
            content = path.read_bytes()
            sidecar_path = _match_sidecar_name(rel, json_lookup)
            meta = _parse_takeout_sidecar(sidecar_path.read_bytes()) if sidecar_path else {}

            target_album = album_id
            if not target_album and auto_albums:
                alb_name = _takeout_album_from_path(rel)
                if alb_name:
                    if alb_name not in album_cache:
                        pre = db.query(GalleryAlbum).filter(
                            GalleryAlbum.owner == owner, GalleryAlbum.name == alb_name
                        ).first()
                        aid = _ensure_album(db, owner, alb_name, description="Imported from Google Takeout")
                        if aid:
                            album_cache[alb_name] = aid
                            if not pre:
                                albums_created += 1
                    target_album = album_cache.get(alb_name)

            res = ingest_gallery_bytes(
                db,
                owner,
                content,
                path.name,
                source="google_takeout",
                model_label="google_takeout",
                album_id=target_album,
                prompt_override=meta.get("prompt"),
                tags=meta.get("tags"),
                taken_at=meta.get("taken_at"),
                gps_lat=meta.get("gps_lat"),
                gps_lng=meta.get("gps_lng"),
                run_ocr=run_ocr,
                run_embed=run_embed,
            )
            if res.get("ok"):
                imported += 1
                imported_ids.append(res["id"])
            elif res.get("duplicate"):
                duplicates += 1
            else:
                errors.append(f"{path.name}: {res.get('error', 'failed')}")
        except Exception as exc:
            errors.append(f"{path.name}: {exc}")

    db.commit()
    return {
        "ok": True,
        "found": len(media_files),
        "imported": imported,
        "duplicates": duplicates,
        "albums_created": albums_created,
        "errors": errors[:25],
        "image_ids": imported_ids,
    }


# ---------------------------------------------------------------------------
# Pathway 2B: Immich Full-Library Connector (Smart CLIP Search, Import, Share)
# ---------------------------------------------------------------------------

def get_immich_config(db, owner: str) -> Dict[str, str]:
    conn = _get_connection(db, owner, "immich")
    cfg = _load_conn_config(conn)
    base_url = (cfg.get("base_url") or os.getenv("IMMICH_URL") or "").strip().rstrip("/")
    api_key = (cfg.get("api_key") or os.getenv("IMMICH_API_KEY") or "").strip()
    return {"base_url": base_url, "api_key": api_key, "configured": bool(base_url and api_key)}


def save_immich_config(db, owner: str, base_url: str, api_key: Optional[str] = None) -> Dict[str, Any]:
    conn = _get_connection(db, owner, "immich")
    if not conn:
        conn = GoogleMediaConnection(
            id=str(uuid.uuid4()),
            owner=(owner or None),
            provider="immich",
        )
        db.add(conn)
    cfg = _load_conn_config(conn)
    cfg["base_url"] = base_url.strip().rstrip("/")
    if api_key is not None and api_key.strip():
        cfg["api_key"] = api_key.strip()
    conn.config_json = json.dumps(cfg)
    db.commit()
    return {"base_url": cfg["base_url"], "configured": bool(cfg.get("base_url") and cfg.get("api_key"))}


def _immich_headers(api_key: str) -> Dict[str, str]:
    return {"x-api-key": api_key, "Accept": "application/json"}


async def immich_ping(base_url: str, api_key: str) -> Dict[str, Any]:
    async with httpx.AsyncClient(timeout=10.0) as client:
        res = await client.get(f"{base_url}/api/server/ping", headers=_immich_headers(api_key))
        if not res.is_success:
            raise ValueError(f"Immich ping failed ({res.status_code}): {res.text[:200]}")
        # Validate API key via /api/users/me
        me = await client.get(f"{base_url}/api/users/me", headers=_immich_headers(api_key))
        if not me.is_success:
            raise ValueError(f"Immich API key rejected ({me.status_code})")
        user_info = me.json()
        return {
            "ok": True,
            "ping": res.json(),
            "user_email": user_info.get("email"),
            "user_name": user_info.get("name"),
        }


async def immich_search(
    base_url: str,
    api_key: str,
    query: str = "",
    size: int = 36,
) -> List[Dict[str, Any]]:
    """Search Immich using CLIP smart search when query is given, or recent metadata list."""
    async with httpx.AsyncClient(timeout=20.0) as client:
        if query.strip():
            res = await client.post(
                f"{base_url}/api/search/smart",
                headers=_immich_headers(api_key),
                json={"query": query.strip(), "size": max(1, min(size, 100))},
            )
            if not res.is_success:
                # Fallback to metadata search
                res = await client.post(
                    f"{base_url}/api/search/metadata",
                    headers=_immich_headers(api_key),
                    json={"originalFileName": query.strip(), "size": max(1, min(size, 100))},
                )
        else:
            res = await client.post(
                f"{base_url}/api/search/metadata",
                headers=_immich_headers(api_key),
                json={"size": max(1, min(size, 100))},
            )
        if not res.is_success:
            raise ValueError(f"Immich search failed ({res.status_code}): {res.text[:250]}")
        data = res.json()
        assets = (data.get("assets") or {}).get("items") or []
        results = []
        for a in assets:
            aid = a.get("id")
            if not aid:
                continue
            exif = a.get("exifInfo") or {}
            results.append({
                "id": aid,
                "filename": a.get("originalFileName") or f"immich_{aid}.jpg",
                "type": a.get("type") or "IMAGE",
                "taken_at": exif.get("dateTimeOriginal") or a.get("fileCreatedAt"),
                "description": exif.get("description") or "",
                "city": exif.get("city") or "",
                "country": exif.get("country") or "",
                "thumbnail_url": f"/api/gallery/immich/thumbnail/{aid}",
                "web_url": f"{base_url}/photos/{aid}",
            })
        return results


async def immich_fetch_thumbnail(base_url: str, api_key: str, asset_id: str) -> Tuple[bytes, str]:
    async with httpx.AsyncClient(timeout=20.0) as client:
        res = await client.get(
            f"{base_url}/api/assets/{asset_id}/thumbnail",
            headers=_immich_headers(api_key),
            params={"size": "thumbnail"},
        )
        if not res.is_success:
            raise ValueError(f"Immich thumbnail failed ({res.status_code})")
        return res.content, res.headers.get("content-type", "image/jpeg")


async def immich_import_assets(
    db,
    owner: str,
    base_url: str,
    api_key: str,
    asset_ids: List[str],
    *,
    album_id: Optional[str] = None,
    run_ocr: bool = True,
    run_embed: bool = True,
) -> Dict[str, Any]:
    imported = 0
    duplicates = 0
    errors: List[str] = []
    imported_ids: List[str] = []

    async with httpx.AsyncClient(timeout=60.0) as client:
        for aid in asset_ids:
            try:
                meta_res = await client.get(
                    f"{base_url}/api/assets/{aid}",
                    headers=_immich_headers(api_key),
                )
                meta = meta_res.json() if meta_res.is_success else {}
                exif = meta.get("exifInfo") or {}
                orig_name = meta.get("originalFileName") or f"immich_{aid}.jpg"

                dl = await client.get(
                    f"{base_url}/api/assets/{aid}/original",
                    headers=_immich_headers(api_key),
                )
                if not dl.is_success:
                    errors.append(f"{orig_name}: HTTP {dl.status_code}")
                    continue

                taken_at = None
                raw_dt = exif.get("dateTimeOriginal") or meta.get("fileCreatedAt")
                if raw_dt:
                    try:
                        taken_at = datetime.fromisoformat(str(raw_dt).replace("Z", "+00:00")).replace(tzinfo=None)
                    except Exception:
                        pass

                gps_lat = f"{exif['latitude']:.6f}" if isinstance(exif.get("latitude"), (int, float)) else None
                gps_lng = f"{exif['longitude']:.6f}" if isinstance(exif.get("longitude"), (int, float)) else None
                tags = ", ".join(
                    t for t in [exif.get("city"), exif.get("state"), exif.get("country")] if t
                )

                res = ingest_gallery_bytes(
                    db,
                    owner,
                    dl.content,
                    orig_name,
                    source="immich",
                    model_label="immich",
                    mime_type=dl.headers.get("content-type"),
                    album_id=album_id,
                    prompt_override=exif.get("description") or None,
                    tags=tags,
                    taken_at=taken_at,
                    gps_lat=gps_lat,
                    gps_lng=gps_lng,
                    external_id=aid,
                    external_url=f"{base_url}/photos/{aid}",
                    run_ocr=run_ocr,
                    run_embed=run_embed,
                )
                if res.get("ok"):
                    imported += 1
                    imported_ids.append(res["id"])
                elif res.get("duplicate"):
                    duplicates += 1
                else:
                    errors.append(f"{orig_name}: {res.get('error', 'failed')}")
            except Exception as exc:
                errors.append(f"{aid}: {exc}")

    db.commit()
    return {
        "ok": True,
        "imported": imported,
        "duplicates": duplicates,
        "errors": errors[:20],
        "image_ids": imported_ids,
    }


async def immich_create_shared_link(
    base_url: str,
    api_key: str,
    asset_ids: List[str],
    *,
    description: str = "",
    expires_hours: Optional[int] = None,
    password: Optional[str] = None,
    allow_download: bool = True,
) -> Dict[str, Any]:
    payload: Dict[str, Any] = {
        "type": "INDIVIDUAL",
        "assetIds": asset_ids,
        "description": description or "Shared via Odysseus",
        "allowDownload": bool(allow_download),
        "allowUpload": False,
        "showMetadata": True,
    }
    if expires_hours and expires_hours > 0:
        exp = datetime.now(timezone.utc) + timedelta(hours=int(expires_hours))
        payload["expiresAt"] = exp.isoformat()
    if password:
        payload["password"] = password

    async with httpx.AsyncClient(timeout=20.0) as client:
        res = await client.post(
            f"{base_url}/api/shared-links",
            headers=_immich_headers(api_key),
            json=payload,
        )
    if not res.is_success:
        raise ValueError(f"Immich shared link creation failed ({res.status_code}): {res.text[:250]}")
    data = res.json()
    key = data.get("key") or ""
    return {
        "ok": True,
        "id": data.get("id"),
        "key": key,
        "url": f"{base_url}/share/{key}" if key else base_url,
    }


# ---------------------------------------------------------------------------
# Pathway 3: Google Drive Bridge (Search, Browse, Import, Upload & Share)
# ---------------------------------------------------------------------------

def _escape_drive_q(value: str) -> str:
    return value.replace("\\", "\\\\").replace("'", "\\'")


async def drive_list_files(
    access_token: str,
    *,
    query: str = "",
    folder_id: Optional[str] = None,
    page_size: int = 30,
    media_only: bool = True,
) -> List[Dict[str, Any]]:
    clauses = ["trashed = false"]
    if media_only:
        clauses.append("(mimeType contains 'image/' or mimeType contains 'video/')")
    if folder_id:
        clauses.append(f"'{_escape_drive_q(folder_id)}' in parents")
    if query.strip():
        escaped = _escape_drive_q(query.strip())
        clauses.append(f"(name contains '{escaped}' or fullText contains '{escaped}')")

    params = {
        "q": " and ".join(clauses),
        "pageSize": max(1, min(page_size, 100)),
        "orderBy": "modifiedTime desc",
        "fields": "files(id,name,mimeType,size,modifiedTime,createdTime,thumbnailLink,webViewLink,webContentLink,imageMediaMetadata)",
        "supportsAllDrives": "true",
        "includeItemsFromAllDrives": "true",
    }
    async with httpx.AsyncClient(timeout=20.0) as client:
        res = await client.get(
            f"{GOOGLE_DRIVE_API}/files",
            headers={"Authorization": f"Bearer {access_token}"},
            params=params,
        )
    if not res.is_success:
        raise ValueError(f"Google Drive search failed ({res.status_code}): {res.text[:300]}")
    return res.json().get("files") or []


async def drive_import_files(
    db,
    owner: str,
    access_token: str,
    file_ids: List[str],
    *,
    album_id: Optional[str] = None,
    run_ocr: bool = True,
    run_embed: bool = True,
) -> Dict[str, Any]:
    imported = 0
    duplicates = 0
    errors: List[str] = []
    imported_ids: List[str] = []

    async with httpx.AsyncClient(timeout=60.0, follow_redirects=True) as client:
        for fid in file_ids:
            try:
                meta_res = await client.get(
                    f"{GOOGLE_DRIVE_API}/files/{fid}",
                    headers={"Authorization": f"Bearer {access_token}"},
                    params={
                        "fields": "id,name,mimeType,createdTime,webViewLink,imageMediaMetadata",
                        "supportsAllDrives": "true",
                    },
                )
                if not meta_res.is_success:
                    errors.append(f"{fid}: metadata HTTP {meta_res.status_code}")
                    continue
                meta = meta_res.json()
                fname = meta.get("name") or f"drive_{fid}.jpg"
                mime = meta.get("mimeType") or ""

                dl = await client.get(
                    f"{GOOGLE_DRIVE_API}/files/{fid}",
                    headers={"Authorization": f"Bearer {access_token}"},
                    params={"alt": "media", "supportsAllDrives": "true"},
                )
                if not dl.is_success:
                    errors.append(f"{fname}: download HTTP {dl.status_code}")
                    continue

                taken_at = None
                img_meta = meta.get("imageMediaMetadata") or {}
                if img_meta.get("time"):
                    try:
                        taken_at = datetime.strptime(img_meta["time"], "%Y:%m:%d %H:%M:%S")
                    except Exception:
                        pass
                if not taken_at and meta.get("createdTime"):
                    try:
                        taken_at = datetime.fromisoformat(meta["createdTime"].replace("Z", "+00:00")).replace(tzinfo=None)
                    except Exception:
                        pass

                loc = img_meta.get("location") or {}
                gps_lat = f"{loc['latitude']:.6f}" if isinstance(loc.get("latitude"), (int, float)) else None
                gps_lng = f"{loc['longitude']:.6f}" if isinstance(loc.get("longitude"), (int, float)) else None

                res = ingest_gallery_bytes(
                    db,
                    owner,
                    dl.content,
                    fname,
                    source="google_drive",
                    model_label="google_drive",
                    mime_type=mime,
                    album_id=album_id,
                    taken_at=taken_at,
                    gps_lat=gps_lat,
                    gps_lng=gps_lng,
                    external_id=fid,
                    external_url=meta.get("webViewLink"),
                    run_ocr=run_ocr,
                    run_embed=run_embed,
                )
                if res.get("ok"):
                    imported += 1
                    imported_ids.append(res["id"])
                elif res.get("duplicate"):
                    duplicates += 1
                else:
                    errors.append(f"{fname}: {res.get('error', 'failed')}")
            except Exception as exc:
                errors.append(f"{fid}: {exc}")

    db.commit()
    return {
        "ok": True,
        "imported": imported,
        "duplicates": duplicates,
        "errors": errors[:20],
        "image_ids": imported_ids,
    }


async def drive_upload_gallery_image(
    access_token: str,
    filename: str,
    content: bytes,
    mime_type: str,
    *,
    folder_id: Optional[str] = None,
    make_public: bool = False,
) -> Dict[str, Any]:
    """Upload a GalleryImage to Google Drive and optionally create an anyone-with-link share URL."""
    metadata: Dict[str, Any] = {"name": filename}
    if folder_id:
        metadata["parents"] = [folder_id]

    boundary = f"odysseus_{uuid.uuid4().hex}"
    meta_bytes = json.dumps(metadata).encode("utf-8")
    body = (
        f"--{boundary}\r\n"
        f"Content-Type: application/json; charset=UTF-8\r\n\r\n"
    ).encode("utf-8") + meta_bytes + (
        f"\r\n--{boundary}\r\n"
        f"Content-Type: {mime_type}\r\n\r\n"
    ).encode("utf-8") + content + f"\r\n--{boundary}--\r\n".encode("utf-8")

    async with httpx.AsyncClient(timeout=60.0) as client:
        res = await client.post(
            f"{GOOGLE_DRIVE_UPLOAD_API}/files",
            params={
                "uploadType": "multipart",
                "fields": "id,name,webViewLink,webContentLink",
            },
            headers={
                "Authorization": f"Bearer {access_token}",
                "Content-Type": f"multipart/related; boundary={boundary}",
            },
            content=body,
        )
        if not res.is_success:
            raise ValueError(f"Google Drive upload failed ({res.status_code}): {res.text[:300]}")
        file_info = res.json()
        fid = file_info["id"]

        shared = False
        if make_public:
            perm = await client.post(
                f"{GOOGLE_DRIVE_API}/files/{fid}/permissions",
                headers={"Authorization": f"Bearer {access_token}"},
                json={"role": "reader", "type": "anyone"},
            )
            shared = perm.is_success

    return {
        "ok": True,
        "file_id": fid,
        "name": file_info.get("name"),
        "web_view_link": file_info.get("webViewLink"),
        "web_content_link": file_info.get("webContentLink"),
        "shared_anyone": shared,
    }
