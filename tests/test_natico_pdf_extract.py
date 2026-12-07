import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from services.natico_lanes import pdf_extract  # noqa: E402


def make_pdf(path: Path, lines: list[str]) -> None:
    """Write a tiny single-page PDF with the given text lines, with a correct xref table."""
    ops = " ".join(f"({line}) Tj 0 -16 Td" for line in lines)
    stream = f"BT /F1 12 Tf 72 720 Td {ops} ET"
    objs = [
        "<< /Type /Catalog /Pages 2 0 R >>",
        "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R "
        "/Resources << /Font << /F1 5 0 R >> >> >>",
        f"<< /Length {len(stream)} >>\nstream\n{stream}\nendstream",
        "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out = b"%PDF-1.4\n"
    offsets = []
    for i, body in enumerate(objs, start=1):
        offsets.append(len(out))
        out += f"{i} 0 obj\n{body}\nendobj\n".encode("latin-1")
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode("latin-1")
    for off in offsets:
        out += f"{off:010d} 00000 n \n".encode("latin-1")
    out += (f"trailer\n<< /Root 1 0 R /Size {len(objs) + 1} >>\n"
            f"startxref\n{xref}\n%%EOF\n").encode("latin-1")
    path.write_bytes(out)


class PdfExtractTests(unittest.TestCase):
    def test_extracts_text_and_leaves_source_untouched(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            src_dir, staging = tmp / "src", tmp / "staging"
            src_dir.mkdir()
            pdf = src_dir / "letter.pdf"
            make_pdf(pdf, ["Benefits summary", "Plan year 2027"])
            before = pdf_extract.sha256(pdf)
            counts = pdf_extract.run(str(src_dir), str(staging), str(tmp / "log.txt"))
            self.assertEqual(counts, {"extracted": 1, "failed": 0})
            self.assertEqual(before, pdf_extract.sha256(pdf))
            record = (staging / "letter.text.md").read_text(encoding="utf-8")
            self.assertIn("human_verified: false", record)
            self.assertIn("lane: unassigned", record)
            self.assertIn("Benefits summary", record)
            self.assertIn("## Page 1", record)

    def test_never_overwrites_existing_record(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            src_dir, staging = tmp / "src", tmp / "staging"
            src_dir.mkdir()
            staging.mkdir()
            make_pdf(src_dir / "a.pdf", ["Hello"])
            (staging / "a.text.md").write_text("keep me", encoding="utf-8")
            pdf_extract.run(str(src_dir), str(staging), str(tmp / "log.txt"))
            self.assertEqual((staging / "a.text.md").read_text(encoding="utf-8"), "keep me")
            self.assertTrue((staging / "a.text__2.md").exists())

    def test_bad_pdf_is_logged_and_batch_continues(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            src_dir, staging = tmp / "src", tmp / "staging"
            src_dir.mkdir()
            (src_dir / "broken.pdf").write_bytes(b"not a pdf")
            make_pdf(src_dir / "good.pdf", ["Still works"])
            counts = pdf_extract.run(str(src_dir), str(staging), str(tmp / "log.txt"))
            self.assertEqual(counts, {"extracted": 1, "failed": 1})
            self.assertIn("FAILED", (tmp / "log.txt").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
