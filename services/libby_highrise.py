"""LibbyHD High-Rise Building Spatial Architecture & SME_Taxonomy_Archivist Engine.

Models Matthew Herbert's life operating system as a multi-floor High-Rise Building:
- Each FLOOR is an ecosystem (Penthouse, Paediatric Care, Advocacy/Benefits,
  Medical & Caregiver Support, Commercial/Finance, Lobby/Sorting, Basement Vault).
- Each floor contains explicitly typed SPACES:
    * boardroom  — multi-SME synthesis, packet approval, executive advocacy
    * conference — clinic/agency meetings, handoffs, intake coordination
    * office     — dedicated person/case workspace (strict Callum vs. Finnley separation)
    * cabinet    — primary artifacts, receipts, recordings, locked privacy/quarantine drawers

Powered by `SME_Taxonomy_Archivist` (Sorting, Tagging & High-Rise Filing Archivist):
- Capture first, never delete raw originals.
- Quarantines `RAW_BACKUP_*` and duplicate `(1)` copies into Basement Vault (B1) so
  upper floors stay clean and navigable without losing provenance.
- Enforces SOUL.md privacy walls: `do_not_send` locked drawer, Kellsie medical isolation,
  and strict Callum (USER-003) vs. Finnley (USER-004) separation.
"""

from __future__ import annotations

import logging
import re
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from core.database import LibbyEvent, LibbyTriageItem
from services.libby_agent_control import list_chat_transcripts
from services.libby_workspace import (
    build_obsidian_graph,
    get_drive_root,
    get_knowledge_graph_dir,
    read_vault_note,
    save_vault_note,
)

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# High-Rise Building Floor & Space Architecture (Floors F6 -> B1)
# ---------------------------------------------------------------------------

HIGHRISE_FLOORS: List[Dict[str, Any]] = [
    {
        "id": "F6",
        "code": "PH · F6",
        "name": "Penthouse — Executive Advocacy & Synthesis",
        "ecosystem": "Executive Command, Multi-SME Synthesis & Live Queues",
        "accent": "#e8b25c",
        "sme_ids": ["SME_Libby", "SME_Benefits_Advocacy"],
        "spaces": [
            {
                "id": "ph_boardroom",
                "type": "boardroom",
                "name": "Executive Advocacy Boardroom",
                "subtitle": "Beside-Me Presenter · Rule 6 Packet Export · Multi-SME Review",
                "privacy": "5-point Rule 6 gate required before any external release.",
                "drill_query": "DASHBOARD",
                "open_action": {"type": "open_view", "view": "advocate", "mode": "matthew_advocacy"},
                "tags": ["executive", "advocacy", "rule6", "synthesis"],
            },
            {
                "id": "ph_conference",
                "type": "conference",
                "name": "Active Strategy Conference Room",
                "subtitle": "NOW.md · WAITING ON.md · Active Priorities & Deadlines",
                "privacy": "Household command view; keep strategy memos out of third-party packets.",
                "drill_query": "00_HOME",
                "open_action": {"type": "open_note", "path": "00_HOME/NOW.md"},
                "tags": ["now", "waiting-on", "priorities", "00_HOME"],
            },
            {
                "id": "ph_cabinet",
                "type": "cabinet",
                "name": "Master Verified Proof Cabinet",
                "subtitle": "Source-Supported Ledger Records & Cross-Case Primary Proofs",
                "privacy": "Only source_supported & approved artifacts; do_not_send auto-stripped.",
                "drill_query": "09_SOURCES",
                "open_action": {"type": "open_view", "view": "command", "tab": "packets"},
                "tags": ["proofs", "sources", "verified"],
            },
        ],
    },
    {
        "id": "F5",
        "code": "F5",
        "name": "Paediatric Care Wing — Strict Twin Separation",
        "ecosystem": "Separate Callum (Baby A) & Finnley (Baby B) Care, Cardiology & Formula",
        "accent": "#c9a0e8",
        "sme_ids": ["SME_Care_Chronology"],
        "spaces": [
            {
                "id": "f5_callum_office",
                "type": "office",
                "name": "Callum Suite (Baby A · Left)",
                "subtitle": "USER-003 · Separate Feeds, Baseline Growth & Paediatric Log",
                "room_id": "callum_care",
                "person_id": "USER-003",
                "privacy": "STRICT ISOLATION: Callum (USER-003) ONLY. Never merge with Finnley.",
                "drill_query": "Callum",
                "open_action": {"type": "open_view", "view": "advocate", "mode": "callum_clinic"},
                "tags": ["callum", "baby-a", "user-003", "paediatric"],
            },
            {
                "id": "f5_finnley_office",
                "type": "office",
                "name": "Finnley Suite (Baby B · Right)",
                "subtitle": "USER-004 · SVT, Propranolol, Choking/Paced Feeds, SSAH & DTC",
                "room_id": "finnley_care",
                "person_id": "USER-004",
                "privacy": "STRICT ISOLATION: Finnley (USER-004) ONLY. Never calculate/alter doses.",
                "drill_query": "Finnley",
                "open_action": {"type": "open_view", "view": "advocate", "mode": "finnley_clinic"},
                "tags": ["finnley", "baby-b", "user-004", "svt", "ssah", "paediatric"],
            },
            {
                "id": "f5_clinic_conf",
                "type": "conference",
                "name": "Paediatric Clinic Conference Room",
                "subtitle": "McMaster Cardiology · Care Ratios · Nonverbal Clinic Handoff",
                "room_id": "finnley_care",
                "privacy": "Present Finnley vs. Callum care ratios cleanly side-by-side without merging.",
                "drill_query": "SVT",
                "open_action": {"type": "open_view", "view": "command", "tab": "care"},
                "tags": ["clinic", "cardiology", "care-ratios", "handoff"],
            },
            {
                "id": "f5_formula_cabinet",
                "type": "cabinet",
                "name": "Formula & Pharmacy File Cabinet",
                "subtitle": "Hespeler Pharmacy · Preston Medical / Dr. Misra · Rx & Stock",
                "room_id": "formula_supply",
                "privacy": "Keep separate nutrition prescriptions & forms per child.",
                "drill_query": "Formula",
                "open_action": {"type": "open_drive", "path": "", "query": "formula"},
                "tags": ["formula", "pharmacy", "prescriptions"],
            },
        ],
    },
    {
        "id": "F4",
        "code": "F4",
        "name": "Advocacy, Disability & Benefits Floor",
        "ecosystem": "ODSP, MCCSS, Traverse Independence, OBIA, DTC & SSAH",
        "accent": "#e8b25c",
        "sme_ids": ["SME_Benefits_Advocacy"],
        "spaces": [
            {
                "id": "f4_odsp_office",
                "type": "office",
                "name": "ODSP / Traverse / OBIA Office",
                "subtitle": "USER-001 · Disability Supports, Accommodations & Case Management",
                "room_id": "odsp_mccss",
                "person_id": "USER-001",
                "privacy": "WALL: Never include Kellsie medical/obstetric records in ODSP exports.",
                "drill_query": "ODSP",
                "open_action": {"type": "open_view", "view": "advocate", "mode": "matthew_advocacy"},
                "tags": ["odsp", "mccss", "traverse", "obia", "advocacy"],
            },
            {
                "id": "f4_benefits_boardroom",
                "type": "boardroom",
                "name": "DTC / SSAH & Accommodations Boardroom",
                "subtitle": "Benefit Applications, Functional Impact Statements & Escalations",
                "room_id": "odsp_mccss",
                "privacy": "Preserve verbatim severity quotes (Rule 5); mark unknowns required_to_confirm.",
                "drill_query": "SSAH",
                "open_action": {"type": "open_view", "view": "command", "tab": "packets"},
                "tags": ["dtc", "ssah", "accommodations", "benefits"],
            },
            {
                "id": "f4_agencies_cabinet",
                "type": "cabinet",
                "name": "Agency Letters & Forms File Cabinet",
                "subtitle": "03_ORGANIZATIONS · Approvals, Intake Letters & Caseworker Proofs",
                "room_id": "odsp_mccss",
                "privacy": "Read-only primary copies with SHA-256 provenance.",
                "drill_query": "03_ORGANIZATIONS",
                "open_action": {"type": "open_drive", "path": "", "query": "odsp"},
                "tags": ["agencies", "letters", "03_ORGANIZATIONS"],
            },
        ],
    },
    {
        "id": "F3",
        "code": "F3",
        "name": "Medical & Caregiver Support Floor",
        "ecosystem": "Matthew Medical (OH@Home/Ostomy/Dental) & Kellsie Care Relief",
        "accent": "#5cc8b0",
        "sme_ids": ["SME_Benefits_Advocacy", "SME_Care_Chronology"],
        "spaces": [
            {
                "id": "f3_matthew_office",
                "type": "office",
                "name": "Matthew Medical & OH@Home Office",
                "subtitle": "USER-001 · Ostomy, NSWOC, Dental, GI & MyChart Care",
                "room_id": "matthew_medical",
                "person_id": "USER-001",
                "privacy": "Private clinical files stay local/Drive; Rule 6 redaction before release.",
                "drill_query": "Matthew",
                "open_action": {"type": "open_view", "view": "advocate", "mode": "matthew_advocacy"},
                "tags": ["matthew", "medical", "ostomy", "nswoc", "dental", "mychart"],
            },
            {
                "id": "f3_kellsie_office",
                "type": "office",
                "name": "Kellsie Care Relief & Rest Office",
                "subtitle": "USER-002 · Caregiver Coverage, Protected Rest & Support",
                "room_id": "kellsie_support",
                "person_id": "USER-002",
                "privacy": "STRICT WALL: Kellsie private medical/pregnancy records NEVER leak to ODSP/Rogers.",
                "drill_query": "Kellsie",
                "open_action": {"type": "open_view", "view": "advocate", "mode": "kellsie_relief"},
                "tags": ["kellsie", "caregiver", "respite", "rest"],
            },
            {
                "id": "f3_coverage_conf",
                "type": "conference",
                "name": "Respite & Care Coverage Conference Room",
                "subtitle": "Grandparent Coverage · Home-Care Hours · Caregiver Burnout Proof",
                "room_id": "kellsie_support",
                "privacy": "Track trained-caregiver dependency vs. protected rest blocks.",
                "drill_query": "respite",
                "open_action": {"type": "open_view", "view": "command", "tab": "care"},
                "tags": ["respite", "coverage", "caregiver-burden"],
            },
            {
                "id": "f3_medical_cabinet",
                "type": "cabinet",
                "name": "Private Medical Records File Cabinet",
                "subtitle": "MyChart Exports, Clinical Summaries & Locked Private Notes",
                "room_id": "matthew_medical",
                "privacy": "Sensitive PHI — locked behind Rule 6 consent gate.",
                "drill_query": "ostomy",
                "open_action": {"type": "open_drive", "path": "", "query": "medical"},
                "tags": ["medical-records", "phi", "locked"],
            },
        ],
    },
    {
        "id": "F2",
        "code": "F2",
        "name": "Commercial Disputes, FOI & Finance Floor",
        "ecosystem": "Rogers/CCTS Dispute, FOI/MFIPPA, MTO & Cost/Burden Accounting",
        "accent": "#e07a6e",
        "sme_ids": ["SME_Records_Dispute"],
        "spaces": [
            {
                "id": "f2_rogers_office",
                "type": "office",
                "name": "Rogers / CCTS Dispute Office",
                "subtitle": "Telecom Billing Claims, Call Hold Times & Escalation Timeline",
                "room_id": "rogers_dispute",
                "privacy": "COMMERCIAL SCOPE ONLY: Zero medical or family records allowed.",
                "drill_query": "Rogers",
                "open_action": {"type": "open_drive", "path": "", "query": "rogers"},
                "tags": ["rogers", "ccts", "telecom", "dispute"],
            },
            {
                "id": "f2_finance_office",
                "type": "office",
                "name": "Receipts & Cost/Burden Office",
                "subtitle": "Direct Expenses, Parking, Travel, Reimbursements & Missing Proofs",
                "room_id": "finance_receipts",
                "privacy": "Unknown cost = required_to_confirm (NEVER $0). Tag missing proofs receipt_needed.",
                "drill_query": "receipt",
                "open_action": {"type": "open_view", "view": "command", "tab": "ledger"},
                "tags": ["finance", "receipts", "cost-burden", "reimbursement"],
            },
            {
                "id": "f2_dispute_conf",
                "type": "conference",
                "name": "FOI / MFIPPA & Escalation Conference Room",
                "subtitle": "FOI Requests, MTO, Missing Agency Records & Household Ops",
                "room_id": "household_ops",
                "privacy": "Log every written request & unanswered deadline with provenance.",
                "drill_query": "FOI",
                "open_action": {"type": "open_view", "view": "command", "tab": "queues"},
                "tags": ["foi", "mfippa", "mto", "household-ops"],
            },
            {
                "id": "f2_audio_cabinet",
                "type": "cabinet",
                "name": "Audio Recordings & Invoices File Cabinet",
                "subtitle": "AUDIO_EVIDENCE · Call Recordings, Transcripts & Billing Proofs",
                "room_id": "rogers_dispute",
                "privacy": "Immutable originals with SHA-256 verification.",
                "drill_query": "11_TRANSCRIPTS",
                "open_action": {"type": "open_drive", "path": "", "query": "audio"},
                "tags": ["audio", "recordings", "transcripts", "invoices"],
            },
        ],
    },
    {
        "id": "F1",
        "code": "F1 · LOBBY",
        "name": "Lobby, Reception & Taxonomy Sorting Desk",
        "ecosystem": "SME_Taxonomy_Archivist · Messy Intake Triage · Connectors · Chat Audit",
        "accent": "#7fb2e6",
        "sme_ids": ["SME_Taxonomy_Archivist", "SME_Libby"],
        "spaces": [
            {
                "id": "f1_sorting_desk",
                "type": "office",
                "name": "Sorting & Tagging Desk (SME Archivist)",
                "subtitle": "Auto-Classification · Tag Taxonomy · Duplicate & Clutter Detection",
                "privacy": "Non-destructive filing only — never deletes raw records.",
                "drill_query": "04_DOMAINS",
                "open_action": {"type": "open_view", "view": "command", "tab": "witnesses"},
                "tags": ["taxonomy", "sorting", "tagging", "archivist"],
            },
            {
                "id": "f1_triage_conf",
                "type": "conference",
                "name": "Intake & Triage Reception",
                "subtitle": "Drop Messy Notes/Photos Here · Confirm or Teach Libby Rules",
                "privacy": "Capture first, classify later — zero silent Event Ledger mutations.",
                "drill_query": "08_TASKS",
                "open_action": {"type": "open_view", "view": "triage"},
                "tags": ["intake", "triage", "learning-rules"],
            },
            {
                "id": "f1_connectors_office",
                "type": "office",
                "name": "Connectors & Systems Control Desk",
                "subtitle": "Obsidian · MyDrive · ChromaDB · Ollama · 06_SYSTEMS & Templates",
                "privacy": "Live service health & local-first privacy monitoring.",
                "drill_query": "06_SYSTEMS",
                "open_action": {"type": "open_view", "view": "connectors"},
                "tags": ["connectors", "integrations", "systems", "meta"],
            },
            {
                "id": "f1_people_cabinet",
                "type": "cabinet",
                "name": "People & Providers Directory Cabinet",
                "subtitle": "01_PEOPLE · Doctors, Caseworkers, Clinicians, Family & Contacts",
                "privacy": "Personal contact directory — exclude private third-party contacts from external packets.",
                "drill_query": "01_PEOPLE",
                "open_action": {"type": "open_view", "view": "note"},
                "tags": ["people", "contacts", "providers", "01_PEOPLE"],
            },
            {
                "id": "f1_transcripts_cabinet",
                "type": "cabinet",
                "name": "Chat Audit & Training Log Cabinet",
                "subtitle": "Auto-Saved MyDrive_docs/LibbyHD/chat_transcripts (.jsonl + .md)",
                "privacy": "Automatic back-and-forth audit & training log stored on MyDrive.",
                "drill_query": "chat_transcripts",
                "open_action": {"type": "open_drive", "path": "LibbyHD/chat_transcripts", "query": ""},
                "tags": ["chat-audit", "transcripts", "training"],
            },
        ],
    },
    {
        "id": "B1",
        "code": "B1 · VAULT",
        "name": "Basement Vault — Raw Archives & Quarantine",
        "ecosystem": "Immutable Raw Originals, RAW_BACKUP Isolation, Duplicate & Privacy Drawers",
        "accent": "#9aa4b2",
        "sme_ids": ["SME_Taxonomy_Archivist", "SME_Libby"],
        "spaces": [
            {
                "id": "b1_raw_cabinet",
                "type": "cabinet",
                "name": "Raw Backups & Immutable Originals Vault",
                "subtitle": "RAW_BACKUP_* Folders Kept Out of Upper-Floor Clutter (Never Deleted)",
                "privacy": "Read-only archive — preserved verbatim, hidden from default upper-floor views.",
                "drill_query": "RAW_BACKUP",
                "open_action": {"type": "open_drive", "path": "", "query": "RAW_BACKUP"},
                "tags": ["raw-backup", "archive", "immutable"],
            },
            {
                "id": "b1_dupes_cabinet",
                "type": "cabinet",
                "name": "Duplicate Copies Quarantine Drawer",
                "subtitle": "Detected (1) / (2) Duplicate Notes Flagged by SME_Taxonomy_Archivist",
                "privacy": "Quarantined from default Mind Map without deleting any file.",
                "drill_query": "(1)",
                "open_action": {"type": "open_view", "view": "note"},
                "tags": ["duplicates", "quarantine", "cleanup"],
            },
            {
                "id": "b1_locked_cabinet",
                "type": "cabinet",
                "name": "Locked do_not_send Privacy Drawer",
                "subtitle": "Private Strategy Memos & Shielded Items Blocked from External Packets",
                "privacy": "HARD PRIVACY LOCK: Auto-excluded from Advocate Presenter & exports.",
                "drill_query": "do_not_send",
                "open_action": {"type": "open_view", "view": "command", "tab": "ledger"},
                "tags": ["do-not-send", "privacy-lock", "shielded"],
            },
        ],
    },
]

_DUPE_RE = re.compile(r"\(\d+\)(?:\.[^.]+)?$|\bcopy\b|\bduplicate\b", re.I)

_HIGHRISE_CACHE: Dict[str, Tuple[float, Dict[str, Any]]] = {}
_HIGHRISE_CACHE_TTL = 20.0


def invalidate_highrise_cache() -> None:
    _HIGHRISE_CACHE.clear()


# ---------------------------------------------------------------------------
# SME_Taxonomy_Archivist — Classification & Tagging Engine
# ---------------------------------------------------------------------------

def classify_artifact(
    text: str,
    *,
    filename: str = "",
    folder: str = "",
    source_status: str = "",
) -> Dict[str, Any]:
    """Classify any text, Obsidian note, Drive file, or messy capture into a
    High-Rise Floor, Space (office/boardroom/conference/cabinet), Room, Person,
    canonical tags, and SOUL.md privacy guardrails."""
    raw_label = (filename or "").strip()
    raw_folder = (folder or "").strip()
    blob = f"{raw_label} {raw_folder} {text or ''}".strip()
    low = blob.lower()
    st_low = (source_status or "").strip().lower()

    tags: List[str] = []
    privacy_flags: List[str] = []
    reasons: List[str] = []

    def add_tag(t: str):
        clean = re.sub(r"[^a-z0-9_-]+", "-", t.lower()).strip("-")
        if clean and clean not in tags:
            tags.append(clean)

    # Privacy & Quarantine Pre-Checks (SOUL.md + Non-Destructive Archival)
    is_do_not_send = st_low == "do_not_send" or "do_not_send" in low or "do not send" in low or "private strategy" in low
    is_raw_backup = "raw_backup" in low or "not_source_of_truth" in low
    is_duplicate = bool(_DUPE_RE.search(raw_label))

    mentions_callum = bool(re.search(r"\b(?:callum|baby\s*a)\b", low))
    mentions_finnley = bool(re.search(r"\b(?:finnley|finley|baby\s*b)\b", low))
    mentions_kellsie = "kellsie" in low
    mentions_odsp = any(k in low for k in ("odsp", "mccss", "traverse", "obia", "biaww"))

    if is_do_not_send:
        privacy_flags.append("do_not_send_locked")
        add_tag("do-not-send")
    if mentions_callum and mentions_finnley:
        privacy_flags.append("twin_separation_required")
        reasons.append("Mentions both Callum (Baby A) and Finnley (Baby B) — keep separate child timelines.")
    if mentions_kellsie and mentions_odsp:
        privacy_flags.append("kellsie_odsp_wall")
        reasons.append("Privacy wall: never mix Kellsie medical records into ODSP/third-party packets.")
    if is_duplicate:
        privacy_flags.append("duplicate_copy_quarantine")
        add_tag("duplicate-copy")
    if is_raw_backup:
        privacy_flags.append("raw_backup_quarantine")
        add_tag("raw-backup")

    # Determine Floor & Space (ordered from strict quarantine -> specific domains -> fallback)
    floor_id = "F1"
    space_id = "f1_sorting_desk"
    room_id = "household_ops"
    person_id = "HOUSEHOLD"

    if is_do_not_send:
        floor_id, space_id, room_id = "B1", "b1_locked_cabinet", "household_ops"
        reasons.append("Quarantined in Basement Vault B1 Locked do_not_send Privacy Drawer.")
    elif is_raw_backup:
        floor_id, space_id, room_id = "B1", "b1_raw_cabinet", "household_ops"
        reasons.append("Isolated in Basement Vault B1 Raw Backups Vault (non-destructive).")
    elif is_duplicate:
        floor_id, space_id, room_id = "B1", "b1_dupes_cabinet", "household_ops"
        reasons.append("Flagged as duplicate copy in Basement Vault B1 Duplicate Quarantine Drawer.")
    elif "chat_transcript" in low:
        floor_id, space_id, room_id = "F1", "f1_transcripts_cabinet", "household_ops"
        add_tag("chat-audit")
        reasons.append("Filed in Floor 1 Chat Audit & Training Log Cabinet.")
    elif any(k in low for k in ("formula", "hespeler", "preston", "misra", "pharmacy", "nutramigen", "alimentum", "vitalpeptide")):
        floor_id, space_id, room_id = "F5", "f5_formula_cabinet", "formula_supply"
        add_tag("formula")
        add_tag("pharmacy")
        reasons.append("Filed on Floor 5 (Paediatric Care) in Formula & Pharmacy File Cabinet.")
    elif mentions_callum and not mentions_finnley:
        floor_id, space_id, room_id, person_id = "F5", "f5_callum_office", "callum_care", "USER-003"
        add_tag("callum")
        add_tag("baby-a")
        reasons.append("Filed on Floor 5 in Callum Suite (Baby A · USER-003).")
    elif mentions_finnley or any(k in low for k in ("svt", "propranolol", "mcmaster", "cardiology", "chok", "regurg", "paced feed")):
        floor_id, room_id, person_id = "F5", "finnley_care", "USER-004"
        if any(k in low for k in ("clinic", "cardiology", "mcmaster", "handoff", "ratio")):
            space_id = "f5_clinic_conf"
            add_tag("clinic-handoff")
        else:
            space_id = "f5_finnley_office"
        add_tag("finnley")
        add_tag("baby-b")
        if "svt" in low:
            add_tag("svt")
        if "ssah" in low:
            add_tag("ssah")
        reasons.append("Filed on Floor 5 in Finnley Paediatric Care Wing (Baby B · USER-004).")
    elif any(k in low for k in ("rogers", "ccts", "telecom", "cell bill", "internet bill", "audio_evidence")):
        floor_id, room_id = "F2", "rogers_dispute"
        if any(k in low for k in ("audio", "recording", "transcript", ".mp3", ".m4a", ".wav", "11_transcripts")):
            space_id = "f2_audio_cabinet"
            add_tag("audio-evidence")
        else:
            space_id = "f2_rogers_office"
        add_tag("rogers")
        add_tag("commercial-dispute")
        reasons.append("Filed on Floor 2 in Rogers / CCTS Commercial Dispute Wing.")
    elif any(k in low for k in ("ssah", "dtc", "disability tax", "accommodation", "benefit")):
        floor_id, space_id, room_id, person_id = "F4", "f4_benefits_boardroom", "odsp_mccss", "USER-001"
        add_tag("benefits")
        if "ssah" in low:
            add_tag("ssah")
        if "dtc" in low:
            add_tag("dtc")
        reasons.append("Filed on Floor 4 in DTC / SSAH & Accommodations Boardroom.")
    elif mentions_odsp or raw_folder.upper() == "03_ORGANIZATIONS":
        floor_id, room_id, person_id = "F4", "odsp_mccss", "USER-001"
        if raw_folder.upper() == "03_ORGANIZATIONS" or any(k in low for k in ("letter", "form", "approval", ".pdf", ".docx")):
            space_id = "f4_agencies_cabinet"
            add_tag("agency-record")
        else:
            space_id = "f4_odsp_office"
        add_tag("odsp")
        add_tag("advocacy")
        reasons.append("Filed on Floor 4 in Advocacy, Disability & Benefits Floor.")
    elif mentions_kellsie or any(k in low for k in ("grandparent", "babysitter", "respite", "coverage", "rest block")):
        floor_id, room_id, person_id = "F3", "kellsie_support", "USER-002"
        if any(k in low for k in ("respite", "coverage", "grandparent", "schedule")):
            space_id = "f3_coverage_conf"
            add_tag("respite")
        else:
            space_id = "f3_kellsie_office"
        add_tag("kellsie")
        add_tag("caregiver-relief")
        reasons.append("Filed on Floor 3 in Kellsie Care Relief & Protected Rest Wing.")
    elif any(k in low for k in ("ostomy", "nswoc", "dental", "dentist", "oh@home", "athome", "mychart", "stoma", "forbes", "matthew")):
        floor_id, room_id, person_id = "F3", "matthew_medical", "USER-001"
        if any(k in low for k in ("mychart", "lab", "report", "record", ".pdf")):
            space_id = "f3_medical_cabinet"
            add_tag("medical-record")
        else:
            space_id = "f3_matthew_office"
        add_tag("matthew")
        add_tag("medical")
        reasons.append("Filed on Floor 3 in Matthew Medical & OH@Home Wing.")
    elif any(k in low for k in ("receipt", "parking", "taxi", "uber", "gas", "invoice", "reimburs", "cost", "money", "$")):
        floor_id, space_id, room_id = "F2", "f2_finance_office", "finance_receipts"
        add_tag("finance")
        add_tag("cost-burden")
        reasons.append("Filed on Floor 2 in Receipts & Cost/Burden Accounting Office.")
    elif any(k in low for k in ("foi", "mfippa", "mto", "license", "legal", "ombudsman")):
        floor_id, space_id, room_id = "F2", "f2_dispute_conf", "household_ops"
        add_tag("foi-records")
        reasons.append("Filed on Floor 2 in FOI / MFIPPA & Escalation Conference Room.")
    elif raw_folder.upper() == "11_TRANSCRIPTS":
        floor_id, space_id, room_id = "F2", "f2_audio_cabinet", "rogers_dispute"
        add_tag("transcript")
        reasons.append("Filed on Floor 2 in Audio Recordings & Transcripts Cabinet.")
    elif raw_folder.upper() == "00_HOME" or any(k in low for k in ("now.md", "waiting on", "dashboard", "blueprint")):
        floor_id, space_id, room_id = "F6", "ph_conference", "household_ops"
        add_tag("command-queue")
        reasons.append("Filed in Penthouse (F6) Active Strategy Conference Room.")
    elif raw_folder.upper() == "09_SOURCES" or raw_folder.upper() in ("90_INDEXES", "07_TIMELINE"):
        floor_id, space_id, room_id = "F6", "ph_cabinet", "household_ops"
        add_tag("primary-source" if raw_folder.upper() == "09_SOURCES" else "index-timeline")
        reasons.append("Filed in Penthouse (F6) Master Verified Proof & Index Cabinet.")
    elif raw_folder.upper() in ("02_CASES", "04_DOMAINS", "05_PROJECTS"):
        floor_id, space_id, room_id = "F6", "ph_boardroom", "household_ops"
        add_tag("case-domain")
        reasons.append("Filed in Penthouse (F6) Executive Advocacy Boardroom.")
    elif raw_folder.upper() == "01_PEOPLE":
        floor_id, space_id, room_id = "F1", "f1_people_cabinet", "household_ops"
        add_tag("people-directory")
        reasons.append("Filed on Floor 1 in People & Providers Directory Cabinet (01_PEOPLE).")
    elif raw_folder.upper() in ("06_SYSTEMS", "99_META", "10_TEMPLATES"):
        floor_id, space_id, room_id = "F1", "f1_connectors_office", "household_ops"
        add_tag("system-config")
        reasons.append("Filed on Floor 1 in Connectors & Systems Control Desk.")
    elif raw_folder.upper() == "91_TOPICS":
        if any(k in low for k in ("health", "hospital", "clinic", "doctor", "nurse", "med")):
            floor_id, space_id, room_id = "F3", "f3_medical_cabinet", "matthew_medical"
            add_tag("topic-medical")
            reasons.append("Filed on Floor 3 in Private Medical Records Cabinet.")
        elif any(k in low for k in ("ow", "ontario works", "welfare", "housing", "gov", "legal")):
            floor_id, space_id, room_id = "F4", "f4_agencies_cabinet", "odsp_mccss"
            add_tag("topic-advocacy")
            reasons.append("Filed on Floor 4 in Agency Letters & Forms Cabinet.")
        else:
            floor_id, space_id, room_id = "F6", "ph_cabinet", "household_ops"
            add_tag("topic-index")
            reasons.append("Filed in Penthouse (F6) Master Proof & Topic Index Cabinet.")
    elif raw_folder.upper() == "08_TASKS":
        floor_id, space_id, room_id = "F1", "f1_triage_conf", "household_ops"
        add_tag("task")
        reasons.append("Filed on Floor 1 (Lobby) Intake & Tasks Reception.")
    else:
        floor_id, space_id, room_id = "F1", "f1_sorting_desk", "household_ops"
        add_tag("needs-review")
        reasons.append("Routed to Floor 1 Sorting & Tagging Desk (SME_Taxonomy_Archivist) for review.")

    if raw_folder:
        add_tag(raw_folder)

    # Resolve human-friendly floor & space metadata
    floor_meta = next((f for f in HIGHRISE_FLOORS if f["id"] == floor_id), HIGHRISE_FLOORS[-2])
    space_meta = next((s for s in floor_meta["spaces"] if s["id"] == space_id), floor_meta["spaces"][0])

    return {
        "ok": True,
        "sme_id": "SME_Taxonomy_Archivist",
        "floor_id": floor_meta["id"],
        "floor_code": floor_meta["code"],
        "floor_name": floor_meta["name"],
        "space_id": space_meta["id"],
        "space_type": space_meta["type"],
        "space_name": space_meta["name"],
        "room_id": room_id,
        "person_id": person_id,
        "tags": tags,
        "privacy_flags": privacy_flags,
        "privacy_boundary": space_meta["privacy"],
        "reason": " ".join(reasons),
    }


# ---------------------------------------------------------------------------
# Live Populated High-Rise Building Directory + SME Taxonomy Audit
# ---------------------------------------------------------------------------

def build_highrise_directory(db, owner: Optional[str]) -> Dict[str, Any]:
    """Build the complete High-Rise Building state populated with REAL Obsidian notes,
    Drive hubs, Event Ledger entries, Triage items, and Chat Audit logs."""
    ckey = f"hr:{owner or 'anon'}:{get_knowledge_graph_dir()}:{get_drive_root()}"
    cached = _HIGHRISE_CACHE.get(ckey)
    if cached and (time.monotonic() - cached[0]) < _HIGHRISE_CACHE_TTL:
        return cached[1]

    og = build_obsidian_graph()
    all_notes = og.get("nodes") or []

    # Prepare mutable per-space item buckets
    space_items: Dict[str, Dict[str, Any]] = {}
    for fl in HIGHRISE_FLOORS:
        for sp in fl["spaces"]:
            space_items[sp["id"]] = {
                "note_count": 0,
                "drive_count": 0,
                "event_count": 0,
                "triage_count": 0,
                "notes": [],
                "drive_items": [],
                "events": [],
            }

    stats = {
        "total_notes": len(all_notes),
        "cleanly_filed_notes": 0,
        "needs_review_notes": 0,
        "duplicate_notes_quarantined": 0,
        "raw_backup_dirs_quarantined": 0,
        "do_not_send_shielded": 0,
        "chat_transcript_files": 0,
        "ledger_events": 0,
        "pending_triage": 0,
    }

    # 1. Classify every real Obsidian note into its Floor -> Space
    for n in all_notes:
        cls = classify_artifact("", filename=n["label"], folder=n["folder"])
        sid = cls["space_id"]
        bucket = space_items.get(sid)
        if not bucket:
            continue
        bucket["note_count"] += 1
        if len(bucket["notes"]) < 14:
            bucket["notes"].append({
                "path": n["id"],
                "title": n["label"],
                "folder": n["folder"],
                "degree": n.get("degree", 0),
                "tags": cls["tags"][:5],
                "privacy_flags": cls["privacy_flags"],
            })
        if "duplicate_copy_quarantine" in cls["privacy_flags"]:
            stats["duplicate_notes_quarantined"] += 1
        elif "needs-review" in cls["tags"]:
            stats["needs_review_notes"] += 1
        else:
            stats["cleanly_filed_notes"] += 1

    # 2. Classify top-level Google Drive folders & key files into High-Rise Cabinets/Offices
    drive_root = get_drive_root()
    if drive_root and drive_root.exists():
        try:
            for entry in sorted(drive_root.iterdir(), key=lambda x: x.name.lower()):
                if entry.name.startswith(".") or entry.name == "FAMILYOS_KNOWLEDGE_GRAPH":
                    continue
                cls = classify_artifact("", filename=entry.name, folder=entry.name if entry.is_dir() else "")
                if "raw_backup_quarantine" in cls["privacy_flags"]:
                    stats["raw_backup_dirs_quarantined"] += 1
                bucket = space_items.get(cls["space_id"])
                if bucket:
                    bucket["drive_count"] += 1
                    if len(bucket["drive_items"]) < 10:
                        bucket["drive_items"].append({
                            "name": entry.name,
                            "path": entry.name,
                            "type": "dir" if entry.is_dir() else "file",
                            "tags": cls["tags"][:4],
                        })
        except Exception as exc:
            logger.debug("High-Rise Drive scan skipped: %s", exc)

    # 3. Chat audit transcripts -> Floor 1 Chat Audit Cabinet
    tx = list_chat_transcripts()
    tx_files = tx.get("files") or []
    stats["chat_transcript_files"] = len(tx_files)
    if tx_files:
        b_tx = space_items["f1_transcripts_cabinet"]
        b_tx["drive_count"] += len(tx_files)
        for tf in tx_files[:8]:
            b_tx["drive_items"].append({
                "name": tf["name"],
                "path": f"LibbyHD/chat_transcripts/{tf['name']}",
                "type": "file",
                "tags": ["chat-audit", "auto-logged"],
            })

    # 4. Event Ledger records -> Floors + Locked do_not_send Drawer
    ev_q = db.query(LibbyEvent).filter(LibbyEvent.is_active == True)
    if owner:
        ev_q = ev_q.filter(LibbyEvent.owner == owner)
    events = ev_q.order_by(LibbyEvent.occurred_at.desc()).limit(250).all()
    stats["ledger_events"] = len(events)
    for ev in events:
        cls = classify_artifact(
            f"{ev.summary or ''} {ev.case_id or ''} {ev.person_id or ''}",
            source_status=ev.source_status or "",
        )
        if ev.source_status == "do_not_send":
            stats["do_not_send_shielded"] += 1
        bucket = space_items.get(cls["space_id"])
        if bucket:
            bucket["event_count"] += 1
            if len(bucket["events"]) < 8:
                bucket["events"].append({
                    "event_id": ev.event_id,
                    "person_id": ev.person_id,
                    "case_id": ev.case_id,
                    "summary": (ev.summary or "")[:140],
                    "source_status": ev.source_status,
                })
        # Also mirror source_supported verified records into Penthouse Proof Cabinet count
        if ev.source_status == "source_supported":
            space_items["ph_cabinet"]["event_count"] += 1

    # 5. Pending Triage items -> Floor 1 Intake Reception
    tr_q = db.query(LibbyTriageItem).filter(LibbyTriageItem.status == "pending")
    if owner:
        tr_q = tr_q.filter(LibbyTriageItem.owner == owner)
    pending_triage = tr_q.count()
    stats["pending_triage"] = pending_triage
    space_items["f1_triage_conf"]["triage_count"] = pending_triage

    # 6. Check if Matthew's iPhone ChatGPT High-Rise Blueprint note exists yet
    vault = get_knowledge_graph_dir()
    blueprint_path = None
    if vault and (vault / "00_HOME" / "HIGHRISE_BLUEPRINT.md").exists():
        blueprint_path = "00_HOME/HIGHRISE_BLUEPRINT.md"

    # Assemble response floors
    floors_out: List[Dict[str, Any]] = []
    for fl in HIGHRISE_FLOORS:
        spaces_out = []
        floor_total = 0
        for sp in fl["spaces"]:
            b = space_items[sp["id"]]
            total_items = b["note_count"] + b["drive_count"] + b["event_count"] + b["triage_count"]
            floor_total += total_items
            spaces_out.append({
                **sp,
                "counts": {
                    "notes": b["note_count"],
                    "drive": b["drive_count"],
                    "events": b["event_count"],
                    "triage": b["triage_count"],
                    "total": total_items,
                },
                "notes": b["notes"],
                "drive_items": b["drive_items"],
                "events": b["events"],
            })
        floors_out.append({
            "id": fl["id"],
            "code": fl["code"],
            "name": fl["name"],
            "ecosystem": fl["ecosystem"],
            "accent": fl["accent"],
            "sme_ids": fl["sme_ids"],
            "total_items": floor_total,
            "spaces": spaces_out,
        })

    result = {
        "ok": True,
        "sme": {
            "sme_id": "SME_Taxonomy_Archivist",
            "name": "Sorting, Tagging & High-Rise Filing Archivist",
            "status": "active",
        },
        "blueprint_path": blueprint_path,
        "stats": stats,
        "floors": floors_out,
    }
    _HIGHRISE_CACHE[ckey] = (time.monotonic(), result)
    return result


# ---------------------------------------------------------------------------
# Non-Destructive Obsidian Note Auto-Tagging & Blueprint Import
# ---------------------------------------------------------------------------

def apply_taxonomy_tags_to_note(rel_path: str) -> Dict[str, Any]:
    """Run SME_Taxonomy_Archivist on an Obsidian note and non-destructively add
    clean YAML frontmatter (`highrise_floor`, `highrise_space`, `tags`) without
    touching a single word of the note body."""
    note = read_vault_note(rel_path)
    cls = classify_artifact(
        note["body"][:2000],
        filename=note["title"],
        folder=note["folder"],
    )

    raw = note["raw"]
    tag_yaml = "[" + ", ".join(cls["tags"]) + "]"
    now_iso = datetime.now().strftime("%Y-%m-%d %H:%M")

    if raw.startswith("---\n") and "\n---\n" in raw[4:]:
        end_idx = raw.index("\n---\n", 4)
        fm_block = raw[4:end_idx]
        body_part = raw[end_idx + 5 :]
        # Strip any prior highrise_* lines so we replace cleanly without duplicating
        kept_lines = [
            ln for ln in fm_block.splitlines()
            if not ln.startswith(("highrise_floor:", "highrise_space:", "taxonomy_sme:", "taxonomy_tagged_at:", "taxonomy_tags:"))
        ]
        kept_lines.extend([
            f"highrise_floor: {cls['floor_id']}",
            f"highrise_space: {cls['space_id']}",
            f"taxonomy_tags: {tag_yaml}",
            "taxonomy_sme: SME_Taxonomy_Archivist",
            f"taxonomy_tagged_at: {now_iso}",
        ])
        new_raw = "---\n" + "\n".join(kept_lines) + "\n---\n" + body_part
    else:
        fm_header = (
            "---\n"
            f"highrise_floor: {cls['floor_id']}\n"
            f"highrise_space: {cls['space_id']}\n"
            f"taxonomy_tags: {tag_yaml}\n"
            "taxonomy_sme: SME_Taxonomy_Archivist\n"
            f"taxonomy_tagged_at: {now_iso}\n"
            "---\n"
        )
        new_raw = fm_header + raw

    updated = save_vault_note(note["path"], new_raw)
    invalidate_highrise_cache()
    return {
        "ok": True,
        "path": updated["path"],
        "classification": cls,
        "frontmatter": updated["frontmatter"],
    }


def save_highrise_blueprint(markdown_text: str) -> Dict[str, Any]:
    """Save Matthew's iPhone ChatGPT High-Rise architectural notes into Obsidian
    (`00_HOME/HIGHRISE_BLUEPRINT.md`) so the entire building & Mind Map stay synced."""
    clean = (markdown_text or "").strip()
    if not clean:
        raise ValueError("Blueprint text cannot be empty.")
    stamp = datetime.now().strftime("%Y-%m-%d %H:%M")
    content = (
        "---\n"
        "type: highrise_blueprint\n"
        "highrise_floor: F6\n"
        "highrise_space: ph_conference\n"
        "taxonomy_sme: SME_Taxonomy_Archivist\n"
        f"updated_at: {stamp}\n"
        "---\n"
        "# LibbyHD High-Rise Building Blueprint\n\n"
        f"{clean}\n"
    )
    saved = save_vault_note("00_HOME/HIGHRISE_BLUEPRINT.md", content)
    invalidate_highrise_cache()
    return {"ok": True, "path": saved["path"], "word_count": saved["word_count"]}
