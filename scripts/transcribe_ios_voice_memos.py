"""
transcribe_ios_voice_memos.py
Offline, resumable, BelowNormal-priority faster-whisper worker for all untranscribed
iPhone Voice Memos in E:\\Guest\\Voice Memos (334 .m4a files).

Automatically skips any memo already transcribed in:
- E:\\00_SYSTEM\\openclaw\\workspace\\audio_pipeline\\02_transcripts\\
- E:\\LibbyHD_Media_Vault\\audio_transcripts\\vm_*.json
- FAMILYOS_KNOWLEDGE_GRAPH/11_TRANSCRIPTS/IOS_VOICE_MEMOS/*.md

Enforces SOUL.md privacy boundaries (Kellsie Private sealed in F4, never mirrored to USB)
and updates E:\\LibbyHD_Media_Vault\\audio_transcribe_progress.json for the live progress bar.
"""

import argparse
import hashlib
import json
import logging
import os
import re
import sqlite3
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Set, Tuple

LIBBY_DIR = Path(__file__).resolve().parent.parent
APP_DB_PATH = LIBBY_DIR / "data" / "app.db"

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [IOS-VM-WHISPER] %(levelname)s %(message)s",
)
logger = logging.getLogger("libby.ios_vm_whisper")

VOICE_MEMOS_DIR = Path(r"E:\Guest\Voice Memos")
AUDIO_PIPELINE_TX = Path(r"E:\00_SYSTEM\openclaw\workspace\audio_pipeline\02_transcripts")
MEDIA_VAULT_ROOT = Path(r"E:\LibbyHD_Media_Vault")
VAULT_DIR = Path(r"C:\Users\15192\familyos\libby\data\personal_docs\MyDrive_docs\FAMILYOS_KNOWLEDGE_GRAPH")
OUT_MD_DIR = VAULT_DIR / "11_TRANSCRIPTS" / "IOS_VOICE_MEMOS"
USB_MD_DIR = Path(r"E:\LibbyHD_USB_BUNDLE\00_OBSIDIAN_VAULT\11_TRANSCRIPTS\IOS_VOICE_MEMOS")


def _lower_priority() -> None:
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


def _existing_pipeline_tokens() -> Set[str]:
    """Build set of YYYY-MM-DD_HHMM tokens already transcribed in audio_pipeline."""
    tokens: Set[str] = set()
    if AUDIO_PIPELINE_TX.exists():
        for f in AUDIO_PIPELINE_TX.glob("*.txt"):
            m = re.search(r"(\d{4}-\d{2}-\d{2}_\d{4})", f.name)
            if m:
                tokens.add(m.group(1))
    return tokens


def _memo_token(name: str) -> str:
    m = re.search(r"(\d{4}-\d{2}-\d{2})\s+(\d{2})\s+(\d{2})", name)
    return f"{m.group(1)}_{m.group(2)}{m.group(3)}" if m else ""


def _infer_space(title: str, text: str) -> Tuple[str, str, str, str, str, str, bool]:
    low = f"{title} {text[:4000]}".lower()
    is_kellsie = bool(re.search(r"(?:^|[^a-z0-9])kellsie(?:[^a-z0-9]|$)", title.lower()))
    if is_kellsie:
        return ("F4", "F4", "f4_kellsie_office", "office", "Kellsie Private & Care Relief Suite", "USER-002", True)
    if re.search(r"(?:^|[^a-z0-9])(?:finnley|finley|baby[\s_-]*b)(?:[^a-z0-9]|$)", low) or any(
        k in low for k in ("svt", "propranolol", "cardiology", "nicu")
    ):
        return ("F6", "F6", "f6_finnley_office", "office", "Finnley Suite (Baby B · Right)", "USER-004", False)
    if re.search(r"(?:^|[^a-z0-9])(?:callum|baby[\s_-]*a)(?:[^a-z0-9]|$)", low):
        return ("F6", "F6", "f6_callum_office", "office", "Callum Suite (Baby A · Left)", "USER-003", False)
    if any(k in low for k in ("odsp", "mccss", "caseworker", "social assistance", "traverse", "obia")):
        return ("F5", "F5", "f5_odsp_office", "office", "ODSP / MCCSS / Traverse / OBIA Office", "USER-001", False)
    if any(k in low for k in ("rogers", "ccts", "shaw", "billing dispute")):
        return ("F3", "F3", "f3_rogers_office", "office", "Rogers / CCTS Dispute Office", "USER-001", False)
    if any(k in low for k in ("mcmaster", "mount sinai", "hospital", "cmh", "preston medical", "doctor", "clinic", "pharmacy")):
        return ("F4", "F4", "f4_matthew_office", "office", "Matthew Medical & OH@Home Office", "USER-001", False)
    return ("F3", "F3", "f3_audio_cabinet", "cabinet", "Audio & Voice Evidence File Cabinet", "HOUSEHOLD", False)


def run_vm_transcribe(model_size: str = "base.en", limit: int = 0) -> Dict[str, Any]:
    _lower_priority()
    from faster_whisper import WhisperModel

    tx_json_dir = MEDIA_VAULT_ROOT / "audio_transcripts"
    tx_json_dir.mkdir(parents=True, exist_ok=True)
    OUT_MD_DIR.mkdir(parents=True, exist_ok=True)
    USB_MD_DIR.mkdir(parents=True, exist_ok=True)
    progress_file = MEDIA_VAULT_ROOT / "audio_transcribe_progress.json"

    existing_tokens = _existing_pipeline_tokens()
    all_vms = sorted([f for f in VOICE_MEMOS_DIR.glob("*.m4a") if f.is_file()], key=lambda x: x.name, reverse=True)
    targets = [f for f in all_vms if _memo_token(f.name) not in existing_tokens]
    if limit and limit > 0:
        targets = targets[:limit]

    state: Dict[str, Any] = {
        "running": True,
        "status": "loading_model_voice_memos",
        "pid": os.getpid(),
        "model": model_size,
        "job_label": "iOS Voice Memos",
        "total_target": len(targets),
        "processed": 0,
        "skipped_already_done": len(all_vms) - len(targets),
        "errors": 0,
        "last_file": "",
        "started_at": datetime.now().isoformat(timespec="seconds"),
        "updated_at": datetime.now().isoformat(timespec="seconds"),
        "finished_at": None,
    }
    _write_progress(progress_file, state)
    logger.info("Loading offline faster-whisper '%s' for %d untranscribed Voice Memos (%d already in audio_pipeline)…", model_size, len(targets), len(all_vms) - len(targets))

    try:
        model = WhisperModel(model_size, device="cpu", compute_type="int8", cpu_threads=4, local_files_only=True)
    except Exception:
        model = WhisperModel(model_size, device="cpu", compute_type="int8", cpu_threads=4)
    state["status"] = "transcribing_voice_memos"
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
                json_out = tx_json_dir / f"vm_{short_sha}_{safe_stem}.json"
                md_safe = re.sub(r'[\\/:*?"<>|]+', "_", audio_path.stem).strip(" ._")[:110]
                md_out = OUT_MD_DIR / f"{md_safe}.md"

                if json_out.exists() and md_out.exists():
                    state["skipped_already_done"] += 1
                    state["processed"] += 1
                    continue

                logger.info("[%d/%d] Transcribing Voice Memo %s (%.2f MB)…", idx, len(targets), audio_path.name, audio_path.stat().st_size / 1024 / 1024)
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

                fl_id, fl_code, sp_id, sp_type, sp_name, person_id, is_kellsie = _infer_space(audio_path.stem, full_text)
                payload = {
                    "audio_id": f"IOSVM-{short_sha[:8].upper()}",
                    "source_app": "iPhone Voice Memos",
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

                md_text = "\n".join([
                    "---",
                    f'title: "{audio_path.stem}"',
                    "type: ios_voice_memo",
                    f'audio_id: "{payload["audio_id"]}"',
                    f'duration: "{dur_fmt}"',
                    f"highrise_floor: {fl_id}",
                    f"highrise_space: {sp_id}",
                    f"privacy: {'kellsie_private' if is_kellsie else 'standard'}",
                    f'original_source: "{audio_path}"',
                    "tags: [voice-memo, ios, whisper-local, transcript]",
                    "---",
                    f"# {audio_path.stem}",
                    "",
                    f"**Audio ID:** `{payload['audio_id']}` · **Duration:** `{dur_fmt}` · **High-Rise:** `{fl_code} · {sp_name}`",
                    "",
                    "## Transcript",
                    "",
                    full_text or "_(No speech detected)_",
                    "",
                ])
                md_out.write_text(md_text, encoding="utf-8")
                if not is_kellsie:
                    try:
                        (USB_MD_DIR / md_out.name).write_text(md_text, encoding="utf-8")
                    except Exception:
                        pass

                # Update libby_master_toc row for this voice memo
                conn.execute(
                    "UPDATE libby_master_toc SET floor_id=?, floor_code=?, space_id=?, space_type=?, space_name=?, person_id=? WHERE name=?",
                    (fl_id, fl_code, sp_id, sp_type, sp_name, person_id, audio_path.name),
                )
                conn.commit()

                state["processed"] += 1
                state["last_file"] = audio_path.name
                state["updated_at"] = datetime.now().isoformat(timespec="seconds")
                _write_progress(progress_file, state)
                logger.info("  ✓ Done %s (%s audio in %.1fs) -> %s", audio_path.name, dur_fmt, payload["elapsed_sec"], fl_id)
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
    logger.info("ALL DONE: %d / %d Voice Memos processed (%d skipped, %d errors)", state["processed"], state["total_target"], state["skipped_already_done"], state["errors"])
    return state


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--model", default="base.en")
    parser.add_argument("--limit", type=int, default=0)
    args = parser.parse_args()
    run_vm_transcribe(model_size=args.model, limit=args.limit)
