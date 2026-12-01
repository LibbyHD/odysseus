"""
auto_chain_voice_memos.py
Watches E:\\LibbyHD_Media_Vault\\audio_transcribe_progress.json until the current
iOS Call Recordings Whisper pass completes, then automatically chains:
  1. compile_obsidian_graph.py (links newly transcribed iOS Call Notes to real cases/orgs/timelines)
  2. sync_highrise_toc_and_rag.py --sync-rag (embeds newly transcribed iOS Calls into ChromaDB)
  3. transcribe_ios_voice_memos.py --model base.en (transcribes remaining ~206 Voice Memos)
  4. Final compile_obsidian_graph.py + sync_highrise_toc_and_rag.py --sync-rag
"""

import json
import logging
import subprocess
import sys
import time
from pathlib import Path

logging.basicConfig(level=logging.INFO, format="%(asctime)s [CHAIN] %(levelname)s %(message)s")
logger = logging.getLogger("libby.auto_chain_vm")

LIBBY_DIR = Path(r"C:\Users\15192\familyos\libby")
VENV_PY = LIBBY_DIR / "venv" / "Scripts" / "python.exe"
WHISPER_PY = Path(r"E:\00_SYSTEM\tools\whisper-env\Scripts\python.exe")
AUDIO_PROG = Path(r"E:\LibbyHD_Media_Vault\audio_transcribe_progress.json")


def _run(cmd, label: str) -> int:
    logger.info("Starting chained stage: %s", label)
    proc = subprocess.run(cmd, cwd=str(LIBBY_DIR))
    logger.info("Finished stage %s (exit=%d)", label, proc.returncode)
    return proc.returncode


def main() -> int:
    logger.info("Waiting for iOS Call Recordings Whisper pass to complete at %s…", AUDIO_PROG)
    while True:
        try:
            if AUDIO_PROG.exists():
                st = json.loads(AUDIO_PROG.read_text(encoding="utf-8"))
                if not st.get("running") and st.get("status") == "complete":
                    logger.info("iOS Call Recordings complete (%s/%s). Starting post-call chain!", st.get("processed"), st.get("total_target"))
                    break
        except Exception as exc:
            logger.warning("Read progress error: %s", exc)
        time.sleep(30)

    # 1. Recompile Obsidian links + populate case notes with newly transcribed iOS Calls
    _run([str(VENV_PY), "scripts\\compile_obsidian_graph.py"], "compile_obsidian_graph (post-iOS-calls)")
    # 2. Rebuild Master TOC + embed newly transcribed iOS Calls into ChromaDB
    _run([str(VENV_PY), "scripts\\sync_highrise_toc_and_rag.py", "--sync-rag"], "sync_toc_and_rag (post-iOS-calls)")
    # 3. Transcribe remaining untranscribed iOS Voice Memos (~206 files)
    _run([str(WHISPER_PY), "scripts\\transcribe_ios_voice_memos.py", "--model", "base.en"], "transcribe_ios_voice_memos")
    # 4. Final Obsidian graph compile + Master TOC + ChromaDB RAG sync
    _run([str(VENV_PY), "scripts\\compile_obsidian_graph.py"], "compile_obsidian_graph (final)")
    _run([str(VENV_PY), "scripts\\sync_highrise_toc_and_rag.py", "--sync-rag"], "sync_toc_and_rag (final)")

    logger.info("ALL CHAINED STAGES COMPLETE!")
    return 0


if __name__ == "__main__":
    sys.exit(main())
