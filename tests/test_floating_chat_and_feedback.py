"""Tests for Part 1 (floating chat widget auto-injection with CSP nonce),
Part 2 (on-screen agent action audit log + Approved Folders path-confined file tools),
and Part 3 (Flag button libby_feedback CRUD, screenshot saving under data/feedback/,
and Markdown export /api/libbyhd/feedback/export.md)."""

from __future__ import annotations

import base64
import io
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from core.database import Base
from routes.libbyhd_routes import setup_libbyhd_routes
from src.app_helpers import serve_html_with_nonce


def _sample_png_data_url() -> str:
    im = Image.new("RGB", (32, 24), color=(232, 178, 92))
    buf = io.BytesIO()
    im.save(buf, format="PNG")
    b64 = base64.b64encode(buf.getvalue()).decode("ascii")
    return f"data:image/png;base64,{b64}"


@pytest.fixture()
def feedback_env(tmp_path, monkeypatch):
    data_dir = tmp_path / "data"
    pdocs = data_dir / "personal_docs"
    pdocs.mkdir(parents=True)
    outside = tmp_path / "outside_secret"
    outside.mkdir(parents=True)
    (outside / "secret.txt").write_text("DO_NOT_READ", encoding="utf-8")

    db_file = tmp_path / "test_feedback.db"
    engine = create_engine(f"sqlite:///{db_file.as_posix()}", connect_args={"check_same_thread": False})
    TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    Base.metadata.create_all(bind=engine)

    monkeypatch.setenv("AUTH_ENABLED", "false")
    monkeypatch.setenv("LIBBYHD_DATA_DIR", str(data_dir))
    monkeypatch.setenv("LIBBYHD_PERSONAL_DOCS_DIR", str(pdocs))
    monkeypatch.setattr("routes.libbyhd_routes.SessionLocal", TestingSessionLocal)

    app = FastAPI()
    app.include_router(setup_libbyhd_routes())
    return {
        "client": TestClient(app),
        "data_dir": data_dir,
        "pdocs": pdocs,
        "outside": outside,
    }


def test_serve_html_with_nonce_injects_floating_widget_and_skips_login(tmp_path):
    page = tmp_path / "command.html"
    page.write_text("<html><head><title>Test</title></head><body><main>Hi</main></body></html>", encoding="utf-8")
    login = tmp_path / "login.html"
    login.write_text("<html><head></head><body>Login</body></html>", encoding="utf-8")

    fake_req = SimpleNamespace(state=SimpleNamespace(csp_nonce="nonce-abc123"))

    resp = serve_html_with_nonce(fake_req, str(page))
    body = resp.body.decode("utf-8")
    assert '/static/libby/chat-widget.css' in body
    assert 'nonce="nonce-abc123" src="/static/libby/chat-widget.js"' in body

    login_resp = serve_html_with_nonce(fake_req, str(login))
    assert '/static/libby/chat-widget.js' not in login_resp.body.decode("utf-8")


def test_approved_folders_file_tools_and_traversal_refusal(feedback_env):
    client = feedback_env["client"]
    pdocs = feedback_env["pdocs"]
    outside = feedback_env["outside"]

    # Default approved folders includes personal_docs
    af = client.get("/api/libbyhd/approved-folders").json()
    assert af["ok"] is True
    assert len(af["folders"]) == 1
    assert af["folders"][0].lower().endswith("personal_docs")

    # Write, read, list, and move inside approved folder
    w = client.post("/api/libbyhd/files/write", json={"path": "notes/test.md", "content": "Hello Libby"})
    assert w.status_code == 200

    rd = client.post("/api/libbyhd/files/read", json={"path": "notes/test.md"})
    assert rd.status_code == 200
    assert rd.json()["content"] == "Hello Libby"

    ls = client.post("/api/libbyhd/files/list", json={"path": "notes"})
    assert ls.status_code == 200
    assert any(e["name"] == "test.md" for e in ls.json()["entries"])

    mv = client.post("/api/libbyhd/files/move", json={"src": "notes/test.md", "dst": "notes/moved.md"})
    assert mv.status_code == 200
    assert (pdocs / "notes" / "moved.md").exists()

    # Refuse '..' traversal
    bad_dotdot = client.post("/api/libbyhd/files/read", json={"path": "../outside_secret/secret.txt"})
    assert bad_dotdot.status_code == 400

    # Refuse absolute path outside approved folders
    bad_outside = client.post("/api/libbyhd/files/read", json={"path": str(outside / "secret.txt")})
    assert bad_outside.status_code == 403

    # Refuse write outside approved folders
    bad_write = client.post("/api/libbyhd/files/write", json={"path": str(outside / "pwn.txt"), "content": "x"})
    assert bad_write.status_code == 403

    # Verify audit log recorded the file actions
    audit = client.get("/api/libbyhd/audit").json()["entries"]
    assert any(a["action"] == "agent:write_file" for a in audit)
    assert any(a["action"] == "agent:move_file" for a in audit)


def test_agent_action_audit_log_endpoint(feedback_env):
    client = feedback_env["client"]
    r = client.post("/api/libbyhd/agent-actions/log", json={
        "page": "/home",
        "action": "click",
        "target": "Re-index MyDrive_docs",
        "result": "clicked",
    })
    assert r.status_code == 200
    body = r.json()
    assert body["action"] == "click"
    assert body["page"] == "/home"

    audit = client.get("/api/libbyhd/audit").json()["entries"]
    assert any(a["action"] == "agent:click" and "Re-index MyDrive_docs" in a["reason"] for a in audit)


def test_feedback_flag_create_screenshot_export_and_status_update(feedback_env):
    client = feedback_env["client"]
    data_dir = feedback_env["data_dir"]

    # Create a flag with screenshot
    create = client.post("/api/libbyhd/feedback", json={
        "page_route": "/libbyhd#care",
        "selector": '[data-libby-id="cmd-tab-care"]',
        "libby_id": "cmd-tab-care",
        "element_text": "Callum vs. Finnley Care",
        "viewport": "1280x800",
        "note": "Make the feed timer button larger on iPad",
        "kind": "Change",
        "screenshot_data_url": _sample_png_data_url(),
    })
    assert create.status_code == 200
    item = create.json()["item"]
    fid = item["id"]
    assert item["status"] == "Open"
    assert item["kind"] == "Change"
    assert item["screenshot_path"].endswith(".png")
    assert (data_dir / "feedback" / item["screenshot_path"]).exists()

    # Fetch saved screenshot
    shot = client.get(f"/api/libbyhd/feedback/screenshot/{fid}")
    assert shot.status_code == 200
    assert shot.headers["content-type"].startswith("image/")

    # List open flags
    listed = client.get("/api/libbyhd/feedback?status=open").json()["items"]
    assert len(listed) == 1
    assert listed[0]["id"] == fid

    # Export open flags as Markdown for Claude & Gemini
    md_resp = client.get("/api/libbyhd/feedback/export.md")
    assert md_resp.status_code == 200
    md = md_resp.text
    assert fid in md
    assert "/libbyhd#care" in md
    assert "Make the feed timer button larger on iPad" in md
    assert "cmd-tab-care" in md

    # Update status to Done with resolved_by note
    upd = client.patch(f"/api/libbyhd/feedback/{fid}", json={
        "status": "Done",
        "resolved_by": "Claude — increased button padding in commit abc123",
    })
    assert upd.status_code == 200
    assert upd.json()["item"]["status"] == "Done"
    assert "Claude" in upd.json()["item"]["resolved_by"]

    # Open export now shows no open flags
    md_after = client.get("/api/libbyhd/feedback/export.md").text
    assert "No open flags right now" in md_after


def test_personal_docs_skips_damaged_files_instead_of_crashing(tmp_path):
    from src.personal_docs import load_personal_index

    (tmp_path / "good.md").write_text("# Valid Note\nFinnley care log preserved.", encoding="utf-8")
    (tmp_path / "broken.pdf").write_bytes(b"%PDF-1.4\x00CORRUPT_TRUNCATED_BYTES")
    (tmp_path / "broken.docx").write_bytes(b"PK\x03\x04NOT_A_REAL_DOCX_ZIP")
    (tmp_path / "broken.doc").write_bytes(b"\xd0\xcf\x11\xe0BROKEN_LEGACY_DOC")

    indexed = load_personal_index(str(tmp_path))
    names = {f["name"] for f in indexed}
    assert "good.md" in names
    good_entry = next(f for f in indexed if f["name"] == "good.md")
    assert any("Finnley care log" in ch for ch in good_entry["chunks"])


def test_chat_transcript_audit_logger_saves_jsonl_and_markdown(feedback_env, tmp_path, monkeypatch):
    tdir = tmp_path / "MyDrive_docs" / "LibbyHD" / "chat_transcripts"
    monkeypatch.setenv("LIBBYHD_TRANSCRIPTS_DIR", str(tdir))
    client = feedback_env["client"]

    r = client.post("/api/libbyhd/chat-transcript", json={
        "user_message": "are you functioning",
        "assistant_reply": "Yes — connected and ready.",
        "session_id": "sess-001",
        "model": "qwen2.5",
        "page_route": "/home",
        "status": "ok",
        "latency_ms": 420,
    })
    assert r.status_code == 200
    body = r.json()
    assert body["ok"] is True

    listing = client.get("/api/libbyhd/chat-transcripts").json()
    assert listing["ok"] is True
    assert len(listing["files"]) == 1
    md_text = (tdir / listing["files"][0]["name"]).read_text(encoding="utf-8")
    assert "are you functioning" in md_text
    assert "Yes — connected and ready." in md_text


