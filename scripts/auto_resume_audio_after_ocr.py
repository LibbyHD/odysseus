"""
auto_resume_audio_after_ocr.py
Monitors E:\\LibbyHD_Media_Vault\\ocr_progress.json.
When OCR finishes (status == 'complete' and running == False),
automatically launches scripts\\transcribe_untranscribed_audio.py
so the 84 remaining Otter / Drive audio recordings resume without user intervention.
"""

import json
import logging
import os
import subprocess
import sys
import time
from pathlib import Path

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger("AutoResumeAudio")

OCR_PROG = Path(r"E:\LibbyHD_Media_Vault\ocr_progress.json")
AUDIO_PROG = Path(r"E:\LibbyHD_Media_Vault\audio_transcribe_progress.json")
WHISPER_PY = Path(r"E:\00_SYSTEM\tools\whisper-env\Scripts\python.exe")
LIBBY_DIR = Path(r"C:\Users\15192\familyos\libby")
SCRIPT = LIBBY_DIR / "scripts" / "transcribe_untranscribed_audio.py"


def main():
    logger.info("Watching OCR progress at %s...", OCR_PROG)
    while True:
        try:
            if OCR_PROG.exists():
                with open(OCR_PROG, "r", encoding="utf-8") as f:
                    state = json.load(f)
                is_running = state.get("running", False)
                status = state.get("status", "")
                processed = state.get("processed", 0)
                total = state.get("total_target", 0)

                if not is_running and status == "complete":
                    logger.info("OCR is complete (%d/%d processed)! Auto-resuming audio transcription...", processed, total)
                    # Check if audio is waiting
                    if AUDIO_PROG.exists():
                        try:
                            with open(AUDIO_PROG, "r", encoding="utf-8") as af:
                                ast = json.load(af)
                            ast["status"] = "queued_to_resume"
                            with open(AUDIO_PROG, "w", encoding="utf-8") as af:
                                json.dump(ast, af, indent=2)
                        except Exception:
                            pass

                    # Launch transcription
                    cmd = [str(WHISPER_PY), str(SCRIPT), "--model", "base.en"]
                    logger.info("Executing: %s", " ".join(cmd))
                    p = subprocess.Popen(cmd, cwd=str(LIBBY_DIR))
                    logger.info("Launched audio transcriber PID=%d. Watcher exiting.", p.pid)
                    return 0
                else:
                    logger.debug("OCR still active: %d/%d (%s)", processed, total, status)
        except Exception as e:
            logger.warning("Error reading OCR state: %s", e)

        time.sleep(30)


if __name__ == "__main__":
    sys.exit(main())
