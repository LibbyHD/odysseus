"""Staging Gate for Natico lanes: list staged records and let a signed-in person approve them.

- Reads only inside NATICO_STAGING_DIR. Refuses any path that leaves it.
- Approval rewrites the record's frontmatter in place. It never deletes or moves a file.
- The approver is the signed-in Odysseus user, never a name typed into the page.
"""
from __future__ import annotations

import html
import os
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse

from services.natico_lanes.gate import RecordError, parse_frontmatter, approve, route_record
from src.auth_helpers import require_authenticated_request


def _staging_dir() -> Path:
    raw = os.environ.get("NATICO_STAGING_DIR", "").strip()
    if not raw:
        raise HTTPException(status_code=503, detail="NATICO_STAGING_DIR is not set")
    root = Path(raw).resolve()
    if not root.is_dir():
        raise HTTPException(status_code=503, detail="staging folder not found")
    return root


def _safe_child(root: Path, name: str) -> Path:
    target = (root / name).resolve()
    if root not in target.parents or target.suffix.lower() != ".md":
        raise HTTPException(status_code=400, detail="invalid record path")
    return target


def _rewrite_frontmatter(text: str, new_meta: dict) -> str:
    lines = text.splitlines(keepends=True)
    end = next(i for i, l in enumerate(lines[1:], start=1) if l.strip() == "---")
    keep = []
    for line in lines[1:end]:
        key = line.partition(":")[0].strip()
        if key in ("human_verified", "status", "verified_by"):
            continue
        keep.append(line)
    for key in ("human_verified", "status", "verified_by"):
        if key in new_meta:
            value = new_meta[key]
            keep.append(f"{key}: {str(value).lower() if isinstance(value, bool) else value}\n")
    return "---\n" + "".join(keep) + "---\n" + "".join(lines[end + 1:])


def setup_natico_staging_routes() -> APIRouter:
    router = APIRouter(prefix="/natico", tags=["natico"])

    @router.get("/staging", response_class=HTMLResponse)
    def staging_page(request: Request):
        require_authenticated_request(request)
        root = _staging_dir()
        rows = []
        for path in sorted(p for p in root.iterdir() if p.is_file()):
            if path.suffix.lower() != ".md":
                # Any file type can be staged (photos, video, audio, PDFs, documents).
                # It needs a Markdown record with lane and status before it can be approved.
                rows.append(f"<tr><td>{html.escape(path.name)}</td><td>unassigned</td><td>stored, needs a record</td><td></td></tr>")
                continue
            try:
                meta = parse_frontmatter(path.read_text(encoding="utf-8"))
                lane = route_record(meta)
                state = "verified" if meta.get("human_verified") is True else "waiting for approval"
            except (RecordError, OSError) as e:
                lane, state = "needs review", html.escape(str(e))
            name = html.escape(path.name)
            button = ""
            if state == "waiting for approval":
                button = f'<button onclick="approve(\'{name}\')">Approve</button>'
            rows.append(f"<tr><td>{name}</td><td>{html.escape(lane)}</td><td>{state}</td><td>{button}</td></tr>")
        body = "".join(rows) or '<tr><td colspan="4">Nothing is waiting.</td></tr>'
        page = f"""<!DOCTYPE html><html><head><meta charset="utf-8"><title>Staging Gate</title>
<style>body{{font-family:Segoe UI,system-ui,sans-serif;margin:24px;font-size:18px}}
table{{border-collapse:collapse;width:100%}}td,th{{border-bottom:1px solid #ccc;padding:10px;text-align:left}}
button{{font-size:18px;padding:10px 18px}}</style></head><body>
<h1>Staging Gate</h1><p>Nothing moves to a lane until a person approves it here.</p>
<table><tr><th>Record</th><th>Lane</th><th>State</th><th></th></tr>{body}</table>
<script>
async function approve(name) {{
  const r = await fetch('/natico/staging/approve', {{method:'POST', headers:{{'Content-Type':'application/json'}}, body: JSON.stringify({{file:name}})}});
  if (r.ok) location.reload(); else alert('Could not approve: ' + r.status);
}}
</script></body></html>"""
        return HTMLResponse(page)

    @router.post("/staging/approve")
    async def approve_record(request: Request):
        user = require_authenticated_request(request)
        if not user:
            raise HTTPException(status_code=401, detail="sign in first")
        root = _staging_dir()
        payload = await request.json()
        path = _safe_child(root, str(payload.get("file", "")))
        if not path.is_file():
            raise HTTPException(status_code=404, detail="record not found")
        text = path.read_text(encoding="utf-8")
        try:
            updated = approve(parse_frontmatter(text), user)
        except RecordError as e:
            raise HTTPException(status_code=409, detail=str(e))
        tmp = path.with_suffix(".md.tmp")
        tmp.write_text(_rewrite_frontmatter(text, {k: updated[k] for k in ("human_verified", "status", "verified_by")}), encoding="utf-8")
        os.replace(tmp, path)
        return {"ok": True, "verified_by": user}

    return router
