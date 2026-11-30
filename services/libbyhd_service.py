"""LibbyHD canonical service: Knowledge Graph views, Event/Cost ledgers,
Callum/Finnley separate care ratio engine, and gated evidence packet export.

Implements the operating rules from SOUL.md and FAMILYOS_KNOWLEDGE_GRAPH:
- Rule 1: Every event gets an SME.
- Rule 2: Multi-level review & immutable audit logging.
- Rule 3: Every event automatically creates a Cost/Burden record; unknown is
          'required_to_confirm', never 0.
- Rule 4: Absolute source discipline & status labels; never export do_not_send.
- Rule 5: Preserve severity quotes verbatim.
- Rule 6: 5-point approval gate before final external export.
- Household rule: Callum (USER-003, Baby A · left) and Finnley (USER-004,
  Baby B · right) are strictly separate individuals; never merge records.
"""

from __future__ import annotations

import json
import logging
import os
import re
import uuid
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from core.database import LibbyAuditLog, LibbyCostRecord, LibbyEvent

logger = logging.getLogger(__name__)

LIBBY_PEOPLE: Dict[str, Dict[str, str]] = {
    "USER-001": {"id": "USER-001", "name": "Matthew Herbert", "short": "Matthew", "role": "Parent · Primary", "accent": "#e8b25c"},
    "USER-002": {"id": "USER-002", "name": "Kellsie Hnatejko", "short": "Kellsie", "role": "Parent · Care Lead", "accent": "#5cc8b0"},
    "USER-003": {"id": "USER-003", "name": "Callum Hnatejko-Herbert", "short": "Callum", "role": "Baby A · left", "accent": "#7fb2e6"},
    "USER-004": {"id": "USER-004", "name": "Finnley Hnatejko-Herbert", "short": "Finnley", "role": "Baby B · right", "accent": "#c9a0e8"},
    "HOUSEHOLD": {"id": "HOUSEHOLD", "name": "Household", "short": "Household", "role": "Shared operations", "accent": "#b9b3a9"},
}

LIBBY_CASES: List[Dict[str, str]] = [
    {"id": "FINNLEY_CARE", "label": "Finnley Care Intensity, Monitoring, DTC & Respite", "default_person": "USER-004"},
    {"id": "FINNLEY_SVT", "label": "Finnley SVT / Cardiology", "default_person": "USER-004"},
    {"id": "CALLUM", "label": "Callum Individual Care & Feeding", "default_person": "USER-003"},
    {"id": "FORMULA", "label": "Twin Formula Supply Chain", "default_person": "HOUSEHOLD"},
    {"id": "MATTHEW", "label": "Matthew Health, Ostomy, Dental & Supports", "default_person": "USER-001"},
    {"id": "ODSP", "label": "ODSP, Traverse, OBIA & Disability Supports", "default_person": "USER-001"},
    {"id": "KELLSIE", "label": "Kellsie Care Relief & Coverage", "default_person": "USER-002"},
    {"id": "ROGERS", "label": "Rogers Dispute", "default_person": "HOUSEHOLD"},
    {"id": "RECORDS", "label": "Records, FOI & Advocacy", "default_person": "HOUSEHOLD"},
]

VALID_SOURCE_STATUSES = (
    "source_supported",
    "intake_reported",
    "estimated_requires_review",
    "required_to_confirm",
    "agency_controlled_record_needed",
    "receipt_needed",
    "do_not_send",
)

VALID_REVIEW_STATUSES = ("captured", "processed", "reviewed", "approved", "closed")
CHILD_INDIVIDUAL_EVENT_TYPES = {"feed", "symptom", "medication_note"}


def get_knowledge_graph_dir() -> Optional[Path]:
    """Locate the synced FAMILYOS_KNOWLEDGE_GRAPH directory if present."""
    override = (os.getenv("LIBBYHD_GRAPH_DIR") or "").strip()
    if override:
        p = Path(override)
        if p.exists() and p.is_dir():
            return p
    candidates: List[Path] = []
    try:
        from src.constants import PERSONAL_DIR
        candidates.append(Path(PERSONAL_DIR) / "MyDrive_docs" / "FAMILYOS_KNOWLEDGE_GRAPH")
        candidates.append(Path(PERSONAL_DIR) / "FAMILYOS_KNOWLEDGE_GRAPH")
    except Exception:
        pass
    candidates.extend([
        Path("data/personal_docs/MyDrive_docs/FAMILYOS_KNOWLEDGE_GRAPH"),
        Path("data/personal_docs/FAMILYOS_KNOWLEDGE_GRAPH"),
    ])
    for cand in candidates:
        if cand.exists() and cand.is_dir():
            return cand
    return None


# ---------------------------------------------------------------------------
# Knowledge Graph Parsers (Read-Only, Provenance-Preserving)
# ---------------------------------------------------------------------------

def _split_frontmatter(text: str) -> Tuple[Dict[str, str], str]:
    meta: Dict[str, str] = {}
    clean = text.lstrip("\ufeff")
    if clean.startswith("---\n") or clean.startswith("---\r\n"):
        parts = re.split(r"^---\s*$", clean, maxsplit=2, flags=re.MULTILINE)
        if len(parts) >= 3:
            for line in parts[1].splitlines():
                if ":" in line:
                    k, v = line.split(":", 1)
                    meta[k.strip()] = v.strip().strip('"').strip("'")
            return meta, parts[2].strip()
    return meta, clean.strip()


def _clean_wikilinks(s: str) -> str:
    return re.sub(r"\[\[([^\]|]+)(?:\|([^\]]+))?\]\]", lambda m: m.group(2) or m.group(1), s)


def _parse_md_table(body: str) -> List[Dict[str, str]]:
    lines = [ln.strip() for ln in body.splitlines() if ln.strip().startswith("|")]
    if len(lines) < 3:
        return []
    headers = [_clean_wikilinks(c.strip()).lower().replace(" ", "_") for c in lines[0].strip("|").split("|")]
    rows: List[Dict[str, str]] = []
    for ln in lines[2:]:
        cells = [_clean_wikilinks(c.strip()) for c in ln.strip("|").split("|")]
        if len(cells) != len(headers):
            continue
        rows.append(dict(zip(headers, cells)))
    return rows


def _parse_md_bullets(body: str) -> List[str]:
    out: List[str] = []
    for ln in body.splitlines():
        m = re.match(r"^\s*(?:[-*]|\d+\.)\s+(.+)$", ln)
        if m:
            out.append(_clean_wikilinks(m.group(1).strip()))
    return out


def _read_graph_doc(graph_dir: Path, rel_path: str) -> Optional[Dict[str, Any]]:
    p = graph_dir / rel_path
    if not p.exists() or not p.is_file():
        return None
    try:
        raw = p.read_text(encoding="utf-8", errors="replace")
        meta, body = _split_frontmatter(raw)
        title_m = re.search(r"^#\s+(.+)$", body, flags=re.MULTILINE)
        title = _clean_wikilinks(title_m.group(1).strip()) if title_m else p.stem
        return {
            "path": rel_path.replace("\\", "/"),
            "title": title,
            "meta": meta,
            "body": body,
            "bullets": _parse_md_bullets(body),
            "table": _parse_md_table(body),
            "updated_at": datetime.fromtimestamp(p.stat().st_mtime).isoformat(),
        }
    except Exception as exc:
        logger.warning(f"Failed reading graph doc {rel_path}: {exc}")
        return None


def load_graph_overview() -> Dict[str, Any]:
    """Return structured live FamilyOS Knowledge Graph queues, dashboards & cases."""
    graph_dir = get_knowledge_graph_dir()
    if not graph_dir:
        return {"available": False, "graph_dir": None, "queues": {}, "cases": [], "dashboards": {}}

    queues: Dict[str, Any] = {}
    for key, rel in (
        ("now", "00_HOME/NOW.md"),
        ("waiting_on", "00_HOME/WAITING ON.md"),
        ("review_queue", "00_HOME/REVIEW QUEUE.md"),
        ("clinical_loops", "00_HOME/CLINICAL OPEN LOOPS.md"),
        ("money_outstanding", "00_HOME/MONEY OUTSTANDING.md"),
        ("tech_loops", "00_HOME/TECH OPEN LOOPS.md"),
        ("recent_changes", "00_HOME/RECENT CHANGES.md"),
    ):
        doc = _read_graph_doc(graph_dir, rel)
        if doc:
            queues[key] = doc

    dashboards: Dict[str, Any] = {}
    for person_key, rel in (
        ("USER-001", "00_HOME/Matthew Daily Dashboard.md"),
        ("USER-002", "00_HOME/Kellsie Daily Dashboard.md"),
    ):
        doc = _read_graph_doc(graph_dir, rel)
        if doc:
            dashboards[person_key] = doc

    cases: List[Dict[str, Any]] = []
    cases_dir = graph_dir / "02_CASES"
    if cases_dir.exists():
        for fp in sorted(cases_dir.glob("*.md")):
            doc = _read_graph_doc(graph_dir, f"02_CASES/{fp.name}")
            if doc:
                cases.append({
                    "slug": fp.stem,
                    "title": doc["title"],
                    "path": doc["path"],
                    "meta": doc["meta"],
                    "preview": "\n".join(doc["bullets"][:4]) or doc["body"][:280],
                    "body": doc["body"][:4000],
                })

    return {
        "available": True,
        "graph_dir": str(graph_dir),
        "queues": queues,
        "dashboards": dashboards,
        "cases": cases,
    }


def search_knowledge_graph(query: str, limit: int = 20) -> List[Dict[str, Any]]:
    """Fast local full-text search across all markdown files in FAMILYOS_KNOWLEDGE_GRAPH."""
    q = (query or "").strip().lower()
    if not q:
        return []
    graph_dir = get_knowledge_graph_dir()
    if not graph_dir:
        return []
    tokens = [t for t in q.split() if t]
    matches: List[Tuple[int, Dict[str, Any]]] = []
    for fp in graph_dir.rglob("*.md"):
        try:
            raw = fp.read_text(encoding="utf-8", errors="replace")
        except Exception:
            continue
        low = raw.lower()
        name_low = fp.stem.lower()
        score = 0
        for tok in tokens:
            if tok in name_low:
                score += 4
            cnt = low.count(tok)
            if cnt > 0:
                score += min(cnt, 5)
            else:
                score = 0
                break
        if score <= 0:
            continue
        # Grab best matching line snippet
        snippet = ""
        for ln in raw.splitlines():
            if any(tok in ln.lower() for tok in tokens):
                snippet = _clean_wikilinks(ln.strip())[:240]
                break
        rel = fp.relative_to(graph_dir).as_posix()
        matches.append((score, {
            "title": fp.stem,
            "path": rel,
            "folder": rel.split("/", 1)[0] if "/" in rel else "",
            "snippet": snippet,
            "score": score,
        }))
    matches.sort(key=lambda x: x[0], reverse=True)
    return [m for _, m in matches[:max(1, min(limit, 50))]]


# ---------------------------------------------------------------------------
# Event + Automatic Cost/Burden Creation & Review Workflow
# ---------------------------------------------------------------------------

def _sanitize_code(raw: str, default: str = "GENERAL") -> str:
    cleaned = re.sub(r"[^A-Za-z0-9]+", "_", (raw or "").strip().upper()).strip("_")
    return cleaned[:24] or default


def _next_sequence_ids(db, case_code: str, dt: datetime) -> Tuple[str, str]:
    day = dt.strftime("%Y%m%d")
    evt_prefix = f"EVT-{case_code}-{day}-"
    existing_count = (
        db.query(LibbyEvent)
        .filter(LibbyEvent.event_id.like(f"{evt_prefix}%"))
        .count()
    )
    seq = existing_count + 1
    while True:
        evt_id = f"EVT-{case_code}-{day}-{seq:03d}"
        cost_id = f"COST-{case_code}-{day}-{seq:03d}"
        exists = db.query(LibbyEvent.id).filter(LibbyEvent.event_id == evt_id).first()
        if not exists:
            return evt_id, cost_id
        seq += 1


def _write_audit(
    db,
    owner: Optional[str],
    target_type: str,
    target_id: str,
    action: str,
    actor: str = "Matthew",
    reason: str = "",
    meta: Optional[Dict[str, Any]] = None,
) -> None:
    db.add(LibbyAuditLog(
        id=str(uuid.uuid4()),
        owner=owner,
        target_type=target_type,
        target_id=target_id,
        action=action,
        actor=(actor or "Matthew")[:64],
        reason=(reason or "")[:500],
        meta_json=json.dumps(meta or {}),
    ))


def _default_cost_type(event_type: str) -> str:
    return {
        "appointment": "appointment",
        "call": "call",
        "voicemail": "call",
        "medication_note": "medication",
        "feed": "caregiver",
        "symptom": "caregiver",
        "coverage": "support",
        "cost": "supply",
    }.get(event_type, "caregiver")


def create_libby_event(
    db,
    owner: Optional[str],
    payload: Dict[str, Any],
) -> Dict[str, Any]:
    """Create a LibbyEvent + mandatory paired LibbyCostRecord + audit entry."""
    person_id = (payload.get("person_id") or "").strip().upper()
    if person_id in ("TWINS", "BOTH", "CALLUM_AND_FINNLEY"):
        raise ValueError(
            "Callum (USER-003, Baby A · left) and Finnley (USER-004, Baby B · right) "
            "must never be merged into one record. Choose one person per entry."
        )
    if person_id not in LIBBY_PEOPLE:
        raise ValueError(f"Invalid person_id '{person_id}'. Use one of: {', '.join(LIBBY_PEOPLE.keys())}")

    event_type = (payload.get("event_type") or "observation").strip().lower()
    if event_type in CHILD_INDIVIDUAL_EVENT_TYPES and person_id == "HOUSEHOLD":
        raise ValueError("Individual feed, symptom, or medication observations must be assigned to a specific person (not HOUSEHOLD).")

    summary = (payload.get("summary") or "").strip()
    verbatim_quote = (payload.get("verbatim_quote") or "").strip()
    if not summary and not verbatim_quote:
        raise ValueError("Provide a summary or verbatim quote.")
    if not summary:
        summary = verbatim_quote[:160]

    case_code = _sanitize_code(payload.get("case_id") or _default_case_for_person(person_id), "GENERAL")
    source_status = (payload.get("source_status") or "intake_reported").strip()
    if source_status not in VALID_SOURCE_STATUSES:
        raise ValueError(f"Invalid source_status '{source_status}'")

    sme_assigned = (payload.get("sme_assigned") or "SME_Libby").strip() or "SME_Libby"
    occurred_raw = payload.get("occurred_at")
    occurred_at = datetime.utcnow()
    if occurred_raw:
        try:
            occurred_at = datetime.fromisoformat(str(occurred_raw).replace("Z", "+00:00")).replace(tzinfo=None)
        except Exception:
            pass

    duration_min = payload.get("duration_minutes")
    if duration_min is not None and str(duration_min).strip() != "":
        duration_min = max(0, int(duration_min))
    else:
        duration_min = None

    care_flags = payload.get("care_flags") or {}
    if not isinstance(care_flags, dict):
        care_flags = {}

    evt_id, cost_id = _next_sequence_ids(db, case_code, occurred_at)
    evt = LibbyEvent(
        id=str(uuid.uuid4()),
        event_id=evt_id,
        owner=owner,
        person_id=person_id,
        case_id=case_code,
        occurred_at=occurred_at,
        event_type=event_type,
        contact=(payload.get("contact") or "").strip()[:200],
        summary=summary[:1500],
        verbatim_quote=verbatim_quote[:3000],
        source_id=(payload.get("source_id") or "").strip()[:64],
        source_status=source_status,
        sme_assigned=sme_assigned[:64],
        review_status="captured",
        duration_minutes=duration_min,
        care_flags=json.dumps(care_flags),
        notes=(payload.get("notes") or "").strip()[:4000],
        is_active=True,
    )
    db.add(evt)

    # Rule 3: Mandatory paired Cost/Burden record. Unknown stays NULL / required_to_confirm.
    cost_in = payload.get("cost") or {}
    def _opt_float(val):
        if val is None or str(val).strip() == "":
            return None
        return float(val)

    def _opt_int(val):
        if val is None or str(val).strip() == "":
            return None
        return int(val)

    cost_rec = LibbyCostRecord(
        id=str(uuid.uuid4()),
        cost_id=cost_id,
        event_id=evt_id,
        owner=owner,
        case_id=case_code,
        person_id=person_id,
        cost_type=(cost_in.get("cost_type") or _default_cost_type(event_type)).strip()[:40],
        money_amount=_opt_float(cost_in.get("money_amount")),
        time_minutes=_opt_int(cost_in.get("time_minutes")) if cost_in.get("time_minutes") not in (None, "") else duration_min,
        travel_km=_opt_float(cost_in.get("travel_km")),
        parking_amount=_opt_float(cost_in.get("parking_amount")),
        pain_impact=(cost_in.get("pain_impact") or "required_to_confirm").strip()[:32],
        fatigue_impact=(cost_in.get("fatigue_impact") or "required_to_confirm").strip()[:32],
        sleep_impact=(cost_in.get("sleep_impact") or "required_to_confirm").strip()[:32],
        meal_impact=(cost_in.get("meal_impact") or "required_to_confirm").strip()[:32],
        caregiver_impact=(cost_in.get("caregiver_impact") or "required_to_confirm").strip()[:64],
        proof_status=(cost_in.get("proof_status") or ("intake_reported" if (cost_in.get("money_amount") not in (None, "") or duration_min is not None) else "required_to_confirm")).strip()[:48],
        sme_assigned=sme_assigned[:64],
        notes=(cost_in.get("notes") or "").strip()[:2000],
    )
    db.add(cost_rec)

    _write_audit(
        db,
        owner,
        "event",
        evt_id,
        "captured",
        actor=payload.get("actor") or "Matthew",
        reason=f"Captured {event_type} for {person_id} with paired {cost_id}",
        meta={"cost_id": cost_id, "source_status": source_status},
    )
    db.commit()
    return event_to_dict(evt, cost_rec)


def _default_case_for_person(person_id: str) -> str:
    return {
        "USER-001": "MATTHEW",
        "USER-002": "KELLSIE",
        "USER-003": "CALLUM",
        "USER-004": "FINNLEY_CARE",
    }.get(person_id, "HOUSEHOLD")


def cost_to_dict(c: Optional[LibbyCostRecord]) -> Optional[Dict[str, Any]]:
    if not c:
        return None
    return {
        "id": c.id,
        "cost_id": c.cost_id,
        "event_id": c.event_id,
        "case_id": c.case_id,
        "person_id": c.person_id,
        "cost_type": c.cost_type,
        "money_amount": c.money_amount,
        "time_minutes": c.time_minutes,
        "travel_km": c.travel_km,
        "parking_amount": c.parking_amount,
        "pain_impact": c.pain_impact,
        "fatigue_impact": c.fatigue_impact,
        "sleep_impact": c.sleep_impact,
        "meal_impact": c.meal_impact,
        "caregiver_impact": c.caregiver_impact,
        "proof_status": c.proof_status,
        "sme_assigned": c.sme_assigned,
        "notes": c.notes or "",
    }


def event_to_dict(e: LibbyEvent, cost: Optional[LibbyCostRecord] = None) -> Dict[str, Any]:
    try:
        flags = json.loads(e.care_flags or "{}")
    except Exception:
        flags = {}
    person = LIBBY_PEOPLE.get(e.person_id) or {"id": e.person_id, "name": e.person_id, "short": e.person_id, "role": "", "accent": "#b9b3a9"}
    return {
        "id": e.id,
        "event_id": e.event_id,
        "person_id": e.person_id,
        "person_name": person["short"],
        "person_role": person["role"],
        "person_accent": person["accent"],
        "case_id": e.case_id,
        "occurred_at": e.occurred_at.isoformat() if e.occurred_at else None,
        "event_type": e.event_type,
        "contact": e.contact or "",
        "summary": e.summary,
        "verbatim_quote": e.verbatim_quote or "",
        "source_id": e.source_id or "",
        "source_status": e.source_status,
        "sme_assigned": e.sme_assigned,
        "review_status": e.review_status,
        "reviewer": e.reviewer,
        "approver": e.approver,
        "reviewed_at": e.reviewed_at.isoformat() if e.reviewed_at else None,
        "approved_at": e.approved_at.isoformat() if e.approved_at else None,
        "duration_minutes": e.duration_minutes,
        "care_flags": flags,
        "notes": e.notes or "",
        "cost": cost_to_dict(cost),
        "created_at": e.created_at.isoformat() if e.created_at else None,
    }


def compute_care_ratios(events: List[LibbyEvent], days: int = 7) -> Dict[str, Any]:
    """Compute separate Callum (USER-003) vs Finnley (USER-004) care & feed ratios."""
    cutoff = datetime.utcnow() - timedelta(days=days) if days and days > 0 else None

    def _blank(pid: str) -> Dict[str, Any]:
        p = LIBBY_PEOPLE[pid]
        return {
            "person_id": pid,
            "name": p["short"],
            "role": p["role"],
            "feed_count": 0,
            "feed_minutes": 0,
            "avg_feed_minutes": 0.0,
            "care_event_count": 0,
            "total_care_minutes": 0,
            "choking_or_regurg_count": 0,
            "svt_check_count": 0,
            "last_event_at": None,
        }

    callum = _blank("USER-003")
    finnley = _blank("USER-004")
    coverage_minutes = 0
    coverage_sessions = 0

    for e in events:
        if cutoff and e.occurred_at and e.occurred_at < cutoff:
            continue
        if e.event_type == "coverage":
            coverage_sessions += 1
            coverage_minutes += int(e.duration_minutes or 0)
            continue
        bucket = callum if e.person_id == "USER-003" else (finnley if e.person_id == "USER-004" else None)
        if not bucket:
            continue
        bucket["care_event_count"] += 1
        mins = int(e.duration_minutes or 0)
        bucket["total_care_minutes"] += mins
        if e.event_type == "feed":
            bucket["feed_count"] += 1
            bucket["feed_minutes"] += mins
        try:
            flags = json.loads(e.care_flags or "{}")
        except Exception:
            flags = {}
        if flags.get("choking") or flags.get("regurgitation"):
            bucket["choking_or_regurg_count"] += 1
        if flags.get("svt_check"):
            bucket["svt_check_count"] += 1
        if e.occurred_at:
            iso = e.occurred_at.isoformat()
            if not bucket["last_event_at"] or iso > bucket["last_event_at"]:
                bucket["last_event_at"] = iso

    for b in (callum, finnley):
        if b["feed_count"] > 0:
            b["avg_feed_minutes"] = round(b["feed_minutes"] / b["feed_count"], 1)

    feed_time_ratio = (
        round(finnley["feed_minutes"] / callum["feed_minutes"], 2)
        if callum["feed_minutes"] > 0
        else None
    )
    avg_feed_ratio = (
        round(finnley["avg_feed_minutes"] / callum["avg_feed_minutes"], 2)
        if callum["avg_feed_minutes"] > 0
        else None
    )
    total_care_ratio = (
        round(finnley["total_care_minutes"] / callum["total_care_minutes"], 2)
        if callum["total_care_minutes"] > 0
        else None
    )

    return {
        "window_days": days,
        "callum": callum,
        "finnley": finnley,
        "ratios": {
            "finnley_to_callum_feed_minutes": feed_time_ratio,
            "finnley_to_callum_avg_feed": avg_feed_ratio,
            "finnley_to_callum_total_care": total_care_ratio,
        },
        "coverage": {
            "sessions": coverage_sessions,
            "minutes": coverage_minutes,
            "hours": round(coverage_minutes / 60.0, 1),
        },
    }


def build_evidence_packet(
    events: List[LibbyEvent],
    costs_by_event: Dict[str, LibbyCostRecord],
    *,
    title: str,
    recipient: str = "",
    case_id: Optional[str] = None,
    person_id: Optional[str] = None,
    mode: str = "draft_preview",
    gates: Optional[Dict[str, bool]] = None,
) -> Dict[str, Any]:
    """Generate a clinician/caseworker/advocacy packet obeying SOUL.md Rules 3-7."""
    gates = gates or {}
    required_gates = ("sme_reviewed", "sources_verified", "approver_signed", "redaction_checked", "consent_granted")
    missing_gates = [g for g in required_gates if not gates.get(g)]
    if mode == "final_export" and missing_gates:
        raise ValueError(
            "SOUL.md Rule 6 Approval Gate blocked export. Missing checks: " + ", ".join(missing_gates)
        )

    # Rule 4 & 7: Never include do_not_send records in external packets
    included: List[LibbyEvent] = []
    excluded_do_not_send = 0
    for e in events:
        if e.source_status == "do_not_send":
            excluded_do_not_send += 1
            continue
        cost = costs_by_event.get(e.event_id)
        if cost and cost.proof_status == "do_not_send":
            excluded_do_not_send += 1
            continue
        included.append(e)

    now_str = datetime.utcnow().strftime("%Y-%m-%d %H:%M UTC")
    status_banner = (
        "APPROVED EXTERNAL PACKET (5-Point Gate Verified)"
        if mode == "final_export"
        else "DRAFT PREVIEW — NOT APPROVED FOR EXTERNAL RELEASE"
    )

    lines = [
        f"# {title or 'LibbyHD Evidence & Care Brief'}",
        "",
        f"> **Status:** {status_banner}",
        f"> **Generated:** {now_str}",
    ]
    if recipient:
        lines.append(f"> **Intended Recipient:** {recipient}")
    if case_id:
        lines.append(f"> **Case:** `{case_id}`")
    if person_id and person_id in LIBBY_PEOPLE:
        p = LIBBY_PEOPLE[person_id]
        lines.append(f"> **Person:** {p['name']} (`{p['id']}` — {p['role']})")
    lines.append(f"> **Included Records:** {len(included)} (Excluded `do_not_send`: {excluded_do_not_send})")
    lines.append("")
    lines.append("---")
    lines.append("")

    # Separate Callum vs Finnley care summary if either child has records
    if any(e.person_id in ("USER-003", "USER-004") for e in included):
        ratios = compute_care_ratios(included, days=0)
        c = ratios["callum"]
        f = ratios["finnley"]
        r = ratios["ratios"]
        lines.extend([
            "## Separate Care & Feeding Intensity Summary (Callum vs. Finnley)",
            "",
            "*Per LibbyHD governance, Callum (`USER-003`, Baby A · left) and Finnley (`USER-004`, Baby B · right) are recorded separately and never merged.*",
            "",
            "| Person | Feeds | Total Feed Min | Avg Feed Min | Choking/Regurg Reports | SVT Checks | Total Care Min |",
            "|---|---:|---:|---:|---:|---:|---:|",
            f"| **Callum** (`USER-003`) | {c['feed_count']} | {c['feed_minutes']} | {c['avg_feed_minutes']} | {c['choking_or_regurg_count']} | {c['svt_check_count']} | {c['total_care_minutes']} |",
            f"| **Finnley** (`USER-004`) | {f['feed_count']} | {f['feed_minutes']} | {f['avg_feed_minutes']} | {f['choking_or_regurg_count']} | {f['svt_check_count']} | {f['total_care_minutes']} |",
            "",
        ])
        if r["finnley_to_callum_avg_feed"] is not None:
            lines.append(f"- **Finnley-to-Callum Avg Feed Duration Ratio:** `{r['finnley_to_callum_avg_feed']}x`")
        if r["finnley_to_callum_total_care"] is not None:
            lines.append(f"- **Finnley-to-Callum Total Care Time Ratio:** `{r['finnley_to_callum_total_care']}x`")
        lines.append("")

    # Cost & Burden Summary (Rule 3: unknown stays required_to_confirm, never 0)
    known_money = 0.0
    known_time = 0
    unknown_money_count = 0
    for e in included:
        cost = costs_by_event.get(e.event_id)
        if not cost:
            unknown_money_count += 1
            continue
        if cost.money_amount is not None:
            known_money += float(cost.money_amount)
        else:
            unknown_money_count += 1
        if cost.parking_amount is not None:
            known_money += float(cost.parking_amount)
        if cost.time_minutes is not None:
            known_time += int(cost.time_minutes)

    lines.extend([
        "## Cost & Caregiver Burden Summary (Rule 3)",
        f"- **Documented direct money/parking total:** `${known_money:,.2f}`",
        f"- **Documented time burden:** `{known_time} minutes` ({round(known_time / 60.0, 1)} hours)",
        f"- **Records with money cost `required_to_confirm`:** `{unknown_money_count}` *(unknown cost is not zero)*",
        "",
        "## Chronological Event & Evidence Ledger",
        "",
    ])

    for e in sorted(included, key=lambda x: x.occurred_at or datetime.min):
        when = e.occurred_at.strftime("%Y-%m-%d %H:%M") if e.occurred_at else "date_required_to_confirm"
        p = LIBBY_PEOPLE.get(e.person_id, {"name": e.person_id})
        cost = costs_by_event.get(e.event_id)
        lines.append(f"### {when} — {e.event_id} ({p['name']})")
        lines.append(
            f"- **Type:** `{e.event_type}` | **Case:** `{e.case_id}` | "
            f"**Source Status:** `{e.source_status}` | **Review:** `{e.review_status}` | **SME:** `{e.sme_assigned}`"
        )
        if e.source_id:
            lines.append(f"- **Source Citation:** `{e.source_id}`")
        if e.contact:
            lines.append(f"- **Contact / Provider:** {e.contact}")
        lines.append(f"- **Summary:** {e.summary}")
        if e.verbatim_quote:
            lines.append(f"- **Verbatim Quote (Rule 5):** \"{e.verbatim_quote}\"")
        if e.duration_minutes is not None:
            lines.append(f"- **Duration:** {e.duration_minutes} min")
        if cost:
            money_str = f"${cost.money_amount:,.2f}" if cost.money_amount is not None else "required_to_confirm"
            time_str = f"{cost.time_minutes} min" if cost.time_minutes is not None else "required_to_confirm"
            lines.append(
                f"- **Cost/Burden (`{cost.cost_id}`):** money=`{money_str}`, time=`{time_str}`, "
                f"pain=`{cost.pain_impact}`, fatigue=`{cost.fatigue_impact}`, caregiver=`{cost.caregiver_impact}`, "
                f"proof=`{cost.proof_status}`"
            )
        lines.append("")

    return {
        "ok": True,
        "mode": mode,
        "status_banner": status_banner,
        "included_count": len(included),
        "excluded_do_not_send": excluded_do_not_send,
        "markdown": "\n".join(lines),
    }
