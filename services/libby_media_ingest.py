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
AUDIO_EXTS = {".m4a", ".mp3", ".wav", ".ogg", ".flac", ".aac", ".opus", ".amr", ".wma", ".mp4a"}
MEDIA_EXTS = IMAGE_EXTS | VIDEO_EXTS

DEFAULT_TAKEOUT_DIR = Path(r"G:\My Drive\Takeout")
DEFAULT_ONEDRIVE_PICTURES = Path(r"C:\Users\15192\OneDrive\Pictures")
DEFAULT_CMH_DIAGNOSTICS = Path(r"E:\CMH DIAGNOSTIC IMAGES")
DEFAULT_AUDIO_PIPELINE_DIR = Path(r"E:\00_SYSTEM\openclaw\workspace\audio_pipeline")
DEFAULT_GDRIVE_AUDIO_DIR = Path(r"G:\My Drive\AUDIO_EVIDENCE_CONSOLIDATED__PRESERVE_ORIGINALS")
DEFAULT_GDRIVE_ROOT_DIR = Path(r"G:\My Drive")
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


def get_audio_pipeline_dir() -> Path:
    env = os.getenv("LIBBYHD_AUDIO_PIPELINE_DIR", "").strip()
    return Path(env) if env else DEFAULT_AUDIO_PIPELINE_DIR


def get_gdrive_audio_dir() -> Path:
    env = os.getenv("LIBBYHD_GDRIVE_AUDIO_DIR", "").strip()
    return Path(env) if env else DEFAULT_GDRIVE_AUDIO_DIR


def get_gdrive_root_audio_dir() -> Path:
    env = os.getenv("LIBBYHD_GDRIVE_ROOT_DIR", "").strip()
    return Path(env) if env else DEFAULT_GDRIVE_ROOT_DIR


def get_audio_transcribe_status() -> Dict[str, Any]:
    prog = get_media_vault_root() / "audio_transcribe_progress.json"
    if prog.exists():
        try:
            data = json.loads(prog.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return {"ok": True, **data}
        except Exception:
            pass
    return {"ok": True, "running": False, "status": "idle", "processed": 0, "total_target": 0}


def _remap_audio_drive_path(raw_path: str, base_dir: Path) -> Optional[Path]:
    """Remap legacy D:\\00_SYSTEM\\openclaw\\workspace\\audio_pipeline\\... paths to active E:\\ root."""
    if not raw_path:
        return None
    norm = raw_path.replace("\\", "/")
    marker = "audio_pipeline/"
    idx = norm.lower().find(marker)
    if idx >= 0:
        sub = norm[idx + len(marker) :].lstrip("/")
        cand = base_dir / sub
        if cand.exists():
            return cand
    p = Path(raw_path)
    return p if p.exists() else None


def scan_zero_copy_audio_sources() -> List[Dict[str, Any]]:
    """Zero-copy scan of ALL iOS Voice Memos (E:\\ audio_pipeline + 181 transcripts),
    Otter.ai / Consolidated Drive Audio (G:\\My Drive\\AUDIO_EVIDENCE_CONSOLIDATED),
    and loose G:\\My Drive audio recordings."""
    records: List[Dict[str, Any]] = []

    # 1. E:\00_SYSTEM\openclaw\workspace\audio_pipeline (181 iOS .m4a + 181 paired transcripts!)
    ap = get_audio_pipeline_dir()
    if ap.exists():
        idx_map: Dict[str, Dict[str, Any]] = {}
        idx_file = ap / "MASTER_TRANSCRIPT_INDEX.json"
        if idx_file.exists():
            try:
                raw_idx = json.loads(idx_file.read_text(encoding="utf-8", errors="replace"))
                if isinstance(raw_idx, list):
                    for item in raw_idx:
                        ep = str(item.get("extracted_path") or "")
                        if ep:
                            idx_map[Path(ep.replace("\\", "/")).name.lower()] = item
            except Exception as exc:
                logger.debug("audio_pipeline index read note: %s", exc)

        ext_root = ap / "01_extracted"
        if ext_root.exists():
            for root, dirs, files in os.walk(ext_root):
                dirs[:] = [d for d in dirs if not d.startswith(".")]
                for f in files:
                    ext = Path(f).suffix.lower()
                    if ext not in AUDIO_EXTS:
                        continue
                    full = Path(root) / f
                    try:
                        rel_sub = full.relative_to(ext_root).as_posix()
                        st = full.stat()
                        sz = st.st_size
                        mtime = datetime.fromtimestamp(st.st_mtime).isoformat(timespec="seconds")
                    except Exception:
                        continue
                    meta = idx_map.get(f.lower(), {})
                    tx_snippet = ""
                    tx_path = _remap_audio_drive_path(str(meta.get("transcript_path") or ""), ap)
                    if not tx_path:
                        cand_tx = ap / "02_transcripts" / f"{Path(f).stem}.txt"
                        if cand_tx.exists():
                            tx_path = cand_tx
                    if tx_path and tx_path.is_file():
                        try:
                            tx_snippet = tx_path.read_text(encoding="utf-8", errors="replace")[:900]
                        except Exception:
                            pass
                    category = str(meta.get("category") or Path(rel_sub).parts[0] if "/" in rel_sub else "IOS_AUDIO")
                    records.append({
                        "source": "audio",
                        "rel_path": f"audio_e::{rel_sub}",
                        "name": f,
                        "parent_dir": f"iOS_Audio_Pipeline/{category}",
                        "top_bucket": "iOS_Audio_Pipeline",
                        "ext": ext,
                        "size_bytes": int(sz or 0),
                        "modified_at": f"{meta.get('date')}T{meta.get('time')}:00" if meta.get("date") and meta.get("time") else mtime,
                        "audio_id": str(meta.get("id") or ""),
                        "duration_fmt": str(meta.get("duration_fmt") or ""),
                        "category": category,
                        "has_transcript": bool(tx_path and tx_path.is_file()),
                        "transcript_snippet": tx_snippet,
                        "archive_kind": "ios_audio_pipeline",
                    })

    # 2. G:\My Drive\AUDIO_EVIDENCE_CONSOLIDATED__PRESERVE_ORIGINALS (89 Otter.ai / Meeting .mp3s)
    ga = get_gdrive_audio_dir()
    if ga.exists():
        tx_vault = get_media_vault_root() / "audio_transcripts"
        for root, dirs, files in os.walk(ga):
            dirs[:] = [d for d in dirs if not d.startswith(".")]
            for f in files:
                ext = Path(f).suffix.lower()
                if ext not in AUDIO_EXTS:
                    continue
                full = Path(root) / f
                try:
                    rel_sub = full.relative_to(ga).as_posix()
                    st = full.stat()
                    sz = st.st_size
                    mtime = datetime.fromtimestamp(st.st_mtime).isoformat(timespec="seconds")
                except Exception:
                    continue
                # Check if our Whisper worker already transcribed it
                stem_safe = "".join(c if c.isalnum() or c in "._-" else "_" for c in Path(f).stem)[:56]
                tx_snippet = ""
                has_tx = False
                if tx_vault.exists():
                    matches = list(tx_vault.glob(f"*_{stem_safe}.json"))
                    if matches:
                        has_tx = True
                        try:
                            jd = json.loads(matches[0].read_text(encoding="utf-8", errors="replace"))
                            tx_snippet = str(jd.get("text") or "")[:900]
                        except Exception:
                            pass
                records.append({
                    "source": "audio",
                    "rel_path": f"audio_g::{rel_sub}",
                    "name": f,
                    "parent_dir": "Otter_Audio_Evidence",
                    "top_bucket": "Otter_Audio_Evidence",
                    "ext": ext,
                    "size_bytes": int(sz or 0),
                    "modified_at": mtime,
                    "audio_id": "",
                    "duration_fmt": "",
                    "category": "OTTER_AUDIO",
                    "has_transcript": has_tx,
                    "transcript_snippet": tx_snippet,
                    "archive_kind": "otter_audio_evidence",
                })

    # 3. Loose audio calls at root of G:\My Drive (e.g. Call with Jimmy Hewak.m4a, ODSP Review.mp3)
    gr = get_gdrive_root_audio_dir()
    if gr.exists():
        try:
            for entry in gr.iterdir():
                if not entry.is_file() or entry.suffix.lower() not in AUDIO_EXTS:
                    continue
                try:
                    st = entry.stat()
                    sz = st.st_size
                    mtime = datetime.fromtimestamp(st.st_mtime).isoformat(timespec="seconds")
                except Exception:
                    continue
                records.append({
                    "source": "audio",
                    "rel_path": f"audio_groot::{entry.name}",
                    "name": entry.name,
                    "parent_dir": "GDrive_Root_Audio",
                    "top_bucket": "GDrive_Root_Audio",
                    "ext": entry.suffix.lower(),
                    "size_bytes": int(sz or 0),
                    "modified_at": mtime,
                    "audio_id": "",
                    "duration_fmt": "",
                    "category": "DRIVE_AUDIO",
                    "has_transcript": False,
                    "transcript_snippet": "",
                    "archive_kind": "gdrive_root_audio",
                })
        except Exception as exc:
            logger.debug("GDrive root audio scan note: %s", exc)

    return records


def sync_audio_pipeline_transcripts_to_obsidian() -> Dict[str, Any]:
    """Promote all 181 existing iOS audio_pipeline .txt transcripts into canonical
    Obsidian notes (`11_TRANSCRIPTS/IOS_AUDIO/*.md`) following 99_META/AUDIO_TRANSCRIPT_ONTOLOGY.md
    (idempotent — skips existing files, never duplicates audio bytes)."""
    from services.libby_highrise import classify_artifact
    from services.libby_workspace import _invalidate_vault_cache, get_knowledge_graph_dir

    ap = get_audio_pipeline_dir()
    vault = get_knowledge_graph_dir()
    if not ap.exists() or not vault:
        return {"ok": True, "created": 0, "skipped": 0, "total": 0}

    out_dir = vault / "11_TRANSCRIPTS" / "IOS_AUDIO"
    out_dir.mkdir(parents=True, exist_ok=True)

    idx_by_stem: Dict[str, Dict[str, Any]] = {}
    idx_file = ap / "MASTER_TRANSCRIPT_INDEX.json"
    if idx_file.exists():
        try:
            raw_idx = json.loads(idx_file.read_text(encoding="utf-8", errors="replace"))
            if isinstance(raw_idx, list):
                for item in raw_idx:
                    tp = str(item.get("transcript_path") or "")
                    if tp:
                        idx_by_stem[Path(tp.replace("\\", "/")).stem.lower()] = item
        except Exception:
            pass

    tx_dir = ap / "02_transcripts"
    if not tx_dir.exists():
        return {"ok": True, "created": 0, "skipped": 0, "total": 0}

    created = 0
    skipped = 0
    for txt_file in sorted(tx_dir.glob("*.txt")):
        safe_name = "".join(c if c.isalnum() or c in " ._-()" else "_" for c in txt_file.stem).strip()[:120]
        dest = out_dir / f"{safe_name}.md"
        if dest.exists():
            skipped += 1
            continue
        try:
            body = txt_file.read_text(encoding="utf-8", errors="replace").strip()
        except Exception:
            continue
        meta = idx_by_stem.get(txt_file.stem.lower(), {})
        title = str(meta.get("title") or txt_file.stem)
        category = str(meta.get("category") or "IOS_AUDIO")
        cls = classify_artifact(f"{title} {category} {body[:2000]}", filename=title, folder="11_TRANSCRIPTS", rel_path=f"11_TRANSCRIPTS/IOS_AUDIO/{safe_name}.md")
        tags = sorted(set(["audio", "transcript", "ios-voice-memo"] + cls["tags"]))
        # Generate clean wikilinks for durable entities (Rule from AUDIO_TRANSCRIPT_ONTOLOGY.md)
        low_b = f"{title} {body[:3000]}".lower()
        links = []
        if "finnley" in low_b or "svt" in low_b:
            links.append("[[Finnley SVT]]")
        if "odsp" in low_b or "mccss" in low_b or "traverse" in low_b:
            links.append("[[ODSP and Disability Supports]]")
        if "rogers" in low_b:
            links.append("[[Rogers Dispute]]")
        if "formula" in low_b or "hespeler" in low_b:
            links.append("[[Twin Formula Supply Chain]]")
        if "kellsie" in low_b:
            links.append("[[Kellsie Hnatejko]]")
        if "matthew" in low_b or "ostomy" in low_b:
            links.append("[[Matthew Herbert]]")

        rec_at = f"{meta.get('date', '')} {meta.get('time', '')}".strip() or "unknown"
        md_lines = [
            "---",
            f"audio_id: {meta.get('id') or safe_name[:32]}",
            "source_app: Voice Memos / iOS Audio",
            f"recorded_at: \"{rec_at}\"",
            f"duration: \"{meta.get('duration_fmt') or ''}\"",
            "transcript_status: complete",
            "audio_status: preserved",
            f"category: {category}",
            f"highrise_floor: {cls['floor_id']}",
            f"highrise_space: {cls['space_id']}",
            f"tags: [{', '.join(tags[:10])}]",
            "source_of_truth: audio_original_on_E_drive",
            "---",
            f"# {title}",
            "",
            f"- **Audio ID:** `{meta.get('id') or 'IOS-AUDIO'}` · **Recorded:** `{rec_at}` · **Duration:** `{meta.get('duration_fmt') or 'n/a'}` · **High-Rise Filing:** `{cls['floor_code']} · {cls['space_name']}`",
            f"- **Linked Entities:** {' · '.join(links) if links else '[[Records and Advocacy]]'}",
            "- **Evidence Rule:** Transcript is derivative; original `.m4a` audio preserved in `E:\\00_SYSTEM\\openclaw\\workspace\\audio_pipeline\\01_extracted\\`.",
            "",
            "## Transcript",
            "",
            body or "_(Empty transcript)_",
            "",
        ]
        dest.write_text("\n".join(md_lines), encoding="utf-8")
        created += 1

    if created > 0:
        _invalidate_vault_cache()
    return {"ok": True, "created": created, "skipped": skipped, "total": created + skipped}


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
            ".m4a": "audio/mp4",
            ".mp4a": "audio/mp4",
            ".mp3": "audio/mpeg",
            ".wav": "audio/wav",
            ".ogg": "audio/ogg",
            ".aac": "audio/aac",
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

    if vp.startswith("audio_e::"):
        rel = vp[len("audio_e::") :].lstrip("/\\")
        base = (get_audio_pipeline_dir() / "01_extracted").resolve()
        target = (base / rel).resolve()
        if base != target and base not in target.parents:
            raise ValueError("Path escapes audio_pipeline root.")
        if not target.is_file():
            raise FileNotFoundError(f"Audio not found: {rel}")
        return target.read_bytes(), _ctype(target.name), target.name

    if vp.startswith("audio_g::"):
        rel = vp[len("audio_g::") :].lstrip("/\\")
        base = get_gdrive_audio_dir().resolve()
        target = (base / rel).resolve()
        if base != target and base not in target.parents:
            raise ValueError("Path escapes GDrive audio root.")
        if not target.is_file():
            raise FileNotFoundError(f"Audio not found: {rel}")
        return target.read_bytes(), _ctype(target.name), target.name

    if vp.startswith("audio_groot::"):
        fname = Path(vp[len("audio_groot::") :]).name
        base = get_gdrive_root_audio_dir().resolve()
        target = (base / fname).resolve()
        if target.parent != base or target.suffix.lower() not in AUDIO_EXTS:
            raise ValueError("Invalid root audio path.")
        if not target.is_file():
            raise FileNotFoundError(f"Audio not found: {fname}")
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
