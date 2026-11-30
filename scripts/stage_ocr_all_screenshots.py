"""Resumable, low-priority standalone RapidOCR + High-Rise Proof Router worker
for ALL Google Photos Takeout PNG screenshots + OneDrive Screenshots.

Runs in its own Python process (zero GIL impact on live Libby on port 7000),
stages extracted screenshots + lightweight WebP thumbnails ONLY onto
`E:\\LibbyHD_Media_Vault\\` (312+ GB free, zero bytes on C:\\), writes live
telemetry to `E:\\LibbyHD_Media_Vault\\ocr_progress.json`, upserts searchable
`GalleryImage` rows (powering Advocate Presenter Instant Proof Finder & /gallery),
and lets `SME_Taxonomy_Archivist` auto-promote proof screenshots (MyChart, ODSP,
Finnley/SVT, Callum, Rogers, Formula/Pharmacy, Receipts) directly onto Floors F6-F3.
"""

from __future__ import annotations

import argparse
import ctypes
import hashlib
import io
import json
import logging
import os
import shutil
import sys
import time
import zipfile
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Tuple

# Ensure repo root is on sys.path when invoked from anywhere
REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [OCR-WORKER] %(levelname)s %(message)s",
)
logger = logging.getLogger("libby.ocr_worker")


def _lower_process_priority() -> None:
    """Set BELOW_NORMAL_PRIORITY_CLASS on Windows so live Libby & UI stay snappy."""
    if os.name == "nt":
        try:
            BELOW_NORMAL_PRIORITY_CLASS = 0x00004000
            handle = ctypes.windll.kernel32.GetCurrentProcess()
            ctypes.windll.kernel32.SetPriorityClass(handle, BELOW_NORMAL_PRIORITY_CLASS)
        except Exception:
            pass


def _write_progress(progress_file: Path, state: Dict[str, Any]) -> None:
    try:
        tmp = progress_file.with_suffix(".tmp")
        tmp.write_text(json.dumps(state, indent=2, ensure_ascii=False), encoding="utf-8")
        tmp.replace(progress_file)
    except Exception as exc:
        logger.debug("Progress write skipped: %s", exc)


def _commit_with_retry(db, max_tries: int = 8) -> None:
    for attempt in range(max_tries):
        try:
            db.commit()
            return
        except Exception as exc:
            if "locked" in str(exc).lower() and attempt < max_tries - 1:
                time.sleep(0.25 * (attempt + 1))
                continue
            db.rollback()
            raise


def run_ocr_pass(limit: int = 0, owner: str = "matthew") -> Dict[str, Any]:
    _lower_process_priority()

    from PIL import Image
    from sqlalchemy import text as sql_text

    from core.database import GalleryImage, LibbyCatalogItem, SessionLocal
    from services.google_media import extract_ocr_text
    from services.libby_highrise import classify_artifact, ensure_catalog_ingested
    from services.libby_media_ingest import (
        get_media_vault_root,
        get_onedrive_pictures_dir,
        get_takeout_dir,
    )

    from services.google_media import get_gallery_dir

    # Run in background with BelowNormal priority so web server/UI never hangs
    try:
        import psutil
        psutil.Process().nice(psutil.BELOW_NORMAL_PRIORITY_CLASS)
    except Exception:
        pass

    gallery_dir = get_gallery_dir()
    vault_root = get_media_vault_root()
    shots_dir = vault_root / "screenshots"
    thumbs_dir = vault_root / "thumbs"
    shots_dir.mkdir(parents=True, exist_ok=True)
    thumbs_dir.mkdir(parents=True, exist_ok=True)
    progress_file = vault_root / "ocr_progress.json"
    promoted_log = vault_root / "promoted_proofs.jsonl"

    db = SessionLocal()
    try:
        try:
            db.execute(sql_text("PRAGMA journal_mode=WAL"))
            db.execute(sql_text("PRAGMA busy_timeout=30000"))
        except Exception:
            pass

        ensure_catalog_ingested(db)

        # Gather ALL PNG screenshot candidates (Google Photos Takeout + OneDrive) not yet OCR-indexed
        q = (
            db.query(LibbyCatalogItem)
            .filter(
                LibbyCatalogItem.source == "photo",
                LibbyCatalogItem.ext == ".png",
                ~LibbyCatalogItem.tags_json.like("%ocr-indexed%"),
            )
            .order_by(LibbyCatalogItem.modified_at.desc())
        )
        if limit and limit > 0:
            q = q.limit(limit)
        candidates: List[LibbyCatalogItem] = q.all()

        already_done = (
            db.query(LibbyCatalogItem)
            .filter(
                LibbyCatalogItem.source == "photo",
                LibbyCatalogItem.ext == ".png",
                LibbyCatalogItem.tags_json.like("%ocr-indexed%"),
            )
            .count()
        )
        total_all = already_done + len(candidates)

        state: Dict[str, Any] = {
            "running": True,
            "status": "running",
            "pid": os.getpid(),
            "vault_root": str(vault_root),
            "already_done_before_run": already_done,
            "processed": already_done,
            "session_processed": 0,
            "total_target": total_all,
            "promoted_proofs": 0,
            "with_text": 0,
            "errors": 0,
            "last_file": "",
            "started_at": datetime.now().isoformat(timespec="seconds"),
            "updated_at": datetime.now().isoformat(timespec="seconds"),
            "finished_at": None,
        }
        _write_progress(progress_file, state)
        logger.info(
            "Starting resumable RapidOCR pass: %d remaining (%d already done, %d total PNG screenshots) -> %s",
            len(candidates),
            already_done,
            total_all,
            vault_root,
        )

        # Group by Takeout ZIP vs OneDrive so we open each 31GB ZIP handle ONCE
        by_zip: Dict[str, List[Tuple[int, str, str]]] = {}
        onedrive_items: List[Tuple[int, str, str]] = []
        for row in candidates:
            vp = row.rel_path[len("photo:") :] if row.rel_path.startswith("photo:") else row.rel_path
            if vp.startswith("zip::"):
                parts = vp.split("::", 2)
                if len(parts) == 3:
                    by_zip.setdefault(parts[1], []).append((row.id, parts[2], row.name))
            elif vp.startswith("onedrive::"):
                onedrive_items.append((row.id, vp[len("onedrive::") :], row.name))

        pending_commit = 0

        def _process_one(row_id: int, raw: bytes, fname: str, source_tag: str) -> None:
            nonlocal pending_commit
            row = db.query(LibbyCatalogItem).filter(LibbyCatalogItem.id == row_id).first()
            if not row:
                return

            sha = hashlib.sha256(raw).hexdigest()
            short_id = sha[:16]
            safe_stem = "".join(c if c.isalnum() or c in "._-" else "_" for c in Path(fname).stem)[:56]
            out_file = shots_dir / f"{short_id}_{safe_stem}.png"
            thumb_file = thumbs_dir / f"{short_id}.webp"

            if not out_file.exists():
                out_file.write_bytes(raw)
            if not thumb_file.exists():
                try:
                    im = Image.open(io.BytesIO(raw)).convert("RGB")
                    im.thumbnail((420, 420))
                    im.save(thumb_file, format="WEBP", quality=76)
                except Exception:
                    pass

            # Downscale before OCR (text in screenshots stays legible at ~1400px; ~2x faster)
            ocr_bytes = raw
            try:
                im_o = Image.open(io.BytesIO(raw)).convert("RGB")
                if max(im_o.size) > 1400:
                    im_o.thumbnail((1400, 1400))
                    buf_o = io.BytesIO()
                    im_o.save(buf_o, format="PNG")
                    ocr_bytes = buf_o.getvalue()
            except Exception:
                pass
            ocr_txt = extract_ocr_text(ocr_bytes)
            if ocr_txt:
                state["with_text"] += 1

            cls = classify_artifact(ocr_txt[:2200], filename=fname, folder="", rel_path=fname)
            try:
                tags = json.loads(row.tags_json or "[]")
            except Exception:
                tags = []
            if "ocr-indexed" not in tags:
                tags.append("ocr-indexed")

            promoted = False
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
                promoted = True
                state["promoted_proofs"] += 1
                try:
                    with promoted_log.open("a", encoding="utf-8") as plf:
                        plf.write(json.dumps({
                            "at": datetime.now().isoformat(timespec="seconds"),
                            "name": fname,
                            "sha256": sha,
                            "staged_file": str(out_file),
                            "floor": cls["floor_code"],
                            "space": cls["space_name"],
                            "tags": cls["tags"][:8],
                            "ocr_snippet": ocr_txt[:260].replace("\n", " "),
                        }, ensure_ascii=False) + "\n")
                except Exception:
                    pass

            row.tags_json = json.dumps(tags[:12], ensure_ascii=False)

            # Only screenshots that actually contain text become searchable Gallery rows.
            # The lightweight WebP thumb is copied into the gallery dir so /api/generated-image serves it.
            if ocr_txt:
                existing_g = db.query(GalleryImage).filter(GalleryImage.file_hash == sha).first()
                if not existing_g:
                    g_name = f"gphoto_{short_id}.webp"
                    try:
                        if thumb_file.exists() and not (gallery_dir / g_name).exists():
                            shutil.copy2(thumb_file, gallery_dir / g_name)
                    except Exception:
                        pass
                    db.add(GalleryImage(
                        id=f"gphoto-{short_id}",
                        owner=owner,
                        filename=g_name,
                        prompt=f"Screenshot ({cls['floor_code'] if promoted else 'Photos'}): {fname}",
                        tags=",".join(tags[:10]),
                        source=source_tag,
                        file_hash=sha,
                        ocr_text=ocr_txt[:4000],
                        is_active=True,
                    ))

            state["processed"] += 1
            state["session_processed"] += 1
            state["last_file"] = fname
            state["updated_at"] = datetime.now().isoformat(timespec="seconds")
            pending_commit += 1

            _write_progress(progress_file, state)
            if pending_commit >= 1:
                _commit_with_retry(db)
                pending_commit = 0
                time.sleep(0.02)
                if state["session_processed"] % 50 == 0:
                    logger.info(
                        "Progress: %d / %d screenshots OCR'd | %d with text | %d auto-promoted proofs | %d errors",
                        state["processed"],
                        state["total_target"],
                        state["with_text"],
                        state["promoted_proofs"],
                        state["errors"],
                    )

        # 1. Process OneDrive Screenshots first (fast local SSD!)
        od_root = get_onedrive_pictures_dir()
        for row_id, rel_sub, fname in onedrive_items:
            try:
                p = od_root / rel_sub
                if p.is_file():
                    _process_one(row_id, p.read_bytes(), fname, "onedrive_screenshot")
            except Exception as exc:
                db.rollback()
                state["errors"] += 1
                state["last_error"] = f"{fname}: {exc}"[:240]
                logger.warning("OneDrive screenshot err %s: %s", fname, exc)

        # 2. Process Google Photos Takeout ZIP PNG screenshots (single open handle per ZIP!)
        tdir = get_takeout_dir()
        for zname, entries in by_zip.items():
            zp = tdir / zname
            if not zp.exists():
                continue
            logger.info("Opening Takeout archive %s (%d PNG screenshots queued)…", zname, len(entries))
            with zipfile.ZipFile(zp, "r") as zf:
                for row_id, inner, fname in entries:
                    try:
                        raw = zf.read(inner)
                        _process_one(row_id, raw, fname, "google_photos_takeout")
                    except Exception as exc:
                        db.rollback()
                        state["errors"] += 1
                        state["last_error"] = f"{fname}: {exc}"[:240]
                        logger.warning("Takeout screenshot err %s: %s", fname, exc)

        if pending_commit > 0:
            _commit_with_retry(db)

        state["running"] = False
        state["status"] = "complete"
        state["finished_at"] = datetime.now().isoformat(timespec="seconds")
        state["updated_at"] = state["finished_at"]
        _write_progress(progress_file, state)
        logger.info(
            "DONE! %d / %d screenshots OCR'd | %d with text | %d auto-promoted proofs | %d errors",
            state["processed"],
            state["total_target"],
            state["with_text"],
            state["promoted_proofs"],
            state["errors"],
        )
        return state
    finally:
        db.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Resumable RapidOCR worker for all LibbyHD screenshots")
    parser.add_argument("--limit", type=int, default=0, help="Max screenshots to process (0 = all remaining)")
    parser.add_argument("--owner", type=str, default="matthew", help="Owner username for GalleryImage rows")
    args = parser.parse_args()
    run_ocr_pass(limit=args.limit, owner=args.owner)
