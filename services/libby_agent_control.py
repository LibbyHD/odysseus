"""LibbyHD Part 2 & Part 3 backend service:
- Approved Folders allow-list & strict path-confined file tools (list_dir, read_file, write_file, move_file)
- Agent on-screen action audit logging into libby_audit_logs
- Feedback / Flag capture (libby_feedback), screenshot persistence under data/feedback/,
  and Markdown export (/api/libbyhd/feedback/export.md) for Claude & Gemini.
"""

from __future__ import annotations

import base64
import json
import logging
import os
import re
import shutil
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

from core.database import LibbyAuditLog, LibbyFeedback
from services.libbyhd_service import _write_audit

logger = logging.getLogger(__name__)

VALID_FEEDBACK_KINDS = ("Bug", "Change", "Idea")
VALID_FEEDBACK_STATUSES = ("Open", "In progress", "Done", "Won't do")

_STATUS_CANON = {
    "open": "Open",
    "in progress": "In progress",
    "in_progress": "In progress",
    "done": "Done",
    "won't do": "Won't do",
    "wont do": "Won't do",
    "wont_do": "Won't do",
}

_KIND_CANON = {
    "bug": "Bug",
    "change": "Change",
    "idea": "Idea",
}


# ---------------------------------------------------------------------------
# Data Directories (Overridable via env for isolated tests)
# ---------------------------------------------------------------------------

def get_data_dir() -> Path:
    override = (os.getenv("LIBBYHD_DATA_DIR") or os.getenv("ODYSSEUS_DATA_DIR") or "").strip()
    if override:
        return Path(override)
    try:
        from core.constants import DATA_DIR
        return Path(DATA_DIR)
    except Exception:
        return Path("data")


def get_feedback_dir() -> Path:
    d = get_data_dir() / "feedback"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _approved_folders_config_path() -> Path:
    d = get_data_dir()
    d.mkdir(parents=True, exist_ok=True)
    return d / "libby_approved_folders.json"


def _default_personal_docs_dir() -> Path:
    override = (os.getenv("LIBBYHD_PERSONAL_DOCS_DIR") or "").strip()
    if override:
        return Path(override)
    return get_data_dir() / "personal_docs"


# ---------------------------------------------------------------------------
# Part 2: Approved Folders Allow-List & Strict Path-Confined File Tools
# ---------------------------------------------------------------------------

def get_approved_folders() -> List[str]:
    """Return resolved approved folder paths (always includes personal_docs by default)."""
    cfg = _approved_folders_config_path()
    default_dir = _default_personal_docs_dir()
    default_dir.mkdir(parents=True, exist_ok=True)
    default_real = os.path.realpath(str(default_dir))

    folders: List[str] = []
    if cfg.exists():
        try:
            raw = json.loads(cfg.read_text(encoding="utf-8"))
            if isinstance(raw, list):
                for item in raw:
                    s = str(item or "").strip()
                    if s:
                        folders.append(os.path.realpath(s))
        except Exception as exc:
            logger.warning("Failed reading approved folders config: %s", exc)

    if not folders:
        folders = [default_real]
    elif default_real not in folders:
        # Ensure personal_docs remains available unless explicitly empty-check failed
        pass

    # Deduplicate preserving order
    seen = set()
    unique: List[str] = []
    for f in folders:
        key = os.path.normcase(f)
        if key not in seen:
            seen.add(key)
            unique.append(f)
    return unique


def save_approved_folders(folders: List[str]) -> List[str]:
    """Persist approved folders allow-list; reject non-existent or relative traversal paths."""
    cleaned: List[str] = []
    seen = set()
    for raw in folders:
        s = str(raw or "").strip()
        if not s:
            continue
        if ".." in Path(s).parts:
            raise ValueError(f"Refusing path containing '..': {s}")
        real = os.path.realpath(s)
        if not os.path.isdir(real):
            raise ValueError(f"Approved folder does not exist or is not a directory: {s}")
        key = os.path.normcase(real)
        if key not in seen:
            seen.add(key)
            cleaned.append(real)
    cfg = _approved_folders_config_path()
    cfg.write_text(json.dumps(cleaned, indent=2), encoding="utf-8")
    return cleaned


def _is_within_dir(candidate_real: str, root_real: str) -> bool:
    try:
        cand_norm = os.path.normcase(candidate_real)
        root_norm = os.path.normcase(root_real)
        return os.path.commonpath([cand_norm, root_norm]) == root_norm
    except ValueError:
        # Different drives on Windows
        return False


def resolve_approved_path(user_path: str, *, allow_nonexistent_leaf: bool = False) -> Path:
    """Resolve user_path strictly within Settings -> Approved folders.

    - Refuses any '..' path component.
    - Resolves symlinks via os.path.realpath on the path (or existing parent for new files).
    - Refuses any target that leaves the approved folders allow-list.
    """
    raw = str(user_path or "").strip()
    if not raw:
        raise ValueError("Path is required.")

    # Refuse explicit '..' traversal components before resolving
    norm_parts = Path(raw.replace("\\", "/")).parts
    if ".." in norm_parts:
        raise ValueError("Path traversal ('..') is not allowed.")

    approved = get_approved_folders()
    if not approved:
        raise ValueError("No approved folders configured.")

    p = Path(raw)
    if not p.is_absolute():
        # Resolve relative paths against the first approved folder (personal_docs by default)
        p = Path(approved[0]) / p

    # Resolve symlinks strictly: if leaf doesn't exist yet (write/move dest), resolve existing ancestor
    if p.exists() or p.is_symlink():
        real_str = os.path.realpath(str(p))
    elif allow_nonexistent_leaf:
        # Walk up to nearest existing ancestor to catch symlinked parent dirs
        cur = p
        tail_parts: List[str] = []
        while not cur.exists() and not cur.is_symlink():
            if cur.parent == cur:
                break
            tail_parts.append(cur.name)
            cur = cur.parent
        base_real = Path(os.path.realpath(str(cur)))
        for part in reversed(tail_parts):
            base_real = base_real / part
        real_str = os.path.normpath(str(base_real))
    else:
        raise FileNotFoundError(f"Path not found: {raw}")

    if not any(_is_within_dir(real_str, root) for root in approved):
        raise PermissionError("Path is outside Settings -> Approved folders.")

    return Path(real_str)


def agent_list_dir(db, owner: Optional[str], path: str = "") -> Dict[str, Any]:
    approved = get_approved_folders()
    target = Path(approved[0]) if not (path or "").strip() else resolve_approved_path(path)
    if not target.is_dir():
        raise ValueError("Target is not a directory.")

    entries: List[Dict[str, Any]] = []
    for child in sorted(target.iterdir(), key=lambda x: (not x.is_dir(), x.name.lower())):
        if child.name.startswith("."):
            continue
        # Skip symlinks that escape approved folders
        child_real = os.path.realpath(str(child))
        if not any(_is_within_dir(child_real, root) for root in approved):
            continue
        try:
            st = child.stat()
            size = 0 if child.is_dir() else st.st_size
            mtime = datetime.fromtimestamp(st.st_mtime).isoformat()
        except Exception:
            size, mtime = 0, None
        entries.append({
            "name": child.name,
            "path": str(child),
            "type": "dir" if child.is_dir() else "file",
            "size": size,
            "modified_at": mtime,
        })

    log_agent_action(db, owner, page="files", action="list_dir", target=str(target), result=f"listed {len(entries)} entries")
    return {"ok": True, "path": str(target), "entries": entries[:200]}


def agent_read_file(db, owner: Optional[str], path: str, *, max_chars: int = 50000) -> Dict[str, Any]:
    target = resolve_approved_path(path)
    if not target.is_file():
        raise ValueError("Target is not a file.")
    content = target.read_text(encoding="utf-8", errors="replace")[:max_chars]
    log_agent_action(db, owner, page="files", action="read_file", target=str(target), result=f"read {len(content)} chars")
    return {"ok": True, "path": str(target), "content": content, "truncated": len(content) >= max_chars}


def agent_write_file(db, owner: Optional[str], path: str, content: str) -> Dict[str, Any]:
    target = resolve_approved_path(path, allow_nonexistent_leaf=True)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")
    log_agent_action(db, owner, page="files", action="write_file", target=str(target), result=f"wrote {len(content)} chars")
    return {"ok": True, "path": str(target), "bytes": len(content.encode("utf-8"))}


def agent_move_file(db, owner: Optional[str], src_path: str, dst_path: str) -> Dict[str, Any]:
    src = resolve_approved_path(src_path)
    dst = resolve_approved_path(dst_path, allow_nonexistent_leaf=True)
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(src), str(dst))
    log_agent_action(db, owner, page="files", action="move_file", target=f"{src} -> {dst}", result="moved")
    return {"ok": True, "src": str(src), "dst": str(dst)}


# ---------------------------------------------------------------------------
# Part 2: On-Screen Agent Action Audit Logger (writes to libby_audit_logs)
# ---------------------------------------------------------------------------

def log_agent_action(
    db,
    owner: Optional[str],
    *,
    page: str,
    action: str,
    target: str,
    result: str = "ok",
    actor: str = "LibbyAgent",
    extra: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    meta = {
        "time": datetime.utcnow().isoformat() + "Z",
        "page": (page or "")[:200],
        "action": (action or "")[:64],
        "target": (target or "")[:300],
        "result": (result or "")[:300],
        **(extra or {}),
    }
    _write_audit(
        db,
        owner,
        target_type="agent_action",
        target_id=(target or page or action or "page")[:128],
        action=f"agent:{action}",
        actor=actor,
        reason=f"[{page}] {action} -> {target}: {result}",
        meta=meta,
    )
    db.commit()
    return {
        "ok": True,
        "time": meta["time"],
        "page": meta["page"],
        "action": meta["action"],
        "target": meta["target"],
        "result": meta["result"],
    }


# ---------------------------------------------------------------------------
# Part 3: Feedback / Flag Storage, Screenshots & Markdown Export
# ---------------------------------------------------------------------------

def _canon_kind(raw: Optional[str]) -> str:
    val = _KIND_CANON.get((raw or "").strip().lower())
    return val or "Bug"


def _canon_status(raw: Optional[str]) -> str:
    val = _STATUS_CANON.get((raw or "").strip().lower())
    if not val:
        raise ValueError(f"Invalid feedback status '{raw}'. Allowed: {', '.join(VALID_FEEDBACK_STATUSES)}")
    return val


def _save_screenshot_data_url(feedback_id: str, data_url: Optional[str]) -> Optional[str]:
    if not data_url or not isinstance(data_url, str):
        return None
    m = re.match(r"^data:image/(png|jpeg|jpg|webp);base64,(.+)$", data_url.strip(), re.S | re.I)
    if not m:
        return None
    ext = m.group(1).lower()
    if ext == "jpeg":
        ext = "jpg"
    raw_b64 = m.group(2)
    try:
        img_bytes = base64.b64decode(raw_b64, validate=False)
    except Exception:
        return None
    if not img_bytes or len(img_bytes) > 8 * 1024 * 1024:
        return None
    out_dir = get_feedback_dir()
    filename = f"{feedback_id}.{ext}"
    out_path = out_dir / filename
    out_path.write_bytes(img_bytes)
    return filename


def feedback_to_dict(fb: LibbyFeedback) -> Dict[str, Any]:
    return {
        "id": fb.id,
        "page_route": fb.page_route,
        "selector": fb.selector or "",
        "libby_id": fb.libby_id or "",
        "element_text": fb.element_text or "",
        "screenshot_path": fb.screenshot_path or "",
        "screenshot_url": f"/api/libbyhd/feedback/screenshot/{fb.id}" if fb.screenshot_path else None,
        "viewport": fb.viewport or "",
        "note": fb.note,
        "kind": fb.kind,
        "status": fb.status,
        "resolved_by": fb.resolved_by or "",
        "created_at": fb.created_at.isoformat() if fb.created_at else None,
        "updated_at": fb.updated_at.isoformat() if fb.updated_at else None,
    }


def create_feedback_item(db, owner: Optional[str], payload: Dict[str, Any]) -> Dict[str, Any]:
    note = str(payload.get("note") or "").strip()
    if not note:
        raise ValueError("Feedback note is required.")

    fid = f"FLG-{datetime.utcnow().strftime('%Y%m%d')}-{uuid.uuid4().hex[:6].upper()}"
    screenshot_file = _save_screenshot_data_url(fid, payload.get("screenshot_data_url"))

    fb = LibbyFeedback(
        id=fid,
        owner=owner,
        page_route=str(payload.get("page_route") or "/").strip()[:255],
        selector=str(payload.get("selector") or "").strip()[:500],
        libby_id=str(payload.get("libby_id") or "").strip()[:128],
        element_text=str(payload.get("element_text") or "").strip()[:500],
        screenshot_path=screenshot_file or "",
        viewport=str(payload.get("viewport") or "").strip()[:64],
        note=note,
        kind=_canon_kind(payload.get("kind")),
        status="Open",
        resolved_by="",
    )
    db.add(fb)
    _write_audit(
        db,
        owner,
        target_type="feedback",
        target_id=fid,
        action="created",
        actor=owner or "Matthew",
        reason=f"[{fb.kind}] {fb.page_route}: {note[:120]}",
    )
    db.commit()
    return feedback_to_dict(fb)


def list_feedback_items(db, owner: Optional[str], status: Optional[str] = None, limit: int = 200) -> List[Dict[str, Any]]:
    q = db.query(LibbyFeedback)
    if owner:
        q = q.filter((LibbyFeedback.owner == owner) | (LibbyFeedback.owner == None))
    if status and status.strip().lower() != "all":
        canon = _STATUS_CANON.get(status.strip().lower())
        if canon:
            q = q.filter(LibbyFeedback.status == canon)
    rows = q.order_by(LibbyFeedback.created_at.desc()).limit(limit).all()
    return [feedback_to_dict(r) for r in rows]


def update_feedback_item(db, owner: Optional[str], feedback_id: str, payload: Dict[str, Any]) -> Dict[str, Any]:
    q = db.query(LibbyFeedback).filter(LibbyFeedback.id == feedback_id)
    if owner:
        q = q.filter((LibbyFeedback.owner == owner) | (LibbyFeedback.owner == None))
    fb = q.first()
    if not fb:
        raise FileNotFoundError(f"Feedback flag not found: {feedback_id}")

    prev_status = fb.status
    if "status" in payload and payload["status"] is not None:
        fb.status = _canon_status(payload["status"])
    if "resolved_by" in payload and payload["resolved_by"] is not None:
        fb.resolved_by = str(payload["resolved_by"]).strip()[:500]
    if "kind" in payload and payload["kind"] is not None:
        fb.kind = _canon_kind(payload["kind"])

    _write_audit(
        db,
        owner,
        target_type="feedback",
        target_id=fb.id,
        action="updated",
        actor=owner or "Matthew",
        reason=f"Status {prev_status} -> {fb.status}" + (f" ({fb.resolved_by})" if fb.resolved_by else ""),
    )
    db.commit()
    return feedback_to_dict(fb)


def export_feedback_markdown(db, owner: Optional[str]) -> str:
    items = list_feedback_items(db, owner, status="open", limit=500)
    lines = [
        "# LibbyHD Open Feedback Flags (For Claude & Gemini)",
        "",
        f"- Generated: `{datetime.utcnow().strftime('%Y-%m-%d %H:%M:%S UTC')}`",
        f"- Open flags: `{len(items)}`",
        "",
    ]
    if not items:
        lines.append("_No open flags right now._")
        return "\n".join(lines)



    for it in items:
        lines.append(f"## [{it['kind']}] {it['id']} — `{it['page_route']}`")
        lines.append(f"- **Status:** {it['status']}")
        lines.append(f"- **Created:** `{it['created_at'] or ''}`")
        if it["viewport"]:
            lines.append(f"- **Viewport:** `{it['viewport']}`")
        if it["libby_id"]:
            lines.append(f"- **data-libby-id:** `{it['libby_id']}`")
        if it["selector"]:
            lines.append(f"- **Selector:** `{it['selector']}`")
        if it["element_text"]:
            lines.append(f"- **Element text:** {it['element_text']}")
        if it["screenshot_path"]:
            lines.append(f"- **Screenshot:** `data/feedback/{it['screenshot_path']}`")
        lines.append("")
        lines.append(f"> {it['note']}")
        lines.append("")

    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Live Connectors Health Audit & Instant Proof Finder
# ---------------------------------------------------------------------------

def check_connectors_health(db, owner: Optional[str]) -> Dict[str, Any]:
    """Live, read-only health check across all LibbyHD connectors (never exposes secret values)."""
    import httpx
    from core.database import EmailAccount, GalleryImage, GoogleMediaConnection, ModelEndpoint
    from services.libby_workspace import build_obsidian_graph, get_drive_root

    items: List[Dict[str, Any]] = []

    # 1. Obsidian Knowledge Graph
    try:
        og = build_obsidian_graph()
        if og.get("available"):
            items.append({
                "id": "obsidian",
                "name": "Obsidian Knowledge Graph",
                "status": "connected",
                "detail": f"{len(og.get('nodes', []))} notes · {len(og.get('edges', []))} wikilinks synced",
                "action_label": "Open Mind Map",
                "action_view": "graph",
            })
        else:
            items.append({
                "id": "obsidian",
                "name": "Obsidian Knowledge Graph",
                "status": "needs_setup",
                "detail": "FAMILYOS_KNOWLEDGE_GRAPH folder not detected",
                "action_label": "Open Drive",
                "action_view": "drive",
            })
    except Exception as exc:
        items.append({"id": "obsidian", "name": "Obsidian Knowledge Graph", "status": "offline", "detail": str(exc)[:100]})

    # 2. ChromaDB Vector Search
    try:
        with httpx.Client(timeout=1.5) as client:
            cols = client.get("http://127.0.0.1:8100/api/v2/tenants/default_tenant/databases/default_database/collections").json()
            rag_chunks = 0
            for col in cols if isinstance(cols, list) else []:
                if "rag" in str(col.get("name") or ""):
                    cnt_r = client.get(
                        f"http://127.0.0.1:8100/api/v2/tenants/default_tenant/databases/default_database/collections/{col['id']}/count"
                    )
                    if cnt_r.status_code == 200 and cnt_r.text.strip().isdigit():
                        rag_chunks += int(cnt_r.text.strip())
            items.append({
                "id": "chromadb",
                "name": "Document Search (ChromaDB)",
                "status": "connected",
                "detail": f"{rag_chunks:,} indexed passages ready on localhost:8100",
                "action_label": "Open Library",
                "action_url": "/library",
            })
    except Exception:
        items.append({
            "id": "chromadb",
            "name": "Document Search (ChromaDB)",
            "status": "offline",
            "detail": "ChromaDB not responding on localhost:8100",
            "action_label": "Open Library",
            "action_url": "/library",
        })

    # 3. Synced MyDrive_docs
    drive_root = get_drive_root()
    items.append({
        "id": "mydrive_local",
        "name": "Synced Google Drive (MyDrive_docs)",
        "status": "connected" if drive_root else "needs_setup",
        "detail": str(drive_root) if drive_root else "MyDrive_docs folder not found",
        "action_label": "Browse Drive",
        "action_view": "drive",
    })

    # 4. AI Models (Gemini / Groq / Ollama)
    has_gemini_key = bool((os.getenv("GEMINI_API_KEY") or "").strip())
    has_groq_key = bool((os.getenv("GROQ_API_KEY") or "").strip())
    endpoints = db.query(ModelEndpoint).all() if hasattr(ModelEndpoint, "__tablename__") else []
    ep_names = [e.name for e in endpoints if getattr(e, "name", None)]
    ollama_up = False
    try:
        with httpx.Client(timeout=1.2) as client:
            ollama_up = client.get("http://127.0.0.1:11434/api/tags").status_code == 200
    except Exception:
        pass
    if has_gemini_key or has_groq_key or ollama_up:
        active_bits = []
        if has_gemini_key:
            active_bits.append("Gemini key set")
        if has_groq_key:
            active_bits.append("Groq key set")
        if ollama_up:
            active_bits.append("Ollama running")
        items.append({
            "id": "ai_models",
            "name": "AI Models (Gemini / Groq / Ollama)",
            "status": "connected",
            "detail": " · ".join(active_bits),
            "action_label": "Open Chat",
            "action_url": "/chat",
        })
    else:
        items.append({
            "id": "ai_models",
            "name": "AI Models (Gemini / Groq / Ollama)",
            "status": "needs_setup",
            "detail": f"Configured endpoints: {', '.join(ep_names[:3]) or 'none'} — add free Gemini key via /setup gemini in Chat",
            "action_label": "Get Gemini Key ↗",
            "action_url": "https://aistudio.google.com/app/apikey",
            "external": True,
        })

    # 5. Google Photos & Live Google Drive OAuth
    oauth_ready = bool((os.getenv("GOOGLE_OAUTH_CLIENT_ID") or "").strip() and (os.getenv("GOOGLE_OAUTH_CLIENT_SECRET") or "").strip())
    g_conns = db.query(GoogleMediaConnection).all()
    g_connected = [c.provider for c in g_conns if getattr(c, "access_token", None)]
    gal_count = db.query(GalleryImage).count()
    items.append({
        "id": "google_photos_drive",
        "name": "Google Photos & Live Drive OAuth",
        "status": "connected" if g_connected else "needs_setup",
        "detail": (
            f"Connected: {', '.join(g_connected)} · {gal_count} gallery items"
            if g_connected
            else ("Google client configured — click Allow once in Photos & Cloud" if oauth_ready else "Google OAuth client missing in .env")
        ),
        "action_label": "Connect in Photos",
        "action_url": "/gallery",
    })

    # 6. Gmail & Calendar
    email_count = db.query(EmailAccount).count()
    items.append({
        "id": "gmail_calendar",
        "name": "Gmail & Calendar",
        "status": "connected" if email_count > 0 else "needs_setup",
        "detail": f"{email_count} account(s) connected" if email_count else "Not connected yet — add Gmail in Email settings",
        "action_label": "Open Email",
        "action_url": "/email",
    })

    # 7. SearXNG Web Search
    searx_up = False
    try:
        searx_url = (os.getenv("SEARXNG_INSTANCE") or "http://127.0.0.1:8080").rstrip("/")
        with httpx.Client(timeout=1.2) as client:
            searx_up = client.get(f"{searx_url}/healthz").status_code < 400
    except Exception:
        pass
    items.append({
        "id": "searxng",
        "name": "Web Search (SearXNG)",
        "status": "connected" if searx_up else "offline",
        "detail": "Running locally on port 8080" if searx_up else "SearXNG not reachable on port 8080",
    })

    # 8. Private Phone Tunnel (libby.libbyhd.org)
    tunnel_cfg = Path(os.path.expanduser("~")) / ".cloudflared" / "config-libby.yml"
    items.append({
        "id": "phone_tunnel",
        "name": "Private Phone Address (libby.libbyhd.org)",
        "status": "connected" if tunnel_cfg.exists() else "needs_setup",
        "detail": "Cloudflare tunnel configured behind Google Access" if tunnel_cfg.exists() else "Tunnel config not found",
        "action_label": "Open Phone URL ↗",
        "action_url": "https://libby.libbyhd.org",
        "external": True,
    })

    connected_n = sum(1 for x in items if x["status"] == "connected")
    return {
        "ok": True,
        "summary": {"connected": connected_n, "total": len(items)},
        "connectors": items,
    }


def find_instant_proofs(
    db,
    owner: Optional[str],
    query: str,
    *,
    advocate_safe: bool = True,
    limit: int = 8,
) -> Dict[str, Any]:
    """Instant primary-artifact proof finder across Obsidian, MyDrive_docs, Event Ledger, and OCR Photos."""
    from core.database import GalleryImage, LibbyCostRecord, LibbyEvent
    from services.libby_workspace import list_drive_local, search_vault

    q = (query or "").strip()
    if not q:
        return {"ok": True, "query": "", "proofs": []}

    proofs: List[Dict[str, Any]] = []

    # 1. Event Ledger (with paired Cost/Burden + Verbatim Quote; strips do_not_send in advocate_safe mode)
    ev_q = db.query(LibbyEvent).filter(LibbyEvent.is_active == True)
    if owner:
        ev_q = ev_q.filter(LibbyEvent.owner == owner)
    if advocate_safe:
        ev_q = ev_q.filter(LibbyEvent.source_status != "do_not_send")

    terms = [t for t in re.split(r"\s+", q.lower()) if len(t) >= 2]
    matched_events = []
    for ev in ev_q.order_by(LibbyEvent.occurred_at.desc()).limit(150).all():
        blob = f"{ev.summary} {ev.verbatim_quote or ''} {ev.case_id} {ev.person_id} {ev.source_id or ''}".lower()
        if any(t in blob for t in terms):
            matched_events.append(ev)
            if len(matched_events) >= limit:
                break

    for ev in matched_events:
        cost = db.query(LibbyCostRecord).filter(LibbyCostRecord.event_id == ev.event_id).first()
        cost_str = ""
        if cost:
            m_txt = f"${cost.money_amount:.2f}" if cost.money_amount is not None else "required_to_confirm"
            t_txt = f"{cost.time_minutes}m" if cost.time_minutes is not None else "required_to_confirm"
            cost_str = f" · cost: {m_txt} · time: {t_txt}"
        proofs.append({
            "kind": "ledger_event",
            "title": f"{ev.event_id} ({ev.person_id} · {ev.case_id})",
            "snippet": ev.summary + (f' — "{ev.verbatim_quote}"' if ev.verbatim_quote else "") + cost_str,
            "source_status": ev.source_status,
            "source_id": ev.source_id or ev.event_id,
            "open_action": {"type": "open_view", "view": "command", "tab": "ledger"},
        })

    # 2. Obsidian Vault Notes
    for hit in search_vault(q, limit=limit):
        proofs.append({
            "kind": "obsidian_note",
            "title": hit["title"],
            "path": hit["path"],
            "snippet": hit["snippet"] or hit["path"],
            "source_status": "source_supported",
            "open_action": {"type": "open_note", "path": hit["path"]},
        })

    # 3. Synced Google Drive Primary Artifacts (PDF, DOCX, Audio, Image)
    try:
        d_res = list_drive_local(query=q, limit=limit)
        for it in d_res.get("items") or []:
            if it["type"] != "file":
                continue
            if advocate_safe and "do_not_send" in it["path"].lower():
                continue
            proofs.append({
                "kind": f"drive_{it['kind']}",
                "title": it["name"],
                "path": it["path"],
                "snippet": f"Drive artifact ({it['kind']}) · {it['path']}",
                "source_status": "source_supported",
                "open_action": {"type": "preview_drive_file", "path": it["path"]},
            })
    except Exception:
        pass

    # 4. OCR Gallery Photos
    try:
        g_q = db.query(GalleryImage)
        if owner:
            g_q = g_q.filter(GalleryImage.owner == owner)
        for img in g_q.order_by(GalleryImage.created_at.desc()).limit(100).all():
            blob = f"{img.prompt or ''} {img.ocr_text or ''} {img.filename or ''}".lower()
            if any(t in blob for t in terms):
                proofs.append({
                    "kind": "gallery_photo",
                    "title": img.filename or img.id,
                    "snippet": (img.ocr_text or img.prompt or "Gallery image")[:180],
                    "source_status": "source_supported",
                    "open_action": {"type": "open_view", "view": "gallery"},
                })
                if len(proofs) >= limit * 3:
                    break
    except Exception:
        pass

    return {
        "ok": True,
        "query": q,
        "advocate_safe": advocate_safe,
        "total": len(proofs),
        "proofs": proofs[: limit * 3],
    }


# ---------------------------------------------------------------------------
# Automatic Chat Audit & Training Transcript Logger (Saved to MyDrive_docs)
# ---------------------------------------------------------------------------

def get_chat_transcripts_dir() -> Path:
    """Resolve LibbyHD/chat_transcripts inside MyDrive_docs (falls back to data/chat_transcripts)."""
    override = (os.getenv("LIBBYHD_TRANSCRIPTS_DIR") or "").strip()
    if override:
        d = Path(override)
        d.mkdir(parents=True, exist_ok=True)
        return d
    from services.libby_workspace import get_drive_root
    drive = get_drive_root()
    base = (drive / "LibbyHD" / "chat_transcripts") if drive else (get_data_dir() / "chat_transcripts")
    base.mkdir(parents=True, exist_ok=True)
    return base


def log_chat_turn_to_drive(
    db,
    owner: Optional[str],
    *,
    user_message: str,
    assistant_reply: str = "",
    session_id: str = "",
    model: str = "",
    page_route: str = "/",
    status: str = "ok",
    error: str = "",
    latency_ms: Optional[int] = None,
) -> Dict[str, Any]:
    """Append a back-and-forth chat turn to daily .jsonl and .md files in MyDrive_docs for auditing & training."""
    now = datetime.utcnow()
    day = now.strftime("%Y-%m-%d")
    ts = now.isoformat() + "Z"
    tdir = get_chat_transcripts_dir()

    record = {
        "timestamp": ts,
        "owner": owner or "Matthew",
        "session_id": str(session_id or "")[:128],
        "model": str(model or "")[:128],
        "page_route": str(page_route or "/")[:255],
        "status": str(status or "ok")[:32],
        "latency_ms": latency_ms,
        "user_message": str(user_message or ""),
        "assistant_reply": str(assistant_reply or ""),
        "error": str(error or ""),
    }

    jsonl_path = tdir / f"{day}.jsonl"
    with jsonl_path.open("a", encoding="utf-8") as jf:
        jf.write(json.dumps(record, ensure_ascii=False) + "\n")

    md_path = tdir / f"{day}.md"
    if not md_path.exists():
        md_path.write_text(f"# Libby Chat Audit & Training Log — {day}\n\n", encoding="utf-8")
    md_block = [
        f"## {now.strftime('%H:%M:%S UTC')} · `{record['page_route']}` · model: `{record['model'] or 'default'}` · status: `{record['status']}`",
        f"- **Session:** `{record['session_id'] or 'none'}`" + (f" · **Latency:** `{latency_ms} ms`" if latency_ms is not None else ""),
        "",
        f"**You:** {record['user_message']}",
        "",
    ]
    if record["assistant_reply"]:
        md_block.append(f"**Libby:** {record['assistant_reply']}")
    elif record["error"]:
        md_block.append(f"**Libby (Error):** `{record['error']}`")
    else:
        md_block.append("**Libby:** _(no reply returned)_")
    md_block.append("\n---\n")
    with md_path.open("a", encoding="utf-8") as mf:
        mf.write("\n".join(md_block))

    return {
        "ok": True,
        "timestamp": ts,
        "jsonl_path": str(jsonl_path),
        "markdown_path": str(md_path),
    }


def list_chat_transcripts(limit: int = 30) -> Dict[str, Any]:
    tdir = get_chat_transcripts_dir()
    files = []
    for p in sorted(tdir.glob("*.md"), reverse=True)[:limit]:
        st = p.stat()
        files.append({
            "name": p.name,
            "path": str(p),
            "jsonl_name": p.with_suffix(".jsonl").name,
            "size": st.st_size,
            "modified_at": datetime.fromtimestamp(st.st_mtime).isoformat(),
        })
    return {"ok": True, "directory": str(tdir), "files": files}


