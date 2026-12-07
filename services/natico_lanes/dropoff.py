"""Folder drop-off into staging: copy any file type from a drop folder into the staging folder.

Rules:
- Copies only. Never deletes, moves or edits the source files.
- Never overwrites: a file already staged under the same name is kept, and the copy gets a new name.
- Skips exact duplicates by SHA-256 (the hash is checked against files already in staging).
- Each copied file gets a Markdown record next to it, with human_verified: false and no lane yet.
  A person assigns the lane and approves it in the Staging Gate.
- Writes one line per copy to the drop-off log.
"""
from __future__ import annotations

import datetime as _dt
import hashlib
import os
import shutil
from pathlib import Path


def sha256(path: Path, chunk: int = 1024 * 1024) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(chunk), b""):
            h.update(block)
    return h.hexdigest()


def _unique_name(dest: Path) -> Path:
    if not dest.exists():
        return dest
    stem, suffix = dest.stem, dest.suffix
    n = 2
    while True:
        candidate = dest.with_name(f"{stem}__{n}{suffix}")
        if not candidate.exists():
            return candidate
        n += 1


def _record_text(name: str, digest: str, source_uri: str) -> str:
    today = _dt.date.today().isoformat()
    return (
        "---\n"
        f"id: {digest[:16]}\n"
        "lane: unassigned\n"
        "type: file\n"
        "status: staging\n"
        f"source_uri: {source_uri}\n"
        f"created: {today}\n"
        "human_verified: false\n"
        f"file: {name}\n"
        "---\n"
        f"Staged from the drop-off folder: {name}\n"
    )


def run(drop_dir: str, staging_dir: str, log_path: str) -> dict:
    drop, staging = Path(drop_dir), Path(staging_dir)
    if not drop.is_dir():
        raise RuntimeError(f"drop-off folder not found: {drop}")
    staging.mkdir(parents=True, exist_ok=True)
    known = {sha256(p) for p in staging.iterdir() if p.is_file() and p.suffix.lower() != ".md"}
    counts = {"copied": 0, "duplicate": 0, "failed": 0}
    stamp = _dt.datetime.now().isoformat(timespec="seconds")
    with open(log_path, "a", encoding="utf-8") as log:
        for src in sorted(p for p in drop.rglob("*") if p.is_file()):
            try:
                digest = sha256(src)
                if digest in known:
                    counts["duplicate"] += 1
                    log.write(f"{stamp} DUPLICATE {src}\n")
                    continue
                dest = _unique_name(staging / src.name)
                shutil.copy2(src, dest)  # copy only; the source is left as it is
                (staging / (dest.stem + ".md")).write_text(_record_text(dest.name, digest, f"dropoff:{src.name}"), encoding="utf-8")
                known.add(digest)
                counts["copied"] += 1
                log.write(f"{stamp} COPIED {src} -> {dest.name}\n")
            except OSError as e:
                counts["failed"] += 1
                log.write(f"{stamp} FAILED {src} ({type(e).__name__})\n")
    return counts
