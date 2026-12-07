import os, tempfile, pathlib
from services.natico_lanes import dropoff


def _tmp():
    return pathlib.Path(tempfile.mkdtemp())


def test_copies_any_type_and_keeps_source():
    d, s = _tmp(), _tmp()
    src = d / "clip.mp4"
    src.write_bytes(b"video-bytes")
    counts = dropoff.run(str(d), str(s / "staging"), str(s / "log.txt"))
    assert counts["copied"] == 1
    assert src.exists() and src.read_bytes() == b"video-bytes"
    assert (s / "staging" / "clip.mp4").exists()
    rec = (s / "staging" / "clip.md").read_text(encoding="utf-8")
    assert "human_verified: false" in rec and "lane: unassigned" in rec


def test_duplicates_are_skipped_by_hash():
    d, s = _tmp(), _tmp()
    (d / "a.pdf").write_bytes(b"same")
    (d / "b.pdf").write_bytes(b"same")
    counts = dropoff.run(str(d), str(s / "staging"), str(s / "log.txt"))
    assert counts["copied"] == 1 and counts["duplicate"] == 1


def test_never_overwrites_existing_names():
    d, s = _tmp(), _tmp()
    staging = s / "staging"
    staging.mkdir()
    (staging / "note.txt").write_bytes(b"old")
    (d / "note.txt").write_bytes(b"new")
    dropoff.run(str(d), str(staging), str(s / "log.txt"))
    assert (staging / "note.txt").read_bytes() == b"old"
    assert (staging / "note__2.txt").read_bytes() == b"new"
