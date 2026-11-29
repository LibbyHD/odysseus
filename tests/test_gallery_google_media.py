"""End-to-end tests for Gallery Google Photos Picker, Google Drive Bridge,
Google Takeout, Immich Connector, OCR/Semantic Search, and Public Share Links."""

from __future__ import annotations

import io
import json
import zipfile
from datetime import datetime, timedelta

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from core.database import Base, GalleryAlbum, GalleryImage, GalleryShare
from routes.gallery_media_routes import setup_gallery_media_routes
from routes.gallery_routes import setup_gallery_routes
import services.google_media as gm


def _make_png_bytes(color=(40, 120, 220), size=(64, 48)) -> bytes:
    im = Image.new("RGB", size, color=color)
    buf = io.BytesIO()
    im.save(buf, format="PNG")
    return buf.getvalue()


@pytest.fixture()
def gallery_env(tmp_path, monkeypatch):
    """Isolated SQLite DB + isolated image directory + TestClient."""
    db_file = tmp_path / "test_gallery.db"
    img_dir = tmp_path / "generated_images"
    img_dir.mkdir(parents=True, exist_ok=True)

    engine = create_engine(f"sqlite:///{db_file.as_posix()}", connect_args={"check_same_thread": False})
    TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    Base.metadata.create_all(bind=engine)

    # Patch SessionLocal and gallery storage dir in all relevant modules
    monkeypatch.setattr("routes.gallery_media_routes.SessionLocal", TestingSessionLocal)
    monkeypatch.setattr("routes.gallery_routes.SessionLocal", TestingSessionLocal)
    monkeypatch.setattr("services.google_media.get_gallery_dir", lambda: img_dir)
    monkeypatch.setattr("routes.gallery_media_routes.get_gallery_dir", lambda: img_dir)

    # Deterministic lightweight fake embeddings so tests don't need model downloads
    def _fake_embed(text: str):
        t = (text or "").lower()
        return [
            1.0 if any(k in t for k in ("receipt", "invoice", "clinic", "medical", "doctor")) else 0.0,
            1.0 if any(k in t for k in ("beach", "sunset", "ocean", "vacation")) else 0.0,
            1.0 if any(k in t for k in ("cat", "dog", "pet", "puppy")) else 0.0,
            0.1,
        ]

    monkeypatch.setattr(gm, "compute_text_embedding", _fake_embed)

    app = FastAPI()
    current_user = {"name": "alice"}

    @app.middleware("http")
    async def _inject_user(request, call_next):
        if not request.url.path.startswith(("/share/gallery", "/api/share/gallery")):
            request.state.current_user = current_user["name"]
        return await call_next(request)

    # Same order as app.py: gallery_media_routes BEFORE gallery_routes
    app.include_router(setup_gallery_media_routes())
    app.include_router(setup_gallery_routes())

    client = TestClient(app)
    return {
        "client": client,
        "db_factory": TestingSessionLocal,
        "img_dir": img_dir,
        "tmp_path": tmp_path,
        "current_user": current_user,
    }


def test_takeout_zip_and_folder_import_with_sidecars_and_albums(gallery_env):
    client = gallery_env["client"]
    tmp_path = gallery_env["tmp_path"]

    # Build a realistic Google Takeout .zip with JSON sidecar + album folder
    zip_buf = io.BytesIO()
    png_a = _make_png_bytes((200, 50, 50))
    sidecar = {
        "title": "clinic_letter.png",
        "description": "Neurology referral letter from clinic",
        "photoTakenTime": {"timestamp": "1735689600"},  # 2025-01-01T00:00:00Z
        "geoData": {"latitude": 43.4643, "longitude": -80.5204},
        "people": [{"name": "Dr Smith"}],
    }
    with zipfile.ZipFile(zip_buf, "w") as zf:
        zf.writestr("Takeout/Google Photos/Medical Docs/clinic_letter.png", png_a)
        zf.writestr("Takeout/Google Photos/Medical Docs/clinic_letter.png.supplemental-metadata.json", json.dumps(sidecar))

    res = client.post(
        "/api/gallery/takeout/import-zip",
        files={"file": ("takeout.zip", zip_buf.getvalue(), "application/zip")},
        data={"auto_albums": "true", "run_ocr": "false", "run_embed": "true"},
    )
    assert res.status_code == 200
    body = res.json()
    assert body["ok"] is True
    assert body["imported"] == 1
    assert body["albums_created"] == 1

    # Re-importing the exact same zip skips duplicates
    res_dup = client.post(
        "/api/gallery/takeout/import-zip",
        files={"file": ("takeout.zip", zip_buf.getvalue(), "application/zip")},
    )
    assert res_dup.status_code == 200
    assert res_dup.json()["duplicates"] == 1
    assert res_dup.json()["imported"] == 0

    # Verify album + metadata + semantic search via /api/gallery/library
    albs = client.get("/api/gallery/albums").json()["albums"]
    assert any(a["name"] == "Medical Docs" and a["count"] == 1 for a in albs)

    lib = client.get("/api/gallery/library", params={"search": "doctor invoice", "search_mode": "semantic"}).json()
    assert lib["total"] == 1
    item = lib["items"][0]
    assert item["source"] == "google_takeout"
    assert "Dr Smith" in item["tags"]
    assert item["gps"]["lat"] == "43.464300"
    assert item["taken_at"].startswith("2025-01-01")

    # Also test local folder Takeout import
    takeout_dir = tmp_path / "local_takeout" / "Beach Trip"
    takeout_dir.mkdir(parents=True)
    (takeout_dir / "sunset.png").write_bytes(_make_png_bytes((255, 160, 40)))
    (takeout_dir / "sunset.png.json").write_text(json.dumps({
        "title": "sunset.png",
        "description": "Ocean sunset at the beach",
    }), encoding="utf-8")

    res_folder = client.post(
        "/api/gallery/takeout/import-folder",
        json={"folder_path": str(tmp_path / "local_takeout"), "auto_albums": True, "run_embed": True},
    )
    assert res_folder.status_code == 200
    assert res_folder.json()["imported"] == 1

    # Semantic search distinguishes beach vs medical
    beach_res = client.get("/api/gallery/library", params={"search": "vacation ocean", "search_mode": "semantic"}).json()
    assert beach_res["total"] == 1
    assert "sunset" in beach_res["items"][0]["prompt"].lower()


def test_ocr_text_search_and_single_ocr_endpoint(gallery_env, monkeypatch):
    client = gallery_env["client"]
    db = gallery_env["db_factory"]()
    png = _make_png_bytes((10, 20, 30))
    ing = gm.ingest_gallery_bytes(db, "alice", png, "scan01.png", source="local", run_embed=True)
    db.commit()
    db.close()

    monkeypatch.setattr("routes.gallery_media_routes.extract_ocr_text", lambda b: "OBIA Intake Form Ref #88412")
    ocr_res = client.post(f"/api/gallery/{ing['id']}/ocr")
    assert ocr_res.status_code == 200
    assert "OBIA Intake Form" in ocr_res.json()["ocr_text"]

    # Searching by OCR text finds the photo in keyword and hybrid modes
    found = client.get("/api/gallery/library", params={"search": "88412", "search_mode": "keyword"}).json()
    assert found["total"] == 1
    assert found["items"][0]["id"] == ing["id"]
    assert "OBIA Intake Form" in found["items"][0]["ocr_text"]


def test_google_photos_picker_and_drive_bridge_endpoints(gallery_env, monkeypatch):
    client = gallery_env["client"]

    # Configure Google OAuth credentials in encrypted storage
    cfg_res = client.post(
        "/api/gallery/google/config",
        json={"client_id": "test-cid.apps.googleusercontent.com", "client_secret": "test-secret"},
    )
    assert cfg_res.status_code == 200
    assert cfg_res.json()["configured"] is True

    # Mock valid Google access token & upstream API calls
    async def _fake_token(db, owner):
        return "fake-google-token"

    monkeypatch.setattr("routes.gallery_media_routes.get_valid_google_access_token", _fake_token)

    async def _fake_create_picker(tok, max_item_count=None):
        return {"id": "sess-123", "pickerUri": "https://photospicker.google.com/s/sess-123", "pollingConfig": {}}

    async def _fake_poll_picker(tok, sid):
        return {"id": sid, "mediaItemsSet": True}

    async def _fake_import_picker(db, owner, tok, sid, **kwargs):
        res = gm.ingest_gallery_bytes(
            db, owner, _make_png_bytes((90, 200, 110)), "picked_photo.png",
            source="google_photos", external_id="gp-item-1", run_embed=True,
        )
        db.commit()
        return {"ok": True, "total_selected": 1, "imported": 1, "duplicates": 0, "errors": [], "image_ids": [res["id"]]}

    monkeypatch.setattr("routes.gallery_media_routes.create_picker_session", _fake_create_picker)
    monkeypatch.setattr("routes.gallery_media_routes.get_picker_session", _fake_poll_picker)
    monkeypatch.setattr("routes.gallery_media_routes.import_picker_session", _fake_import_picker)

    # Pathway 1: Picker create -> poll -> import
    s = client.post("/api/gallery/google-photos/picker/session", json={}).json()
    assert s["ok"] is True
    assert s["session_id"] == "sess-123"

    polled = client.get("/api/gallery/google-photos/picker/session/sess-123").json()
    assert polled["media_items_set"] is True

    imp = client.post("/api/gallery/google-photos/picker/session/sess-123/import", json={}).json()
    assert imp["imported"] == 1
    picked_id = imp["image_ids"][0]

    # Pathway 3: Google Drive list & upload-to-share
    async def _fake_drive_list(tok, **kwargs):
        return [{"id": "drv-1", "name": "scan.jpg", "mimeType": "image/jpeg", "webViewLink": "https://drive.google.com/file/d/drv-1/view"}]

    async def _fake_drive_upload(tok, filename, content, mime_type, folder_id=None, make_public=False):
        return {
            "ok": True,
            "file_id": "drv-up-1",
            "name": filename,
            "web_view_link": "https://drive.google.com/file/d/drv-up-1/view",
            "shared_anyone": make_public,
        }

    monkeypatch.setattr("routes.gallery_media_routes.drive_list_files", _fake_drive_list)
    monkeypatch.setattr("routes.gallery_media_routes.drive_upload_gallery_image", _fake_drive_upload)

    files_res = client.get("/api/gallery/drive/files", params={"q": "scan"}).json()
    assert files_res["ok"] is True
    assert files_res["files"][0]["id"] == "drv-1"

    up_res = client.post("/api/gallery/drive/upload", json={"image_ids": [picked_id], "make_public": True}).json()
    assert up_res["ok"] is True
    assert up_res["uploaded"][0]["shared_anyone"] is True
    assert "drive.google.com" in up_res["uploaded"][0]["web_view_link"]


def test_immich_connector_config_search_and_share(gallery_env, monkeypatch):
    client = gallery_env["client"]

    save = client.post(
        "/api/gallery/immich/config",
        json={"base_url": "http://immich.local:2283", "api_key": "immich-secret-key"},
    )
    assert save.status_code == 200
    assert save.json()["configured"] is True

    async def _fake_search(base_url, api_key, query="", size=36):
        return [{"id": "asset-99", "filename": "puppy.jpg", "type": "IMAGE", "thumbnail_url": "/api/gallery/immich/thumbnail/asset-99"}]

    async def _fake_share(base_url, api_key, asset_ids, **kwargs):
        return {"ok": True, "id": "sh-1", "key": "abc123", "url": f"{base_url}/share/abc123"}

    monkeypatch.setattr("routes.gallery_media_routes.immich_search", _fake_search)
    monkeypatch.setattr("routes.gallery_media_routes.immich_create_shared_link", _fake_share)

    sr = client.get("/api/gallery/immich/search", params={"q": "puppy"}).json()
    assert sr["ok"] is True
    assert sr["items"][0]["id"] == "asset-99"

    sh = client.post("/api/gallery/immich/share", json={"asset_ids": ["asset-99"]}).json()
    assert sh["ok"] is True
    assert sh["url"] == "http://immich.local:2283/share/abc123"


def test_public_and_password_protected_gallery_shares(gallery_env):
    client = gallery_env["client"]
    db = gallery_env["db_factory"]()

    img1 = gm.ingest_gallery_bytes(db, "alice", _make_png_bytes((10, 10, 200)), "photo1.png", source="local")
    img2 = gm.ingest_gallery_bytes(db, "alice", _make_png_bytes((20, 200, 10)), "photo2.png", source="local")
    secret_img = gm.ingest_gallery_bytes(db, "alice", _make_png_bytes((200, 20, 20)), "private.png", source="local")
    db.commit()
    db.close()

    # Create password-protected share for img1 + img2 (NOT secret_img)
    create_res = client.post(
        "/api/gallery/shares",
        json={
            "image_ids": [img1["id"], img2["id"]],
            "title": "Case Packet Photos",
            "password": "my-secret-pass",
            "allow_download": True,
            "expires_hours": 24,
        },
    )
    assert create_res.status_code == 200
    share = create_res.json()["share"]
    token = share["token"]
    assert share["has_password"] is True
    assert share["item_count"] == 2

    # Unauthenticated visitor sees locked state and cannot download media yet
    locked_data = client.get(f"/api/share/gallery/{token}/data").json()
    assert locked_data["locked"] is True
    assert client.get(f"/api/share/gallery/{token}/media/{img1['id']}").status_code == 403

    # Wrong password rejected
    bad_pw = client.post(f"/api/share/gallery/{token}/unlock", json={"password": "wrong"})
    assert bad_pw.status_code == 403

    # Correct password unlocks via signed cookie
    good_pw = client.post(f"/api/share/gallery/{token}/unlock", json={"password": "my-secret-pass"})
    assert good_pw.status_code == 200

    unlocked_data = client.get(f"/api/share/gallery/{token}/data").json()
    assert unlocked_data["locked"] is False
    assert len(unlocked_data["items"]) == 2

    # Public HTML viewer renders and increments view count
    html_res = client.get(f"/share/gallery/{token}")
    assert html_res.status_code == 200
    assert "Case Packet Photos" in html_res.text

    # Authorized image serves bytes; unrelated private image returns 404!
    media_ok = client.get(f"/api/share/gallery/{token}/media/{img1['id']}")
    assert media_ok.status_code == 200
    assert media_ok.headers["content-type"] == "image/png"
    assert client.get(f"/api/share/gallery/{token}/media/{secret_img['id']}").status_code == 404

    # ZIP download contains both shared files
    zip_res = client.get(f"/api/share/gallery/{token}/zip")
    assert zip_res.status_code == 200
    with zipfile.ZipFile(io.BytesIO(zip_res.content), "r") as zf:
        assert len(zf.namelist()) == 2

    # Revoke share -> immediately returns 404
    rev = client.delete(f"/api/gallery/shares/{share['id']}")
    assert rev.status_code == 200
    assert client.get(f"/api/share/gallery/{token}/data").status_code == 404
