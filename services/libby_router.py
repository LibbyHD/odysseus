"""LibbyHD Intent Router, Self-Learning Corrections, Office Rooms (Call-Forward),
Witness Bench, Sky Node Brain Constellation, and Nonverbal Handoff service.

Implements the true North Star from LIBBY_AGENT_OPERATING_CHARTER.md,
LIBBY_AGENT_HANDSHAKE.md, LIBBY_COMMONS_FRONT_DOOR.md, and CLAUDE_DESIGN_HANDOFF.md:
- Capture first. Classify later. Never delete raw.
- Messy input -> Intent Router -> Triage Queue (confirm or correct & learn) -> Ledger.
- Never silently mutate the Event Ledger; make uncertainty explicitly visible.
- Every life issue has an Office Room; every SME/agent sits on the Witness Bench
  with explicit can-testify / cannot-testify boundaries.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import uuid
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

from core.database import (
    GalleryImage,
    LibbyAuditLog,
    LibbyCorrectionRule,
    LibbyCostRecord,
    LibbyEvent,
    LibbyTriageItem,
)
from services.libbyhd_service import (
    LIBBY_PEOPLE,
    _write_audit,
    compute_care_ratios,
    create_libby_event,
    event_to_dict,
    load_graph_overview,
    search_knowledge_graph,
)

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Office Rooms (Assembly Hall / Office Building Metaphor)
# ---------------------------------------------------------------------------

OFFICE_ROOMS: List[Dict[str, Any]] = [
    {
        "id": "finnley_care",
        "name": "Finnley Care & SVT Office",
        "subtitle": "Baby B · right · USER-004 · Monitoring, Choking, DTC & Respite",
        "accent": "#c9a0e8",
        "risk": "urgent",
        "default_person": "USER-004",
        "cases": ["FINNLEY_CARE", "FINNLEY_SVT"],
        "agencies": ["McMaster Children's Hospital", "Paediatric Cardiology", "Ontario Health atHome"],
        "graph_keywords": ["finnley", "svt", "propranolol", "choking", "respite", "dtc", "cardiology"],
        "privacy_boundary": "Strictly Finnley (USER-004) only. Never merge with Callum (USER-003). Never calculate or alter medication doses.",
        "keywords": ["finnley", "finley", "baby b", "svt", "propranolol", "chok", "regurg", "cardiology", "mcmaster", "rhythm", "vagal", "dtc", "respite"],
    },
    {
        "id": "callum_care",
        "name": "Callum Individual Office",
        "subtitle": "Baby A · left · USER-003 · Separate Feeds & Care Baseline",
        "accent": "#7fb2e6",
        "risk": "normal",
        "default_person": "USER-003",
        "cases": ["CALLUM"],
        "agencies": ["Paediatric Care Team"],
        "graph_keywords": ["callum"],
        "privacy_boundary": "Strictly Callum (USER-003) only. Never merge with Finnley (USER-004).",
        "keywords": ["callum", "baby a"],
    },
    {
        "id": "formula_supply",
        "name": "Twin Formula Supply Office",
        "subtitle": "Prescriptions, Refills, Pharmacy Adjudication & Stock",
        "accent": "#5cc8b0",
        "risk": "urgent",
        "default_person": "HOUSEHOLD",
        "cases": ["FORMULA"],
        "agencies": ["Preston Medical Centre / Dr. Misra", "Hespeler Pharmacy", "Shoppers Drug Mart"],
        "graph_keywords": ["formula", "hespeler", "preston", "misra", "pharmacy"],
        "privacy_boundary": "Keep separate nutrition forms & prescriptions per child (Callum vs. Finnley).",
        "keywords": ["formula", "hespeler", "pharmacy", "preston", "misra", "shoppers", "refill", "nutramigen", "alimentum", "vitalpeptide", "prescription", "rx"],
    },
    {
        "id": "odsp_mccss",
        "name": "ODSP / Traverse / OBIA Office",
        "subtitle": "USER-001 · Disability Supports, Case Management & Advocacy",
        "accent": "#e8b25c",
        "risk": "high",
        "default_person": "USER-001",
        "cases": ["ODSP"],
        "agencies": ["ODSP", "MCCSS", "Traverse Independence", "OBIA", "BIAWW"],
        "graph_keywords": ["odsp", "mccss", "traverse", "obia", "disability", "special necessities"],
        "privacy_boundary": "NEVER mix Kellsie pregnancy/obstetric medical material into ODSP or benefits exports.",
        "keywords": ["odsp", "mccss", "traverse", "obia", "biaww", "caseworker", "disability", "benefit", "mandatory special", "intake", "referral"],
    },
    {
        "id": "matthew_medical",
        "name": "Matthew Medical & OH@Home Office",
        "subtitle": "USER-001 · Ostomy, NSWOC, Dental, GI & MyChart",
        "accent": "#e8b25c",
        "risk": "high",
        "default_person": "USER-001",
        "cases": ["MATTHEW"],
        "agencies": ["Ontario Health atHome", "NSWOC", "Intestinal Failure Clinic", "Dental"],
        "graph_keywords": ["ostomy", "nswoc", "dental", "mychart", "matthew", "gi"],
        "privacy_boundary": "Private medical records stay in Drive / local vault; never expose without Rule 6 redaction & consent.",
        "keywords": ["ostomy", "nswoc", "dental", "dentist", "oh@home", "athome", "mychart", "gi ", "forbes", "stoma", "supplies", "matthew"],
    },
    {
        "id": "kellsie_support",
        "name": "Kellsie Care & Relief Office",
        "subtitle": "USER-002 · Caregiver Coverage, Protected Rest & Support",
        "accent": "#5cc8b0",
        "risk": "high",
        "default_person": "USER-002",
        "cases": ["KELLSIE"],
        "agencies": ["Respite / Home-Care", "Family Coverage"],
        "graph_keywords": ["kellsie", "coverage", "relief", "rest", "respite"],
        "privacy_boundary": "Keep Kellsie (USER-002) private medical & pregnancy records strictly isolated from ODSP/Rogers/third-party exports.",
        "keywords": ["kellsie", "grandparent", "babysitter", "coverage", "relief", "rest block", "mom"],
    },
    {
        "id": "rogers_dispute",
        "name": "Rogers Dispute Office",
        "subtitle": "Recordings, Billing Claims, CCTS & Evidence Inventory",
        "accent": "#e07a6e",
        "risk": "medium",
        "default_person": "HOUSEHOLD",
        "cases": ["ROGERS"],
        "agencies": ["Rogers Communications", "CCTS"],
        "graph_keywords": ["rogers"],
        "privacy_boundary": "Keep strictly commercial/billing scope; NEVER include medical or family records.",
        "keywords": ["rogers", "ccts", "telecom", "cell bill", "internet bill", "dispute"],
    },
    {
        "id": "finance_receipts",
        "name": "Receipts & Cost/Burden Office",
        "subtitle": "Direct Expenses, Parking, Travel, Reimbursements & Missing Proofs",
        "accent": "#e8b25c",
        "risk": "medium",
        "default_person": "HOUSEHOLD",
        "cases": ["ODSP", "RECORDS"],
        "agencies": ["ODSP Reimbursement", "CRA DTC"],
        "graph_keywords": ["money", "receipt", "cost", "reimburs", "financial"],
        "privacy_boundary": "Unknown cost is required_to_confirm, never $0. Tag missing proofs as receipt_needed.",
        "keywords": ["receipt", "parking", "taxi", "uber", "gas", "paid", "cost", "invoice", "bill", "reimburs", "$"],
    },
    {
        "id": "household_ops",
        "name": "Household & Records Office",
        "subtitle": "FOI / MFIPPA, MTO, Drive Vault, Food & Daily Operations",
        "accent": "#b9b3a9",
        "risk": "normal",
        "default_person": "HOUSEHOLD",
        "cases": ["RECORDS"],
        "agencies": ["MTO", "FOI / MFIPPA", "Family Food"],
        "graph_keywords": ["foi", "mto", "food", "household", "records"],
        "privacy_boundary": "General operations; route personal medical items to their dedicated individual office.",
        "keywords": ["foi", "mfippa", "mto", "license", "grocery", "food", "household", "rent", "records"],
    },
]

ROOMS_BY_ID = {r["id"]: r for r in OFFICE_ROOMS}

# ---------------------------------------------------------------------------
# Witness Bench (SME Registry with Can / Cannot Testify Scope)
# ---------------------------------------------------------------------------

WITNESS_BENCH: List[Dict[str, Any]] = [
    {
        "sme_id": "SME_Libby",
        "name": "Libby (Orchestrator & Intake Witness)",
        "role": "Intent Router · Source Register · Timeline Keeper",
        "rooms": [r["id"] for r in OFFICE_ROOMS],
        "can_testify": [
            "Exact timestamp and SHA-256 hash when raw evidence or messy input entered LibbyHD",
            "Source status classification (source_supported vs intake_reported vs required_to_confirm)",
            "Verbatim quotes captured without alteration (Rule 5) and audit trail history (Rule 2)",
        ],
        "cannot_testify": [
            "Medical diagnoses, clinical prognosis, or medication dose calculations",
            "Legal advice or unverified facts lacking primary sources",
        ],
    },
    {
        "sme_id": "SME_Care_Chronology",
        "name": "Paediatric Care & Ratio Witness",
        "role": "Separate Child Care Logs (Callum USER-003 vs. Finnley USER-004)",
        "rooms": ["finnley_care", "callum_care", "formula_supply", "kellsie_support"],
        "can_testify": [
            "Separate logged feeding durations, counts, and auto-calculated Finnley:Callum care ratios",
            "Parent-reported choking/regurgitation and SVT check timestamps linked to source records",
            "Trained caregiver coverage hours vs. single-caregiver dependency evidence for respite/DTC",
        ],
        "cannot_testify": [
            "Clinical interpretation of cardiac rhythms or modifying Propranolol dosing",
            "Merging Callum and Finnley into one combined twin timeline",
        ],
    },
    {
        "sme_id": "SME_Benefits_Advocacy",
        "name": "ODSP / Traverse / OBIA Advocacy Witness",
        "role": "Disability Supports, Accommodations & Cost/Burden Rollups",
        "rooms": ["odsp_mccss", "matthew_medical", "finance_receipts"],
        "can_testify": [
            "Documented direct costs, travel/parking, time burden, and items marked required_to_confirm",
            "Functional accommodation needs and verbatim impact statements for caseworkers/clinicians",
            "Verified source citations and Rule 6 redaction/consent readiness before release",
        ],
        "cannot_testify": [
            "Agency eligibility determinations or sharing Kellsie medical records in Matthew/ODSP packets",
        ],
    },
    {
        "sme_id": "SME_Records_Dispute",
        "name": "Records, FOI & Commercial Dispute Witness",
        "role": "Rogers Dispute · FOI/MFIPPA · MTO · Missing Evidence Queue",
        "rooms": ["rogers_dispute", "household_ops", "finance_receipts"],
        "can_testify": [
            "Inventory of recordings, letters, bills, SHA-256 provenance, and missing agency records",
            "Chronological sequence of calls, hold times, and unanswered written requests",
        ],
        "cannot_testify": [
            "Formal legal representation or claiming unreceived agency recordings exist without proof",
        ],
    },
    {
        "sme_id": "SME_Taxonomy_Archivist",
        "name": "Sorting, Tagging & High-Rise Filing Archivist",
        "role": "Auto-Classification · Tag Taxonomy · Floor/Office/Cabinet Filing · Duplicate Quarantine",
        "rooms": [r["id"] for r in OFFICE_ROOMS],
        "can_testify": [
            "Exact High-Rise Floor, Office/Boardroom/Conference Room/File Cabinet placement and tag taxonomy for every note, Drive file, or triage record",
            "Detection of duplicate copies like (1)/(2), RAW_BACKUP clutter, untagged notes, and privacy-sensitive boundaries (do_not_send, Kellsie isolation, Callum vs. Finnley separation)",
            "Provenance of every learned routing/sorting rule confirmed by Matthew",
        ],
        "cannot_testify": [
            "Deleting or overwriting raw originals (duplicates and raw backups are quarantined into Basement Vault B1, never deleted)",
            "Altering verbatim severity quotes, calculating medication doses, or merging Callum (USER-003) and Finnley (USER-004)",
        ],
    },
]


# ---------------------------------------------------------------------------
# Intent Router (Messy Input -> Inferred Triage Item, Zero Silent Mutation)
# ---------------------------------------------------------------------------

def _extract_duration_minutes(text: str) -> Optional[int]:
    m_hr = re.search(r"(\d+(?:\.\d+)?)\s*(?:hours?|hrs?|h)\b", text, re.I)
    if m_hr:
        return max(1, int(round(float(m_hr.group(1)) * 60)))
    m_min = re.search(r"(\d+)\s*(?:minutes?|mins?|m)\b", text, re.I)
    if m_min:
        return max(1, int(m_min.group(1)))
    return None


def _extract_money(text: str) -> Optional[float]:
    m = re.search(r"\$\s*(\d+(?:\.\d{1,2})?)", text)
    if m:
        return float(m.group(1))
    m2 = re.search(r"(\d+(?:\.\d{1,2})?)\s*(?:dollars?|cad|bucks)\b", text, re.I)
    if m2:
        return float(m2.group(1))
    return None


def _next_triage_id(db, dt: datetime) -> str:
    day = dt.strftime("%Y%m%d")
    prefix = f"TRG-{day}-"
    cnt = db.query(LibbyTriageItem).filter(LibbyTriageItem.triage_id.like(f"{prefix}%")).count()
    seq = cnt + 1
    while True:
        tid = f"{prefix}{seq:03d}"
        if not db.query(LibbyTriageItem.id).filter(LibbyTriageItem.triage_id == tid).first():
            return tid
        seq += 1


def route_messy_input(
    db,
    owner: Optional[str],
    raw_text: str,
    *,
    channel: str = "front_door",
    attachment_name: Optional[str] = None,
    attachment_bytes: Optional[bytes] = None,
    attachment_mime: Optional[str] = None,
    hint_room: Optional[str] = None,
) -> Dict[str, Any]:
    """Classify messy text/file into a confirmable Triage Item without mutating the Ledger."""
    clean_text = (raw_text or "").strip()
    if not clean_text and not attachment_bytes:
        raise ValueError("Drop some text, voice note, screenshot, or file first.")

    # Preserve raw attachment: SHA-256 + OCR + Gallery vault (if image/video)
    att_sha = None
    att_gallery_id = None
    att_ocr = ""
    if attachment_bytes:
        att_sha = hashlib.sha256(attachment_bytes).hexdigest()
        ext = (attachment_name or "").rsplit(".", 1)[-1].lower() if attachment_name and "." in attachment_name else ""
        if ext in ("png", "jpg", "jpeg", "webp", "gif", "mp4", "mov", "webm"):
            try:
                from services.google_media import extract_ocr_text, ingest_gallery_bytes
                if ext in ("png", "jpg", "jpeg", "webp", "gif"):
                    att_ocr = extract_ocr_text(attachment_bytes)
                ing = ingest_gallery_bytes(
                    db,
                    owner or "",
                    attachment_bytes,
                    attachment_name or f"intake.{ext}",
                    source="libby_intake",
                    model_label="libby_intake",
                    mime_type=attachment_mime,
                    prompt_override=clean_text[:200] or (attachment_name or "Libby intake"),
                    run_ocr=False,
                    run_embed=True,
                )
                att_gallery_id = ing.get("id")
                if att_gallery_id and att_ocr:
                    g_img = db.query(GalleryImage).filter(GalleryImage.id == att_gallery_id).first()
                    if g_img and not g_img.ocr_text:
                        g_img.ocr_text = att_ocr
            except Exception as exc:
                logger.debug(f"Triage attachment gallery ingest skipped: {exc}")

    combined = " ".join(p for p in (clean_text, attachment_name or "", att_ocr) if p).strip()
    low = combined.lower()

    uncertainty: List[str] = []
    matched_rules: List[str] = []

    # 1. Check Matthew's self-learned correction rules FIRST
    rq = db.query(LibbyCorrectionRule).filter(LibbyCorrectionRule.is_active == True)
    if owner:
        rq = rq.filter((LibbyCorrectionRule.owner == owner) | (LibbyCorrectionRule.owner == None))
    rules = rq.order_by(LibbyCorrectionRule.times_applied.desc()).all()

    room_id = hint_room if hint_room in ROOMS_BY_ID else None
    person_id: Optional[str] = None
    case_id: Optional[str] = None
    event_type: Optional[str] = None
    intent: Optional[str] = None

    for rule in rules:
        trig = (rule.trigger_phrase or "").strip().lower()
        if trig and trig in low:
            matched_rules.append(rule.id)
            if not room_id and rule.target_room in ROOMS_BY_ID:
                room_id = rule.target_room
            if not person_id and rule.target_person_id in LIBBY_PEOPLE:
                person_id = rule.target_person_id
            if not case_id and rule.target_case_id:
                case_id = rule.target_case_id
            if not event_type and rule.target_event_type:
                event_type = rule.target_event_type
            if not intent and rule.target_intent:
                intent = rule.target_intent
            rule.times_applied = (rule.times_applied or 0) + 1

    # 2. Infer Office Room via keyword scoring (with strong priority for explicit person/case anchors)
    anchor_boosts: Dict[str, int] = {}
    if any(k in low for k in ("finnley", "finley", "baby b")) and not any(k in low for k in ("callum", "baby a")):
        anchor_boosts["finnley_care"] = 4
    if any(k in low for k in ("callum", "baby a")) and not any(k in low for k in ("finnley", "finley", "baby b")):
        anchor_boosts["callum_care"] = 4
    if any(k in low for k in ("rogers", "ccts")):
        anchor_boosts["rogers_dispute"] = 4
    if any(k in low for k in ("odsp", "mccss", "traverse", "obia", "biaww")):
        anchor_boosts["odsp_mccss"] = 3
    if any(k in low for k in ("formula", "hespeler", "nutramigen", "alimentum", "vitalpeptide")):
        anchor_boosts["formula_supply"] = 3
    if any(k in low for k in ("ostomy", "nswoc", "oh@home", "stoma")):
        anchor_boosts["matthew_medical"] = 3
    if "kellsie" in low:
        anchor_boosts["kellsie_support"] = 3

    best_room_score = 0
    if not room_id:
        for r in OFFICE_ROOMS:
            sc = sum(1 for kw in r["keywords"] if kw in low) + anchor_boosts.get(r["id"], 0)
            if sc > best_room_score:
                best_room_score = sc
                room_id = r["id"]
    if not room_id:
        room_id = "household_ops"
        uncertainty.append("Could not tell which Office Room this belongs to — defaulted to Household; correct & teach Libby below.")

    room = ROOMS_BY_ID[room_id]

    # 3. Strict Twin Separation check
    mentions_callum = any(k in low for k in ("callum", "baby a"))
    mentions_finnley = any(k in low for k in ("finnley", "finley", "baby b"))
    mentions_twins = "twin" in low or (mentions_callum and mentions_finnley)

    if not person_id:
        if mentions_finnley and not mentions_callum:
            person_id = "USER-004"
        elif mentions_callum and not mentions_finnley:
            person_id = "USER-003"
        elif "kellsie" in low:
            person_id = "USER-002"
        elif "matthew" in low or room_id in ("odsp_mccss", "matthew_medical"):
            person_id = "USER-001"
        else:
            person_id = room["default_person"]

    if not case_id:
        if "svt" in low or "propranolol" in low or "cardiology" in low:
            case_id = "FINNLEY_SVT"
        else:
            case_id = room["cases"][0]

    # 4. Infer event_type and intent
    duration_min = _extract_duration_minutes(combined)
    money_amt = _extract_money(combined)
    has_choking = any(k in low for k in ("chok", "regurg", "spit up", "gag", "blue", "breath"))
    has_svt = any(k in low for k in ("svt", "heart rate", "rhythm", "bpm", "vagal", "propranolol"))

    if not event_type:
        if any(k in low for k in ("feed", "fed", "bottle", "ounce", "oz", "ml")):
            event_type = "feed"
        elif has_choking or has_svt or any(k in low for k in ("symptom", "pain", "flare", "fever")):
            event_type = "symptom"
        elif any(k in low for k in ("voicemail", "called", "phone", "spoke with", "on hold")):
            event_type = "call"
        elif any(k in low for k in ("appointment", "clinic", "visit", "doctor", "dr ")):
            event_type = "appointment"
        elif any(k in low for k in ("coverage", "respite", "grandparent", "rest block", "watched")):
            event_type = "coverage"
        elif money_amt is not None or any(k in low for k in ("receipt", "parking", "paid", "invoice", "cost")):
            event_type = "cost"
        else:
            event_type = "observation"

    if not intent:
        if any(k in low for k in ("remind me", "todo", "to-do", "need to ", "follow up", "don't forget")):
            intent = "create_task"
        elif event_type == "feed":
            intent = "log_feed"
        elif attachment_bytes and not clean_text:
            intent = "attach_evidence"
        elif event_type == "cost":
            intent = "log_cost"
        else:
            intent = "log_event"

    # Guardrail: if feed/symptom mentions both twins, flag uncertainty explicitly!
    if mentions_twins and event_type in ("feed", "symptom", "medication_note"):
        uncertainty.append("Both Callum (A) and Finnley (B) or 'twins' were mentioned — confirm one individual child before committing (never merged).")
        if person_id == "HOUSEHOLD":
            person_id = "USER-004"

    # 5. Source status & honest confidence (never overstate!)
    if attachment_bytes:
        source_status = "source_supported"
    elif money_amt is not None and "receipt" not in low:
        source_status = "receipt_needed"
        uncertainty.append("Dollar amount mentioned without an attached receipt — marked receipt_needed.")
    else:
        source_status = "intake_reported"
        uncertainty.append("No primary file/document attached yet — marked intake_reported.")

    if money_amt is None and event_type in ("appointment", "call", "cost", "symptom"):
        uncertainty.append("Direct cost not stated — paired COST record will remain required_to_confirm (never $0).")

    if matched_rules and not mentions_twins:
        confidence = "high" if attachment_bytes else "medium"
    elif best_room_score >= 2 and not mentions_twins:
        confidence = "medium"
    else:
        confidence = "low"

    # Suggested short summary + verbatim preservation
    summary = clean_text.splitlines()[0][:180] if clean_text else f"Attached {attachment_name or 'evidence'}"
    proposed = {
        "summary": summary,
        "verbatim_quote": clean_text,
        "duration_minutes": duration_min,
        "money_amount": money_amt,
        "care_flags": {"choking": has_choking, "svt_check": has_svt},
        "source_id": f"SRC-INTAKE-{att_sha[:8].upper()}" if att_sha else "",
        "sme_assigned": _default_sme_for_room(room_id),
    }

    now = datetime.utcnow()
    tid = _next_triage_id(db, now)
    item = LibbyTriageItem(
        id=str(uuid.uuid4()),
        triage_id=tid,
        owner=owner,
        channel=channel,
        raw_text=clean_text,
        attachment_name=attachment_name,
        attachment_sha256=att_sha,
        attachment_gallery_id=att_gallery_id,
        attachment_ocr_text=att_ocr,
        inferred_intent=intent,
        inferred_room=room_id,
        inferred_person_id=person_id,
        inferred_case_id=case_id,
        inferred_event_type=event_type,
        inferred_source_status=source_status,
        confidence=confidence,
        uncertainty_notes=json.dumps(uncertainty),
        proposed_action_json=json.dumps(proposed),
        matched_rules_json=json.dumps(matched_rules),
        status="pending",
    )
    db.add(item)
    _write_audit(
        db, owner, "triage", tid, "routed",
        actor="SME_Libby",
        reason=f"Routed messy {channel} input -> room={room_id}, person={person_id}, confidence={confidence}",
        meta={"matched_rules": matched_rules, "has_attachment": bool(attachment_bytes)},
    )
    db.commit()
    return triage_to_dict(item)


def _default_sme_for_room(room_id: str) -> str:
    if room_id in ("finnley_care", "callum_care", "formula_supply", "kellsie_support"):
        return "SME_Care_Chronology"
    if room_id in ("odsp_mccss", "matthew_medical"):
        return "SME_Benefits_Advocacy"
    if room_id in ("rogers_dispute", "household_ops"):
        return "SME_Records_Dispute"
    return "SME_Libby"


def triage_to_dict(t: LibbyTriageItem) -> Dict[str, Any]:
    room = ROOMS_BY_ID.get(t.inferred_room) or {"id": t.inferred_room, "name": t.inferred_room, "accent": "#b9b3a9"}
    person = LIBBY_PEOPLE.get(t.inferred_person_id) or {"id": t.inferred_person_id, "short": t.inferred_person_id, "role": "", "accent": "#b9b3a9"}
    try:
        unc = json.loads(t.uncertainty_notes or "[]")
    except Exception:
        unc = []
    try:
        prop = json.loads(t.proposed_action_json or "{}")
    except Exception:
        prop = {}
    try:
        rules = json.loads(t.matched_rules_json or "[]")
    except Exception:
        rules = []
    return {
        "id": t.id,
        "triage_id": t.triage_id,
        "channel": t.channel,
        "raw_text": t.raw_text,
        "attachment_name": t.attachment_name,
        "attachment_sha256": t.attachment_sha256,
        "attachment_gallery_id": t.attachment_gallery_id,
        "attachment_ocr_text": t.attachment_ocr_text or "",
        "inferred_intent": t.inferred_intent,
        "inferred_room": t.inferred_room,
        "room_name": room["name"],
        "room_accent": room["accent"],
        "inferred_person_id": t.inferred_person_id,
        "person_name": person["short"],
        "person_role": person["role"],
        "person_accent": person["accent"],
        "inferred_case_id": t.inferred_case_id,
        "inferred_event_type": t.inferred_event_type,
        "inferred_source_status": t.inferred_source_status,
        "confidence": t.confidence,
        "uncertainty_notes": unc,
        "proposed": prop,
        "matched_rules": rules,
        "status": t.status,
        "committed_event_id": t.committed_event_id,
        "created_at": t.created_at.isoformat() if t.created_at else None,
        "resolved_at": t.resolved_at.isoformat() if t.resolved_at else None,
    }


def confirm_triage_item(
    db,
    owner: Optional[str],
    item: LibbyTriageItem,
    overrides: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Confirm a Triage Item into the canonical Event Ledger (and optionally learn a correction rule)."""
    overrides = overrides or {}
    if item.status != "pending":
        raise ValueError(f"Triage item {item.triage_id} is already {item.status}")

    try:
        prop = json.loads(item.proposed_action_json or "{}")
    except Exception:
        prop = {}

    final_room = (overrides.get("room") or overrides.get("room_id") or item.inferred_room).strip()
    final_person = (overrides.get("person_id") or item.inferred_person_id).strip().upper()
    final_case = (overrides.get("case_id") or item.inferred_case_id).strip().upper()
    final_type = (overrides.get("event_type") or item.inferred_event_type).strip().lower()
    final_source_status = (overrides.get("source_status") or item.inferred_source_status).strip()
    final_summary = (overrides.get("summary") or prop.get("summary") or item.raw_text or "Captured item").strip()

    was_corrected = (
        final_room != item.inferred_room
        or final_person != item.inferred_person_id
        or final_case != item.inferred_case_id
        or final_type != item.inferred_event_type
    )

    # Commit to canonical Event + Cost Ledger
    event_dict = create_libby_event(
        db,
        owner,
        {
            "person_id": final_person,
            "case_id": final_case,
            "event_type": final_type,
            "summary": final_summary,
            "verbatim_quote": prop.get("verbatim_quote") or item.raw_text,
            "source_id": prop.get("source_id") or "",
            "source_status": final_source_status,
            "sme_assigned": _default_sme_for_room(final_room),
            "duration_minutes": overrides.get("duration_minutes", prop.get("duration_minutes")),
            "care_flags": prop.get("care_flags") or {},
            "cost": {
                "money_amount": overrides.get("money_amount", prop.get("money_amount")),
                "time_minutes": overrides.get("duration_minutes", prop.get("duration_minutes")),
            },
            "notes": f"Confirmed from {item.triage_id}" + (f" · attachment sha256:{item.attachment_sha256[:12]}" if item.attachment_sha256 else ""),
        },
    )

    # Self-learning loop: if user corrected OR gave a trigger_phrase, persist a LibbyCorrectionRule!
    learned_rule = None
    learn_phrase = (overrides.get("learn_phrase") or "").strip()
    if not learn_phrase and was_corrected and overrides.get("remember_correction", True):
        # Extract the most distinctive 1-2 word token from raw_text as default learned phrase
        words = [w for w in re.findall(r"[A-Za-z0-9@]{4,}", item.raw_text or "") if w.lower() not in ("this", "that", "with", "from", "about", "today", "just", "have", "need", "please", "minutes")]
        if words:
            learn_phrase = words[0].lower()

    if learn_phrase:
        existing_rule = (
            db.query(LibbyCorrectionRule)
            .filter(
                LibbyCorrectionRule.trigger_phrase == learn_phrase.lower(),
                LibbyCorrectionRule.is_active == True,
            )
            .first()
        )
        rule_reason = overrides.get("reason") or overrides.get("learn_reason")
        if existing_rule:
            existing_rule.target_room = final_room
            existing_rule.target_person_id = final_person
            existing_rule.target_case_id = final_case
            existing_rule.target_event_type = final_type
            existing_rule.reason = rule_reason or f"Updated from {item.triage_id}"
            learned_rule = existing_rule
        else:
            learned_rule = LibbyCorrectionRule(
                id=str(uuid.uuid4()),
                owner=owner,
                trigger_phrase=learn_phrase.lower()[:160],
                target_room=final_room,
                target_person_id=final_person,
                target_case_id=final_case,
                target_event_type=final_type,
                reason=rule_reason or f"Learned from correction on {item.triage_id}",
                times_applied=0,
                is_active=True,
            )
            db.add(learned_rule)
        _write_audit(
            db, owner, "correction_rule", learn_phrase.lower(), "learned",
            actor="Matthew",
            reason=f"'{learn_phrase.lower()}' -> room={final_room}, person={final_person}, case={final_case}",
        )

    item.inferred_room = final_room
    item.inferred_person_id = final_person
    item.inferred_case_id = final_case
    item.inferred_event_type = final_type
    item.inferred_source_status = final_source_status
    item.status = "corrected_and_confirmed" if was_corrected else "confirmed"
    item.committed_event_id = event_dict["event_id"]
    item.resolved_at = datetime.utcnow()
    db.commit()

    return {
        "ok": True,
        "triage": triage_to_dict(item),
        "event": event_dict,
        "learned_rule": {
            "id": learned_rule.id,
            "trigger_phrase": learned_rule.trigger_phrase,
            "target_room": learned_rule.target_room,
            "target_person_id": learned_rule.target_person_id,
            "target_case_id": learned_rule.target_case_id,
        } if learned_rule else None,
    }


# ---------------------------------------------------------------------------
# Office Room Call-Forward Dossier (10-Point Call-Forward Rule)
# ---------------------------------------------------------------------------

def list_office_rooms_status(db, owner: Optional[str]) -> List[Dict[str, Any]]:
    ev_q = db.query(LibbyEvent).filter(LibbyEvent.is_active == True)
    tr_q = db.query(LibbyTriageItem).filter(LibbyTriageItem.status == "pending")
    if owner:
        ev_q = ev_q.filter(LibbyEvent.owner == owner)
        tr_q = tr_q.filter(LibbyTriageItem.owner == owner)
    events = ev_q.all()
    pending_triage = tr_q.all()

    out = []
    for r in OFFICE_ROOMS:
        case_set = set(r["cases"])
        room_events = [e for e in events if e.case_id in case_set or (r["default_person"] in ("USER-003", "USER-004") and e.person_id == r["default_person"])]
        room_triage = [t for t in pending_triage if t.inferred_room == r["id"]]
        needs_confirm = sum(1 for e in room_events if e.source_status in ("required_to_confirm", "receipt_needed", "agency_controlled_record_needed"))
        out.append({
            "id": r["id"],
            "name": r["name"],
            "subtitle": r["subtitle"],
            "accent": r["accent"],
            "risk": r["risk"],
            "default_person": r["default_person"],
            "cases": r["cases"],
            "agencies": r["agencies"],
            "event_count": len(room_events),
            "pending_triage": len(room_triage),
            "missing_proof_count": needs_confirm,
        })
    return out


def build_room_dossier(db, owner: Optional[str], room_id: str) -> Dict[str, Any]:
    """Call everyone forward into an Office Room (LIBBY_COMMONS_FRONT_DOOR.md 10-point rule)."""
    room = ROOMS_BY_ID.get(room_id)
    if not room:
        raise ValueError(f"Unknown office room: {room_id}")

    ev_q = db.query(LibbyEvent).filter(LibbyEvent.is_active == True)
    tr_q = db.query(LibbyTriageItem).filter(LibbyTriageItem.inferred_room == room_id, LibbyTriageItem.status == "pending")
    if owner:
        ev_q = ev_q.filter(LibbyEvent.owner == owner)
        tr_q = tr_q.filter(LibbyTriageItem.owner == owner)
    all_events = ev_q.order_by(LibbyEvent.occurred_at.desc()).all()
    case_set = set(room["cases"])
    room_events = [
        e for e in all_events
        if e.case_id in case_set or (room["default_person"] in ("USER-003", "USER-004") and e.person_id == room["default_person"])
    ]
    evt_ids = [e.event_id for e in room_events]
    costs_map: Dict[str, LibbyCostRecord] = {}
    if evt_ids:
        for c in db.query(LibbyCostRecord).filter(LibbyCostRecord.event_id.in_(evt_ids)).all():
            costs_map[c.event_id] = c

    # Relevant Knowledge Graph files
    kg_hits: List[Dict[str, Any]] = []
    seen_paths = set()
    for kw in room["graph_keywords"][:4]:
        for hit in search_knowledge_graph(kw, limit=4):
            if hit["path"] not in seen_paths:
                seen_paths.add(hit["path"])
                kg_hits.append(hit)

    # Missing evidence / unresolved items
    missing: List[str] = []
    for e in room_events:
        if e.source_status in ("required_to_confirm", "receipt_needed", "agency_controlled_record_needed"):
            missing.append(f"{e.event_id} ({e.source_status}): {e.summary}")
        c = costs_map.get(e.event_id)
        if c and c.money_amount is None and c.proof_status == "required_to_confirm":
            missing.append(f"{c.cost_id}: money/burden cost required_to_confirm")

    witnesses = [w for w in WITNESS_BENCH if room_id in w["rooms"]]
    pending_triage = [triage_to_dict(t) for t in tr_q.order_by(LibbyTriageItem.created_at.desc()).all()]

    person_info = LIBBY_PEOPLE.get(room["default_person"], LIBBY_PEOPLE["HOUSEHOLD"])
    next_action = (
        f"Review & confirm {len(pending_triage)} pending triage item(s) in this room."
        if pending_triage
        else (
            f"Resolve {len(missing)} missing source/cost confirmation(s) before external export."
            if missing
            else "Drop any new note, photo, call, or receipt in the Front Door to add to this room."
        )
    )

    return {
        "ok": True,
        "room": room,
        "person": person_info,
        "agencies": room["agencies"],
        "privacy_boundary": room["privacy_boundary"],
        "witnesses": witnesses,
        "pending_triage": pending_triage,
        "events": [event_to_dict(e, costs_map.get(e.event_id)) for e in room_events[:30]],
        "graph_docs": kg_hits[:10],
        "missing_evidence": missing[:12],
        "next_action": next_action,
    }


# ---------------------------------------------------------------------------
# Sky Node Brain Constellation (Systems + People + Rooms + Witnesses + Triage)
# ---------------------------------------------------------------------------

def build_constellation_graph(db, owner: Optional[str]) -> Dict[str, Any]:
    rooms_status = list_office_rooms_status(db, owner)
    nodes: List[Dict[str, Any]] = []
    edges: List[Dict[str, str]] = []

    # Core Hub
    nodes.append({"id": "hub_libby", "label": "Libby Commons", "group": "system", "color": "#e8b25c", "size": 26, "subtitle": "Assembly Hall & Intent Router"})
    for sid, label, sub in (
        ("sys_drive", "Google Drive Vault", "Raw evidence & Photos"),
        ("sys_graph", "FamilyOS Graph", "Obsidian case memory"),
        ("sys_gallery", "Gallery & OCR", "Photos, Picker, Immich, Shares"),
        ("sys_ledger", "Event & Cost Spine", "SOUL.md audited records"),
    ):
        nodes.append({"id": sid, "label": label, "group": "system", "color": "#5cc8b0", "size": 16, "subtitle": sub})
        edges.append({"from": "hub_libby", "to": sid})

    # People (strictly separate!)
    for pid, p in LIBBY_PEOPLE.items():
        if pid == "HOUSEHOLD":
            continue
        nodes.append({"id": pid, "label": p["short"], "group": "person", "color": p["accent"], "size": 20, "subtitle": p["role"]})
        edges.append({"from": "hub_libby", "to": pid})

    # Office Rooms
    for r in rooms_status:
        rid = f"room_{r['id']}"
        nodes.append({
            "id": rid,
            "room_id": r["id"],
            "label": r["name"].replace(" Office", ""),
            "group": "room",
            "color": r["accent"],
            "size": 18 + min(8, r["event_count"] + r["pending_triage"] * 2),
            "subtitle": f"{r['event_count']} records · {r['pending_triage']} triage · {r['risk']}",
            "risk": r["risk"],
        })
        edges.append({"from": "hub_libby", "to": rid})
        if r["default_person"] in ("USER-001", "USER-002", "USER-003", "USER-004"):
            edges.append({"from": r["default_person"], "to": rid})

    # Witnesses / SMEs
    for w in WITNESS_BENCH:
        wid = w["sme_id"]
        nodes.append({"id": wid, "label": w["name"].split(" (")[0], "group": "witness", "color": "#ffd58a", "size": 14, "subtitle": w["role"]})
        for r_id in w["rooms"][:3]:
            edges.append({"from": wid, "to": f"room_{r_id}"})

    # Auto-discovered real notes & wikilinks from FAMILYOS_KNOWLEDGE_GRAPH (zero manual entry)
    try:
        from services.libby_workspace import build_obsidian_graph
        og = build_obsidian_graph()
        if og.get("available") and og.get("nodes"):
            top_notes = [n for n in og["nodes"] if n.get("degree", 0) > 0][:18]
            note_ids = set()
            for nd in top_notes:
                nid = f"note_{nd['id']}"
                note_ids.add(nd["id"])
                nodes.append({
                    "id": nid,
                    "vault_path": nd["id"],
                    "label": nd["label"][:28],
                    "group": "vault_note",
                    "color": nd.get("color", "#7fb2e6"),
                    "size": 12 + min(8, nd.get("degree", 0) // 4),
                    "subtitle": f"{nd['folder']} · {nd['degree']} links",
                })
                edges.append({"from": "sys_graph", "to": nid})
            for e in og.get("edges", []):
                if e["from"] in note_ids and e["to"] in note_ids:
                    edges.append({"from": f"note_{e['from']}", "to": f"note_{e['to']}"})
    except Exception:
        pass

    return {"ok": True, "nodes": nodes, "edges": edges}


# ---------------------------------------------------------------------------
# Nonverbal Handoff Mode (Calm, High-Contrast Clinic / Caseworker Cards)
# ---------------------------------------------------------------------------

def build_nonverbal_handoff(db, owner: Optional[str], mode: str = "matthew_advocacy") -> Dict[str, Any]:
    ev_q = db.query(LibbyEvent).filter(LibbyEvent.is_active == True)
    if owner:
        ev_q = ev_q.filter(LibbyEvent.owner == owner)
    events = ev_q.order_by(LibbyEvent.occurred_at.desc()).all()
    ratios = compute_care_ratios(events, days=7)

    if mode == "finnley_clinic":
        f = ratios["finnley"]
        rt = ratios["ratios"]
        recent_f = [e for e in events if e.person_id == "USER-004" and e.source_status != "do_not_send"][:4]
        return {
            "ok": True,
            "mode": mode,
            "accent": "#c9a0e8",
            "badge": "FINNLEY · BABY B (RIGHT) · USER-004 — INDIVIDUAL RECORD",
            "title": "Clinical & Care Handoff — Finnley Hnatejko-Herbert",
            "alert": "SAFETY: Any acute breathing, colour, or responsiveness change requires immediate clinical/emergency response.",
            "bullets": [
                "Separate child record: Finnley (Baby B, right) is NEVER merged with Callum (Baby A, left).",
                f"Last 7 days logged: {f['feed_count']} feeds ({f['feed_minutes']} min total, avg {f['avg_feed_minutes']} min), {f['choking_or_regurg_count']} parent-reported choking/regurgitation episode(s), {f['svt_check_count']} SVT check(s).",
                f"Care-time comparison vs. Callum (7d): {rt['finnley_to_callum_total_care']}x total care time." if rt["finnley_to_callum_total_care"] is not None else "Separate Callum & Finnley timestamps are being captured for ratio comparison.",
                "Medication note: Family working report for Propranolol must always be reconciled against the prescriber's written record; never calculate or change doses here.",
                "Accessibility request: Please provide written cardiology/monitoring schedule and an objective, visual, clinician-approved monitoring pathway.",
            ],
            "recent_observations": [
                {"when": e.occurred_at.strftime("%Y-%m-%d %H:%M") if e.occurred_at else "", "summary": e.summary, "quote": e.verbatim_quote or "", "status": e.source_status}
                for e in recent_f
            ],
        }

    if mode == "callum_clinic":
        c = ratios["callum"]
        recent_c = [e for e in events if e.person_id == "USER-003" and e.source_status != "do_not_send"][:4]
        return {
            "ok": True,
            "mode": mode,
            "accent": "#7fb2e6",
            "badge": "CALLUM · BABY A (LEFT) · USER-003 — INDIVIDUAL RECORD",
            "title": "Clinical & Care Handoff — Callum Hnatejko-Herbert",
            "alert": "Individual Callum record (Baby A · left). Kept strictly separate from Finnley (Baby B · right).",
            "bullets": [
                f"Last 7 days logged: {c['feed_count']} feeds ({c['feed_minutes']} min total, avg {c['avg_feed_minutes']} min), {c['total_care_minutes']} total care minutes.",
                "Please keep nutrition forms, prescriptions, and clinical notes under Callum individually.",
            ],
            "recent_observations": [
                {"when": e.occurred_at.strftime("%Y-%m-%d %H:%M") if e.occurred_at else "", "summary": e.summary, "quote": e.verbatim_quote or "", "status": e.source_status}
                for e in recent_c
            ],
        }

    if mode == "kellsie_relief":
        cov = ratios["coverage"]
        return {
            "ok": True,
            "mode": mode,
            "accent": "#5cc8b0",
            "badge": "KELLSIE · USER-002 — CARE COVERAGE & RESPITE HANDOFF",
            "title": "Caregiver Relief & Trained Coverage Brief",
            "alert": "Trained coverage required for Finnley: untrained babysitters cannot be assumed capable of cardiac rhythm assessment, vagal response, or rapid choking intervention.",
            "bullets": [
                f"Trained caregiver coverage logged (7d): {cov['hours']} hours across {cov['sessions']} session(s).",
                "Goal: Protect a daily uninterrupted rest block whenever trained coverage is present.",
                "Privacy boundary: Kellsie's personal medical records are kept strictly separate from third-party/ODSP/commercial files.",
            ],
            "recent_observations": [],
        }

    # Default: matthew_advocacy (Traverse / OBIA / ODSP / Clinic accommodation handoff)
    recent_m = [e for e in events if e.person_id == "USER-001" and e.source_status != "do_not_send"][:4]
    return {
        "ok": True,
        "mode": "matthew_advocacy",
        "accent": "#e8b25c",
        "badge": "MATTHEW HERBERT · USER-001 — NONVERBAL ACCOMMODATION HANDOFF",
        "title": "Communication & Support Handoff — Matthew Herbert",
        "alert": "I am using a written handoff right now to save cognitive energy and avoid relying on memory.",
        "bullets": [
            "Written follow-up requested: Please provide key next steps, dates, forms, or instructions in writing (or email/portal) so nothing is lost.",
            "Current support priorities: Traverse Independence / OBIA navigation, ODSP/disability supports, ostomy & dental care continuity, and household twin care supports.",
            "Source & consent boundary: Any records shared externally are reviewed and consented first; private family medical records remain separate.",
        ],
        "recent_observations": [
            {"when": e.occurred_at.strftime("%Y-%m-%d %H:%M") if e.occurred_at else "", "summary": e.summary, "quote": e.verbatim_quote or "", "status": e.source_status}
            for e in recent_m
        ],
    }
