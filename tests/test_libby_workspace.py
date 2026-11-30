"""Tests for Libby Unified Workspace: Obsidian Vault (tree, [[wikilinks]], backlinks,
save/append, real wikilink graph), Google Drive local browser/preview + traversal guard,
and Agentic Chat UI navigation/control."""

from __future__ import annotations

import zipfile

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from core.database import Base
from routes.libbyhd_routes import setup_libbyhd_routes
from routes.workspace_routes import setup_workspace_routes


@pytest.fixture()
def ws_client(tmp_path, monkeypatch):
    db_file = tmp_path / "test_ws.db"
    engine = create_engine(f"sqlite:///{db_file.as_posix()}", connect_args={"check_same_thread": False})
    TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    Base.metadata.create_all(bind=engine)

    # Create isolated Obsidian vault + MyDrive_docs
    drive = tmp_path / "MyDrive_docs"
    vault = drive / "FAMILYOS_KNOWLEDGE_GRAPH"
    (vault / "00_HOME").mkdir(parents=True)
    (vault / "02_CASES").mkdir(parents=True)
    (drive / "AUDIO_EVIDENCE").mkdir(parents=True)

    (vault / "00_HOME" / "NOW.md").write_text(
        "---\ntype: view\n---\n# NOW\n\n- Check [[Finnley SVT]] and [[ODSP Advocacy|ODSP]]\n",
        encoding="utf-8",
    )
    (vault / "02_CASES" / "Finnley SVT.md").write_text(
        "# Finnley SVT\n\nCardiology plan linked from [[NOW]] and [[ODSP Advocacy]].\n",
        encoding="utf-8",
    )
    (vault / "02_CASES" / "ODSP Advocacy.md").write_text(
        "# ODSP Advocacy\n\nTraverse Independence & special necessities.\n",
        encoding="utf-8",
    )

    # Sample Drive text & DOCX files
    (drive / "AUDIO_EVIDENCE" / "rogers_call_log.txt").write_text(
        "Rogers billing dispute call log — hold time 48 minutes.",
        encoding="utf-8",
    )
    docx_path = drive / "odsp_letter.docx"
    with zipfile.ZipFile(docx_path, "w") as zf:
        zf.writestr(
            "word/document.xml",
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            "<w:body><w:p><w:r><w:t>ODSP Written Confirmation Letter</w:t></w:r></w:p></w:body></w:document>",
        )

    monkeypatch.setenv("AUTH_ENABLED", "false")
    monkeypatch.setenv("LIBBYHD_GRAPH_DIR", str(vault))
    monkeypatch.setenv("LIBBYHD_DRIVE_DIR", str(drive))
    monkeypatch.setenv("LIBBYHD_TAKEOUT_DIR", str(tmp_path / "takeout"))
    monkeypatch.setenv("LIBBYHD_ONEDRIVE_PICTURES_DIR", str(tmp_path / "onedrive_pics"))
    monkeypatch.setenv("LIBBYHD_CMH_DIAGNOSTICS_DIR", str(tmp_path / "cmh_diag"))
    monkeypatch.setenv("LIBBYHD_MEDIA_VAULT_DIR", str(tmp_path / "media_vault"))
    monkeypatch.setenv("LIBBYHD_USB_BUNDLE_DIR", str(tmp_path / "usb_bundle"))
    monkeypatch.setenv("LIBBYHD_AUDIO_PIPELINE_DIR", str(tmp_path / "audio_pipeline"))
    monkeypatch.setenv("LIBBYHD_GDRIVE_AUDIO_DIR", str(tmp_path / "gdrive_audio"))
    monkeypatch.setenv("LIBBYHD_GDRIVE_ROOT_DIR", str(tmp_path / "gdrive_root"))
    monkeypatch.setattr("routes.workspace_routes.SessionLocal", TestingSessionLocal)
    monkeypatch.setattr("routes.libbyhd_routes.SessionLocal", TestingSessionLocal)
    monkeypatch.setattr("services.libby_workspace._optional_llm_reply", lambda _s, _u: None)

    app = FastAPI()
    app.include_router(setup_libbyhd_routes())
    app.include_router(setup_workspace_routes())
    return TestClient(app)


def test_obsidian_vault_tree_read_wikilinks_backlinks_save_and_graph(ws_client):
    tree = ws_client.get("/api/workspace/vault/tree").json()
    assert tree["available"] is True
    assert tree["total_notes"] == 3

    # Read Finnley SVT and verify outgoing links + incoming backlinks from NOW.md
    note = ws_client.get("/api/workspace/vault/note", params={"path": "Finnley SVT"}).json()
    assert note["path"] == "02_CASES/Finnley SVT.md"
    assert any(l["resolved_path"] == "02_CASES/ODSP Advocacy.md" for l in note["outgoing_links"])
    assert any(b["path"] == "00_HOME/NOW.md" for b in note["backlinks"])

    # Edit & append to note
    app_r = ws_client.post("/api/workspace/vault/append", json={
        "path": "02_CASES/Finnley SVT.md",
        "text": "Cardiology clinic requested written rhythm log.",
    })
    assert app_r.status_code == 200
    assert "written rhythm log" in app_r.json()["body"]

    # Path traversal MUST be rejected
    bad = ws_client.put("/api/workspace/vault/note", json={
        "path": "../../evil.md",
        "content": "nope",
    })
    assert bad.status_code == 400

    # Real [[wikilink]] graph + focus highlight
    g = ws_client.get("/api/workspace/vault/graph", params={"focus": "ODSP"}).json()
    assert g["available"] is True
    assert len(g["nodes"]) == 3
    assert len(g["edges"]) >= 3
    assert g["focus_id"] == "02_CASES/ODSP Advocacy.md"
    assert "00_HOME/NOW.md" in g["highlight_ids"]


def test_drive_local_browse_search_docx_preview_and_traversal_block(ws_client):
    root = ws_client.get("/api/workspace/drive/list").json()
    assert root["available"] is True
    names = {i["name"] for i in root["items"]}
    assert "AUDIO_EVIDENCE" in names
    assert "odsp_letter.docx" in names

    # Recursive search
    sr = ws_client.get("/api/workspace/drive/list", params={"q": "rogers"}).json()
    assert len(sr["items"]) == 1
    assert sr["items"][0]["name"] == "rogers_call_log.txt"

    # DOCX extraction + SHA-256 provenance
    pv = ws_client.get("/api/workspace/drive/preview", params={"path": "odsp_letter.docx"}).json()
    assert pv["kind"] == "docx"
    assert "ODSP Written Confirmation Letter" in pv["text"]
    assert len(pv["sha256"]) == 64

    # Path traversal rejected
    bad = ws_client.get("/api/workspace/drive/preview", params={"path": "../secret.txt"})
    assert bad.status_code == 400


def test_agentic_chat_controls_navigation_obsidian_drive_and_triage(ws_client):
    # 1. Navigate to an Obsidian note by voice/chat
    r1 = ws_client.post("/api/workspace/chat", json={"message": "Open Finnley SVT"})
    assert r1.status_code == 200
    b1 = r1.json()
    assert any(a["type"] == "open_note" and a["path"] == "02_CASES/Finnley SVT.md" for a in b1["actions"])

    # 2. Append to currently open Obsidian note using active_context
    r2 = ws_client.post("/api/workspace/chat", json={
        "message": "Add a note to this page: Spoken update from hands-free chat",
        "active_context": {"view": "note", "vault_path": "02_CASES/Finnley SVT.md"},
    })
    assert r2.status_code == 200
    assert any(a["type"] == "open_note" for a in r2.json()["actions"])
    re_read = ws_client.get("/api/workspace/vault/note", params={"path": "02_CASES/Finnley SVT.md"}).json()
    assert "Spoken update from hands-free chat" in re_read["body"]

    # 3. Focus Obsidian Graph via chat
    r3 = ws_client.post("/api/workspace/chat", json={"message": "Show graph for ODSP"})
    assert r3.status_code == 200
    assert any(a["type"] == "open_graph" and a["focus"] == "odsp" for a in r3.json()["actions"])

    # 4. Search & preview Drive file via chat
    r4 = ws_client.post("/api/workspace/chat", json={"message": "Find and open rogers in Drive"})
    assert r4.status_code == 200
    acts4 = r4.json()["actions"]
    assert any(a["type"] == "open_drive" for a in acts4)
    assert any(a["type"] == "preview_drive_file" and "rogers_call_log.txt" in a["path"] for a in acts4)

    # 5. Open Nonverbal Handoff for Finnley
    r5 = ws_client.post("/api/workspace/chat", json={"message": "Open Nonverbal Handoff for Finnley"})
    assert r5.status_code == 200
    assert any(a["type"] == "open_view" and a["view"] == "handoff" and a["mode"] == "finnley_clinic" for a in r5.json()["actions"])

    # 6. Capture messy feed into Triage then Confirm hands-free via chat!
    r6 = ws_client.post("/api/workspace/chat", json={"message": "Log Finnley 40 min paced feed with mild regurgitation"})
    assert r6.status_code == 200
    assert r6.json()["triage_item"]["inferred_room"] == "finnley_care"

    r7 = ws_client.post("/api/workspace/chat", json={"message": "confirm"})
    assert r7.status_code == 200
    assert "EVT-FINNLEY_CARE-" in r7.json()["reply"]
    events = ws_client.get("/api/libbyhd/events").json()["events"]
    assert len(events) == 1


def test_connected_mindmap_unites_obsidian_people_rooms_and_drive(ws_client):
    mm = ws_client.get("/api/workspace/mindmap", params={"focus": "Finnley"}).json()
    assert mm["ok"] is True
    kinds = {n["kind"] for n in mm["nodes"]}
    assert {"hub", "person", "room", "drive", "note"}.issubset(kinds)
    assert mm["stats"]["total_vault_notes"] == 3
    assert len(mm["edges"]) >= 12
    assert mm["focus_id"] is not None
    assert len(mm["highlight_ids"]) >= 2


def test_background_jobs_progress_endpoint(ws_client):
    r = ws_client.get("/api/libbyhd/jobs/progress").json()
    assert r["ok"] is True
    assert {j["key"] for j in r["jobs"]} == {"ocr", "audio"}
    for j in r["jobs"]:
        assert 0.0 <= j["percent"] <= 100.0


def test_connectors_health_and_instant_proof_advocate_safe(ws_client):
    # Seed one shareable event and one private do_not_send event
    ws_client.post("/api/libbyhd/events", json={
        "person_id": "USER-004",
        "case_id": "FINNLEY_CARE",
        "event_type": "feed",
        "summary": "Finnley 45 min paced feed with mild regurgitation",
        "verbatim_quote": "Took 45 minutes upright",
        "source_status": "intake_reported",
    })
    ws_client.post("/api/libbyhd/events", json={
        "person_id": "USER-004",
        "case_id": "FINNLEY_CARE",
        "event_type": "observation",
        "summary": "Finnley private strategy memo do not share",
        "source_status": "do_not_send",
    })

    pf = ws_client.get("/api/libbyhd/proof", params={"q": "Finnley", "advocate_safe": "true"}).json()
    assert pf["ok"] is True
    assert pf["total"] >= 2
    assert all("private strategy memo" not in p["snippet"].lower() for p in pf["proofs"])
    assert any(p["kind"] == "obsidian_note" for p in pf["proofs"])
    assert any(p["kind"] == "ledger_event" for p in pf["proofs"])

    conn = ws_client.get("/api/libbyhd/connectors").json()
    assert conn["ok"] is True
    assert conn["summary"]["total"] >= 6
    ids = {c["id"] for c in conn["connectors"]}
    assert {"obsidian", "mydrive_local", "ai_models", "google_photos_drive"}.issubset(ids)


def test_highrise_building_sme_taxonomy_archivist_and_auto_tagging(ws_client, tmp_path):
    # Add a duplicate "(1)" note and RAW_BACKUP folder to verify non-destructive Basement B1 quarantine
    drive = tmp_path / "MyDrive_docs"
    vault = drive / "FAMILYOS_KNOWLEDGE_GRAPH"
    (vault / "02_CASES" / "Finnley SVT (1).md").write_text("# Duplicate copy\n", encoding="utf-8")
    (drive / "RAW_BACKUP_NOT_SOURCE_OF_TRUTH").mkdir(exist_ok=True)

    # Clear caches so newly added fixture files are picked up
    from services.libby_workspace import _invalidate_vault_cache
    from services.libby_highrise import invalidate_highrise_cache
    _invalidate_vault_cache()
    invalidate_highrise_cache()

    # 1. Mind Map default view hides RAW_BACKUP and (1) duplicates while keeping clean folder clusters
    mm = ws_client.get("/api/workspace/mindmap").json()
    assert mm["ok"] is True
    assert any(n["kind"] == "folder" for n in mm["nodes"])
    assert all("raw_backup" not in n["id"].lower() for n in mm["nodes"])
    assert all("(1)" not in n["label"] for n in mm["nodes"] if n["kind"] == "note")

    # 2. High-Rise directory exposes all 9 approved levels (PH·F7..F1 + B1 + B2) and all 4 space types
    hr = ws_client.get("/api/libbyhd/highrise").json()
    assert hr["ok"] is True
    assert hr["sme"]["sme_id"] == "SME_Taxonomy_Archivist"
    floor_ids = [f["id"] for f in hr["floors"]]
    assert floor_ids == ["F7", "F6", "F5", "F4", "F3", "F2", "F1", "B1", "B2"]
    space_types = {sp["type"] for fl in hr["floors"] for sp in fl["spaces"]}
    assert space_types == {"office", "boardroom", "conference", "cabinet"}
    assert hr["stats"]["duplicate_notes_quarantined"] >= 1
    assert hr["stats"]["raw_backup_dirs_quarantined"] >= 1

    # 3. SME_Taxonomy_Archivist classification enforces strict twin separation & privacy walls
    c_finn = ws_client.post("/api/libbyhd/taxonomy/classify", json={
        "text": "Finnley paced feed 45m and SVT check", "filename": "finnley_log.md",
    }).json()
    assert c_finn["floor_id"] == "F6"
    assert c_finn["space_id"] == "f6_finnley_office"
    assert c_finn["person_id"] == "USER-004"

    c_callum = ws_client.post("/api/libbyhd/taxonomy/classify", json={
        "text": "Callum morning bottle feed 20 min", "filename": "callum_log.md",
    }).json()
    assert c_callum["floor_id"] == "F6"
    assert c_callum["space_id"] == "f6_callum_office"
    assert c_callum["person_id"] == "USER-003"

    c_both = ws_client.post("/api/libbyhd/taxonomy/classify", json={
        "text": "Callum and Finnley both fed this morning",
    }).json()
    assert "twin_separation_required" in c_both["privacy_flags"]

    c_wall = ws_client.post("/api/libbyhd/taxonomy/classify", json={
        "text": "Kellsie obstetric clinic note for ODSP packet",
    }).json()
    assert "kellsie_odsp_wall" in c_wall["privacy_flags"]

    c_lock = ws_client.post("/api/libbyhd/taxonomy/classify", json={
        "text": "Private strategy memo", "source_status": "do_not_send",
    }).json()
    assert c_lock["floor_id"] == "B1"
    assert c_lock["space_id"] == "b1_locked_cabinet"

    # 4. Non-destructive YAML auto-tagging preserves body verbatim
    tag_res = ws_client.post("/api/libbyhd/taxonomy/tag-note", json={
        "path": "02_CASES/Finnley SVT.md",
    })
    assert tag_res.status_code == 200
    assert tag_res.json()["classification"]["floor_id"] == "F6"
    re_read = ws_client.get("/api/workspace/vault/note", params={"path": "02_CASES/Finnley SVT.md"}).json()
    assert re_read["frontmatter"].get("highrise_floor") == "F6"
    assert "Cardiology plan linked from" in re_read["body"]

    # 5. Save iPhone ChatGPT High-Rise Blueprint into Obsidian
    bp = ws_client.post("/api/libbyhd/highrise/blueprint", json={
        "content": "## Floor 7 — Custom Roof Garden\n- Quiet planning deck",
    })
    assert bp.status_code == 200
    assert bp.json()["path"] == "00_HOME/HIGHRISE_BLUEPRINT.md"
    hr_after = ws_client.get("/api/libbyhd/highrise").json()
    assert hr_after["blueprint_path"] == "00_HOME/HIGHRISE_BLUEPRINT.md"

    # 6. Full recursive Drive + Zero-Copy Takeout ZIP Photo + CMH Diagnostic Ingestion -> Master TOC
    raw_dir = drive / "RAW_BACKUP_NOT_SOURCE_OF_TRUTH" / "nested_sub"
    raw_dir.mkdir(parents=True, exist_ok=True)
    (raw_dir / "rogers_copy.txt").write_text(
        "Rogers billing dispute call log — hold time 48 minutes.",
        encoding="utf-8",
    )
    (raw_dir / "finnley_unique_clinic_letter.txt").write_text(
        "Unique McMaster cardiology letter only found in backup cluster.",
        encoding="utf-8",
    )
    # Kellsie private file to verify Kellsie Private Wall exclusion on default Tier-1 USB export
    kellsie_dir = drive / "KELLSIE-MACBOOK"
    kellsie_dir.mkdir(parents=True, exist_ok=True)
    (kellsie_dir / "kellsie_private_note.txt").write_text("Private Kellsie note", encoding="utf-8")

    # Miniature Google Photos Takeout ZIP + CMH Diagnostic Image
    tdir = tmp_path / "takeout"
    tdir.mkdir(parents=True, exist_ok=True)
    tiny_png = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x02\x00\x00\x00\x90wS\xde"
    with zipfile.ZipFile(tdir / "takeout-20261130-test.zip", "w") as zf:
        zf.writestr("Takeout/Google Photos/Photos from 2026/Screenshot_ODSP.png", tiny_png)
        zf.writestr("Takeout/Google Photos/Photos from 2026/clip_family.mp4", b"fakevideo")
    cmh_dir = tmp_path / "cmh_diag"
    cmh_dir.mkdir(parents=True, exist_ok=True)
    (cmh_dir / "scan_001.jpg").write_bytes(b"\xff\xd8\xff\xe0testjpg")

    # Sample Otter.ai MP3 + iOS Audio Pipeline recording & transcript
    ga_dir = tmp_path / "gdrive_audio"
    ga_dir.mkdir(parents=True, exist_ok=True)
    (ga_dir / "ODSP_Call_Review.mp3").write_bytes(b"ID3fakeaudio")
    ap_ext = tmp_path / "audio_pipeline" / "01_extracted" / "MEDICAL"
    ap_tx = tmp_path / "audio_pipeline" / "02_transcripts"
    ap_ext.mkdir(parents=True, exist_ok=True)
    ap_tx.mkdir(parents=True, exist_ok=True)
    (ap_ext / "2026-03-03_Call_Heather_ODSP.m4a").write_bytes(b"fakem4a")
    (ap_tx / "2026-03-03_Call_Heather_ODSP.txt").write_text("Discussed ODSP supports and accommodation letter.", encoding="utf-8")

    ing = ws_client.post("/api/libbyhd/highrise/ingest").json()
    assert ing["ok"] is True
    assert ing["toc_markdown_path"] == "00_HOME/MASTER_TOC.md"
    assert ing["counts"]["drive_files"] >= 5
    assert ing["counts"]["photos"] == 2
    assert ing["counts"]["audio"] == 2
    assert ing["counts"]["videos"] == 1

    # Verify audio streams on demand via /api/libbyhd/media/preview
    toc_aud = ws_client.get("/api/libbyhd/toc", params={"source": "audio", "q": "ODSP_Call_Review"}).json()
    assert toc_aud["summary"]["filtered_total"] == 1
    assert toc_aud["items"][0]["floor_id"] == "F5"
    aud_r = ws_client.get("/api/libbyhd/media/preview", params={"path": toc_aud["items"][0]["path"]})
    assert aud_r.status_code == 200
    assert aud_r.content == b"ID3fakeaudio"

    # Verify zero-copy ZIP photo streams on demand via /api/libbyhd/media/preview
    toc_p = ws_client.get("/api/libbyhd/toc", params={"source": "photo", "q": "Screenshot_ODSP"}).json()
    assert toc_p["summary"]["filtered_total"] == 1
    assert toc_p["items"][0]["floor_id"] == "F1"
    prev_r = ws_client.get("/api/libbyhd/media/preview", params={"path": toc_p["items"][0]["path"]})
    assert prev_r.status_code == 200
    assert prev_r.content == tiny_png

    # CMH Diagnostic scan lands on F4 Diagnostic Imaging Cabinet
    toc_cmh = ws_client.get("/api/libbyhd/toc", params={"q": "scan_001.jpg"}).json()
    assert toc_cmh["items"][0]["floor_id"] == "F4"
    assert toc_cmh["items"][0]["space_id"] == "f4_imaging_cabinet"

    # Front Desk Master TOC search & basement filtering
    toc_all = ws_client.get("/api/libbyhd/toc", params={"q": "finnley_unique_clinic_letter"}).json()
    assert toc_all["ok"] is True
    assert toc_all["summary"]["filtered_total"] == 1
    assert toc_all["items"][0]["is_basement"] is True

    toc_upper = ws_client.get("/api/libbyhd/toc", params={"basement": "exclude"}).json()
    assert all(not it["is_basement"] for it in toc_upper["items"])

    # Surgical Cluster Audit detects exact duplicate + unique gem
    cl_uniq = ws_client.get("/api/libbyhd/highrise/clusters", params={
        "cluster": "RAW_BACKUP_NOT_SOURCE_OF_TRUTH",
        "mode": "unique_only",
    }).json()
    assert cl_uniq["ok"] is True
    assert cl_uniq["summary"]["duplicate_files"] >= 1
    gem = next(i for i in cl_uniq["items"] if i["name"] == "finnley_unique_clinic_letter.txt")
    assert gem["is_unique"] is True
    assert gem["suggested_floor_id"] == "F6"

    # Non-destructive promotion moves the unique gem from Basement B1 onto Floor 6 (#usb-canonical)
    pr = ws_client.post("/api/libbyhd/highrise/promote", json={
        "id": gem["id"],
        "floor_id": "F6",
        "space_id": "f6_finnley_office",
    })
    assert pr.status_code == 200
    assert pr.json()["floor_id"] == "F6"
    assert "usb-canonical" in pr.json()["tags"]
    assert (raw_dir / "finnley_unique_clinic_letter.txt").exists()

    # Tier-1 USB Bundle Exporter excludes Kellsie Private Suite by default!
    usb_dry = ws_client.post("/api/libbyhd/highrise/export-usb", json={
        "include_kellsie_private": False,
        "dry_run": True,
    }).json()
    assert usb_dry["ok"] is True
    assert usb_dry["excluded_kellsie_private"] >= 1
    assert usb_dry["file_count"] >= 3

    usb_real = ws_client.post("/api/libbyhd/highrise/export-usb", json={
        "include_kellsie_private": False,
        "dry_run": False,
    }).json()
    assert usb_real["ok"] is True
    assert (tmp_path / "usb_bundle" / "USB_BUNDLE_MANIFEST.md").exists()
    assert not any("kellsie_private_note" in p.name for p in (tmp_path / "usb_bundle").rglob("*"))



