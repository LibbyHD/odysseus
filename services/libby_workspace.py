"""Libby Unified Workspace service: Obsidian Vault + Google Drive Explorer + Agentic Chat Controller.

Merges:
1. Live Obsidian Vault (FAMILYOS_KNOWLEDGE_GRAPH): tree, [[wikilink]] resolution,
   incoming backlinks, live read/edit/append, and real [[wikilink]] force-graph data.
2. Google Drive Explorer: read-only browser & in-pane preview for synced MyDrive_docs
   (Markdown, DOCX, PDF, Images, Audio recordings) + live Google Drive API bridge.
3. Agentic Chat Controller: natural-language & hands-free voice agent that sees the
   currently open note/file, answers from Vault + Drive + Event Ledger, and emits
   live UI navigation/control actions (`open_note`, `open_graph`, `open_drive`,
   `preview_drive_file`, `open_view`, `route_triage`, `confirm_latest_triage`, etc.).
"""

from __future__ import annotations

import hashlib
import json
import logging
import mimetypes
import os
import re
import time
import xml.etree.ElementTree as ET
import zipfile
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from core.database import LibbyEvent, LibbyTriageItem
from services.libbyhd_service import (
    _clean_wikilinks,
    _split_frontmatter,
    get_knowledge_graph_dir,
)
from services.libby_router import (
    OFFICE_ROOMS,
    confirm_triage_item,
    route_messy_input,
)

logger = logging.getLogger(__name__)

WIKILINK_RE = re.compile(r"\[\[([^\]|#]+)(?:#[^\]|]+)?(?:\|([^\]]+))?\]\]")

_VAULT_CACHE: Dict[str, Tuple[float, Any]] = {}
_VAULT_CACHE_TTL = 30.0


def _invalidate_vault_cache() -> None:
    _VAULT_CACHE.clear()

FOLDER_COLORS: Dict[str, str] = {
    "00_HOME": "#e8b25c",
    "01_PEOPLE": "#5cc8b0",
    "02_CASES": "#c9a0e8",
    "03_ORGANIZATIONS": "#7fb2e6",
    "04_DOMAINS": "#d89c6a",
    "05_PROJECTS": "#8fd19e",
    "06_SYSTEMS": "#7cc6fe",
    "07_TIMELINE": "#e07a6e",
    "08_TASKS": "#f0c674",
    "09_SOURCES": "#a6b8d0",
    "10_TEMPLATES": "#8a857c",
    "11_TRANSCRIPTS": "#d18ec9",
    "90_INDEXES": "#9ab3a8",
    "91_TOPICS": "#b39ddb",
    "99_META": "#8a857c",
}


# ---------------------------------------------------------------------------
# Path Safety & Root Discovery
# ---------------------------------------------------------------------------

def get_drive_root() -> Optional[Path]:
    override = (os.getenv("LIBBYHD_DRIVE_DIR") or "").strip()
    if override:
        p = Path(override)
        if p.exists() and p.is_dir():
            return p
    candidates: List[Path] = []
    try:
        from src.constants import PERSONAL_DIR
        candidates.append(Path(PERSONAL_DIR) / "MyDrive_docs")
    except Exception:
        pass
    candidates.extend([
        Path("data/personal_docs/MyDrive_docs"),
        Path("data/personal_docs"),
    ])
    for cand in candidates:
        if cand.exists() and cand.is_dir():
            return cand
    return None


def _safe_resolve(root: Path, rel_path: str) -> Path:
    """Resolve rel_path strictly inside root; raise ValueError on traversal."""
    clean = (rel_path or "").replace("\\", "/").lstrip("/")
    root_res = root.resolve()
    target = (root_res / clean).resolve()
    if target != root_res and root_res not in target.parents:
        raise ValueError("Path escapes allowed workspace directory.")
    return target


def _file_kind(path: Path) -> str:
    ext = path.suffix.lower()
    if ext in (".md", ".markdown"):
        return "markdown"
    if ext == ".pdf":
        return "pdf"
    if ext == ".docx":
        return "docx"
    if ext in (".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".svg"):
        return "image"
    if ext in (".mp3", ".m4a", ".wav", ".ogg", ".webm", ".aac", ".flac"):
        return "audio"
    if ext in (".mp4", ".mov", ".mkv"):
        return "video"
    if ext in (".txt", ".csv", ".json", ".yaml", ".yml", ".log", ".html", ".htm"):
        return "text"
    return "other"


# ---------------------------------------------------------------------------
# 1. Obsidian Vault Engine (FAMILYOS_KNOWLEDGE_GRAPH)
# ---------------------------------------------------------------------------

def _all_vault_notes(vault: Path) -> List[Path]:
    notes: List[Path] = []
    for p in vault.rglob("*.md"):
        rel_parts = p.relative_to(vault).parts
        if any(part.startswith(".") for part in rel_parts):
            continue
        notes.append(p)
    notes.sort(key=lambda x: x.relative_to(vault).as_posix().lower())
    return notes


def _build_note_index(vault: Path) -> Tuple[Dict[str, str], List[Path]]:
    """Map lowercase stem and relative path (with & without .md) -> canonical posix rel_path."""
    notes = _all_vault_notes(vault)
    idx: Dict[str, str] = {}
    for p in notes:
        rel = p.relative_to(vault).as_posix()
        rel_no_ext = rel[:-3] if rel.lower().endswith(".md") else rel
        idx[rel.lower()] = rel
        idx[rel_no_ext.lower()] = rel
        stem_key = p.stem.lower()
        if stem_key not in idx:
            idx[stem_key] = rel
    return idx, notes


def resolve_wikilink(vault: Path, target: str, idx: Optional[Dict[str, str]] = None) -> Optional[str]:
    if idx is None:
        idx, _ = _build_note_index(vault)
    key = target.strip().replace("\\", "/").lstrip("/").lower()
    if key in idx:
        return idx[key]
    if key.endswith(".md") and key[:-3] in idx:
        return idx[key[:-3]]
    base = key.rsplit("/", 1)[-1]
    if base in idx:
        return idx[base]
    # Soft fallback: substring match on stem
    for k, rel in idx.items():
        if "/" not in k and base and base in k:
            return rel
    return None


def list_vault_tree() -> Dict[str, Any]:
    vault = get_knowledge_graph_dir()
    if not vault:
        return {"ok": True, "available": False, "vault_name": "", "total_notes": 0, "tree": []}

    ckey = f"tree:{vault.resolve()}"
    cached = _VAULT_CACHE.get(ckey)
    if cached and (time.monotonic() - cached[0]) < _VAULT_CACHE_TTL:
        return cached[1]

    notes = _all_vault_notes(vault)
    root_node: Dict[str, Any] = {"name": vault.name, "path": "", "type": "dir", "children": {}}

    for p in notes:
        rel = p.relative_to(vault).as_posix()
        parts = rel.split("/")
        cur = root_node
        for i, part in enumerate(parts[:-1]):
            sub_path = "/".join(parts[: i + 1])
            if part not in cur["children"]:
                cur["children"][part] = {"name": part, "path": sub_path, "type": "dir", "children": {}}
            cur = cur["children"][part]
        cur["children"][parts[-1]] = {
            "name": p.stem,
            "filename": parts[-1],
            "path": rel,
            "type": "file",
            "folder": parts[0] if len(parts) > 1 else "",
        }

    def _finalize(node: Dict[str, Any]) -> List[Dict[str, Any]]:
        dirs = []
        files = []
        for child in node["children"].values():
            if child["type"] == "dir":
                dirs.append({
                    "name": child["name"],
                    "path": child["path"],
                    "type": "dir",
                    "color": FOLDER_COLORS.get(child["name"], "#b9b3a9"),
                    "children": _finalize(child),
                })
            else:
                files.append(child)
        dirs.sort(key=lambda d: d["name"].lower())
        files.sort(key=lambda f: f["name"].lower())
        return dirs + files

    res = {
        "ok": True,
        "available": True,
        "vault_name": vault.name,
        "total_notes": len(notes),
        "tree": _finalize(root_node),
    }
    _VAULT_CACHE[ckey] = (time.monotonic(), res)
    return res


def read_vault_note(rel_path: str) -> Dict[str, Any]:
    vault = get_knowledge_graph_dir()
    if not vault:
        raise ValueError("Obsidian vault (FAMILYOS_KNOWLEDGE_GRAPH) not found.")

    idx, notes = _build_note_index(vault)
    resolved = resolve_wikilink(vault, rel_path, idx)
    target = _safe_resolve(vault, resolved or rel_path)
    if not target.exists() or not target.is_file():
        raise FileNotFoundError(f"Note not found: {rel_path}")

    canonical_rel = target.relative_to(vault).as_posix()
    raw = target.read_text(encoding="utf-8", errors="replace")
    meta, body = _split_frontmatter(raw)

    # Outgoing wikilinks
    outgoing: List[Dict[str, Any]] = []
    seen_out = set()
    for m in WIKILINK_RE.finditer(raw):
        raw_t = m.group(1).strip()
        label = (m.group(2) or raw_t).strip()
        dest = resolve_wikilink(vault, raw_t, idx)
        key = (raw_t.lower(), dest or "")
        if key not in seen_out:
            seen_out.add(key)
            outgoing.append({"target": raw_t, "label": label, "resolved_path": dest})

    # Incoming backlinks across the vault
    stem_low = target.stem.lower()
    rel_no_ext_low = canonical_rel[:-3].lower() if canonical_rel.lower().endswith(".md") else canonical_rel.lower()
    backlinks: List[Dict[str, Any]] = []
    for other in notes:
        if other.resolve() == target.resolve():
            continue
        try:
            otext = other.read_text(encoding="utf-8", errors="replace")
        except Exception:
            continue
        hit_snippet = None
        for m in WIKILINK_RE.finditer(otext):
            t_low = m.group(1).strip().replace("\\", "/").lstrip("/").lower()
            t_base = t_low.rsplit("/", 1)[-1]
            if t_low in (rel_no_ext_low, canonical_rel.lower()) or t_base == stem_low:
                start = max(0, m.start() - 60)
                end = min(len(otext), m.end() + 80)
                hit_snippet = _clean_wikilinks(otext[start:end].replace("\n", " ")).strip()
                break
        if hit_snippet is not None:
            backlinks.append({
                "path": other.relative_to(vault).as_posix(),
                "title": other.stem,
                "snippet": hit_snippet,
            })

    stat = target.stat()
    return {
        "ok": True,
        "path": canonical_rel,
        "title": target.stem,
        "folder": canonical_rel.split("/")[0] if "/" in canonical_rel else "",
        "frontmatter": meta,
        "raw": raw,
        "body": body,
        "outgoing_links": outgoing,
        "backlinks": backlinks,
        "word_count": len(body.split()),
        "modified_at": datetime.fromtimestamp(stat.st_mtime).isoformat(),
    }


def save_vault_note(rel_path: str, content: str, *, create_only: bool = False) -> Dict[str, Any]:
    vault = get_knowledge_graph_dir()
    if not vault:
        raise ValueError("Obsidian vault not found.")
    clean = (rel_path or "").strip().replace("\\", "/").lstrip("/")
    if not clean:
        raise ValueError("Note path is required.")
    if not clean.lower().endswith(".md"):
        clean = f"{clean}.md"
    target = _safe_resolve(vault, clean)
    if create_only and target.exists():
        raise ValueError(f"Note already exists: {clean}")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")
    _invalidate_vault_cache()
    return read_vault_note(target.relative_to(vault).as_posix())


def append_vault_note(rel_path: str, text: str, *, heading: Optional[str] = None) -> Dict[str, Any]:
    vault = get_knowledge_graph_dir()
    if not vault:
        raise ValueError("Obsidian vault not found.")
    idx, _ = _build_note_index(vault)
    resolved = resolve_wikilink(vault, rel_path, idx)
    clean = resolved or (rel_path if rel_path.lower().endswith(".md") else f"{rel_path}.md")
    target = _safe_resolve(vault, clean)
    target.parent.mkdir(parents=True, exist_ok=True)
    existing = target.read_text(encoding="utf-8", errors="replace") if target.exists() else f"# {target.stem}\n"
    stamp = datetime.now().strftime("%Y-%m-%d %H:%M")
    block = f"\n\n### {heading} ({stamp})\n{text.strip()}\n" if heading else f"\n- **[{stamp}]** {text.strip()}\n"
    target.write_text(existing.rstrip() + block, encoding="utf-8")
    _invalidate_vault_cache()
    return read_vault_note(target.relative_to(vault).as_posix())


def search_vault(query: str, limit: int = 25) -> List[Dict[str, Any]]:
    vault = get_knowledge_graph_dir()
    if not vault or not (query or "").strip():
        return []
    q = query.strip().lower()
    terms = [t for t in re.split(r"\s+", q) if len(t) >= 2]
    scored: List[Tuple[int, Dict[str, Any]]] = []
    for p in _all_vault_notes(vault):
        rel = p.relative_to(vault).as_posix()
        title_low = p.stem.lower()
        rel_low = rel.lower()
        try:
            txt = p.read_text(encoding="utf-8", errors="replace")
        except Exception:
            continue
        txt_low = txt.lower()
        score = 0
        if q == title_low:
            score += 100
        elif q in title_low:
            score += 50
        if q in rel_low:
            score += 20
        if q in txt_low:
            score += 15
        for t in terms:
            if t in title_low:
                score += 12
            elif t in txt_low:
                score += 4
        if score <= 0:
            continue
        pos = txt_low.find(q)
        if pos < 0 and terms:
            for t in terms:
                pos = txt_low.find(t)
                if pos >= 0:
                    break
        snippet = ""
        if pos >= 0:
            snippet = _clean_wikilinks(txt[max(0, pos - 70) : min(len(txt), pos + 160)].replace("\n", " ")).strip()
        scored.append((score, {
            "path": rel,
            "title": p.stem,
            "folder": rel.split("/")[0] if "/" in rel else "",
            "snippet": snippet,
            "score": score,
        }))
    scored.sort(key=lambda x: (-x[0], x[1]["title"].lower()))
    return [item for _, item in scored[:limit]]


def build_obsidian_graph(focus: Optional[str] = None) -> Dict[str, Any]:
    """Real Obsidian [[wikilink]] graph built from every note in FAMILYOS_KNOWLEDGE_GRAPH."""
    vault = get_knowledge_graph_dir()
    if not vault:
        return {"ok": True, "available": False, "nodes": [], "edges": [], "focus_id": None}

    ckey = f"graph:{vault.resolve()}:{(focus or '').strip().lower()}"
    cached = _VAULT_CACHE.get(ckey)
    if cached and (time.monotonic() - cached[0]) < _VAULT_CACHE_TTL:
        return cached[1]

    idx, notes = _build_note_index(vault)
    nodes_map: Dict[str, Dict[str, Any]] = {}
    edges: List[Dict[str, str]] = []
    edge_set = set()

    for p in notes:
        rel = p.relative_to(vault).as_posix()
        folder = rel.split("/")[0] if "/" in rel else "ROOT"
        nodes_map[rel] = {
            "id": rel,
            "label": p.stem,
            "folder": folder,
            "color": FOLDER_COLORS.get(folder, "#b9b3a9"),
            "degree": 0,
        }

    for p in notes:
        src = p.relative_to(vault).as_posix()
        try:
            raw = p.read_text(encoding="utf-8", errors="replace")
        except Exception:
            continue
        for m in WIKILINK_RE.finditer(raw):
            dest = resolve_wikilink(vault, m.group(1), idx)
            if dest and dest != src and dest in nodes_map:
                ek = (src, dest)
                if ek not in edge_set:
                    edge_set.add(ek)
                    edges.append({"from": src, "to": dest})
                    nodes_map[src]["degree"] += 1
                    nodes_map[dest]["degree"] += 1

    focus_id = None
    highlight_ids: List[str] = []
    if focus and focus.strip():
        fq = focus.strip().lower()
        # Try direct wikilink resolution first, then substring
        direct = resolve_wikilink(vault, fq, idx)
        if direct and direct in nodes_map:
            focus_id = direct
        else:
            for nid, nd in nodes_map.items():
                if fq in nd["label"].lower() or fq in nid.lower():
                    focus_id = nid
                    break
        if focus_id:
            nbrs = {focus_id}
            for e in edges:
                if e["from"] == focus_id:
                    nbrs.add(e["to"])
                elif e["to"] == focus_id:
                    nbrs.add(e["from"])
            highlight_ids = sorted(nbrs)

    # Prune unlinked BlueBubbles raw contact stubs from default graph view so real
    # cases, people, orgs, transcripts, and timelines shine without 871 orphan dots.
    has_focus = bool(focus and focus.strip())
    if not has_focus:
        pruned_ids = {
            nid for nid, nd in nodes_map.items()
            if nd["degree"] == 0 and "BLUEBUBBLES_CONTACTS/" in nid
        }
        if pruned_ids:
            for pid in pruned_ids:
                nodes_map.pop(pid, None)

    nodes = sorted(nodes_map.values(), key=lambda n: (-n["degree"], n["label"].lower()))
    res = {
        "ok": True,
        "available": True,
        "nodes": nodes,
        "edges": edges,
        "focus_id": focus_id,
        "highlight_ids": highlight_ids,
    }
    _VAULT_CACHE[ckey] = (time.monotonic(), res)
    return res


def build_connected_mindmap(
    db,
    owner: Optional[str],
    *,
    focus: Optional[str] = None,
    include_all_notes: bool = False,
) -> Dict[str, Any]:
    """Structured, non-messy LibbyHD Mind Map uniting Obsidian Vault Folders & Notes,
    People, Office Rooms, and Clean Google Drive Categories with drill-down expansion."""
    from services.libbyhd_service import LIBBY_PEOPLE
    from services.libby_router import list_office_rooms_status

    og = build_obsidian_graph(focus=focus)
    all_obs_nodes = og.get("nodes") or []
    all_obs_edges = og.get("edges") or []
    total_vault_notes = len(all_obs_nodes)
    total_vault_links = len(all_obs_edges)

    nodes: List[Dict[str, Any]] = []
    edges: List[Dict[str, str]] = []
    edge_set = set()
    node_ids_seen = set()

    def add_node(nd: Dict[str, Any]):
        if nd["id"] not in node_ids_seen:
            node_ids_seen.add(nd["id"])
            nodes.append(nd)

    def add_edge(src: str, dst: str):
        if src == dst:
            return
        k = (src, dst)
        if k not in edge_set:
            edge_set.add(k)
            edges.append({"from": src, "to": dst})

    # Folder counts across all 1,052 real Obsidian notes
    folder_notes: Dict[str, List[Dict[str, Any]]] = {}
    for n in all_obs_nodes:
        folder_notes.setdefault(n["folder"], []).append(n)

    # 1. Core Hub
    add_node({
        "id": "hub:libby",
        "label": "LibbyHD",
        "kind": "hub",
        "ring": 0,
        "folder": "SYSTEM",
        "color": "#e8b25c",
        "count": total_vault_notes,
        "degree": 20,
        "subtitle": f"{total_vault_notes} Obsidian notes · {total_vault_links} wikilinks",
        "open_action": {"type": "open_view", "view": "connectors"},
    })

    # 2. People (Ring 1 — 4 clean primary anchors, strictly separated!)
    person_keywords = {
        "USER-001": ("matthew", "odsp", "ostomy", "dental", "traverse", "obia", "mccss"),
        "USER-002": ("kellsie", "coverage", "respite", "relief"),
        "USER-003": ("callum", "baby a"),
        "USER-004": ("finnley", "finley", "baby b", "svt", "ssah", "propranolol"),
    }
    for pid, p in LIBBY_PEOPLE.items():
        if pid == "HOUSEHOLD":
            continue
        nid = f"person:{pid}"
        matched_cnt = sum(1 for n in all_obs_nodes if any(k in f"{n['label']} {n['id']}".lower() for k in person_keywords[pid]))
        add_node({
            "id": nid,
            "label": p["short"],
            "kind": "person",
            "ring": 1,
            "folder": "PEOPLE",
            "color": p["accent"],
            "count": matched_cnt,
            "degree": 14,
            "subtitle": f"{p['role']} · {matched_cnt} linked vault notes",
            "drill_query": p["short"],
            "open_action": {
                "type": "open_view",
                "view": "advocate",
                "mode": {
                    "USER-001": "matthew_advocacy",
                    "USER-002": "kellsie_relief",
                    "USER-003": "callum_clinic",
                    "USER-004": "finnley_clinic",
                }.get(pid, "matthew_advocacy"),
            },
        })
        add_edge("hub:libby", nid)

    # 3. Office Rooms / Life Domains (Ring 2 — 9 clean domain clusters)
    rooms = list_office_rooms_status(db, owner)
    for r in rooms:
        rid = f"room:{r['id']}"
        add_node({
            "id": rid,
            "label": r["name"].replace(" Office", ""),
            "kind": "room",
            "ring": 2,
            "folder": "ROOMS",
            "color": r["accent"],
            "count": r["event_count"] + r["pending_triage"],
            "degree": 8 + r["event_count"],
            "subtitle": f"{r['event_count']} ledger · {r['pending_triage']} triage · {r['risk']} risk",
            "drill_query": r["name"].replace(" Office", "").split("/")[0].strip(),
            "open_action": {"type": "open_view", "view": "command", "tab": "queues"},
        })
        if r["default_person"] in person_keywords:
            add_edge(f"person:{r['default_person']}", rid)
        else:
            add_edge("hub:libby", rid)

    # 4. Obsidian Vault Folder Clusters (Ring 2 — clean overview of ALL 1,052 notes without hairball!)
    key_folders = [
        ("00_HOME", "Home & Queues"),
        ("02_CASES", "Cases"),
        ("03_ORGANIZATIONS", "Agencies"),
        ("04_DOMAINS", "Domains"),
        ("08_TASKS", "Tasks"),
        ("09_SOURCES", "Sources"),
        ("11_TRANSCRIPTS", "Transcripts"),
    ]
    for fcode, flabel in key_folders:
        f_list = folder_notes.get(fcode, [])
        if not f_list:
            continue
        fid = f"folder:{fcode}"
        add_node({
            "id": fid,
            "label": f"{flabel} ({len(f_list)})",
            "kind": "folder",
            "ring": 2,
            "folder": fcode,
            "color": FOLDER_COLORS.get(fcode, "#7fb2e6"),
            "count": len(f_list),
            "degree": 7,
            "subtitle": f"Obsidian folder {fcode} · {len(f_list)} notes — click to expand",
            "drill_query": fcode,
            "open_action": {"type": "open_note", "path": f_list[0]["id"]},
        })
        add_edge("hub:libby", fid)

    # 5. Clean Google Drive Evidence Hubs (Ring 2 — skip noisy RAW_BACKUP_NOT_SOURCE_OF_TRUTH clutter by default!)
    drive_root = get_drive_root()
    if drive_root:
        clean_drive_dirs = []
        for d in sorted(drive_root.iterdir(), key=lambda x: x.name.lower()):
            if not d.is_dir() or d.name.startswith(".") or d.name == "FAMILYOS_KNOWLEDGE_GRAPH":
                continue
            if not include_all_notes and d.name.upper().startswith("RAW_BACKUP"):
                continue
            clean_drive_dirs.append(d)
        for d in clean_drive_dirs[:6]:
            did = f"drive:{d.name}"
            nice = d.name.replace("__PRESERVE_ORIGINALS", "").replace("_", " ").strip()[:24]
            add_node({
                "id": did,
                "label": nice,
                "kind": "drive",
                "ring": 2,
                "folder": "DRIVE",
                "color": "#5cc8b0",
                "count": 0,
                "degree": 5,
                "subtitle": f"Google Drive folder · {d.name}",
                "open_action": {"type": "open_drive", "path": d.name, "query": ""},
            })
            dlow = d.name.lower()
            if "audio" in dlow or "rogers" in dlow:
                add_edge("room:rogers_dispute", did)
            elif "mccss" in dlow or "odsp" in dlow:
                add_edge("room:odsp_mccss", did)
            elif "kellsie" in dlow:
                add_edge("person:USER-002", did)
            else:
                add_edge("hub:libby", did)

    # 6. Progressive Drill-Down Notes (Ring 3):
    # - When `focus` is given (e.g. clicking a Person, Folder, Room, or searching "Finnley"/"ODSP"/"02_CASES"),
    #   bloom up to 36 clean matching Obsidian notes + their real [[wikilinks]]!
    # - When NO focus is given & include_all_notes=False, show ONLY the top 14 cleanest primary hub notes
    #   (filtering out duplicate "(1)" backup titles) so the default map is crystal-clear & readable!
    fq = (focus or "").strip().lower()
    if include_all_notes:
        chosen_obs = all_obs_nodes[:260]
    elif fq:
        hi_set = set(og.get("highlight_ids") or [])
        scored_notes = []
        for n in all_obs_nodes:
            low_blob = f"{n['label']} {n['id']} {n['folder']}".lower()
            if n["id"] in hi_set or fq in low_blob:
                # Filter noisy duplicate "(1)" notes unless specifically searched
                if "(1)" in n["label"] and "(1)" not in fq:
                    continue
                sc = (50 if n["id"] == og.get("focus_id") else 0) + (20 if fq in n["label"].lower() else 0) + n["degree"]
                scored_notes.append((sc, n))
        scored_notes.sort(key=lambda x: (-x[0], x[1]["label"].lower()))
        chosen_obs = [n for _, n in scored_notes[:34]]
    else:
        # Clean default outer ring: top 14 real non-duplicate hub notes from key folders
        chosen_obs = [
            n for n in all_obs_nodes
            if "(1)" not in n["label"]
            and not n["label"].lower().startswith("topic -")
            and n["folder"] in ("00_HOME", "02_CASES", "03_ORGANIZATIONS")
        ][:14]
        if len(chosen_obs) < 6:
            chosen_obs = [n for n in all_obs_nodes if "(1)" not in n["label"]][:12]

    chosen_ids = {n["id"] for n in chosen_obs}
    for n in chosen_obs:
        oid = f"note:{n['id']}"
        add_node({
            "id": oid,
            "vault_path": n["id"],
            "label": n["label"][:30],
            "full_label": n["label"],
            "kind": "note",
            "ring": 3,
            "folder": n["folder"],
            "color": n["color"],
            "count": n["degree"],
            "degree": n["degree"],
            "subtitle": f"Obsidian · {n['id']} · {n['degree']} wikilink(s)",
            "drill_query": n["label"],
            "open_action": {"type": "open_note", "path": n["id"]},
        })
        # Connect note to its most specific parent (Room, Person, or Vault Folder — NOT everything at once!)
        low_title = f"{n['label']} {n['id']}".lower()
        attached = False
        if "finnley" in low_title or "svt" in low_title or "ssah" in low_title:
            add_edge("room:finnley_care", oid); attached = True
        elif "callum" in low_title:
            add_edge("room:callum_care", oid); attached = True
        elif "odsp" in low_title or "traverse" in low_title or "obia" in low_title:
            add_edge("room:odsp_mccss", oid); attached = True
        elif "rogers" in low_title:
            add_edge("room:rogers_dispute", oid); attached = True
        elif "formula" in low_title or "hespeler" in low_title:
            add_edge("room:formula_supply", oid); attached = True
        elif "kellsie" in low_title:
            add_edge("room:kellsie_support", oid); attached = True
        elif "matthew" in low_title or "ostomy" in low_title or "dental" in low_title:
            add_edge("room:matthew_medical", oid); attached = True
        if not attached:
            f_node = f"folder:{n['folder']}"
            if f_node in node_ids_seen:
                add_edge(f_node, oid)
            else:
                add_edge("hub:libby", oid)

    # Real [[wikilink]] edges between visible notes
    for e in all_obs_edges:
        if e["from"] in chosen_ids and e["to"] in chosen_ids:
            add_edge(f"note:{e['from']}", f"note:{e['to']}")

    focus_node_id = None
    highlight_ids: List[str] = []
    if fq:
        if og.get("focus_id") and og["focus_id"] in chosen_ids:
            focus_node_id = f"note:{og['focus_id']}"
        else:
            hit = next((nd for nd in nodes if fq in nd["label"].lower() or fq in nd["id"].lower()), None)
            if hit:
                focus_node_id = hit["id"]
        if focus_node_id:
            nbrs = {focus_node_id}
            for e in edges:
                if e["from"] == focus_node_id:
                    nbrs.add(e["to"])
                elif e["to"] == focus_node_id:
                    nbrs.add(e["from"])
            highlight_ids = sorted(nbrs)

    return {
        "ok": True,
        "available": True,
        "focus": focus or "",
        "stats": {
            "total_vault_notes": total_vault_notes,
            "total_vault_links": total_vault_links,
            "shown_nodes": len(nodes),
            "shown_edges": len(edges),
        },
        "nodes": nodes,
        "edges": edges,
        "focus_id": focus_node_id,
        "highlight_ids": highlight_ids,
    }


# ---------------------------------------------------------------------------
# 2. Google Drive Explorer (Read-Only MyDrive_docs + Live Google Drive Bridge)
# ---------------------------------------------------------------------------

def list_drive_local(rel_path: str = "", query: str = "", limit: int = 120) -> Dict[str, Any]:
    root = get_drive_root()
    if not root:
        return {"ok": True, "available": False, "path": "", "items": []}

    q = (query or "").strip().lower()
    items: List[Dict[str, Any]] = []

    if q:
        terms = [t for t in re.split(r"\s+", q) if t]
        # Bounded recursive search across MyDrive_docs
        scanned = 0
        for p in root.rglob("*"):
            scanned += 1
            if scanned > 12000:
                break
            try:
                rel = p.relative_to(root).as_posix()
            except Exception:
                continue
            low = rel.lower()
            if all(t in low for t in terms):
                is_dir = p.is_dir()
                try:
                    st = p.stat()
                    size = 0 if is_dir else st.st_size
                    mtime = datetime.fromtimestamp(st.st_mtime).isoformat()
                except Exception:
                    size, mtime = 0, None
                items.append({
                    "name": p.name,
                    "path": rel,
                    "type": "dir" if is_dir else "file",
                    "kind": "dir" if is_dir else _file_kind(p),
                    "size": size,
                    "modified_at": mtime,
                })
                if len(items) >= limit:
                    break
        items.sort(key=lambda x: (0 if x["type"] == "dir" else 1, x["name"].lower()))
        return {"ok": True, "available": True, "root": "local", "path": rel_path, "query": query, "items": items}

    folder = _safe_resolve(root, rel_path)
    if not folder.exists() or not folder.is_dir():
        raise FileNotFoundError(f"Drive folder not found: {rel_path}")

    for child in folder.iterdir():
        if child.name.startswith("."):
            continue
        is_dir = child.is_dir()
        try:
            st = child.stat()
            size = 0 if is_dir else st.st_size
            mtime = datetime.fromtimestamp(st.st_mtime).isoformat()
        except Exception:
            size, mtime = 0, None
        items.append({
            "name": child.name,
            "path": child.relative_to(root).as_posix(),
            "type": "dir" if is_dir else "file",
            "kind": "dir" if is_dir else _file_kind(child),
            "size": size,
            "modified_at": mtime,
        })
    items.sort(key=lambda x: (0 if x["type"] == "dir" else 1, x["name"].lower()))
    parent = ""
    if rel_path.strip("/"):
        parts = rel_path.strip("/").split("/")
        parent = "/".join(parts[:-1])
    return {
        "ok": True,
        "available": True,
        "root": "local",
        "path": rel_path.strip("/"),
        "parent": parent,
        "items": items[:limit],
    }


def _extract_docx_text(path: Path, max_chars: int = 40000) -> str:
    try:
        with zipfile.ZipFile(path, "r") as zf:
            xml_bytes = zf.read("word/document.xml")
        root = ET.fromstring(xml_bytes)
        paras: List[str] = []
        for p in root.iter():
            if p.tag.endswith("}p"):
                texts = [t.text for t in p.iter() if t.tag.endswith("}t") and t.text]
                if texts:
                    paras.append("".join(texts))
        return "\n\n".join(paras)[:max_chars]
    except Exception as exc:
        return f"(Could not extract DOCX text: {exc})"


def preview_drive_local(rel_path: str) -> Dict[str, Any]:
    root = get_drive_root()
    if not root:
        raise ValueError("MyDrive_docs directory not found.")
    target = _safe_resolve(root, rel_path)
    if not target.exists() or not target.is_file():
        raise FileNotFoundError(f"File not found: {rel_path}")

    canonical = target.relative_to(root).as_posix()
    kind = _file_kind(target)
    st = target.stat()
    mime, _ = mimetypes.guess_type(target.name)

    # Compute SHA-256 for files up to 25 MB (evidence provenance)
    sha256 = None
    if st.st_size <= 25 * 1024 * 1024:
        h = hashlib.sha256()
        with target.open("rb") as f:
            for chunk in iter(lambda: f.read(65536), b""):
                h.update(chunk)
        sha256 = h.hexdigest()

    text_content: Optional[str] = None
    if kind in ("markdown", "text"):
        text_content = target.read_text(encoding="utf-8", errors="replace")[:60000]
    elif kind == "docx":
        text_content = _extract_docx_text(target)

    # Check if this file is also inside the editable Obsidian vault
    vault_rel = None
    vault = get_knowledge_graph_dir()
    if vault and kind == "markdown":
        try:
            vault_rel = target.resolve().relative_to(vault.resolve()).as_posix()
        except Exception:
            vault_rel = None

    return {
        "ok": True,
        "name": target.name,
        "path": canonical,
        "kind": kind,
        "mime": mime or "application/octet-stream",
        "size": st.st_size,
        "sha256": sha256,
        "modified_at": datetime.fromtimestamp(st.st_mtime).isoformat(),
        "text": text_content,
        "raw_url": f"/api/workspace/drive/raw?path={canonical}",
        "vault_path": vault_rel,
    }


def list_drive_cloud(db, owner: Optional[str], query: str = "", limit: int = 30) -> Dict[str, Any]:
    """Query live Google Drive API if the user connected Google OAuth in Gallery."""
    try:
        from services.google_media import get_google_connection, list_drive_files
        conn = get_google_connection(db, owner or "", "google_drive")
        if not conn or not conn.access_token:
            return {
                "ok": True,
                "connected": False,
                "message": "Live Google Drive OAuth is not connected yet — connect once in Photos & Cloud, or browse your synced MyDrive_docs right here.",
                "items": [],
            }
        files = list_drive_files(db, owner or "", query=query or None, page_size=limit)
        return {"ok": True, "connected": True, "items": files}
    except Exception as exc:
        return {"ok": True, "connected": False, "message": str(exc), "items": []}


# ---------------------------------------------------------------------------
# 3. Agentic Workspace Chat Controller (Answers + Controls & Navigates UI)
# ---------------------------------------------------------------------------

def _optional_llm_reply(system_prompt: str, user_prompt: str) -> Optional[str]:
    """Try local Ollama (if running) with a tight 6s timeout; never blocks or fails."""
    try:
        import httpx
        ollama_base = (os.getenv("OLLAMA_BASE_URL") or "http://127.0.0.1:11434/v1").rstrip("/")
        # Only try if a quick local Ollama model is available
        with httpx.Client(timeout=4.0) as client:
            tags_url = ollama_base.replace("/v1", "") + "/api/tags"
            tr = client.get(tags_url)
            if tr.status_code != 200:
                return None
            models = tr.json().get("models") or []
            if not models:
                return None
            model_name = models[0].get("name")
            if not model_name:
                return None
            r = client.post(
                f"{ollama_base}/chat/completions",
                json={
                    "model": model_name,
                    "messages": [
                        {"role": "system", "content": system_prompt},
                        {"role": "user", "content": user_prompt},
                    ],
                    "temperature": 0.2,
                    "max_tokens": 350,
                },
                timeout=8.0,
            )
            if r.status_code == 200:
                return (r.json()["choices"][0]["message"]["content"] or "").strip()
    except Exception:
        return None
    return None


def run_workspace_chat(
    db,
    owner: Optional[str],
    message: str,
    *,
    active_context: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Process a user chat/voice request, emit live UI control actions, and synthesize a grounded reply."""
    text = (message or "").strip()
    if not text:
        raise ValueError("Message cannot be empty.")

    ctx = active_context or {}
    low = text.lower().strip()
    clean_cmd = re.sub(r"[.!?]+$", "", low).strip()
    actions: List[Dict[str, Any]] = []
    citations: List[Dict[str, Any]] = []

    # --- A. Direct workspace navigation & view controls ---
    if clean_cmd in ("go back", "back", "previous", "previous page"):
        return {
            "ok": True,
            "reply": "Stepping back to your previous view.",
            "spoken_reply": "Going back.",
            "actions": [{"type": "go_back", "label": "← Back"}],
            "citations": [],
        }

    if clean_cmd in ("confirm", "confirm it", "yes confirm", "confirm latest", "log it"):
        q = db.query(LibbyTriageItem).filter(LibbyTriageItem.status == "pending")
        if owner:
            q = q.filter(LibbyTriageItem.owner == owner)
        latest = q.order_by(LibbyTriageItem.created_at.desc()).first()
        if not latest:
            return {
                "ok": True,
                "reply": "There are no pending items in the Triage Queue right now.",
                "spoken_reply": "No pending triage items.",
                "actions": [{"type": "open_view", "view": "triage", "label": "Open Triage"}],
                "citations": [],
            }
        res = confirm_triage_item(db, owner, latest, overrides={})
        ev_id = res["event"]["event_id"]
        return {
            "ok": True,
            "reply": f"Confirmed **{latest.triage_id}** into the Event & Cost Ledger as `{ev_id}`.",
            "spoken_reply": f"Confirmed into the ledger.",
            "actions": [{"type": "refresh_triage", "label": f"✓ Confirmed {ev_id}"}],
            "citations": [],
        }

    # Open Nonverbal Handoff
    if any(k in low for k in ("nonverbal", "handoff", "hand off", "clinic card")):
        mode = "matthew_advocacy"
        if "finnley" in low or "finley" in low:
            mode = "finnley_clinic"
        elif "callum" in low:
            mode = "callum_clinic"
        elif "kellsie" in low or "respite" in low or "relief" in low:
            mode = "kellsie_relief"
        return {
            "ok": True,
            "reply": f"Opened **Nonverbal Handoff** (`{mode.replace('_', ' ')}`). You can print or save it as PDF directly from the toolbar.",
            "spoken_reply": f"Opening Nonverbal Handoff.",
            "actions": [{"type": "open_view", "view": "handoff", "mode": mode, "label": "✋ Nonverbal Handoff"}],
            "citations": [],
        }

    # Open Photos / Gallery
    if any(k in low for k in ("open photos", "open gallery", "show photos", "google photos", "my photos")):
        return {
            "ok": True,
            "reply": "Switched the canvas to **Photos & Cloud Gallery** (Google Photos Picker, Drive Bridge, OCR Search & Share).",
            "spoken_reply": "Opening Photos and Cloud.",
            "actions": [{"type": "open_view", "view": "gallery", "label": "🖼 Photos & Cloud"}],
            "citations": [],
        }

    # Open Triage Queue
    if any(k in low for k in ("open triage", "show triage", "triage queue", "pending triage")):
        return {
            "ok": True,
            "reply": "Opened the **Triage Queue** so you can confirm or teach Libby on any pending items.",
            "spoken_reply": "Opening Triage Queue.",
            "actions": [{"type": "open_view", "view": "triage", "label": "Inbox Triage"}],
            "citations": [],
        }

    # Open High-Rise Building / Taxonomy Sorting SME
    if any(k in low for k in ("high-rise", "highrise", "high rise", "building", "floors", "file cabinet", "boardroom", "taxonomy", "sorting sme")):
        return {
            "ok": True,
            "reply": "Opened the **Libby High-Rise Building** (Floors F6–B1 with Offices, Boardrooms, Conference Rooms, File Cabinets & `SME_Taxonomy_Archivist`).",
            "spoken_reply": "Opening the Libby High-Rise building.",
            "actions": [{"type": "open_view", "view": "highrise", "label": "🏢 High-Rise"}],
            "citations": [],
        }

    # Open Command Center / Care Ratios / Packet Builder / Witness Bench
    if any(k in low for k in ("packet builder", "export packet", "rule 6")):
        return {
            "ok": True,
            "reply": "Opened the **Rule 6 Packet Builder** inside the workspace.",
            "spoken_reply": "Opening Packet Builder.",
            "actions": [{"type": "open_view", "view": "command", "tab": "packets", "label": "📦 Packet Builder"}],
            "citations": [],
        }
    if any(k in low for k in ("care ratio", "feed timer", "callum vs finnley", "callum and finnley care")):
        return {
            "ok": True,
            "reply": "Opened **Callum vs. Finnley Care & Ratios** (strictly separated Baby A / Baby B timers & metrics).",
            "spoken_reply": "Opening Callum and Finnley care ratios.",
            "actions": [{"type": "open_view", "view": "command", "tab": "care", "label": "⚖ Care Ratios"}],
            "citations": [],
        }
    if "witness bench" in low or "learned rules" in low:
        return {
            "ok": True,
            "reply": "Opened the **Witness Bench & Learned Rules**.",
            "spoken_reply": "Opening Witness Bench.",
            "actions": [{"type": "open_view", "view": "command", "tab": "witnesses", "label": "⚖ Witness Bench"}],
            "citations": [],
        }

    # --- B. Obsidian Graph navigation ---
    m_graph = re.search(r"\b(?:open|show|view|focus)\s+(?:the\s+)?(?:obsidian\s+)?graph(?:\s+(?:for|on|around|about)\s+(.+))?$", clean_cmd)
    if m_graph or clean_cmd in ("graph", "graph view", "knowledge graph", "obsidian graph"):
        focus = (m_graph.group(1) or "").strip() if m_graph else ""
        g = build_obsidian_graph(focus=focus or None)
        if focus and g.get("focus_id"):
            reply = f"Focused the **Obsidian Graph** on **{g['focus_id']}** ({len(g.get('highlight_ids', []))} connected notes highlighted)."
            spoken = f"Showing the Obsidian graph around {focus}."
        else:
            reply = f"Opened your live **Obsidian Knowledge Graph** ({len(g.get('nodes', []))} notes, {len(g.get('edges', []))} wikilinks)."
            spoken = f"Opening Obsidian graph with {len(g.get('nodes', []))} notes."
        return {
            "ok": True,
            "reply": reply,
            "spoken_reply": spoken,
            "actions": [{"type": "open_graph", "focus": focus or None, "label": f"✦ Graph{f': {focus}' if focus else ''}"}],
            "citations": [],
        }

    # --- C. Append / Edit active Obsidian note ---
    m_append = re.match(r"^(?:add|append|write)\s+(?:a\s+)?(?:note|line|entry)?\s*(?:to\s+(?:this\s+note|this\s+page|here)|here)?\s*[:,-]?\s*(.+)$", text, re.I)
    if m_append and ctx.get("view") == "note" and ctx.get("vault_path") and any(k in low for k in ("this note", "this page", "append", "add a note", "add note", "add line", "write to this")):
        note_text = m_append.group(1).strip()
        updated = append_vault_note(ctx["vault_path"], note_text)
        return {
            "ok": True,
            "reply": f"Appended your note to **`{updated['path']}`** and refreshed the page.",
            "spoken_reply": f"Added to {updated['title']}.",
            "actions": [{"type": "open_note", "path": updated["path"], "label": f"✎ Updated {updated['title']}"}],
            "citations": [{"source": "obsidian", "path": updated["path"], "title": updated["title"]}],
        }

    # --- D. Google Drive search / browse / open ---
    m_drive = re.search(r"\b(?:drive|gdrive|google drive|mydrive)\b", low)
    if m_drive or re.match(r"^(?:find|search|play|open)\s+.*(?:audio|recording|pdf|docx|letter|receipt|folder)\b", low):
        # Extract search keywords cleanly
        q = re.sub(
            r"\b(?:search|find|open|show|browse|look|check|play|preview|read|in|on|from|about|with|to|me|my|the|a|an|and|for|files?|in google drive|on google drive|google drive|gdrive|drive|mydrive|please)\b",
            " ",
            clean_cmd,
        )
        q = re.sub(r"\s+", " ", q).strip()
        res = list_drive_local(query=q, limit=30) if q else list_drive_local(rel_path="", limit=60)
        items = res.get("items") or []
        actions.append({"type": "open_drive", "query": q, "path": "", "label": f"📁 Drive{f': {q}' if q else ''}"})
        # If there's a clear top file match and user said open/play/preview, open its preview directly!
        first_file = next((it for it in items if it["type"] == "file"), None)
        if first_file and any(w in low for w in ("open", "play", "preview", "read")):
            actions.append({"type": "preview_drive_file", "path": first_file["path"], "label": f"📄 {first_file['name']}"})
            reply = f"Found **{len(items)}** match(es) in Google Drive (`MyDrive_docs`) and opened **`{first_file['name']}`**."
            spoken = f"Found {len(items)} files in Drive and opened {first_file['name']}."
        elif items:
            top_names = ", ".join(f"`{it['name']}`" for it in items[:5])
            reply = f"Switched to **Google Drive** (`MyDrive_docs`){f' for **{q}**' if q else ''} — **{len(items)}** item(s): {top_names}."
            spoken = f"Found {len(items)} items in Drive{f' for {q}' if q else ''}."
        else:
            reply = f"Switched to **Google Drive**, but no local `MyDrive_docs` files matched `{q}`."
            spoken = f"No files matched {q} in Drive."
        return {
            "ok": True,
            "reply": reply,
            "spoken_reply": spoken,
            "actions": actions,
            "citations": [{"source": "drive", "path": it["path"], "title": it["name"]} for it in items[:5]],
        }

    # --- E. Open a specific Obsidian note by name ("open finnley svt", "go to NOW", "show waiting on") ---
    m_open = re.match(r"^(?:open|show|go to|navigate to|pull up|read|view)\s+(?:the\s+)?(?:obsidian\s+)?(?:note\s+)?(.+)$", clean_cmd)
    if m_open:
        target_q = re.sub(r"\b(?:in obsidian|note|page|file|dossier)\b", "", m_open.group(1)).strip()
        if target_q:
            hits = search_vault(target_q, limit=5)
            if hits:
                top = hits[0]
                note = read_vault_note(top["path"])
                preview_lines = [ln.strip() for ln in note["body"].splitlines() if ln.strip() and not ln.strip().startswith("#")][:3]
                summary_txt = " ".join(_clean_wikilinks(l) for l in preview_lines)[:260]
                reply = (
                    f"Opened **`{note['path']}`** ({note['word_count']} words, {len(note['backlinks'])} backlinks)."
                    + (f"\n\n> {summary_txt}" if summary_txt else "")
                )
                return {
                    "ok": True,
                    "reply": reply,
                    "spoken_reply": f"Opened {note['title']}.",
                    "actions": [{"type": "open_note", "path": note["path"], "label": f"↗ {note['title']}"}],
                    "citations": [{"source": "obsidian", "path": note["path"], "title": note["title"]}],
                }
            # Fallback to Drive if not found in Obsidian vault
            d_hits = list_drive_local(query=target_q, limit=10).get("items") or []
            if d_hits:
                first_f = next((i for i in d_hits if i["type"] == "file"), None)
                acts = [{"type": "open_drive", "query": target_q, "path": "", "label": f"📁 Drive: {target_q}"}]
                if first_f:
                    acts.append({"type": "preview_drive_file", "path": first_f["path"], "label": f"📄 {first_f['name']}"})
                return {
                    "ok": True,
                    "reply": f"No Obsidian note matched `{target_q}`, so I checked **Drive** and found **{len(d_hits)}** match(es).",
                    "spoken_reply": f"Found {len(d_hits)} matches in Drive for {target_q}.",
                    "actions": acts,
                    "citations": [{"source": "drive", "path": i["path"], "title": i["name"]} for i in d_hits[:4]],
                }

    # --- F. Messy capture / log intent ("log...", "capture...", or feeding/symptom/cost report) ---
    is_capture = (
        re.match(r"^(?:log|capture|record|route|triage|note that|remember that)\b", low)
        or (
            any(k in low for k in ("choked", "paced feed", "bottle feed", "paid $", "parking", "on hold", "svt check", "regurg"))
            and not low.endswith("?")
            and not low.startswith(("what", "where", "when", "who", "how", "why", "summarize", "explain"))
        )
    )
    if is_capture:
        item = route_messy_input(db, owner, text, channel="workspace_chat")
        mins = f", {item['proposed']['duration_minutes']}m" if item.get("proposed", {}).get("duration_minutes") else ""
        money = f", ${item['proposed']['money_amount']:.2f}" if item.get("proposed", {}).get("money_amount") is not None else ""
        unc_txt = ("\n\n**Needs review:** " + " · ".join(item["uncertainty_notes"][:2])) if item.get("uncertainty_notes") else ""
        reply = (
            f"Routed to **Triage** (`{item['triage_id']}`) → **{item['room_name']}** ({item['person_name']}{mins}{money}, confidence: `{item['confidence']}`). "
            f"Say **`confirm`** to commit it into your Event & Cost Ledger.{unc_txt}"
        )
        return {
            "ok": True,
            "reply": reply,
            "spoken_reply": f"Routed to {item['room_name']}{mins}. Say confirm to log it.",
            "actions": [
                {"type": "open_view", "view": "triage", "label": f"📥 Triage {item['triage_id']}"},
            ],
            "citations": [],
            "triage_item": item,
        }

    # --- G. Grounded Q&A over Active Note + Obsidian Vault + Drive + Event Ledger ---
    context_blocks: List[str] = []

    if ctx.get("view") == "note" and ctx.get("vault_path"):
        try:
            active_note = read_vault_note(ctx["vault_path"])
            context_blocks.append(f"[ACTIVE OBSIDIAN NOTE: {active_note['path']}]\n{active_note['body'][:2200]}")
            citations.append({"source": "obsidian", "path": active_note["path"], "title": active_note["title"]})
        except Exception:
            pass
    elif ctx.get("view") == "drive" and ctx.get("drive_path"):
        try:
            pv = preview_drive_local(ctx["drive_path"])
            if pv.get("text"):
                context_blocks.append(f"[ACTIVE DRIVE FILE: {pv['path']}]\n{pv['text'][:2200]}")
                citations.append({"source": "drive", "path": pv["path"], "title": pv["name"]})
        except Exception:
            pass

    vault_hits = search_vault(text, limit=4)
    for h in vault_hits:
        if not any(c["path"] == h["path"] for c in citations):
            citations.append({"source": "obsidian", "path": h["path"], "title": h["title"]})
        context_blocks.append(f"[VAULT: {h['path']}] {h['snippet']}")

    # Event Ledger matches
    ev_q = db.query(LibbyEvent).filter(LibbyEvent.is_active == True)
    if owner:
        ev_q = ev_q.filter(LibbyEvent.owner == owner)
    ev_matches = []
    q_terms = [t for t in re.split(r"\s+", low) if len(t) >= 3]
    for e in ev_q.order_by(LibbyEvent.occurred_at.desc()).limit(60).all():
        blob = f"{e.summary} {e.verbatim_quote or ''} {e.case_id} {e.person_id}".lower()
        if any(t in blob for t in q_terms):
            ev_matches.append(e)
            if len(ev_matches) >= 4:
                break
    for e in ev_matches:
        context_blocks.append(f"[EVENT {e.event_id} · {e.person_id} · {e.case_id} · {e.source_status}] {e.summary}")

    # Suggest navigating to the best vault hit if not already viewing it
    if vault_hits and vault_hits[0]["path"] != ctx.get("vault_path"):
        actions.append({
            "type": "open_note",
            "path": vault_hits[0]["path"],
            "label": f"↗ {vault_hits[0]['title']}",
            "auto": vault_hits[0]["score"] >= 45,
        })

    # Optional local LLM synthesis (fast, non-blocking)
    llm_ans = None
    if context_blocks:
        sys_p = (
            "You are Libby, Matthew Herbert's calm, evidence-grounded LifeOS assistant inside his merged "
            "Obsidian + Google Drive + Odysseus workspace. Answer concisely from the provided context. "
            "Never merge Callum (USER-003) and Finnley (USER-004). Never invent facts or medication doses."
        )
        usr_p = f"Question: {text}\n\nWorkspace Context:\n" + "\n\n".join(context_blocks[:6])
        llm_ans = _optional_llm_reply(sys_p, usr_p)

    if llm_ans:
        reply = llm_ans
        spoken = re.sub(r"[#*`>\[\]]+", "", llm_ans).split("\n")[0][:220]
    elif context_blocks:
        lines = ["Here's what I found across your workspace:"]
        for h in vault_hits[:3]:
            lines.append(f"- **Obsidian `{h['title']}`**: {h['snippet'] or h['path']}")
        for e in ev_matches[:3]:
            lines.append(f"- **Ledger `{e.event_id}`** ({e.source_status}): {e.summary}")
        if ctx.get("vault_path") and not vault_hits:
            lines.append(f"- Currently viewing **`{ctx['vault_path']}`**. Say *\"open <note>\"*, *\"show graph for <topic>\"*, or *\"find <topic> on Drive\"* to navigate.")
        reply = "\n".join(lines)
        spoken = f"Found {len(vault_hits)} Obsidian notes and {len(ev_matches)} ledger entries."
    else:
        reply = (
            "I didn't find an exact note or file for that yet. You can ask me to:\n"
            "- **Navigate Obsidian:** *“Open Finnley SVT”*, *“Show graph for ODSP”*, *“Add note to this page: …”*\n"
            "- **Browse Drive:** *“Find Rogers audio on Drive”*, *“Open Drive”*\n"
            "- **Capture & Route:** *“Log Finnley 40 min paced feed”* → then *“confirm”*\n"
            "- **Switch Views:** *“Open Nonverbal Handoff”*, *“Open Photos”*, *“Open Packet Builder”*"
        )
        spoken = "I didn't find a direct match. Try saying open Finnley, show graph, or find on Drive."

    return {
        "ok": True,
        "reply": reply,
        "spoken_reply": spoken,
        "actions": actions,
        "citations": citations[:6],
    }
