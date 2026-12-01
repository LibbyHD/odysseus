"""
sync_highrise_toc_and_rag.py
1. Repairs any non-canonical space_id values in libby_master_toc.
2. Registers all 11_TRANSCRIPTS/OTTER_AUDIO/*.md transcripts into libby_master_toc.
3. Builds floor/space OCR Promoted Proof digest notes in 11_TRANSCRIPTS/OCR_PROMOTED_PROOFS/
   so both Obsidian and ChromaDB VectorRAG can semantically search the 2,300+ promoted screenshots.
4. Rebuilds 00_HOME/MASTER_TOC.md from live SQLite counts and mirrors non-private files to USB.
5. Optionally runs ChromaDB VectorRAG incremental sync (--sync-rag).
"""

import argparse
import json
import logging
import re
import sys
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Tuple

LIBBY_DIR = Path(__file__).resolve().parent.parent
if str(LIBBY_DIR) not in sys.path:
    sys.path.insert(0, str(LIBBY_DIR))

logging.basicConfig(level=logging.INFO, format="%(asctime)s [SYNC] %(levelname)s %(message)s")
logger = logging.getLogger("libby.sync_toc_rag")

VAULT_DIR = Path(r"C:\Users\15192\familyos\libby\data\personal_docs\MyDrive_docs\FAMILYOS_KNOWLEDGE_GRAPH")
USB_VAULT = Path(r"E:\LibbyHD_USB_BUNDLE\00_OBSIDIAN_VAULT")
PROMOTED_LOG = Path(r"E:\LibbyHD_Media_Vault\promoted_proofs.jsonl")


def _parse_frontmatter(text: str) -> Dict[str, str]:
    fm: Dict[str, str] = {}
    if not text.startswith("---"):
        return fm
    parts = text.split("---", 2)
    if len(parts) < 3:
        return fm
    for line in parts[1].splitlines():
        if ":" in line:
            k, v = line.split(":", 1)
            fm[k.strip().lower()] = v.strip().strip('"').strip("'")
    return fm


def run_sync(sync_rag: bool = False) -> Dict[str, object]:
    from sqlalchemy import func
    from core.database import GalleryImage, LibbyCatalogItem, SessionLocal
    from services.libby_highrise import (
        HIGHRISE_FLOORS,
        _write_master_toc_markdown,
        classify_artifact,
        invalidate_highrise_cache,
    )

    space_meta: Dict[str, Tuple[str, str, str, str, str]] = {}
    for fl in HIGHRISE_FLOORS:
        for sp in fl["spaces"]:
            space_meta[sp["id"]] = (fl["id"], fl["code"], sp["type"], sp["name"], sp.get("room_id", "household_ops"))

    db = SessionLocal()
    try:
        # 1. Repair legacy space_ids in SQLite
        repaired = 0
        for bad_id, good_id in (
            ("sp_f4_kellsie_private", "f4_kellsie_office"),
            ("sp_f3_audio_evidence", "f3_audio_cabinet"),
        ):
            fl_id, fl_code, sp_type, sp_name, room_id = space_meta[good_id]
            rows = db.query(LibbyCatalogItem).filter(LibbyCatalogItem.space_id == bad_id).all()
            for r in rows:
                r.floor_id = fl_id
                r.floor_code = fl_code
                r.space_id = good_id
                r.space_type = sp_type
                r.space_name = sp_name
                r.room_id = room_id
                repaired += 1
        if repaired:
            logger.info("Repaired %d rows with legacy space_id values.", repaired)

        # 2. Register all 11_TRANSCRIPTS/OTTER_AUDIO/*.md notes in libby_master_toc
        otter_dir = VAULT_DIR / "11_TRANSCRIPTS" / "OTTER_AUDIO"
        otter_added = 0
        otter_updated = 0
        if otter_dir.exists():
            for md in sorted(otter_dir.glob("*.md")):
                rel_key = f"11_TRANSCRIPTS/OTTER_AUDIO/{md.name}"
                text = md.read_text(encoding="utf-8", errors="ignore")
                fm = _parse_frontmatter(text)
                sp_id = fm.get("highrise_space", "")
                if sp_id not in space_meta:
                    cls = classify_artifact(text[:2500], filename=md.name, folder="OTTER_AUDIO", rel_path=rel_key)
                    sp_id = cls["space_id"]
                if "kellsie" in md.name.lower() or sp_id == "f4_kellsie_office":
                    sp_id = "f4_kellsie_office"
                fl_id, fl_code, sp_type, sp_name, room_id = space_meta.get(sp_id, space_meta["f3_audio_cabinet"])
                person_id = "USER-002" if sp_id == "f4_kellsie_office" else (
                    "USER-004" if sp_id == "f6_finnley_office" else (
                        "USER-003" if sp_id == "f6_callum_office" else "HOUSEHOLD"
                    )
                )
                tags_raw = fm.get("tags", "")
                tags = [t.strip() for t in tags_raw.strip("[]").split(",") if t.strip()]
                for must in ("otter-audio", "transcript", "audio"):
                    if must not in tags:
                        tags.append(must)
                st = md.stat()
                mod_str = datetime.fromtimestamp(st.st_mtime).isoformat(timespec="seconds")
                existing = db.query(LibbyCatalogItem).filter(LibbyCatalogItem.rel_path == rel_key).first()
                if not existing:
                    db.add(LibbyCatalogItem(
                        source="obsidian_note",
                        rel_path=rel_key,
                        name=md.name,
                        parent_dir="11_TRANSCRIPTS/OTTER_AUDIO",
                        top_bucket="11_TRANSCRIPTS",
                        ext=".md",
                        size_bytes=st.st_size,
                        modified_at=mod_str,
                        floor_id=fl_id,
                        floor_code=fl_code,
                        space_id=sp_id,
                        space_type=sp_type,
                        space_name=sp_name,
                        room_id=room_id,
                        person_id=person_id,
                        tags_json=json.dumps(tags[:12]),
                        privacy_flags_json=json.dumps(["kellsie_private"] if sp_id == "f4_kellsie_office" else []),
                        is_basement=False,
                    ))
                    otter_added += 1
                else:
                    existing.floor_id = fl_id
                    existing.floor_code = fl_code
                    existing.space_id = sp_id
                    existing.space_type = sp_type
                    existing.space_name = sp_name
                    existing.size_bytes = st.st_size
                    existing.modified_at = mod_str
                    otter_updated += 1
        logger.info("OTTER_AUDIO catalog sync: %d added, %d updated.", otter_added, otter_updated)

        # 3. Generate floor/space OCR Promoted Proof digest notes for Obsidian & ChromaDB RAG
        ocr_digest_dir = VAULT_DIR / "11_TRANSCRIPTS" / "OCR_PROMOTED_PROOFS"
        usb_ocr_dir = USB_VAULT / "11_TRANSCRIPTS" / "OCR_PROMOTED_PROOFS"
        ocr_digest_dir.mkdir(parents=True, exist_ok=True)
        usb_ocr_dir.mkdir(parents=True, exist_ok=True)

        # Gather promoted screenshot items & match OCR text from GalleryImage
        promoted_rows = (
            db.query(LibbyCatalogItem)
            .filter(LibbyCatalogItem.tags_json.like("%proof-screenshot%"))
            .order_by(LibbyCatalogItem.modified_at.desc())
            .all()
        )
        # Map filename -> GalleryImage OCR text (and also load promoted_proofs.jsonl snippets)
        jsonl_by_name: Dict[str, dict] = {}
        if PROMOTED_LOG.exists():
            with PROMOTED_LOG.open("r", encoding="utf-8", errors="ignore") as f:
                for line in f:
                    try:
                        obj = json.loads(line)
                        jsonl_by_name[obj.get("name", "")] = obj
                    except Exception:
                        pass

        # Load full OCR text from GalleryImage keyed by filename fragment in prompt
        gallery_ocr_by_name: Dict[str, str] = {}
        for g_prompt, g_ocr in db.query(GalleryImage.prompt, GalleryImage.ocr_text).filter(
            GalleryImage.id.like("gphoto-%"),
            GalleryImage.ocr_text != None,
            GalleryImage.ocr_text != "",
        ).all():
            if g_prompt and ": " in g_prompt:
                fn = g_prompt.rsplit(": ", 1)[-1].strip()
                if fn and fn not in gallery_ocr_by_name:
                    gallery_ocr_by_name[fn] = (g_ocr or "").strip()

        by_space: Dict[str, List[LibbyCatalogItem]] = defaultdict(list)
        for r in promoted_rows:
            by_space[r.space_id].append(r)

        digest_files_written = 0
        for sp_id, items in sorted(by_space.items()):
            fl_id, fl_code, sp_type, sp_name, room_id = space_meta.get(sp_id, ("F1", "F1", "office", sp_id, "household_ops"))
            is_kellsie = sp_id == "f4_kellsie_office"
            slug = re.sub(r"[^a-zA-Z0-9_-]+", "_", f"{fl_id}_{sp_id}").strip("_")
            md_name = f"OCR_PROOFS_{slug}.md"
            lines = [
                "---",
                f"title: \"OCR Promoted Proofs — {sp_name}\"",
                "type: ocr_proof_digest",
                f"highrise_floor: {fl_id}",
                f"highrise_space: {sp_id}",
                f"item_count: {len(items)}",
                f"updated_at: {datetime.now().isoformat(timespec='seconds')}",
                f"privacy: {'kellsie_private' if is_kellsie else 'standard'}",
                "tags: [ocr-proofs, screenshot-evidence, highrise-digest]",
                "---",
                f"# OCR Promoted Proofs — {fl_code} · {sp_name}",
                "",
                f"> Auto-generated digest of **{len(items)}** RapidOCR-indexed screenshots auto-promoted into **{sp_name}**.",
                "",
            ]
            for it in items:
                full_ocr = gallery_ocr_by_name.get(it.name) or jsonl_by_name.get(it.name, {}).get("ocr_snippet", "")
                clean_ocr = re.sub(r"\s+", " ", full_ocr).strip()[:700]
                lines.append(f"### {it.name} (`{it.modified_at or 'undated'}`)")
                if clean_ocr:
                    lines.append(clean_ocr)
                lines.append("")

            md_text = "\n".join(lines)
            out_path = ocr_digest_dir / md_name
            out_path.write_text(md_text, encoding="utf-8")
            digest_files_written += 1

            # Mirror non-Kellsie digests to USB bundle
            usb_target = usb_ocr_dir / md_name
            if not is_kellsie:
                usb_target.write_text(md_text, encoding="utf-8")
            elif usb_target.exists():
                usb_target.unlink()

            # Register digest note in libby_master_toc
            rel_key = f"11_TRANSCRIPTS/OCR_PROMOTED_PROOFS/{md_name}"
            st = out_path.stat()
            existing = db.query(LibbyCatalogItem).filter(LibbyCatalogItem.rel_path == rel_key).first()
            if not existing:
                db.add(LibbyCatalogItem(
                    source="obsidian_note",
                    rel_path=rel_key,
                    name=md_name,
                    parent_dir="11_TRANSCRIPTS/OCR_PROMOTED_PROOFS",
                    top_bucket="11_TRANSCRIPTS",
                    ext=".md",
                    size_bytes=st.st_size,
                    modified_at=datetime.now().isoformat(timespec="seconds"),
                    floor_id=fl_id,
                    floor_code=fl_code,
                    space_id=sp_id,
                    space_type=sp_type,
                    space_name=sp_name,
                    room_id=room_id,
                    person_id="USER-002" if is_kellsie else "HOUSEHOLD",
                    tags_json=json.dumps(["ocr-proofs", "digest", "evidence"]),
                    privacy_flags_json=json.dumps(["kellsie_private"] if is_kellsie else []),
                    is_basement=False,
                ))
            else:
                existing.size_bytes = st.st_size
                existing.modified_at = datetime.now().isoformat(timespec="seconds")

        db.commit()
        logger.info("Wrote %d space-level OCR proof digest notes covering %d promoted proofs.", digest_files_written, len(promoted_rows))

        # 4. Rebuild 00_HOME/MASTER_TOC.md from live SQLite counts
        floor_counts = Counter(dict(db.query(LibbyCatalogItem.floor_id, func.count(LibbyCatalogItem.id)).group_by(LibbyCatalogItem.floor_id).all()))
        space_counts = Counter(dict(db.query(LibbyCatalogItem.space_id, func.count(LibbyCatalogItem.id)).group_by(LibbyCatalogItem.space_id).all()))
        bucket_counts = Counter(dict(db.query(LibbyCatalogItem.top_bucket, func.count(LibbyCatalogItem.id)).group_by(LibbyCatalogItem.top_bucket).all()))
        ext_counts = Counter(dict(db.query(LibbyCatalogItem.ext, func.count(LibbyCatalogItem.id)).group_by(LibbyCatalogItem.ext).all()))
        src_counts = dict(db.query(LibbyCatalogItem.source, func.count(LibbyCatalogItem.id)).group_by(LibbyCatalogItem.source).all())
        basement_count = db.query(LibbyCatalogItem).filter(LibbyCatalogItem.is_basement == True).count()
        total_items = sum(src_counts.values())

        summary = {
            "total_items": total_items,
            "drive_files": src_counts.get("drive_file", 0),
            "drive_folders": src_counts.get("drive_folder", 0),
            "obsidian_notes": src_counts.get("obsidian_note", 0),
            "photos": src_counts.get("photo", 0),
            "audio": src_counts.get("audio", 0),
            "videos": src_counts.get("video", 0),
            "upper_floors_count": total_items - basement_count,
            "basement_count": basement_count,
        }
        toc_path = _write_master_toc_markdown(floor_counts, space_counts, bucket_counts, ext_counts, summary)
        if toc_path:
            usb_toc = USB_VAULT / "00_HOME" / "MASTER_TOC.md"
            usb_toc.parent.mkdir(parents=True, exist_ok=True)
            usb_toc.write_text((VAULT_DIR / "00_HOME" / "MASTER_TOC.md").read_text(encoding="utf-8"), encoding="utf-8")
            logger.info("Rebuilt MASTER_TOC.md (%d total items) & mirrored to USB.", total_items)

        invalidate_highrise_cache()

        result = {
            "repaired_space_ids": repaired,
            "otter_added": otter_added,
            "otter_updated": otter_updated,
            "ocr_digest_files": digest_files_written,
            "promoted_proofs_digested": len(promoted_rows),
            "master_toc_total_items": total_items,
        }

        # 5. Optional ChromaDB VectorRAG incremental sync
        if sync_rag:
            try:
                import psutil
                psutil.Process().nice(psutil.BELOW_NORMAL_PRIORITY_CLASS)
            except Exception:
                pass
            from src.rag_singleton import get_rag_manager
            vrag = get_rag_manager()
            if vrag and vrag.healthy:
                rag_summary = {}
                for sub in ("00_HOME", "02_CASES", "03_ORGANIZATIONS", "04_DOMAINS", "07_TIMELINE", "11_TRANSCRIPTS"):
                    sub_dir = VAULT_DIR / sub
                    if sub_dir.exists():
                        logger.info("Syncing %s into ChromaDB VectorRAG...", sub_dir)
                        rag_summary[sub] = vrag.index_personal_documents(str(sub_dir))
                result["rag_sync"] = rag_summary
                logger.info("ChromaDB RAG sync complete: %s", rag_summary)
            else:
                result["rag_status"] = "chromadb_unavailable"
                logger.warning("ChromaDB unavailable during sync.")

        print(json.dumps(result, indent=2, default=str))
        return result
    finally:
        db.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--sync-rag", action="store_true", help="Also incrementally index 11_TRANSCRIPTS and 00_HOME into ChromaDB")
    args = parser.parse_args()
    run_sync(sync_rag=args.sync_rag)
