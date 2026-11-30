"""Resumable, low-priority local faster-whisper transcription & Obsidian ontology
worker for all Otter.ai consolidated MP3s and loose G:\My Drive audio recordings.

Intended to run under `E:\\00_SYSTEM\\tools\\whisper-env\\Scripts\\python.exe`
(which has faster-whisper + CTranslate2 + PyAV pre-installed).
- Never modifies or deletes raw audio originals.
- Writes JSON provenance (`sha256`, duration, text) to `E:\\LibbyHD_Media_Vault\\audio_transcripts\\`.
- Writes canonical Obsidian notes (`99_META/AUDIO_TRANSCRIPT_ONTOLOGY.md`) to
  `FAMILYOS_KNOWLEDGE_GRAPH/11_TRANSCRIPTS/OTTER_AUDIO/` with durable [[wikilinks]].
- Tracks live resumable progress in `E:\\LibbyHD_Media_Vault\\audio_transcribe_progress.json`.
"""

from __future__ import annotations

import argparse
import ctypes
import hashlib
import json
import logging
import os
import re
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Tuple

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [WHISPER-WORKER] %(levelname)s %(message)s",
)
logger = logging.getLogger("libby.whisper_worker")

AUDIO_EXTS = {".m4a", ".mp3", ".wav", ".ogg", ".flac", ".aac", ".opus", ".amr", ".mp4a"}

GDRIVE_AUDIO_DIR = Path(r"G:\My Drive\AUDIO_EVIDENCE_CONSOLIDATED__PRESERVE_ORIGINALS")
GDRIVE_ROOT_DIR = Path(r"G:\My Drive")
MEDIA_VAULT_ROOT = Path(r"E:\LibbyHD_Media_Vault")
VAULT_DIR = Path(r"C:\Users\15192\familyos\libby\data\personal_docs\MyDrive_docs\FAMILYOS_KNOWLEDGE_GRAPH")


def _lower_priority() -> None:
    if os.name == "nt":
        try:
            BELOW_NORMAL_PRIORITY_CLASS = 0x00004000
            ctypes.windll.kernel32.SetPriorityClass(ctypes.windll.kernel32.GetCurrentProcess(), BELOW_NORMAL_PRIORITY_CLASS)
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


def _infer_floor_and_links(title: str, text: str) -> Tuple[str, str, List[str], List[str]]:
    low = f"{title} {text[:4000]}".lower()
    links: List[str] = []
    tags: List[str] = ["audio", "transcript", "otter-audio", "whisper-local"]

    if re.search(r"(?:^|[^a-z0-9])(?:finnley|finley|baby[\s_-]*b)(?:[^a-z0-9]|$)", low) or any(k in low for k in ("svt", "nicu", "nursery", "propranolol")):
        floor, space = "F6", "f6_finnley_office"
        links.append("[[Finnley SVT]]")
        tags.extend(["finnley", "paediatric"])
    elif re.search(r"(?:^|[^a-z0-9])(?:callum|baby[\s_-]*a)(?:[^a-z0-9]|$)", low):
        floor, space = "F6", "f6_callum_office"
        links.append("[[Callum]]")
        tags.extend(["callum", "paediatric"])
    elif any(k in low for k in ("odsp", "mccss", "traverse", "obia", "social worker", "system navigation", "benefit", "ssah", "dtc")):
        floor, space = "F5", "f5_odsp_office"
        links.append("[[ODSP and Disability Supports]]")
        tags.extend(["odsp", "advocacy"])
    elif any(k in low for k in ("rogers", "ccts", "telecom")):
        floor, space = "F3", "f3_rogers_office"
        links.append("[[Rogers Dispute]]")
        tags.extend(["rogers", "dispute"])
    elif any(k in low for k in ("ostomy", "nswoc", "hospital", "doctor", "clinic", "dental", "mychart", "scope", "pharmacy", "formula")):
        floor, space = "F4", "f4_matthew_office"
        links.append("[[Matthew Herbert]]")
        tags.extend(["medical"])
    elif "kellsie" in low:
        floor, space = "F4", "f4_kellsie_office"
        links.append("[[Kellsie Hnatejko]]")
        tags.extend(["kellsie"])
    elif any(k in low for k in ("recipe", "food", "grocery")):
        floor, space = "F2", "f2_food_office"
        links.append("[[Family Food]]")
        tags.extend(["family-food"])
    else:
        floor, space = "F3", "f3_audio_cabinet"
        links.append("[[Records and Advocacy]]")

    return floor, space, sorted(set(tags)), links


def run_transcribe_pass(model_size: str = "base", limit: int = 0) -> Dict[str, Any]:
    _lower_priority()
    from faster_whisper import WhisperModel

    tx_json_dir = MEDIA_VAULT_ROOT / "audio_transcripts"
    tx_json_dir.mkdir(parents=True, exist_ok=True)
    obs_out_dir = VAULT_DIR / "11_TRANSCRIPTS" / "OTTER_AUDIO"
    obs_out_dir.mkdir(parents=True, exist_ok=True)
    progress_file = MEDIA_VAULT_ROOT / "audio_transcribe_progress.json"

    # Gather loose G:\My Drive calls FIRST (high-priority Jimmy Hewak, ODSP, System Navigation), then consolidated Otter MP3s
    targets: List[Tuple[Path, str]] = []
    if GDRIVE_ROOT_DIR.exists():
        for f in sorted(GDRIVE_ROOT_DIR.iterdir(), key=lambda x: x.name.lower()):
            if f.is_file() and f.suffix.lower() in AUDIO_EXTS:
                targets.append((f, "GDrive Root Audio"))
    if GDRIVE_AUDIO_DIR.exists():
        for f in sorted(GDRIVE_AUDIO_DIR.rglob("*"), key=lambda x: x.name.lower()):
            if f.is_file() and f.suffix.lower() in AUDIO_EXTS:
                targets.append((f, "Otter / Consolidated Audio Evidence"))

    if limit and limit > 0:
        targets = targets[:limit]

    state: Dict[str, Any] = {
        "running": True,
        "status": "loading_model",
        "pid": os.getpid(),
        "model": model_size,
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
    logger.info("Loading faster-whisper model '%s' (CPU int8, local offline cache) for %d audio files…", model_size, len(targets))

    try:
        model = WhisperModel(model_size, device="cpu", compute_type="int8", cpu_threads=4, local_files_only=True)
    except Exception:
        model = WhisperModel(model_size, device="cpu", compute_type="int8", cpu_threads=4)
    state["status"] = "transcribing"
    _write_progress(progress_file, state)

    for idx, (audio_path, source_app) in enumerate(targets, start=1):
        try:
            sha = _sha256_file(audio_path)
            short_sha = sha[:16]
            safe_stem = "".join(c if c.isalnum() or c in "._-" else "_" for c in audio_path.stem)[:56]
            json_out = tx_json_dir / f"{short_sha}_{safe_stem}.json"
            md_safe = "".join(c if c.isalnum() or c in " ._-()" else "_" for c in audio_path.stem).strip()[:115]
            md_out = obs_out_dir / f"{md_safe}.md"

            if json_out.exists() and md_out.exists():
                state["skipped_already_done"] += 1
                state["processed"] += 1
                continue

            logger.info("[%d/%d] Transcribing %s (%.1f MB)…", idx, len(targets), audio_path.name, audio_path.stat().st_size / 1024 / 1024)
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

            floor, space, tags, links = _infer_floor_and_links(audio_path.stem, full_text)

            payload = {
                "audio_id": f"OTTER-{short_sha[:8].upper()}",
                "source_app": source_app,
                "source_path": str(audio_path),
                "filename": audio_path.name,
                "sha256": sha,
                "duration_sec": dur_sec,
                "duration_fmt": dur_fmt,
                "language": getattr(info, "language", "en"),
                "highrise_floor": floor,
                "highrise_space": space,
                "tags": tags,
                "transcribed_at": datetime.now().isoformat(timespec="seconds"),
                "elapsed_sec": round(time.monotonic() - t0, 1),
                "text": full_text,
            }
            json_out.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")

            md_lines = [
                "---",
                f"audio_id: {payload['audio_id']}",
                f"source_app: \"{source_app}\"",
                f"duration: \"{dur_fmt}\"",
                f"sha256: {sha}",
                "transcript_status: complete",
                "audio_status: preserved",
                f"highrise_floor: {floor}",
                f"highrise_space: {space}",
                f"tags: [{', '.join(tags)}]",
                "source_of_truth: original_audio_in_gdrive",
                "---",
                f"# {audio_path.stem}",
                "",
                f"- **Audio ID:** `{payload['audio_id']}` · **Duration:** `{dur_fmt}` · **High-Rise Filing:** `{floor} · {space}`",
                f"- **SHA-256:** `{sha}`",
                f"- **Linked Entities:** {' · '.join(links)}",
                f"- **Original Preserved Audio:** `{audio_path}`",
                "",
                "## Transcript",
                "",
                full_text or "_(No speech detected)_",
                "",
            ]
            md_out.write_text("\n".join(md_lines), encoding="utf-8")

            state["processed"] += 1
            state["last_file"] = audio_path.name
            state["updated_at"] = datetime.now().isoformat(timespec="seconds")
            _write_progress(progress_file, state)
            logger.info("  ✓ Done %s (%s audio in %.1fs) -> %s", audio_path.name, dur_fmt, payload["elapsed_sec"], floor)
        except Exception as exc:
            state["errors"] += 1
            state["last_file"] = f"ERR:{audio_path.name}"
            state["updated_at"] = datetime.now().isoformat(timespec="seconds")
            _write_progress(progress_file, state)
            logger.warning("Failed transcribing %s: %s", audio_path.name, exc)

    state["running"] = False
    state["status"] = "complete"
    state["finished_at"] = datetime.now().isoformat(timespec="seconds")
    state["updated_at"] = state["finished_at"]
    _write_progress(progress_file, state)
    logger.info("ALL DONE: %d / %d audio files processed (%d skipped, %d errors)", state["processed"], state["total_target"], state["skipped_already_done"], state["errors"])
    return state


if __name__ == "__main__":
    p = argparse.ArgumentParser(description="Resumable faster-whisper transcription worker for LibbyHD")
    p.add_argument("--model", type=str, default="base", help="Whisper model size (tiny/base/small)")
    p.add_argument("--limit", type=int, default=0, help="Max files to transcribe (0 = all)")
    args = p.parse_args()
    run_transcribe_pass(model_size=args.model, limit=args.limit)
