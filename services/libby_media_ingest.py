"""LibbyHD Media Vault, Zero-Copy Google Photos Takeout Indexer, E:\ OCR Stager,
and On-Demand Photo Streamer.

Follows the approved MERGED_HIGHRISE_BLUEPRINT.md:
- NEVER unpacks the 30.27 GB Google Photos Takeout ZIP onto C:\ (only ~27.5 GB free).
- Stage 1 (Zero-Copy): reads the ZIP central directory + JSON sidecars in memory (~3-5s,
  0 MB extra disk) plus OneDrive\Pictures and E:\CMH DIAGNOSTIC IMAGES into `libby_master_toc`.
- Stage 2 (E:\ Staging & OCR): extracts PNG screenshots onto E:\LibbyHD_Media_Vault\
  (312.6 GB free), generates lightweight WebP thumbnails, runs local RapidOCR, creates
  searchable GalleryImage entries, and lets SME_Taxonomy_Archivist auto-promote proof
  screenshots onto Floors F6-F3!
- On-demand preview: serves images from E:\, OneDrive, or streams directly out of the
  Takeout ZIP without extracting the full archive.
"""

from __future__ import annotations

import hashlib
import io
import json
import logging
import os
import threading
import time
import zipfile
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".heic", ".webp", ".gif", ".bmp", ".tif", ".tiff"}
VIDEO_EXTS = {".mp4", ".mov", ".m4v", ".webm", ".avi", ".mkv"}
MEDIA_EXTS = IMAGE_EXTS | VIDEO_EXTS

DEFAULT_TAKEOUT_DIR = Path(r"G:\My Drive\Takeout")
DEFAULT_ONEDRIVE_PICTURES = Path(r"C:\Users\15192\OneDrive\Pictures")
DEFAULT_CMH_DIAGNOSTICS = Path(r"E:\CMH DIAGNOSTIC IMAGES")
DEFAULT_MEDIA_VAULT_ROOT = Path(r"E:\LibbyHD_Media_Vault")
DEFAULT_USB_BUNDLE_ROOT = Path(r"E:\LibbyHD_USB_BUNDLE")

_PHOTO_STAGE_LOCK = threading.Lock()
_PHOTO_STAGE_STATE: Dict[str, Any] = {
    "running": False,
    "status": "idle",
    "processed": 0,
    "total_target": 0,
    "promoted_proofs": 0,
    "errors": 0,
    "last_file": "",
    "vault_root": str(DEFAULT_MEDIA_VAULT_ROOT),
    "started_at": None,
    "finished_at": None,
}


def get_takeout_dir() -> Path:
    env = os.getenv("LIBBYHD_TAKEOUT_DIR", "").strip()
    return Path(env) if env else DEFAULT_TAKEOUT_DIR


def get_onedrive_pictures_dir() -> Path:
    env = os.getenv("LIBBYHD_ONEDRIVE_PICTURES_DIR", "").strip()
    return Path(env) if env else DEFAULT_ONEDRIVE_PICTURES


def get_cmh_diagnostics_dir() -> Path:
    env = os.getenv("LIBBYHD_CMH_DIAGNOSTICS_DIR", "").strip()
    return Path(env) if env else DEFAULT_CMH_DIAGNOSTICS


def get_media_vault_root() -> Path:
    env = os.getenv("LIBBYHD_MEDIA_VAULT_DIR", "").strip()
    return Path(env) if env else DEFAULT_MEDIA_VAULT_ROOT


def get_usb_bundle_root() -> Path:
    env = os.getenv("LIBBYHD_USB_BUNDLE_DIR", "").strip()
    return Path(env) if env else DEFAULT_USB_BUNDLE_ROOT


def get_photo_stage_status() -> Dict[str, Any]:
    merged = {"ok": True, **_PHOTO_STAGE_STATE}
    prog = get_media_vault_root() / "ocr_progress.json"
    if prog.exists():
        try:
            disk = json.loads(prog.read_text(encoding="utf-8"))
            if isinstance(disk, dict):
                merged.update(disk)
        except Exception:
            pass
    return merged


def _find_google_photos_zips() -> List[Path]:
    tdir = get_takeout_dir()
    if not tdir.exists():
        return []
    zips = sorted(tdir.glob("takeout-*.zip"), key=lambda p: p.stat().st_size if p.exists() else 0, reverse=True)
    return zips


def scan_zero_copy_media_sources() -> List[Dict[str, Any]]:
    """Zero-copy scan of ALL local/mounted Google Photos Takeout ZIPs, OneDrive Pictures,
    and E:\\CMH DIAGNOSTIC IMAGES. Returns normalized catalog records ready for
    `libby_master_toc` without extracting any bytes onto C:\\."""
    records: List[Dict[str, Any]] = []

    # 1. Google Photos Takeout ZIPs (central directory read ONLY — 0 MB extracted!)
    for zp in _find_google_photos_zips():
        try:
            with zipfile.ZipFile(zp, "r") as zf:
                infos = zf.infolist()
                # Only index Google Photos entries from Takeout ZIPs
                photo_infos = [
                    i for i in infos
                    if not i.is_dir()
                    and "google photos" in i.filename.lower()
                    and Path(i.filename).suffix.lower() in MEDIA_EXTS
                ]
                if not photo_infos:
                    continue
                for inf in photo_infos:
                    fname = Path(inf.filename).name
                    ext = Path(fname).suffix.lower()
                    parts = inf.filename.split("/")
                    album = parts[2] if len(parts) > 2 else "Google Photos"
                    is_video = ext in VIDEO_EXTS
                    dt_tuple = inf.date_time
                    try:
                        mtime = datetime(*dt_tuple).isoformat(timespec="seconds")
                    except Exception:
                        mtime = ""
                    # Canonical virtual path: "zip::<zip_name>::<inner_path>"
                    rel = f"zip::{zp.name}::{inf.filename}"
                    records.append({
                        "source": "video" if is_video else "photo",
                        "rel_path": rel,
                        "name": fname,
                        "parent_dir": f"Google Photos/{album}",
                        "top_bucket": f"Google_Photos_Takeout/{album}",
                        "ext": ext,
                        "size_bytes": int(inf.file_size or 0),
                        "modified_at": mtime,
                        "is_screenshot": ext == ".png" or "screenshot" in fname.lower(),
                        "archive_kind": "google_photos_takeout",
                    })
        except Exception as exc:
            logger.warning("Zero-copy scan skipped %s: %s", zp.name, exc)

    # 2. OneDrive\Pictures (Camera Roll, Screenshots, Reolink, iPhone imports)
    od = get_onedrive_pictures_dir()
    if od.exists():
        for root, dirs, files in os.walk(od):
            dirs[:] = [d for d in dirs if not d.startswith(".")]
            for f in files:
                ext = Path(f).suffix.lower()
                if ext not in MEDIA_EXTS:
                    continue
                full = Path(root) / f
                try:
                    rel_sub = full.relative_to(od).as_posix()
                    st = full.stat()
                    sz = st.st_size
                    mtime = datetime.fromtimestamp(st.st_mtime).isoformat(timespec="seconds")
                except Exception:
                    continue
                top_sub = rel_sub.split("/")[0] if "/" in rel_sub else "Root"
                is_video = ext in VIDEO_EXTS
                records.append({
                    "source": "video" if is_video else "photo",
                    "rel_path": f"onedrive::{rel_sub}",
                    "name": f,
                    "parent_dir": f"OneDrive/Pictures/{top_sub}",
                    "top_bucket": f"OneDrive_Pictures/{top_sub}",
                    "ext": ext,
                    "size_bytes": int(sz or 0),
                    "modified_at": mtime,
                    "is_screenshot": "screenshot" in rel_sub.lower() or ext == ".png",
                    "is_reolink": "reolink" in rel_sub.lower(),
                    "archive_kind": "onedrive_pictures",
                })

    # 3. E:\CMH DIAGNOSTIC IMAGES (Medical Diagnostic Scans -> F4 Medical Imaging Cabinet!)
    cmh = get_cmh_diagnostics_dir()
    if cmh.exists():
        for root, dirs, files in os.walk(cmh):
            dirs[:] = [d for d in dirs if not d.startswith(".")]
            for f in files:
                ext = Path(f).suffix.lower()
                if ext not in MEDIA_EXTS:
                    continue
                full = Path(root) / f
                try:
                    rel_sub = full.relative_to(cmh).as_posix()
                    st = full.stat()
                    sz = st.st_size
                    mtime = datetime.fromtimestamp(st.st_mtime).isoformat(timespec="seconds")
                except Exception:
                    continue
                records.append({
                    "source": "video" if ext in VIDEO_EXTS else "photo",
                    "rel_path": f"cmh::{rel_sub}",
                    "name": f,
                    "parent_dir": "CMH DIAGNOSTIC IMAGES",
                    "top_bucket": "CMH_DIAGNOSTIC_IMAGES",
                    "ext": ext,
                    "size_bytes": int(sz or 0),
                    "modified_at": mtime,
                    "is_screenshot": False,
                    "archive_kind": "cmh_diagnostics",
                })

    return records


def read_media_bytes_safe(virtual_path: str) -> Tuple[bytes, str, str]:
    """Read image bytes on-demand from a virtual catalog path (`zip::`, `onedrive::`, `cmh::`,
    or `vault::`) with strict traversal checks. Returns (bytes, content_type, filename)."""
    vp = (virtual_path or "").strip()
    if not vp or ".." in vp.split("/") or ".." in vp.split("\\"):
        raise ValueError("Invalid media path.")

    def _ctype(name: str) -> str:
        ext = Path(name).suffix.lower()
        return {
            ".png": "image/png",
            ".jpg": "image/jpeg",
            ".jpeg": "image/jpeg",
            ".webp": "image/webp",
            ".gif": "image/gif",
            ".bmp": "image/bmp",
            ".heic": "image/heic",
        }.get(ext, "application/octet-stream")

    if vp.startswith("zip::"):
        parts = vp.split("::", 2)
        if len(parts) != 3:
            raise ValueError("Malformed ZIP media path.")
        zname, inner = Path(parts[1]).name, parts[2].lstrip("/")
        tdir = get_takeout_dir().resolve()
        zp = (tdir / zname).resolve()
        if tdir not in zp.parents or not zp.exists():
            raise FileNotFoundError(f"Archive not found: {zname}")
        with zipfile.ZipFile(zp, "r") as zf:
            data = zf.read(inner)
        return data, _ctype(inner), Path(inner).name

    if vp.startswith("onedrive::"):
        rel = vp[len("onedrive::") :].lstrip("/\\")
        base = get_onedrive_pictures_dir().resolve()
        target = (base / rel).resolve()
        if base != target and base not in target.parents:
            raise ValueError("Path escapes OneDrive Pictures root.")
        if not target.is_file():
            raise FileNotFoundError(f"File not found: {rel}")
        return target.read_bytes(), _ctype(target.name), target.name

    if vp.startswith("cmh::"):
        rel = vp[len("cmh::") :].lstrip("/\\")
        base = get_cmh_diagnostics_dir().resolve()
        target = (base / rel).resolve()
        if base != target and base not in target.parents:
            raise ValueError("Path escapes CMH Diagnostics root.")
        if not target.is_file():
            raise FileNotFoundError(f"File not found: {rel}")
        return target.read_bytes(), _ctype(target.name), target.name

    if vp.startswith("vault::"):
        rel = vp[len("vault::") :].lstrip("/\\")
        base = get_media_vault_root().resolve()
        target = (base / rel).resolve()
        if base != target and base not in target.parents:
            raise ValueError("Path escapes Media Vault root.")
        if not target.is_file():
            raise FileNotFoundError(f"File not found: {rel}")
        return target.read_bytes(), _ctype(target.name), target.name

    raise ValueError("Unsupported virtual media prefix.")


def start_background_screenshot_ocr_staging(
    *,
    batch_limit: int = 150,
    owner: Optional[str] = None,
) -> Dict[str, Any]:
    """Extract PNG screenshots from Google Photos Takeout ZIP onto E:\\LibbyHD_Media_Vault\\,
    generate tiny WebP thumbnails, run local RapidOCR, and auto-promote proof screenshots
    onto their exact High-Rise Floor (F6-F3) in `libby_master_toc` + `GalleryImage`."""
    with _PHOTO_STAGE_LOCK:
        if _PHOTO_STAGE_STATE.get("running"):
            return {"ok": True, "already_running": True, **_PHOTO_STAGE_STATE}
        _PHOTO_STAGE_STATE.update({
            "running": True,
            "status": "starting",
            "processed": 0,
            "total_target": int(batch_limit),
            "promoted_proofs": 0,
            "errors": 0,
            "last_file": "",
            "vault_root": str(get_media_vault_root()),
            "started_at": datetime.now().isoformat(timespec="seconds"),
            "finished_at": None,
        })

    def _worker():
        from PIL import Image
        from core.database import GalleryImage, LibbyCatalogItem, SessionLocal
        from services.google_media import extract_ocr_text
        from services.libby_highrise import classify_artifact, invalidate_highrise_cache

        vault_root = get_media_vault_root()
        shots_dir = vault_root / "screenshots"
        thumbs_dir = vault_root / "thumbs"
        shots_dir.mkdir(parents=True, exist_ok=True)
        thumbs_dir.mkdir(parents=True, exist_ok=True)

        db = SessionLocal()
        try:
            _PHOTO_STAGE_STATE["status"] = "extracting_and_ocr"
            candidates = (
                db.query(LibbyCatalogItem)
                .filter(
                    LibbyCatalogItem.source == "photo",
                    LibbyCatalogItem.ext == ".png",
                    LibbyCatalogItem.rel_path.like("photo:zip::%"),
                )
                .order_by(LibbyCatalogItem.modified_at.desc())
                .limit(max(1, min(int(batch_limit), 1000)))
                .all()
            )
            _PHOTO_STAGE_STATE["total_target"] = len(candidates)

            # Group by ZIP filename so we open the 31 GB ZIP handle ONCE
            by_zip: Dict[str, List[Tuple[LibbyCatalogItem, str]]] = {}
            for row in candidates:
                vp = row.rel_path[len("photo:") :] if row.rel_path.startswith("photo:") else row.rel_path
                parts = vp.split("::", 2)
                if len(parts) == 3:
                    by_zip.setdefault(parts[1], []).append((row, parts[2]))

            tdir = get_takeout_dir()
            for zname, entries in by_zip.items():
                zp = tdir / zname
                if not zp.exists():
                    continue
                with zipfile.ZipFile(zp, "r") as zf:
                    for row, inner in entries:
                        try:
                            raw = zf.read(inner)
                            sha = hashlib.sha256(raw).hexdigest()
                            short_id = sha[:16]
                            safe_stem = Path(row.name).stem[:60]
                            out_file = shots_dir / f"{short_id}_{safe_stem}.png"
                            thumb_file = thumbs_dir / f"{short_id}.webp"

                            if not out_file.exists():
                                out_file.write_bytes(raw)
                            if not thumb_file.exists():
                                im = Image.open(io.BytesIO(raw)).convert("RGB")
                                im.thumbnail((420, 420))
                                im.save(thumb_file, format="WEBP", quality=78)

                            ocr_txt = extract_ocr_text(raw)
                            cls = classify_artifact(
                                ocr_txt[:2000],
                                filename=row.name,
                                folder="",
                                rel_path=row.name,
                            )

                            # Auto-promote screenshot if OCR reveals real case/medical/advocacy proof!
                            tags = json.loads(row.tags_json or "[]")
                            if "ocr-indexed" not in tags:
                                tags.append("ocr-indexed")
                            if ocr_txt and cls["floor_id"] in ("F6", "F5", "F4", "F3"):
                                row.floor_id = cls["floor_id"]
                                row.floor_code = cls["floor_code"]
                                row.space_id = cls["space_id"]
                                row.space_type = cls["space_type"]
                                row.space_name = cls["space_name"]
                                row.room_id = cls["room_id"]
                                row.person_id = cls["person_id"]
                                row.is_basement = False
                                for t in cls["tags"]:
                                    if t not in tags:
                                        tags.append(t)
                                if "proof-screenshot" not in tags:
                                    tags.append("proof-screenshot")
                                _PHOTO_STAGE_STATE["promoted_proofs"] += 1
                            row.tags_json = json.dumps(tags[:12], ensure_ascii=False)

                            # Upsert searchable GalleryImage record so Advocate Instant Proof Finder hits it!
                            existing_g = db.query(GalleryImage).filter(GalleryImage.source_hash == sha).first()
                            if not existing_g:
                                db.add(GalleryImage(
                                    id=f"gphoto-{short_id}",
                                    owner=owner,
                                    filename=out_file.name,
                                    prompt=f"Google Photos Screenshot: {row.name}",
                                    tags=",".join(tags[:10]),
                                    source="google_photos_takeout",
                                    source_hash=sha,
                                    ocr_text=ocr_txt[:4000] if ocr_txt else "",
                                    is_active=True,
                                ))
                            db.commit()
                            _PHOTO_STAGE_STATE["processed"] += 1
                            _PHOTO_STAGE_STATE["last_file"] = row.name
                        except Exception as exc:
                            logger.debug("Screenshot OCR skipped for %s: %s", row.name, exc)
                            _PHOTO_STAGE_STATE["errors"] += 1

            invalidate_highrise_cache()
            _PHOTO_STAGE_STATE["status"] = "complete"
        except Exception as exc:
            logger.warning("Photo OCR staging error: %s", exc)
            _PHOTO_STAGE_STATE["status"] = f"error: {str(exc)[:160]}"
        finally:
            db.close()
            _PHOTO_STAGE_STATE["running"] = False
            _PHOTO_STAGE_STATE["finished_at"] = datetime.now().isoformat(timespec="seconds")

    t = threading.Thread(target=_worker, name="libby-photo-ocr-stager", daemon=True)
    t.start()
    return {"ok": True, "started": True, **_PHOTO_STAGE_STATE}
