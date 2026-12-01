"""
transcribe_ios_call_recordings.py
Offline, resumable, BelowNormal-priority faster-whisper worker for all 72 embedded
iOS Call Recording `.m4a` files in E:\\Guest\\Notes.

For each call recording:
1. Saves JSON transcript to E:\\LibbyHD_Media_Vault\\audio_transcripts\\ioscall_<sha16>_<stem>.json
2. Appends timestamped `## Whisper Transcript` into its correlated Obsidian note under
   FAMILYOS_KNOWLEDGE_GRAPH/11_TRANSCRIPTS/IOS_CALL_NOTES/
3. Re-classifies the High-Rise floor/space from spoken text (strictly sealing Kellsie calls
   in F4 `f4_kellsie_office` and NEVER mirroring Kellsie calls to E:\\LibbyHD_USB_BUNDLE)
4. Updates E:\\LibbyHD_Media_Vault\\audio_transcribe_progress.json for the live top progress bar.
"""

import argparse
import hashlib
import json
import logging
import os
import re
import sqlite3
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

LIBBY_DIR = Path(__file__).resolve().parent.parent
APP_DB_PATH = LIBBY_DIR / "data" / "app.db"

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [IOS-CALL-WHISPER] %(levelname)s %(message)s",
)
logger = logging.getLogger("libby.ios_call_whisper")

NOTES_DIR = Path(r"E:\Guest\Notes")
MEDIA_VAULT_ROOT = Path(r"E:\LibbyHD_Media_Vault")
VAULT_DIR = Path(r"C:\Users\15192\familyos\libby\data\personal_docs\MyDrive_docs\FAMILYOS_KNOWLEDGE_GRAPH")
IOS_CALL_NOTES_DIR = VAULT_DIR / "11_TRANSCRIPTS" / "IOS_CALL_NOTES"
USB_CALL_NOTES_DIR = Path(r"E:\LibbyHD_USB_BUNDLE\00_OBSIDIAN_VAULT\11_TRANSCRIPTS\IOS_CALL_NOTES")


def _lower_priority() -> None:
    try:
        import psutil
        psutil.Process().nice(psutil.BELOW_NORMAL_PRIORITY_CLASS)
        return
    except Exception:
        pass
    try:
        import ctypes
        ctypes.windll.kernel32.SetPriorityClass(ctypes.windll.kernel32.GetCurrentProcess(), 0x00004000)
    except Exception:
        pass


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(524288), b""):
            h.update(chunk)
    return h.hexdigest()


def _write_progress(p: Path, state: Dict[str, Any]) -> None:
    try:
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps(state, indent=2, ensure_ascii=False), encoding="utf-8")
        tmp.replace(p)
    except Exception:
        pass


def _build_note_index() -> Dict[str, Path]:
    """Map audio_file filename -> existing IOS_CALL_NOTES/*.md path."""
    mapping: Dict[str, Path] = {}
    if not IOS_CALL_NOTES_DIR.exists():
        return mapping
    for md in IOS_CALL_NOTES_DIR.glob("*.md"):
        try:
            head = md.read_text(encoding="utf-8", errors="ignore")[:1200]
            m = re.search(r'^audio_file:\s*"([^"]+)"', head, re.M)
            if m and m.group(1).strip():
                mapping[m.group(1).strip().lower()] = md
        except Exception:
            pass
    return mapping


def _is_kellsie_note(md_path: Optional[Path], audio_path: Path, full_text: str) -> bool:
    low_a = f"{audio_path.parent.name} {audio_path.name}".lower()
    if "kellsie" in low_a:
        return True
    if md_path and md_path.exists():
        head = md_path.read_text(encoding="utf-8", errors="ignore")[:1000].lower()
        if "kellsie" in md_path.name.lower() or "kellsie private" in head or 'contact: "kellsie' in head:
            return True
    return False


def _infer_space(title: str, text: str, is_kellsie: bool) -> Tuple[str, str, str, str, str, str]:
    """Return (floor_id, floor_code, space_id, space_type, space_name, person_id)."""
    if is_kellsie:
        return ("F4", "F4", "f4_kellsie_office", "office", "Kellsie Private & Care Relief Suite", "USER-002")
    low = f"{title} {text[:4000]}".lower()
    if re.search(r"(?:^|[^a-z0-9])(?:finnley|finley|baby[\s_-]*b)(?:[^a-z0-9]|$)", low) or any(
        k in low for k in ("svt", "propranolol", "cardiology", "nicu")
    ):
        return ("F6", "F6", "f6_finnley_office", "office", "Finnley Suite (Baby B · Right)", "USER-004")
    if re.search(r"(?:^|[^a-z0-9])(?:callum|baby[\s_-]*a)(?:[^a-z0-9]|$)", low):
        return ("F6", "F6", "f6_callum_office", "office", "Callum Suite (Baby A · Left)", "USER-003")
    if any(k in low for k in ("odsp", "mccss", "caseworker", "social assistance", "traverse", "obia")):
        return ("F5", "F5", "f5_odsp_office", "office", "ODSP / MCCSS / Traverse / OBIA Office", "USER-001")
    if any(k in low for k in ("dtc", "ssah", "disability tax", "accommodation", "acsd")):
        return ("F5", "F5", "f5_benefits_boardroom", "boardroom", "DTC / SSAH & Accommodations Boardroom", "USER-001")
    if any(k in low for k in ("rogers", "ccts", "shaw", "telecom", "billing dispute")):
        return ("F3", "F3", "f3_rogers_office", "office", "Rogers / CCTS Dispute Office", "USER-001")
    if any(k in low for k in ("foi", "mfippa", "mto", "lawyer", "legal", "ombudsman")):
        return ("F3", "F3", "f3_dispute_conf", "conference", "FOI / MFIPPA / MTO & Legal Conference Room", "USER-001")
    if any(k in low for k in ("hospital", "cmh", "mcmaster", "preston medical", "doctor", "clinic", "pharmacy", "prescription", "ultrasound", "mri", "mychart")):
        return ("F4", "F4", "f4_matthew_office", "office", "Matthew Medical & OH@Home Office", "USER-001")
    return ("F3", "F3", "f3_audio_cabinet", "cabinet", "Audio & Voice Evidence File Cabinet", "HOUSEHOLD")


def run_ios_call_transcribe(model_size: str = "base.en", limit: int = 0) -> Dict[str, Any]:
    _lower_priority()
    from faster_whisper import WhisperModel

    tx_json_dir = MEDIA_VAULT_ROOT / "audio_transcripts"
    tx_json_dir.mkdir(parents=True, exist_ok=True)
    IOS_CALL_NOTES_DIR.mkdir(parents=True, exist_ok=True)
    USB_CALL_NOTES_DIR.mkdir(parents=True, exist_ok=True)
    progress_file = MEDIA_VAULT_ROOT / "audio_transcribe_progress.json"

    targets = sorted(NOTES_DIR.rglob("*.m4a"), key=lambda x: str(x).lower())
    if limit and limit > 0:
        targets = targets[:limit]

    note_by_audio = _build_note_index()

    state: Dict[str, Any] = {
        "running": True,
        "status": "loading_model_ios_calls",
        "pid": os.getpid(),
        "model": model_size,
        "job_label": "iOS Call Recordings",
        "total_target": len(targets),
        "processed": 0,
        "skipped_already_done": 0,
        "errors": 0,
        "last_file": "",
        "started_at": datetime.now().isoformat(timespec="seconds"),
        "updated_at": datetime.now().isoformat(timespec="seconds"),
        "finished_at": None,
    }
    _write_progress(progress_file, state)
    logger.info("Loading offline faster-whisper '%s' for %d iOS call recordings…", model_size, len(targets))

    try:
        model = WhisperModel(model_size, device="cpu", compute_type="int8", cpu_threads=4, local_files_only=True)
    except Exception:
        model = WhisperModel(model_size, device="cpu", compute_type="int8", cpu_threads=4)
    state["status"] = "transcribing_ios_calls"
    _write_progress(progress_file, state)

    conn = sqlite3.connect(str(APP_DB_PATH), timeout=30.0)
    try:
        try:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA busy_timeout=30000")
        except Exception:
            pass

        for idx, audio_path in enumerate(targets, start=1):
            try:
                sha = _sha256_file(audio_path)
                short_sha = sha[:16]
                safe_stem = "".join(c if c.isalnum() or c in "._-" else "_" for c in audio_path.stem)[:56]
                json_out = tx_json_dir / f"ioscall_{short_sha}_{safe_stem}.json"
                md_path = note_by_audio.get(audio_path.name.lower())

                already_embedded = False
                if md_path and md_path.exists():
                    if "## Whisper Transcript" in md_path.read_text(encoding="utf-8", errors="ignore"):
                        already_embedded = True

                if json_out.exists() and (already_embedded or not md_path):
                    state["skipped_already_done"] += 1
                    state["processed"] += 1
                    continue

                logger.info("[%d/%d] Transcribing iOS call %s (%.2f MB)…", idx, len(targets), audio_path.name, audio_path.stat().st_size / 1024 / 1024)
                t0 = time.monotonic()
                segments_gen, info = model.transcribe(str(audio_path), vad_filter=True, beam_size=3)
                lines: List[str] = []
                for seg in segments_gen:
                    txt = (seg.text or "").strip()
                    if txt:
                        m, s = divmod(int(seg.start), 60)
                        lines.append(f"[{m:02d}:{s:02d}] {txt}")
                full_text = "\n".join(lines)
                dur_sec = int(round(getattr(info, "duration", 0) or 0))
                dm, ds = divmod(dur_sec, 60)
                dur_fmt = f"{dm}:{ds:02d}"

                is_kellsie = _is_kellsie_note(md_path, audio_path, full_text)
                fl_id, fl_code, sp_id, sp_type, sp_name, person_id = _infer_space(
                    md_path.stem if md_path else audio_path.stem,
                    full_text,
                    is_kellsie,
                )

                payload = {
                    "audio_id": f"IOSCALL-{short_sha[:8].upper()}",
                    "source_app": "iOS Call Recording (Apple Notes)",
                    "source_path": str(audio_path),
                    "filename": audio_path.name,
                    "sha256": sha,
                    "duration_sec": dur_sec,
                    "duration_fmt": dur_fmt,
                    "highrise_floor": fl_id,
                    "highrise_space": sp_id,
                    "is_kellsie_private": is_kellsie,
                    "transcribed_at": datetime.now().isoformat(timespec="seconds"),
                    "elapsed_sec": round(time.monotonic() - t0, 1),
                    "text": full_text,
                }
                json_out.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")

                # Append transcript into correlated IOS_CALL_NOTES/*.md (or create new MD if loose)
                if md_path and md_path.exists():
                    existing_md = md_path.read_text(encoding="utf-8", errors="ignore")
                    if "## Whisper Transcript" not in existing_md:
                        # Update floor/space in frontmatter if previously in F1 Lobby
                        if 'floor: "F1' in existing_md and fl_id != "F1":
                            existing_md = re.sub(r'^floor:.*$', f'floor: "{fl_code}"', existing_md, count=1, flags=re.M)
                            existing_md = re.sub(r'^space:.*$', f'space: "{sp_name}"', existing_md, count=1, flags=re.M)
                        updated_md = (
                            existing_md.rstrip()
                            + f"\n\n## Whisper Transcript (`{dur_fmt}` · `{payload['audio_id']}`)\n\n"
                            + (full_text or "_(No speech detected)_")
                            + "\n"
                        )
                        md_path.write_text(updated_md, encoding="utf-8")
                        if not is_kellsie:
                            try:
                                (USB_CALL_NOTES_DIR / md_path.name).write_text(updated_md, encoding="utf-8")
                            except Exception:
                                pass
                else:
                    new_md_name = re.sub(r'[\\/:*?"<>|]', "_", f"2026_{audio_path.stem}.md")
                    new_md_path = IOS_CALL_NOTES_DIR / new_md_name
                    new_md = "\n".join([
                        "---",
                        f'title: "{audio_path.stem}"',
                        "type: ios_call_note",
                        f'audio_id: "{payload["audio_id"]}"',
                        f'duration: "{dur_fmt}"',
                        f'floor: "{fl_code}"',
                        f'space: "{sp_name}"',
                        f'audio_file: "{audio_path.name}"',
                        f'original_source: "{audio_path}"',
                        "tags: [ios-call, call-recording, whisper-local, transcript]",
                        "---",
                        "",
                        f"# {audio_path.stem}",
                        "",
                        f"**Audio Attachment:** `{audio_path.name}` · **Duration:** `{dur_fmt}` · **High-Rise:** `{fl_code} · {sp_name}`",
                        "",
                        f"## Whisper Transcript (`{dur_fmt}` · `{payload['audio_id']}`)",
                        "",
                        full_text or "_(No speech detected)_",
                        "",
                    ])
                    new_md_path.write_text(new_md, encoding="utf-8")
                    if not is_kellsie:
                        try:
                            (USB_CALL_NOTES_DIR / new_md_name).write_text(new_md, encoding="utf-8")
                        except Exception:
                            pass

                # Update matching libby_master_toc rows via sqlite3 (zero external deps)
                names_to_update = [audio_path.name]
                if md_path:
                    names_to_update.append(md_path.name)
                placeholders = ",".join("?" for _ in names_to_update)
                cur = conn.execute(
                    f"SELECT id, tags_json FROM libby_master_toc WHERE name IN ({placeholders})",
                    names_to_update,
                )
                for row_id, tags_json_str in cur.fetchall():
                    try:
                        tlist = json.loads(tags_json_str or "[]")
                    except Exception:
                        tlist = []
                    if "whisper-transcribed" not in tlist:
                        tlist.append("whisper-transcribed")
                    new_tags = json.dumps(tlist[:12])
                    if fl_id != "F1" or is_kellsie:
                        conn.execute(
                            "UPDATE libby_master_toc SET floor_id=?, floor_code=?, space_id=?, space_type=?, space_name=?, person_id=?, tags_json=? WHERE id=?",
                            (fl_id, fl_code, sp_id, sp_type, sp_name, person_id, new_tags, row_id),
                        )
                    else:
                        conn.execute(
                            "UPDATE libby_master_toc SET tags_json=? WHERE id=?",
                            (new_tags, row_id),
                        )
                conn.commit()

                state["processed"] += 1
                state["last_file"] = audio_path.name
                state["updated_at"] = datetime.now().isoformat(timespec="seconds")
                _write_progress(progress_file, state)
                logger.info("  ✓ Done %s (%s audio in %.1fs) -> %s (%s)", audio_path.name, dur_fmt, payload["elapsed_sec"], fl_id, sp_name)
                time.sleep(0.05)
            except Exception as exc:
                try:
                    conn.rollback()
                except Exception:
                    pass
                state["errors"] += 1
                state["last_file"] = f"ERR:{audio_path.name}"
                state["updated_at"] = datetime.now().isoformat(timespec="seconds")
                _write_progress(progress_file, state)
                logger.warning("Failed transcribing %s: %s", audio_path.name, exc)
    finally:
        conn.close()

    state["running"] = False
    state["status"] = "complete"
    state["finished_at"] = datetime.now().isoformat(timespec="seconds")
    state["updated_at"] = state["finished_at"]
    _write_progress(progress_file, state)
    logger.info("ALL DONE: %d / %d iOS call recordings processed (%d skipped, %d errors)", state["processed"], state["total_target"], state["skipped_already_done"], state["errors"])
    return state


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--model", default="base.en")
    parser.add_argument("--limit", type=int, default=0)
    args = parser.parse_args()
    run_ios_call_transcribe(model_size=args.model, limit=args.limit)
