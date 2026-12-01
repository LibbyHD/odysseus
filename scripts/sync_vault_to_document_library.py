"""
sync_vault_to_document_library.py
Populates Odysseus's `/library` (`documents` table) with Matthew's core living vault
dossiers, Master TOC, Case briefs, OCR Promoted Proof digests, Otter.ai transcripts,
and transcribed iOS Call Recordings so `/library` is immediately rich & searchable.
"""

import hashlib
import logging
import sys
from datetime import datetime
from pathlib import Path

LIBBY_DIR = Path(__file__).resolve().parent.parent
if str(LIBBY_DIR) not in sys.path:
    sys.path.insert(0, str(LIBBY_DIR))

logging.basicConfig(level=logging.INFO, format="%(asctime)s [LIB-SYNC] %(levelname)s %(message)s")
logger = logging.getLogger("libby.sync_library")

VAULT = Path(r"C:\Users\15192\familyos\libby\data\personal_docs\MyDrive_docs\FAMILYOS_KNOWLEDGE_GRAPH")


def _doc_id(rel_posix: str) -> str:
    return "vdoc-" + hashlib.sha256(rel_posix.encode("utf-8")).hexdigest()[:16]


def run_sync() -> dict:
    from sqlalchemy import text as sql_text
    from core.database import Document, SessionLocal

    targets = []
    # 1. Core vault dossiers (top-level .md in 00_HOME..05_PROJECTS)
    for sub in ("00_HOME", "01_PEOPLE", "02_CASES", "03_ORGANIZATIONS", "04_DOMAINS", "05_PROJECTS"):
        d = VAULT / sub
        if d.exists():
            for md in sorted(d.glob("*.md")):
                targets.append((sub, md))

    # 2. OCR Promoted Proof Digests
    ocr_dir = VAULT / "11_TRANSCRIPTS" / "OCR_PROMOTED_PROOFS"
    if ocr_dir.exists():
        for md in sorted(ocr_dir.glob("*.md")):
            targets.append(("OCR Proofs", md))

    # 3. Otter.ai Transcripts
    otter_dir = VAULT / "11_TRANSCRIPTS" / "OTTER_AUDIO"
    if otter_dir.exists():
        for md in sorted(otter_dir.glob("*.md")):
            targets.append(("Otter Audio", md))

    # 4. Call History Log + Transcribed iOS Call Notes (those containing Whisper transcripts)
    ch = VAULT / "11_TRANSCRIPTS" / "IOS_CALL_HISTORY_LOG.md"
    if ch.exists():
        targets.append(("Call History", ch))
    ios_calls_dir = VAULT / "11_TRANSCRIPTS" / "IOS_CALL_NOTES"
    if ios_calls_dir.exists():
        for md in sorted(ios_calls_dir.glob("*.md")):
            try:
                txt = md.read_text(encoding="utf-8", errors="ignore")
                if "## Whisper Transcript" in txt:
                    targets.append(("iOS Call", md))
            except Exception:
                pass

    db = SessionLocal()
    try:
        db.execute(sql_text("PRAGMA journal_mode=WAL"))
        db.execute(sql_text("PRAGMA busy_timeout=30000"))
        added = 0
        updated = 0
        for label, md in targets:
            rel = md.relative_to(VAULT).as_posix()
            did = _doc_id(rel)
            content = md.read_text(encoding="utf-8", errors="ignore")
            # Keep Document Library rows crisp (cap huge logs at 250k chars)
            if len(content) > 250000:
                content = content[:250000] + "\n\n_(Truncated for editor preview — full note in Obsidian Vault)_"
            title = f"[{label}] {md.stem}"
            existing = db.query(Document).filter(Document.id == did).first()
            if not existing:
                db.add(Document(
                    id=did,
                    title=title,
                    language="markdown",
                    current_content=content,
                    version_count=1,
                    is_active=True,
                    archived=False,
                    owner="admin",
                ))
                added += 1
            else:
                if existing.current_content != content or existing.title != title:
                    existing.title = title
                    existing.current_content = content
                    existing.updated_at = datetime.utcnow()
                    updated += 1
        db.commit()
        res = {"total_synced": len(targets), "added": added, "updated": updated}
        logger.info("Synced living vault into /library: %s", res)
        print(res)
        return res
    finally:
        db.close()


if __name__ == "__main__":
    run_sync()
