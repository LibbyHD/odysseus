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

