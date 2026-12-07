"""Extract searchable text from PDFs in a folder into Markdown records in staging.

Rules:
- Read only. The source PDF is never changed, moved or deleted.
- Never overwrites: an existing text record keeps its name and the new one gets a __2 style name.
- Each text record has frontmatter with human_verified: false and lane: unassigned.
  A person assigns the lane and approves it in the Staging Gate.
- Pages with no extractable text are recorded as empty; they are not guessed at.
- Writes one line per PDF to the log.
"""
from __future__ import annotations

import datetime as _dt
import hashlib
import sys
from pathlib import Path


def sha256(path: Path, chunk: int = 1024 * 1024) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(chunk), b""):
            h.update(block)
    return h.hexdigest()


def _unique(dest: Path) -> Path:
    if not dest.exists():
        return dest
    n = 2
    while True:
        candidate = dest.with_name(f"{dest.stem}__{n}{dest.suffix}")
        if not candidate.exists():
            return candidate
        n += 1


def extract_text(pdf: Path) -> list[str]:
    from pypdf import PdfReader

    reader = PdfReader(str(pdf))
    return [(page.extract_text() or "").strip() for page in reader.pages]


def _record(source_name: str, digest: str, pages: list[str]) -> str:
    today = _dt.date.today().isoformat()
    body = []
    for i, text in enumerate(pages, start=1):
        body.append(f"## Page {i}\n\n{text if text else '_(no extractable text on this page)_'}\n")
    return (
        "---\n"
        f"id: {digest[:16]}\n"
        "lane: unassigned\n"
        "type: pdf_text\n"
        "status: staging\n"
        f"source_file: {source_name}\n"
        f"source_sha256: {digest}\n"
        f"pages: {len(pages)}\n"
        "method: pypdf\n"
        f"created: {today}\n"
        "human_verified: false\n"
        "---\n"
        f"# Text of {source_name}\n\n" + "\n".join(body)
    )


def run(source: str, staging_dir: str, log_path: str) -> dict:
    src = Path(source)
    staging = Path(staging_dir)
    if not src.exists():
        raise RuntimeError(f"source not found: {src}")
    staging.mkdir(parents=True, exist_ok=True)
    pdfs = [src] if src.is_file() else sorted(p for p in src.rglob("*.pdf") if p.is_file())
    counts = {"extracted": 0, "failed": 0}
    stamp = _dt.datetime.now().isoformat(timespec="seconds")
    with open(log_path, "a", encoding="utf-8") as log:
        for pdf in pdfs:
            try:
                digest = sha256(pdf)
                pages = extract_text(pdf)
                dest = _unique(staging / f"{pdf.stem}.text.md")
                dest.write_text(_record(pdf.name, digest, pages), encoding="utf-8")
                counts["extracted"] += 1
                log.write(f"{stamp} EXTRACTED {pdf} -> {dest.name} ({len(pages)} pages)\n")
            except Exception as e:  # keep going; one bad PDF must not stop the batch
                counts["failed"] += 1
                log.write(f"{stamp} FAILED {pdf} ({type(e).__name__}: {e})\n")
    return counts


if __name__ == "__main__":
    if len(sys.argv) != 4:
        print("usage: pdf_extract.py <pdf-or-folder> <staging-dir> <log-file>")
        sys.exit(2)
    print(run(sys.argv[1], sys.argv[2], sys.argv[3]))
