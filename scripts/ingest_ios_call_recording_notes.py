"""
ingest_ios_call_recording_notes.py
Surgically ingests all iOS Apple Notes and embedded Call Recordings from E:\\Guest\\Notes
and E:\\Guest\\Voice Memos into LibbyHD High-Rise catalog and Obsidian Vault.

Correlates call timestamps with E:\\Guest\\Call History to attach contact names, phone numbers,
and durations to each recorded call.
"""

import csv
import hashlib
import json
import logging
import os
import re
import shutil
import sys
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

LIBBY_DIR = Path(__file__).resolve().parent.parent
if str(LIBBY_DIR) not in sys.path:
    sys.path.insert(0, str(LIBBY_DIR))

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger("iOSCallNotesIngest")

GUEST_DIR = Path(r"E:\Guest")
NOTES_DIR = GUEST_DIR / "Notes"
VOICE_MEMOS_DIR = GUEST_DIR / "Voice Memos"
CALL_HISTORY_CSV = GUEST_DIR / "Call History" / "Call History - 2026-05-19 15 19 02.csv"

VAULT_DIR = Path(r"C:\Users\15192\familyos\libby\data\personal_docs\MyDrive_docs\FAMILYOS_KNOWLEDGE_GRAPH")
OUT_VAULT_NOTES = VAULT_DIR / "11_TRANSCRIPTS" / "IOS_CALL_NOTES"
USB_VAULT_NOTES = Path(r"E:\LibbyHD_USB_BUNDLE\00_OBSIDIAN_VAULT\11_TRANSCRIPTS\IOS_CALL_NOTES")


def _sha256(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def load_call_history() -> List[Dict[str, Any]]:
    records = []
    if not CALL_HISTORY_CSV.exists():
        logger.warning("Call history CSV not found at %s", CALL_HISTORY_CSV)
        return records

    try:
        with CALL_HISTORY_CSV.open("r", encoding="utf-8-sig", errors="ignore") as f:
            reader = csv.DictReader(f)
            for r in reader:
                dt_str = r.get("Date", "").strip()
                dt = None
                try:
                    dt = datetime.fromisoformat(dt_str)
                except Exception:
                    pass
                records.append({
                    "dt": dt,
                    "date_str": dt_str,
                    "type": r.get("Call type", "").strip(),
                    "duration": r.get("Duration", "").strip(),
                    "number": r.get("Number", "").strip(),
                    "contact": r.get("Contact", "").strip(),
                    "location": r.get("Location", "").strip(),
                    "service": r.get("Service", "").strip(),
                })
        logger.info("Loaded %d call history records from CSV.", len(records))
    except Exception as e:
        logger.error("Failed to read call history: %s", e)
    return records


def find_matching_call(note_dt: Optional[datetime], history: List[Dict[str, Any]], window_minutes: int = 15) -> Optional[Dict[str, Any]]:
    if not note_dt:
        return None
    best = None
    min_delta = timedelta(minutes=window_minutes)
    for c in history:
        if c["dt"]:
            delta = abs(c["dt"] - note_dt)
            if delta <= min_delta:
                min_delta = delta
                best = c
    return best


def parse_note_datetime(filename: str, content: str) -> Optional[datetime]:
    # Try filename: "Note - 2026-01-05 09 17 19 - Call Recording"
    m = re.search(r"(\d{4})-(\d{2})-(\d{2})\s+(\d{2})\s+(\d{2})\s+(\d{2})", filename)
    if m:
        try:
            return datetime(int(m.group(1)), int(m.group(2)), int(m.group(3)),
                            int(m.group(4)), int(m.group(5)), int(m.group(6)))
        except Exception:
            pass

    # Try first line of content: "1/5/2026 9:17:19 AM" or "4/8/2023 7:33:12 AM"
    first_line = content.strip().split("\n")[0] if content.strip() else ""
    m2 = re.search(r"(\d{1,2})/(\d{1,2})/(\d{4})\s+(\d{1,2}):(\d{2}):(\d{2})\s*(AM|PM)?", first_line, re.I)
    if m2:
        try:
            mo, d, y, hr, mn, sc, ampm = m2.groups()
            h = int(hr)
            if ampm:
                if ampm.upper() == "PM" and h < 12:
                    h += 12
                elif ampm.upper() == "AM" and h == 12:
                    h = 0
            return datetime(int(y), int(mo), int(d), h, int(mn), int(sc))
        except Exception:
            pass
    return None


def run_ingest():
    from core.database import SessionLocal, LibbyCatalogItem
    from services.libby_highrise import classify_artifact

    db = SessionLocal()
    OUT_VAULT_NOTES.mkdir(parents=True, exist_ok=True)
    USB_VAULT_NOTES.mkdir(parents=True, exist_ok=True)

    history = load_call_history()

    if not NOTES_DIR.exists():
        logger.error("Notes dir %s does not exist!", NOTES_DIR)
        return

    txt_files = list(NOTES_DIR.rglob("*.txt"))
    logger.info("Found %d text files in %s", len(txt_files), NOTES_DIR)

    ingested_notes = 0
    ingested_audio = 0

    for tf in txt_files:
        try:
            content = tf.read_text(encoding="utf-8", errors="ignore")
            raw_bytes = tf.read_bytes()
            sha = _sha256(raw_bytes)
            note_dt = parse_note_datetime(tf.name, content)
            matched_call = find_matching_call(note_dt, history)

            # Check for sibling audio file (.m4a)
            sibling_audio = None
            parent_dir = tf.parent
            if parent_dir != NOTES_DIR:
                for af in parent_dir.glob("*.m4a"):
                    sibling_audio = af
                    break
            if not sibling_audio:
                s_dir = NOTES_DIR / tf.stem
                if s_dir.is_dir():
                    for af in s_dir.glob("*.m4a"):
                        sibling_audio = af
                        break
            if not sibling_audio:
                direct_m4a = NOTES_DIR / f"{tf.stem}.m4a"
                if direct_m4a.exists():
                    sibling_audio = direct_m4a

            is_call = "call recording" in tf.name.lower() or "call with" in tf.name.lower() or "call recording" in content.lower() or bool(sibling_audio)

            # Clean Title
            title = tf.stem
            if title.startswith("Note - "):
                title = title[len("Note - "):]
                # Strip timestamp if present
                title = re.sub(r"^\d{4}-\d{2}-\d{2}\s+\d{2}\s+\d{2}\s+\d{2}\s*-\s*", "", title)
            if not title.strip():
                title = "Call Recording" if is_call else "Apple Note"

            contact_name = matched_call.get("contact") if matched_call else ""
            if not contact_name and "call with kellsie" in tf.name.lower():
                contact_name = "Kellsie Hnatejko"

            # Build Canonical Obsidian Note
            date_iso = note_dt.isoformat(timespec="seconds") if note_dt else ""
            date_str = note_dt.strftime("%Y-%m-%d %H:%M") if note_dt else "Unknown"

            cls = classify_artifact(
                f"{title}\n{contact_name}\n{content[:2000]}",
                filename=tf.name,
                folder="iOS Call Notes",
                rel_path=str(tf.relative_to(NOTES_DIR)),
            )

            # Enforce SOUL.md boundaries:
            # If Kellsie, route strictly to F4 Kellsie Private
            is_kellsie_private = (
                "kellsie" in title.lower()
                or "kellsie" in contact_name.lower()
                or cls.get("space_id") == "f4_kellsie_office"
                or cls.get("person_id") == "USER-002"
            )
            if is_kellsie_private:
                cls["floor_id"] = "F4"
                cls["floor_code"] = "F4"
                cls["space_id"] = "f4_kellsie_office"
                cls["space_type"] = "office"
                cls["space_name"] = "Kellsie Private & Care Relief Suite"
                cls["room_id"] = "kellsie_private_wall"
                cls["person_id"] = "USER-002"

            tags = ["ios-note", "apple-notes"]
            if is_call:
                tags.extend(["call-recording", "ios-call"])
            if sibling_audio:
                tags.append("has-audio")
            for t in cls["tags"]:
                if t not in tags:
                    tags.append(t)

            md_lines = [
                "---",
                f"title: \"{title}\"",
                f"type: {'ios_call_note' if is_call else 'ios_apple_note'}",
                f"date: \"{date_iso}\"",
                f"contact: \"{contact_name}\"",
                f"phone: \"{matched_call.get('number', '') if matched_call else ''}\"",
                f"call_type: \"{matched_call.get('type', '') if matched_call else ''}\"",
                f"duration: \"{matched_call.get('duration', '') if matched_call else ''}\"",
                f"floor: \"{cls['floor_code']}\"",
                f"space: \"{cls['space_name']}\"",
                f"tags: {json.dumps(tags[:10])}",
                f"audio_file: \"{sibling_audio.name if sibling_audio else ''}\"",
                f"original_source: \"{str(tf)}\"",
                "---",
                "",
                f"# {title}",
                "",
                f"**Date:** {date_str}  ",
                f"**Contact:** {contact_name or 'Not specified'}  " if is_call else "",
                f"**Duration:** {matched_call.get('duration', 'N/A')}  " if matched_call else "",
                f"**High-Rise Space:** [[{cls['space_name']}]] ({cls['floor_code']})  ",
                f"**Audio Attachment:** `{sibling_audio.name}`  " if sibling_audio else "",
                "",
                "## Note Content",
                "",
                content.strip(),
                "",
            ]
            md_text = "\n".join(l for l in md_lines if l is not None)

            safe_fname = re.sub(r'[\/:*?"<>|]', '_', f"{note_dt.strftime('%Y-%m-%d') if note_dt else '2026'}_{title}.md")
            out_md = OUT_VAULT_NOTES / safe_fname
            out_md.write_text(md_text, encoding="utf-8")

            # Mirror to USB bundle (STRICTLY excluding Kellsie Private Suite per SOUL.md)
            if not is_kellsie_private:
                try:
                    (USB_VAULT_NOTES / safe_fname).write_text(md_text, encoding="utf-8")
                except Exception:
                    pass

            # Ingest into LibbyCatalogItem
            rel_key = f"ios:note::{tf.relative_to(NOTES_DIR)}"
            mod_str = (note_dt or datetime.now()).isoformat(timespec="seconds")
            existing = db.query(LibbyCatalogItem).filter(LibbyCatalogItem.rel_path == rel_key).first()
            if not existing:
                existing = LibbyCatalogItem(
                    rel_path=rel_key,
                    name=safe_fname,
                    source="obsidian_note",
                    parent_dir="11_TRANSCRIPTS/IOS_CALL_NOTES",
                    top_bucket="11_TRANSCRIPTS",
                    ext=".md",
                    size_bytes=len(raw_bytes),
                    floor_id=cls["floor_id"],
                    floor_code=cls["floor_code"],
                    space_id=cls["space_id"],
                    space_type=cls["space_type"],
                    space_name=cls["space_name"],
                    room_id=cls["room_id"],
                    person_id=cls["person_id"],
                    tags_json=json.dumps(tags[:12]),
                    is_basement=False,
                    modified_at=mod_str,
                )
                db.add(existing)
            else:
                existing.floor_id = cls["floor_id"]
                existing.space_id = cls["space_id"]
                existing.tags_json = json.dumps(tags[:12])
            ingested_notes += 1

            # Ingest sibling audio if present
            if sibling_audio:
                audio_raw = sibling_audio.read_bytes()
                a_key = f"ios:audio::{sibling_audio.name}"
                existing_a = db.query(LibbyCatalogItem).filter(LibbyCatalogItem.rel_path == a_key).first()
                if not existing_a:
                    db.add(LibbyCatalogItem(
                        rel_path=a_key,
                        name=sibling_audio.name,
                        source="audio",
                        parent_dir="E:/Guest/Notes",
                        top_bucket="AUDIO_EVIDENCE",
                        ext=".m4a",
                        size_bytes=len(audio_raw),
                        floor_id=cls["floor_id"],
                        floor_code=cls["floor_code"],
                        space_id=cls["space_id"],
                        space_type=cls["space_type"],
                        space_name=cls["space_name"],
                        room_id=cls["room_id"],
                        person_id=cls["person_id"],
                        tags_json=json.dumps(["audio", "ios-call-recording", "m4a", cls["floor_id"].lower()]),
                        is_basement=False,
                        modified_at=mod_str,
                    ))
                    ingested_audio += 1

        except Exception as exc:
            logger.warning("Error processing %s: %s", tf.name, exc)

    # Ingest Voice Memos from E:\Guest\Voice Memos
    if VOICE_MEMOS_DIR.exists():
        vm_files = list(VOICE_MEMOS_DIR.glob("*.m4a"))
        logger.info("Found %d Voice Memos in %s", len(vm_files), VOICE_MEMOS_DIR)
        for vm in vm_files:
            try:
                vm_key = f"ios:voicememo::{vm.name}"
                existing_vm = db.query(LibbyCatalogItem).filter(LibbyCatalogItem.rel_path == vm_key).first()
                if not existing_vm:
                    vm_bytes = vm.read_bytes()
                    db.add(LibbyCatalogItem(
                        rel_path=vm_key,
                        name=vm.name,
                        source="audio",
                        parent_dir="E:/Guest/Voice Memos",
                        top_bucket="VOICE_MEMOS",
                        ext=".m4a",
                        size_bytes=len(vm_bytes),
                        floor_id="F3",
                        floor_code="F3",
                        space_id="f3_audio_cabinet",
                        space_type="cabinet",
                        space_name="Audio & Voice Evidence File Cabinet",
                        room_id="records_disputes",
                        person_id="HOUSEHOLD",
                        tags_json=json.dumps(["audio", "voice-memo", "ios", "m4a"]),
                        is_basement=False,
                        modified_at=datetime.fromtimestamp(vm.stat().st_mtime).isoformat(timespec="seconds"),
                    ))
                    ingested_audio += 1
            except Exception as exc:
                logger.warning("Error ingesting voice memo %s: %s", vm.name, exc)

    db.commit()
    db.close()
    logger.info("FINISHED: Ingested %d notes and %d audio recordings.", ingested_notes, ingested_audio)


if __name__ == "__main__":
    run_ingest()
