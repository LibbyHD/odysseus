"""API routes for the Unified Libby Workspace (Obsidian Vault + Google Drive + Agentic Chat Controller)."""

from __future__ import annotations

import logging
import mimetypes
from typing import Optional

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import FileResponse

from core.database import SessionLocal
from src.auth_helpers import _auth_disabled, require_user
from services.libby_workspace import (
    _safe_resolve,
    append_vault_note,
    build_connected_mindmap,
    build_obsidian_graph,
    get_drive_root,
    list_drive_cloud,
    list_drive_local,
    list_vault_tree,
    preview_drive_local,
    read_vault_note,
    run_workspace_chat,
    save_vault_note,
    search_vault,
)

logger = logging.getLogger(__name__)


def _caller(request: Request) -> Optional[str]:
    if _auth_disabled():
        return None
    user = require_user(request)
    return user if user else None


def setup_workspace_routes() -> APIRouter:
    router = APIRouter(prefix="/api/workspace", tags=["libby-workspace"])

    # ---------------- Obsidian Vault ----------------

    @router.get("/vault/tree")
    async def api_vault_tree(request: Request):
        _caller(request)
        return list_vault_tree()

    @router.get("/vault/note")
    async def api_vault_read(request: Request, path: str = Query(...)):
        _caller(request)
        try:
            return read_vault_note(path)
        except FileNotFoundError as exc:
            raise HTTPException(404, str(exc))
        except ValueError as exc:
            raise HTTPException(400, str(exc))

    @router.put("/vault/note")
    async def api_vault_save(request: Request):
        _caller(request)
        data = await request.json()
        path = str(data.get("path") or "").strip()
        content = str(data.get("content") or "")
        create_only = bool(data.get("create_only", False))
        try:
            return save_vault_note(path, content, create_only=create_only)
        except ValueError as exc:
            raise HTTPException(400, str(exc))

    @router.post("/vault/append")
    async def api_vault_append(request: Request):
        _caller(request)
        data = await request.json()
        path = str(data.get("path") or "").strip()
        text = str(data.get("text") or "").strip()
        heading = (data.get("heading") or "").strip() or None
        if not path or not text:
            raise HTTPException(400, "Both path and text are required.")
        try:
            return append_vault_note(path, text, heading=heading)
        except ValueError as exc:
            raise HTTPException(400, str(exc))

    @router.get("/vault/search")
    async def api_vault_search(request: Request, q: str = Query(""), limit: int = Query(25, ge=1, le=100)):
        _caller(request)
        return {"ok": True, "query": q, "results": search_vault(q, limit=limit)}

    @router.get("/vault/graph")
    async def api_vault_graph(request: Request, focus: Optional[str] = Query(None)):
        _caller(request)
        return build_obsidian_graph(focus=focus)

    @router.get("/mindmap")
    async def api_connected_mindmap(
        request: Request,
        focus: Optional[str] = Query(None),
        include_all: bool = Query(False),
    ):
        user = _caller(request)
        db = SessionLocal()
        try:
            return build_connected_mindmap(db, user, focus=focus, include_all_notes=include_all)
        finally:
            db.close()

    # ---------------- Google Drive (Synced MyDrive_docs + Live OAuth) ----------------

    @router.get("/drive/list")
    async def api_drive_list(
        request: Request,
        root: str = Query("local"),
        path: str = Query(""),
        q: str = Query(""),
        limit: int = Query(120, ge=1, le=300),
    ):
        user = _caller(request)
        if root == "cloud":
            db = SessionLocal()
            try:
                return list_drive_cloud(db, user, query=q, limit=min(limit, 50))
            finally:
                db.close()
        try:
            return list_drive_local(rel_path=path, query=q, limit=limit)
        except FileNotFoundError as exc:
            raise HTTPException(404, str(exc))
        except ValueError as exc:
            raise HTTPException(400, str(exc))

    @router.get("/drive/preview")
    async def api_drive_preview(request: Request, path: str = Query(...)):
        _caller(request)
        try:
            return preview_drive_local(path)
        except FileNotFoundError as exc:
            raise HTTPException(404, str(exc))
        except ValueError as exc:
            raise HTTPException(400, str(exc))

    @router.get("/drive/raw")
    async def api_drive_raw(request: Request, path: str = Query(...)):
        _caller(request)
        drive_root = get_drive_root()
        if not drive_root:
            raise HTTPException(404, "MyDrive_docs root not found")
        try:
            target = _safe_resolve(drive_root, path)
        except ValueError as exc:
            raise HTTPException(400, str(exc))
        if not target.exists() or not target.is_file():
            raise HTTPException(404, "File not found")
        mime, _ = mimetypes.guess_type(target.name)
        return FileResponse(str(target), media_type=mime or "application/octet-stream", filename=target.name)

    # ---------------- Agentic Workspace Chat Controller ----------------

    @router.post("/chat")
    async def api_workspace_chat(request: Request):
        user = _caller(request)
        data = await request.json()
        message = str(data.get("message") or "").strip()
        active_context = data.get("active_context") or {}
        if not message:
            raise HTTPException(400, "Message is required.")
        db = SessionLocal()
        try:
            return run_workspace_chat(db, user, message, active_context=active_context)
        except ValueError as exc:
            raise HTTPException(400, str(exc))
        finally:
            db.close()

    return router
