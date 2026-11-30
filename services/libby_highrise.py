"""LibbyHD High-Rise Building Spatial Architecture, Front Desk Master TOC,
Full Recursive Google Drive + Obsidian Vault Ingestion, & SME_Taxonomy_Archivist.

Models Matthew Herbert's life operating system as a multi-floor High-Rise Building:
- Each FLOOR is an ecosystem (Penthouse F6, Paediatric Care F5, Advocacy/Benefits F4,
  Medical & Caregiver Support F3, Commercial/Finance F2, Lobby/Front Desk/Sorting F1,
  Basement Raw Vault & Quarantine B1).
- Each floor contains explicitly typed SPACES:
    * boardroom  — multi-SME synthesis, packet approval, executive advocacy
    * conference — clinic/agency meetings, handoffs, intake coordination
    * office     — dedicated person/case workspace (strict Callum vs. Finnley separation)
    * cabinet    — primary artifacts, receipts, recordings, locked privacy/quarantine drawers

Powered by `SME_Taxonomy_Archivist` (Sorting, Tagging & High-Rise Filing Archivist):
- Full recursive ingestion & indexing of EVERY Google Drive file, Drive folder, and
  Obsidian Vault note into SQLite (`libby_master_toc`) + `00_HOME/MASTER_TOC.md`.
- Capture first, never delete raw originals.
- Quarantines `RAW_BACKUP_*`, device backups/clones (`LAPTOP_BACKUP_*`, `MAC_COMPLETE_BACKUPS`,
  `iCloud_CLONE_*`, `LIBBYRAW_EXT_BACKUP_*`), and duplicate `(1)` copies into Basement Vault (B1)
  so upper floors stay clean and navigable while every file remains indexed & searchable.
- Enforces SOUL.md privacy walls: `do_not_send` locked drawer, Kellsie medical/MacBook
  isolation, and strict Callum (USER-003) vs. Finnley (USER-004) separation.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import threading
import time
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import func, or_

from core.database import LibbyCatalogItem, LibbyEvent, LibbyTriageItem, utcnow_naive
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
                "subtitle": "NOW.md · WAITING ON.md · MASTER_TOC.md · Active Priorities",
                "privacy": "Household command view; keep strategy memos out of third-party packets.",
                "drill_query": "00_HOME",
                "open_action": {"type": "open_note", "path": "00_HOME/NOW.md"},
                "tags": ["now", "waiting-on", "priorities", "00_HOME"],
            },
            {
                "id": "ph_cabinet",
                "type": "cabinet",
                "name": "Master Verified Proof & Index Cabinet",
                "subtitle": "Source-Supported Ledger Records, 09_SOURCES & Cross-Case Proofs",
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
                "name": "Kellsie Care Relief & Private Suite",
                "subtitle": "USER-002 · Caregiver Coverage, Protected Rest & Kellsie MacBook Files",
                "room_id": "kellsie_support",
                "person_id": "USER-002",
                "privacy": "STRICT WALL: Kellsie private medical/pregnancy/MacBook records NEVER leak to ODSP/Rogers.",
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
        "name": "Lobby, Front Desk Master TOC & Sorting Desk",
        "ecosystem": "Master Table of Contents · SME_Taxonomy_Archivist · Triage · Directory",
        "accent": "#7fb2e6",
        "sme_ids": ["SME_Taxonomy_Archivist", "SME_Libby"],
        "spaces": [
            {
                "id": "f1_master_toc",
                "type": "office",
                "name": "Front Desk — Master Table of Contents",
                "subtitle": "Complete Live Index of ALL Google Drive Files, Folders & Obsidian Notes",
                "privacy": "Upper floors & Basement Vault indexed separately; raw files stay read-only.",
                "drill_query": "MASTER_TOC",
                "open_action": {"type": "open_note", "path": "00_HOME/MASTER_TOC.md"},
                "tags": ["master-toc", "front-desk", "directory", "index"],
            },
            {
                "id": "f1_sorting_desk",
                "type": "office",
                "name": "Sorting & Tagging Desk (SME Archivist)",
                "subtitle": "Auto-Classification · Tag Taxonomy · Uncategorized Drop Queue",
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
        "name": "Basement Vault — Raw Archives, Backups & Quarantine",
        "ecosystem": "Indexed & Searchable Device Backups, RAW_BACKUPs, Duplicates & Privacy Locks",
        "accent": "#9aa4b2",
        "sme_ids": ["SME_Taxonomy_Archivist", "SME_Libby"],
        "spaces": [
            {
                "id": "b1_raw_cabinet",
                "type": "cabinet",
                "name": "Raw Backups & Device Clones Vault",
                "subtitle": "RAW_BACKUP_*, Laptop/Mac Backups & iCloud Clones (Indexed, Never Deleted)",
                "privacy": "Read-only archive — fully indexed & searchable, hidden from default upper-floor clutter.",
                "drill_query": "RAW_BACKUP",
                "open_action": {"type": "open_drive", "path": "", "query": "RAW_BACKUP"},
                "tags": ["raw-backup", "device-backup", "archive", "immutable"],
            },
            {
                "id": "b1_dupes_cabinet",
                "type": "cabinet",
                "name": "Duplicate Copies Quarantine Drawer",
                "subtitle": "Detected (1) / (2) Duplicate Files & Notes Flagged by SME_Taxonomy_Archivist",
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

_FLOOR_MAP = {f["id"]: f for f in HIGHRISE_FLOORS}
_SPACE_MAP = {sp["id"]: (f, sp) for f in HIGHRISE_FLOORS for sp in f["spaces"]}

_DUPE_RE = re.compile(r"\(\d+\)(?:\.[^.]+)?$|\bduplicate\b", re.I)
_BACKUP_BUCKET_MARKERS = (
    "raw_backup",
    "not_source_of_truth",
    "laptop_backup",
    "mac_complete_backups",
    "icloud_clone",
    "libbyraw_ext_backup",
    "libbyraw_backup",
)

_HIGHRISE_CACHE: Dict[str, Tuple[float, Dict[str, Any]]] = {}
_HIGHRISE_CACHE_TTL = 20.0

_INGEST_LOCK = threading.Lock()
_INGEST_STATE: Dict[str, Any] = {
    "catalog_running": False,
    "vector_running": False,
    "last_catalog_at": None,
    "last_catalog_duration_s": None,
    "last_catalog_counts": {},
    "vector_status": "idle",
    "vector_message": "",
}


def invalidate_highrise_cache() -> None:
    _HIGHRISE_CACHE.clear()


def get_ingest_status() -> Dict[str, Any]:
    return {"ok": True, **_INGEST_STATE}


# ---------------------------------------------------------------------------
# SME_Taxonomy_Archivist — Classification & Tagging Engine
# ---------------------------------------------------------------------------

def classify_artifact(
    text: str,
    *,
    filename: str = "",
    folder: str = "",
    source_status: str = "",
    rel_path: str = "",
) -> Dict[str, Any]:
    """Classify any text, Obsidian note, Drive file/folder, or messy capture into a
    High-Rise Floor, Space (office/boardroom/conference/cabinet), Room, Person,
    canonical tags, and SOUL.md privacy guardrails."""
    raw_label = (filename or "").strip()
    raw_folder = (folder or "").strip()
    raw_rel = (rel_path or "").strip()
    blob = f"{raw_label} {raw_folder} {raw_rel} {text or ''}".strip()
    low = blob.lower()
    rel_low = f"{raw_folder}/{raw_label} {raw_rel}".lower()
    st_low = (source_status or "").strip().lower()

    tags: List[str] = []
    privacy_flags: List[str] = []
    reasons: List[str] = []

    def add_tag(t: str):
        clean = re.sub(r"[^a-z0-9_-]+", "-", t.lower()).strip("-")
        if clean and clean not in tags:
            tags.append(clean)

    # Privacy & Basement Quarantine Pre-Checks (SOUL.md + Non-Destructive Archival)
    is_do_not_send = st_low == "do_not_send" or "do_not_send" in low or "do not send" in low or "private strategy" in low
    is_raw_backup = any(m in rel_low or m in low for m in _BACKUP_BUCKET_MARKERS)
    is_duplicate = bool(_DUPE_RE.search(raw_label))
    is_kellsie_macbook = "kellsie-macbook" in rel_low or "kellsie_macbook" in rel_low

    mentions_callum = bool(re.search(r"(?:^|[^a-z0-9])(?:callum|baby[\s_-]*a)(?:[^a-z0-9]|$)", low))
    mentions_finnley = bool(re.search(r"(?:^|[^a-z0-9])(?:finnley|finley|baby[\s_-]*b)(?:[^a-z0-9]|$)", low))
    mentions_kellsie = "kellsie" in low or is_kellsie_macbook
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
    if is_kellsie_macbook:
        privacy_flags.append("kellsie_private_wall")
        add_tag("kellsie-macbook")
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
        reasons.append("Indexed & archived in Basement Vault B1 Raw Backups & Device Clones Vault (non-destructive).")
    elif is_duplicate:
        floor_id, space_id, room_id = "B1", "b1_dupes_cabinet", "household_ops"
        reasons.append("Flagged as duplicate copy in Basement Vault B1 Duplicate Quarantine Drawer.")
    elif is_kellsie_macbook:
        floor_id, space_id, room_id, person_id = "F3", "f3_kellsie_office", "kellsie_support", "USER-002"
        add_tag("kellsie")
        add_tag("caregiver-relief")
        reasons.append("Isolated behind Floor 3 Kellsie Private Suite privacy wall.")
    elif "master_toc" in low or "table of contents" in low:
        floor_id, space_id, room_id = "F1", "f1_master_toc", "household_ops"
        add_tag("master-toc")
        reasons.append("Filed at Floor 1 Lobby Front Desk Master Table of Contents.")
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
    elif mentions_odsp or raw_folder.upper() == "03_ORGANIZATIONS" or any(k in low for k in ("system navigation", "caseworker", "advocacy")):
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
        reasons.append("Filed on Floor 3 in Kellsie Care Relief & Private Suite.")
    elif any(k in low for k in ("ostomy", "nswoc", "dental", "dentist", "oh@home", "athome", "mychart", "stoma", "forbes", "matthew", "primary care", "hospital", "clinic", "health")):
        floor_id, room_id, person_id = "F3", "matthew_medical", "USER-001"
        if any(k in low for k in ("mychart", "lab", "report", "record", ".pdf", "primary care")):
            space_id = "f3_medical_cabinet"
            add_tag("medical-record")
        else:
            space_id = "f3_matthew_office"
        add_tag("matthew")
        add_tag("medical")
        reasons.append("Filed on Floor 3 in Matthew Medical & OH@Home Wing.")
    elif any(k in low for k in ("receipt", "parking", "taxi", "uber", "gas", "invoice", "reimburs", "cost", "money", "quote", "$")):
        floor_id, space_id, room_id = "F2", "f2_finance_office", "finance_receipts"
        add_tag("finance")
        add_tag("cost-burden")
        reasons.append("Filed on Floor 2 in Receipts & Cost/Burden Accounting Office.")
    elif any(k in low for k in ("foi", "mfippa", "mto", "license", "legal", "ombudsman", "call with")):
        floor_id, space_id, room_id = "F2", "f2_dispute_conf", "household_ops"
        add_tag("foi-records")
        reasons.append("Filed on Floor 2 in FOI / MFIPPA & Escalation Conference Room.")
    elif raw_folder.upper() == "11_TRANSCRIPTS" or any(k in low for k in (".mp3", ".m4a", ".wav", "transcript")):
        floor_id, space_id, room_id = "F2", "f2_audio_cabinet", "rogers_dispute"
        add_tag("transcript")
        reasons.append("Filed on Floor 2 in Audio Recordings & Transcripts Cabinet.")
    elif raw_folder.upper() == "00_HOME" or any(k in low for k in ("now.md", "waiting on", "dashboard", "blueprint")):
        floor_id, space_id, room_id = "F6", "ph_conference", "household_ops"
        add_tag("command-queue")
        reasons.append("Filed in Penthouse (F6) Active Strategy Conference Room.")
    elif raw_folder.upper() in ("09_SOURCES", "90_INDEXES", "07_TIMELINE"):
        floor_id, space_id, room_id = "F6", "ph_cabinet", "household_ops"
        add_tag("primary-source" if raw_folder.upper() == "09_SOURCES" else "index-timeline")
        reasons.append("Filed in Penthouse (F6) Master Verified Proof & Index Cabinet.")
    elif raw_folder.upper() in ("02_CASES", "04_DOMAINS", "05_PROJECTS") or "libbyhd" in rel_low or "life_workspaces" in rel_low:
        floor_id, space_id, room_id = "F6", "ph_boardroom", "household_ops"
        add_tag("libbyhd-workspace")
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

    floor_meta = _FLOOR_MAP.get(floor_id, HIGHRISE_FLOORS[-2])
    space_meta = _SPACE_MAP.get(space_id, (floor_meta, floor_meta["spaces"][0]))[1]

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
        "is_basement": floor_meta["id"] == "B1",
        "reason": " ".join(reasons),
    }


# ---------------------------------------------------------------------------
# Full Recursive Google Drive + Obsidian Vault Ingestion -> SQLite Master TOC
# ---------------------------------------------------------------------------

def _start_background_vector_sync() -> None:
    """Kick off non-blocking ChromaDB VectorRAG re-index of personal_docs in a daemon thread."""
    if _INGEST_STATE.get("vector_running"):
        return

    def _run():
        _INGEST_STATE["vector_running"] = True
        _INGEST_STATE["vector_status"] = "indexing"
        _INGEST_STATE["vector_message"] = "Syncing Google Drive documents into ChromaDB VectorRAG…"
        try:
            from src.personal_docs import PersonalDocsManager
            from src.rag_vector import get_vector_rag

            vrag = get_vector_rag()
            if not vrag or not vrag.healthy:
                _INGEST_STATE["vector_status"] = "skipped"
                _INGEST_STATE["vector_message"] = "ChromaDB VectorRAG unavailable; SQLite Master TOC is fully indexed."
                return
            drive = get_drive_root()
            target_dir = str(drive.parent) if drive else "data/personal_docs"
            res = vrag.index_personal_documents(target_dir, force=False)
            _INGEST_STATE["vector_status"] = "complete"
            _INGEST_STATE["vector_message"] = f"VectorRAG synced ({res})"
        except Exception as exc:
            logger.warning("Background VectorRAG sync note: %s", exc)
            _INGEST_STATE["vector_status"] = "error"
            _INGEST_STATE["vector_message"] = str(exc)[:200]
        finally:
            _INGEST_STATE["vector_running"] = False

    t = threading.Thread(target=_run, name="libby-drive-vector-sync", daemon=True)
    t.start()


def _write_master_toc_markdown(
    floor_counts: Counter,
    space_counts: Counter,
    bucket_counts: Counter,
    ext_counts: Counter,
    summary: Dict[str, Any],
) -> Optional[str]:
    """Generate/refresh `00_HOME/MASTER_TOC.md` in Obsidian so Obsidian, the Mind Map,
    and Libby Chat always have a readable Front Desk Master Table of Contents."""
    vault = get_knowledge_graph_dir()
    if not vault:
        return None

    stamp = datetime.now().strftime("%Y-%m-%d %H:%M")
    lines = [
        "---",
        "type: master_toc",
        "highrise_floor: F1",
        "highrise_space: f1_master_toc",
        "taxonomy_sme: SME_Taxonomy_Archivist",
        f"updated_at: {stamp}",
        "---",
        "# LibbyHD Front Desk — Master Table of Contents",
        "",
        f"> Auto-generated by **SME_Taxonomy_Archivist** on `{stamp}` — **non-destructive full index** of Google Drive (`MyDrive_docs`) + Obsidian Vault (`FAMILYOS_KNOWLEDGE_GRAPH`).",
        "",
        "## Live Inventory Summary",
        f"- **Total Indexed Items:** `{summary['total_items']:,}`",
        f"- **Google Drive Files:** `{summary['drive_files']:,}`",
        f"- **Google Drive Folders:** `{summary['drive_folders']:,}`",
        f"- **Obsidian Vault Notes:** `{summary['obsidian_notes']:,}`",
        f"- **Upper-Floor Active Items (PH · F6 → F1):** `{summary['upper_floors_count']:,}`",
        f"- **Basement Vault Items (B1 — Raw Backups, Device Clones, Duplicates & Locked):** `{summary['basement_count']:,}`",
        "",
        "## High-Rise Building Directory (PH · F6 → B1 · Vault)",
        "| Floor | Ecosystem | Spaces (Offices · Boardrooms · Conference · Cabinets) | Indexed Items |",
        "|---|---|---|---:|",
    ]
    for fl in HIGHRISE_FLOORS:
        sp_names = ", ".join(sp["name"] for sp in fl["spaces"])
        lines.append(f"| **{fl['code']}** | {fl['name']} | {sp_names} | {floor_counts.get(fl['id'], 0):,} |")

    lines.extend([
        "",
        "## Space-by-Space Filing Breakdown",
        "| Floor | Space | Type | Items | Privacy Boundary |",
        "|---|---|---|---:|---|",
    ])
    for fl in HIGHRISE_FLOORS:
        for sp in fl["spaces"]:
            lines.append(
                f"| {fl['code']} | {sp['name']} | `{sp['type']}` | {space_counts.get(sp['id'], 0):,} | {sp['privacy']} |"
            )

    if bucket_counts:
        lines.extend([
            "",
            "## Google Drive Top-Level Buckets Ingested",
            "| Drive Bucket | Files & Folders | Destination |",
            "|---|---:|---|",
        ])
        for bname, cnt in bucket_counts.most_common(30):
            cls = classify_artifact("", filename=bname, folder=bname, rel_path=bname)
            lines.append(f"| `{bname}` | {cnt:,} | {cls['floor_code']} · {cls['space_name']} |")

    if ext_counts:
        lines.extend([
            "",
            "## File Types Indexed",
            ", ".join(f"`{ext}` ({cnt:,})" for ext, cnt in ext_counts.most_common(15)),
            "",
        ])

    try:
        saved = save_vault_note("00_HOME/MASTER_TOC.md", "\n".join(lines))
        return saved["path"]
    except Exception as exc:
        logger.warning("Could not write 00_HOME/MASTER_TOC.md: %s", exc)
        return None


def ingest_all_drive_and_vault(
    db,
    *,
    write_toc_markdown: bool = True,
    trigger_vector_sync: bool = False,
) -> Dict[str, Any]:
    """Recursively ingest & index EVERY Google Drive file, Drive folder, and Obsidian Vault note
    into `libby_master_toc` (SQLite) using SME_Taxonomy_Archivist classification."""
    with _INGEST_LOCK:
        t0 = time.monotonic()
        _INGEST_STATE["catalog_running"] = True
        try:
            rows: List[Dict[str, Any]] = []
            seen_paths = set()
            now_dt = utcnow_naive()

            floor_counts: Counter = Counter()
            space_counts: Counter = Counter()
            bucket_counts: Counter = Counter()
            ext_counts: Counter = Counter()
            counts = {
                "drive_files": 0,
                "drive_folders": 0,
                "obsidian_notes": 0,
                "upper_floors_count": 0,
                "basement_count": 0,
                "duplicate_count": 0,
                "raw_backup_count": 0,
                "total_items": 0,
            }

            def _add_row(
                *,
                source: str,
                rel_path: str,
                name: str,
                parent_dir: str,
                top_bucket: str,
                ext: str,
                size_bytes: int,
                modified_at: str,
                cls: Dict[str, Any],
            ):
                key = f"{source}:{rel_path}"
                if key in seen_paths:
                    return
                seen_paths.add(key)
                is_b = bool(cls["is_basement"])
                floor_counts[cls["floor_id"]] += 1
                space_counts[cls["space_id"]] += 1
                if is_b:
                    counts["basement_count"] += 1
                else:
                    counts["upper_floors_count"] += 1
                if "duplicate_copy_quarantine" in cls["privacy_flags"]:
                    counts["duplicate_count"] += 1
                if "raw_backup_quarantine" in cls["privacy_flags"]:
                    counts["raw_backup_count"] += 1
                rows.append({
                    "source": source,
                    "rel_path": key,
                    "name": name[:510],
                    "parent_dir": parent_dir[:510],
                    "top_bucket": top_bucket[:158],
                    "ext": ext[:30],
                    "size_bytes": int(size_bytes or 0),
                    "modified_at": modified_at[:38],
                    "floor_id": cls["floor_id"],
                    "floor_code": cls["floor_code"],
                    "space_id": cls["space_id"],
                    "space_type": cls["space_type"],
                    "space_name": cls["space_name"][:158],
                    "room_id": cls["room_id"],
                    "person_id": cls["person_id"],
                    "tags_json": json.dumps(cls["tags"], ensure_ascii=False),
                    "privacy_flags_json": json.dumps(cls["privacy_flags"], ensure_ascii=False),
                    "is_basement": is_b,
                    "indexed_at": now_dt,
                })

            # 1. Ingest ALL Obsidian Vault notes
            vault = get_knowledge_graph_dir()
            if vault and vault.exists():
                og = build_obsidian_graph()
                for n in (og.get("nodes") or []):
                    rel = n["id"]
                    folder = n["folder"]
                    p = vault / rel
                    sz = 0
                    mtime = ""
                    try:
                        st = p.stat()
                        sz = st.st_size
                        mtime = datetime.fromtimestamp(st.st_mtime).isoformat(timespec="seconds")
                    except Exception:
                        pass
                    cls = classify_artifact("", filename=n["label"], folder=folder, rel_path=rel)
                    _add_row(
                        source="obsidian_note",
                        rel_path=rel,
                        name=n["label"],
                        parent_dir=folder,
                        top_bucket=folder,
                        ext=".md",
                        size_bytes=sz,
                        modified_at=mtime,
                        cls=cls,
                    )
                    counts["obsidian_notes"] += 1
                    ext_counts[".md"] += 1

            # 2. Recursively ingest EVERY Google Drive folder & file (excluding hidden & Obsidian vault)
            drive_root = get_drive_root()
            if drive_root and drive_root.exists():
                for p in drive_root.rglob("*"):
                    try:
                        rel_obj = p.relative_to(drive_root)
                    except Exception:
                        continue
                    parts = rel_obj.parts
                    if not parts:
                        continue
                    if any(part.startswith(".") for part in parts):
                        continue
                    if parts[0] == "FAMILYOS_KNOWLEDGE_GRAPH":
                        continue

                    rel = rel_obj.as_posix()
                    top_bucket = parts[0]
                    parent_dir = rel_obj.parent.as_posix() if str(rel_obj.parent) != "." else ""
                    is_dir = p.is_dir()
                    sz = 0
                    mtime = ""
                    try:
                        st = p.stat()
                        sz = 0 if is_dir else st.st_size
                        mtime = datetime.fromtimestamp(st.st_mtime).isoformat(timespec="seconds")
                    except Exception:
                        pass

                    cls = classify_artifact("", filename=p.name, folder=top_bucket, rel_path=rel)
                    bucket_counts[top_bucket] += 1
                    if is_dir:
                        _add_row(
                            source="drive_folder",
                            rel_path=rel,
                            name=p.name,
                            parent_dir=parent_dir,
                            top_bucket=top_bucket,
                            ext="folder",
                            size_bytes=0,
                            modified_at=mtime,
                            cls=cls,
                        )
                        counts["drive_folders"] += 1
                    else:
                        ext = p.suffix.lower() or "(none)"
                        ext_counts[ext] += 1
                        _add_row(
                            source="drive_file",
                            rel_path=rel,
                            name=p.name,
                            parent_dir=parent_dir,
                            top_bucket=top_bucket,
                            ext=ext,
                            size_bytes=sz,
                            modified_at=mtime,
                            cls=cls,
                        )
                        counts["drive_files"] += 1

            counts["total_items"] = len(rows)

            # Fast atomic replace in SQLite
            db.query(LibbyCatalogItem).delete(synchronize_session=False)
            if rows:
                batch_size = 1000
                for i in range(0, len(rows), batch_size):
                    db.bulk_insert_mappings(LibbyCatalogItem, rows[i : i + batch_size])
            db.commit()

            toc_md_path = None
            if write_toc_markdown:
                toc_md_path = _write_master_toc_markdown(floor_counts, space_counts, bucket_counts, ext_counts, counts)

            elapsed = round(time.monotonic() - t0, 2)
            _INGEST_STATE["last_catalog_at"] = datetime.now().isoformat(timespec="seconds")
            _INGEST_STATE["last_catalog_duration_s"] = elapsed
            _INGEST_STATE["last_catalog_counts"] = counts
            invalidate_highrise_cache()

            if trigger_vector_sync:
                _start_background_vector_sync()

            return {
                "ok": True,
                "elapsed_seconds": elapsed,
                "toc_markdown_path": toc_md_path,
                "counts": counts,
                "floors": dict(floor_counts),
                "top_buckets": [{"name": k, "count": v} for k, v in bucket_counts.most_common(25)],
                "extensions": [{"ext": k, "count": v} for k, v in ext_counts.most_common(15)],
                "vector_sync_started": bool(trigger_vector_sync),
            }
        finally:
            _INGEST_STATE["catalog_running"] = False


def ensure_catalog_ingested(db) -> int:
    """Auto-ingest once on first access if `libby_master_toc` is empty."""
    existing = db.query(func.count(LibbyCatalogItem.id)).scalar() or 0
    if existing == 0:
        ingest_all_drive_and_vault(db, write_toc_markdown=True, trigger_vector_sync=False)
        existing = db.query(func.count(LibbyCatalogItem.id)).scalar() or 0
    return int(existing)


def _strip_source_prefix(key: str, source: str) -> str:
    pref = f"{source}:"
    return key[len(pref) :] if key.startswith(pref) else key


# ---------------------------------------------------------------------------
# Front Desk Master TOC Query (Fast Indexed Search + Filtering + Pagination)
# ---------------------------------------------------------------------------

def query_master_toc(
    db,
    *,
    q: str = "",
    floor_id: str = "",
    space_id: str = "",
    source: str = "all",
    basement: str = "all",
    ext: str = "",
    bucket: str = "",
    limit: int = 80,
    offset: int = 0,
) -> Dict[str, Any]:
    """Query the Front Desk Master Table of Contents across ALL ingested Google Drive
    files, Drive folders, and Obsidian notes in milliseconds."""
    ensure_catalog_ingested(db)

    # Global summary counts (fast indexed GROUP BY)
    src_rows = db.query(LibbyCatalogItem.source, func.count(LibbyCatalogItem.id)).group_by(LibbyCatalogItem.source).all()
    src_map = {s: c for s, c in src_rows}
    base_rows = db.query(LibbyCatalogItem.is_basement, func.count(LibbyCatalogItem.id)).group_by(LibbyCatalogItem.is_basement).all()
    base_map = {bool(b): c for b, c in base_rows}
    fl_rows = db.query(LibbyCatalogItem.floor_id, func.count(LibbyCatalogItem.id)).group_by(LibbyCatalogItem.floor_id).all()
    fl_map = {f: c for f, c in fl_rows}
    bkt_rows = (
        db.query(LibbyCatalogItem.top_bucket, func.count(LibbyCatalogItem.id))
        .filter(LibbyCatalogItem.source.in_(["drive_file", "drive_folder"]))
        .group_by(LibbyCatalogItem.top_bucket)
        .order_by(func.count(LibbyCatalogItem.id).desc())
        .limit(20)
        .all()
    )

    qry = db.query(LibbyCatalogItem)
    term = (q or "").strip()
    if term:
        like = f"%{term}%"
        qry = qry.filter(or_(
            LibbyCatalogItem.name.ilike(like),
            LibbyCatalogItem.rel_path.ilike(like),
            LibbyCatalogItem.parent_dir.ilike(like),
            LibbyCatalogItem.top_bucket.ilike(like),
            LibbyCatalogItem.tags_json.ilike(like),
            LibbyCatalogItem.space_name.ilike(like),
        ))
    if floor_id and floor_id.upper() != "ALL":
        qry = qry.filter(LibbyCatalogItem.floor_id == floor_id.upper())
    if space_id:
        qry = qry.filter(LibbyCatalogItem.space_id == space_id)
    if source and source != "all":
        qry = qry.filter(LibbyCatalogItem.source == source)
    if basement == "only":
        qry = qry.filter(LibbyCatalogItem.is_basement == True)
    elif basement == "exclude":
        qry = qry.filter(LibbyCatalogItem.is_basement == False)
    if ext:
        qry = qry.filter(LibbyCatalogItem.ext == ext.lower())
    if bucket:
        qry = qry.filter(LibbyCatalogItem.top_bucket == bucket)

    filtered_total = qry.count()
    items_orm = (
        qry.order_by(LibbyCatalogItem.is_basement.asc(), LibbyCatalogItem.floor_id.desc(), LibbyCatalogItem.name.asc())
        .offset(max(0, offset))
        .limit(min(max(1, limit), 250))
        .all()
    )

    items = []
    for it in items_orm:
        clean_path = _strip_source_prefix(it.rel_path, it.source)
        try:
            tags = json.loads(it.tags_json or "[]")
        except Exception:
            tags = []
        try:
            pflags = json.loads(it.privacy_flags_json or "[]")
        except Exception:
            pflags = []
        items.append({
            "id": it.id,
            "source": it.source,
            "path": clean_path,
            "name": it.name,
            "parent_dir": it.parent_dir,
            "top_bucket": it.top_bucket,
            "ext": it.ext,
            "size_bytes": it.size_bytes,
            "modified_at": it.modified_at,
            "floor_id": it.floor_id,
            "floor_code": it.floor_code,
            "space_id": it.space_id,
            "space_type": it.space_type,
            "space_name": it.space_name,
            "room_id": it.room_id,
            "person_id": it.person_id,
            "tags": tags,
            "privacy_flags": pflags,
            "is_basement": bool(it.is_basement),
        })

    return {
        "ok": True,
        "summary": {
            "total_items": sum(src_map.values()),
            "drive_files": src_map.get("drive_file", 0),
            "drive_folders": src_map.get("drive_folder", 0),
            "obsidian_notes": src_map.get("obsidian_note", 0),
            "upper_floors_count": base_map.get(False, 0),
            "basement_count": base_map.get(True, 0),
            "filtered_total": filtered_total,
            "toc_markdown_path": "00_HOME/MASTER_TOC.md",
        },
        "floors": [
            {"id": fl["id"], "code": fl["code"], "name": fl["name"], "accent": fl["accent"], "count": fl_map.get(fl["id"], 0)}
            for fl in HIGHRISE_FLOORS
        ],
        "top_buckets": [{"name": b, "count": c} for b, c in bkt_rows],
        "ingest": get_ingest_status(),
        "items": items,
        "limit": limit,
        "offset": offset,
    }


# ---------------------------------------------------------------------------
# Live Populated High-Rise Building Directory + SME Taxonomy Audit
# ---------------------------------------------------------------------------

def build_highrise_directory(db, owner: Optional[str]) -> Dict[str, Any]:
    """Build the complete High-Rise Building state populated with ALL ingested Google Drive
    files & folders, Obsidian notes, Event Ledger entries, Triage items, and Chat Audit logs."""
    ensure_catalog_ingested(db)

    ckey = f"hr:{owner or 'anon'}:{get_knowledge_graph_dir()}:{get_drive_root()}"
    cached = _HIGHRISE_CACHE.get(ckey)
    if cached and (time.monotonic() - cached[0]) < _HIGHRISE_CACHE_TTL:
        return cached[1]

    space_items: Dict[str, Dict[str, Any]] = {}
    for fl in HIGHRISE_FLOORS:
        for sp in fl["spaces"]:
            space_items[sp["id"]] = {
                "note_count": 0,
                "drive_file_count": 0,
                "drive_folder_count": 0,
                "drive_count": 0,
                "event_count": 0,
                "triage_count": 0,
                "notes": [],
                "drive_items": [],
                "events": [],
            }

    # 1. Exact SQLite counts per (space_id, source) across ALL ~9,600+ ingested items!
    grp = (
        db.query(LibbyCatalogItem.space_id, LibbyCatalogItem.source, func.count(LibbyCatalogItem.id))
        .group_by(LibbyCatalogItem.space_id, LibbyCatalogItem.source)
        .all()
    )
    total_notes = 0
    total_drive_files = 0
    total_drive_folders = 0
    for sid, src, cnt in grp:
        b = space_items.get(sid)
        if src == "obsidian_note":
            total_notes += cnt
            if b:
                b["note_count"] += cnt
        elif src == "drive_file":
            total_drive_files += cnt
            if b:
                b["drive_file_count"] += cnt
                b["drive_count"] += cnt
        elif src == "drive_folder":
            total_drive_folders += cnt
            if b:
                b["drive_folder_count"] += cnt
                b["drive_count"] += cnt

    # Populate sample Obsidian notes & Drive files/folders per space (fast indexed lookup)
    for sid, b in space_items.items():
        if b["note_count"] > 0:
            n_rows = (
                db.query(LibbyCatalogItem)
                .filter(LibbyCatalogItem.space_id == sid, LibbyCatalogItem.source == "obsidian_note")
                .order_by(LibbyCatalogItem.name.asc())
                .limit(12)
                .all()
            )
            for row in n_rows:
                b["notes"].append({
                    "path": _strip_source_prefix(row.rel_path, "obsidian_note"),
                    "title": row.name,
                    "folder": row.parent_dir,
                    "degree": 0,
                    "tags": json.loads(row.tags_json or "[]")[:5],
                    "privacy_flags": json.loads(row.privacy_flags_json or "[]"),
                })
        if b["drive_count"] > 0:
            d_rows = (
                db.query(LibbyCatalogItem)
                .filter(
                    LibbyCatalogItem.space_id == sid,
                    LibbyCatalogItem.source.in_(["drive_file", "drive_folder"]),
                )
                .order_by(LibbyCatalogItem.source.desc(), LibbyCatalogItem.name.asc())
                .limit(14)
                .all()
            )
            for row in d_rows:
                b["drive_items"].append({
                    "name": row.name,
                    "path": _strip_source_prefix(row.rel_path, row.source),
                    "type": "dir" if row.source == "drive_folder" else "file",
                    "ext": row.ext,
                    "top_bucket": row.top_bucket,
                    "tags": json.loads(row.tags_json or "[]")[:4],
                })

    # Front Desk Master TOC reflects the total catalog count!
    space_items["f1_master_toc"]["drive_count"] = total_drive_files + total_drive_folders
    space_items["f1_master_toc"]["note_count"] = max(space_items["f1_master_toc"]["note_count"], total_notes)

    dupes_cnt = db.query(func.count(LibbyCatalogItem.id)).filter(LibbyCatalogItem.space_id == "b1_dupes_cabinet").scalar() or 0
    raw_b_cnt = db.query(func.count(LibbyCatalogItem.id)).filter(LibbyCatalogItem.space_id == "b1_raw_cabinet").scalar() or 0
    needs_rev = (
        db.query(func.count(LibbyCatalogItem.id))
        .filter(LibbyCatalogItem.space_id == "f1_sorting_desk", LibbyCatalogItem.source == "obsidian_note")
        .scalar()
        or 0
    )
    basement_total = db.query(func.count(LibbyCatalogItem.id)).filter(LibbyCatalogItem.is_basement == True).scalar() or 0

    stats = {
        "total_notes": total_notes,
        "total_drive_files": total_drive_files,
        "total_drive_folders": total_drive_folders,
        "total_indexed": total_notes + total_drive_files + total_drive_folders,
        "cleanly_filed_notes": max(0, total_notes - needs_rev - dupes_cnt),
        "needs_review_notes": needs_rev,
        "duplicate_notes_quarantined": dupes_cnt,
        "raw_backup_items_quarantined": raw_b_cnt,
        "raw_backup_dirs_quarantined": (
            db.query(func.count(LibbyCatalogItem.id))
            .filter(LibbyCatalogItem.space_id == "b1_raw_cabinet", LibbyCatalogItem.source == "drive_folder")
            .scalar()
            or 0
        ),
        "basement_total": basement_total,
        "do_not_send_shielded": 0,
        "chat_transcript_files": 0,
        "ledger_events": 0,
        "pending_triage": 0,
    }

    # 2. Chat audit transcripts -> Floor 1 Chat Audit Cabinet
    tx = list_chat_transcripts()
    tx_files = tx.get("files") or []
    stats["chat_transcript_files"] = len(tx_files)

    # 3. Event Ledger records -> Floors + Locked do_not_send Drawer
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
        if ev.source_status == "source_supported":
            space_items["ph_cabinet"]["event_count"] += 1

    # 4. Pending Triage items -> Floor 1 Intake Reception
    tr_q = db.query(LibbyTriageItem).filter(LibbyTriageItem.status == "pending")
    if owner:
        tr_q = tr_q.filter(LibbyTriageItem.owner == owner)
    pending_triage = tr_q.count()
    stats["pending_triage"] = pending_triage
    space_items["f1_triage_conf"]["triage_count"] = pending_triage

    # 5. Check for Blueprint & Master TOC notes in Obsidian
    vault = get_knowledge_graph_dir()
    blueprint_path = "00_HOME/HIGHRISE_BLUEPRINT.md" if (vault and (vault / "00_HOME" / "HIGHRISE_BLUEPRINT.md").exists()) else None
    toc_md_path = "00_HOME/MASTER_TOC.md" if (vault and (vault / "00_HOME" / "MASTER_TOC.md").exists()) else None

    floors_out: List[Dict[str, Any]] = []
    for fl in HIGHRISE_FLOORS:
        spaces_out = []
        floor_total = 0
        for sp in fl["spaces"]:
            b = space_items[sp["id"]]
            total_items = b["note_count"] + b["drive_count"] + b["event_count"] + b["triage_count"]
            if sp["id"] != "f1_master_toc":
                floor_total += total_items
            spaces_out.append({
                **sp,
                "counts": {
                    "notes": b["note_count"],
                    "drive": b["drive_count"],
                    "drive_files": b["drive_file_count"],
                    "drive_folders": b["drive_folder_count"],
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
        "toc_markdown_path": toc_md_path,
        "ingest": get_ingest_status(),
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
        rel_path=note["path"],
    )

    raw = note["raw"]
    tag_yaml = "[" + ", ".join(cls["tags"]) + "]"
    now_iso = datetime.now().strftime("%Y-%m-%d %H:%M")

    if raw.startswith("---\n") and "\n---\n" in raw[4:]:
        end_idx = raw.index("\n---\n", 4)
        fm_block = raw[4:end_idx]
        body_part = raw[end_idx + 5 :]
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


# ---------------------------------------------------------------------------
# Surgical Pre-Existing Cluster Audit & USB-Stick Deduplication Engine
# ---------------------------------------------------------------------------

_CLUSTER_AUDIT_CACHE: Dict[str, Tuple[float, Dict[str, Any]]] = {}
_CLUSTER_AUDIT_TTL = 45.0


def _sha256_file_fast(path: Path) -> Optional[str]:
    try:
        h = hashlib.sha256()
        with path.open("rb") as fh:
            for chunk in iter(lambda: fh.read(262144), b""):
                h.update(chunk)
        return h.hexdigest()
    except Exception:
        return None


def _compute_drive_dedup_snapshot(db) -> Dict[str, Any]:
    """Fast exact content-fingerprint analysis across ALL ingested Google Drive files:
    groups by size_bytes first and only SHA-256 hashes same-size candidates."""
    ensure_catalog_ingested(db)
    drive_root = get_drive_root()
    ckey = f"dedup:{drive_root}"
    cached = _CLUSTER_AUDIT_CACHE.get(ckey)
    if cached and (time.monotonic() - cached[0]) < _CLUSTER_AUDIT_TTL:
        return cached[1]

    rows = (
        db.query(LibbyCatalogItem)
        .filter(LibbyCatalogItem.source == "drive_file")
        .all()
    )

    by_size: Dict[int, List[LibbyCatalogItem]] = {}
    for r in rows:
        by_size.setdefault(int(r.size_bytes or 0), []).append(r)

    # Map every row.id -> exact content key ("sz:<size>:<id>" if unique size, else "sha256:<hex>")
    content_key: Dict[int, str] = {}
    groups: Dict[str, List[LibbyCatalogItem]] = {}

    for sz, items in by_size.items():
        if len(items) == 1 or sz == 0:
            for it in items:
                k = f"unique:{sz}:{it.id}"
                content_key[it.id] = k
                groups[k] = [it]
        else:
            for it in items:
                clean_p = _strip_source_prefix(it.rel_path, "drive_file")
                digest = _sha256_file_fast(drive_root / clean_p) if drive_root else None
                k = f"sha256:{digest}" if digest else f"unique:{sz}:{it.id}"
                content_key[it.id] = k
                groups.setdefault(k, []).append(it)

    # Compute raw vs deduplicated USB totals and per-cluster surgical metrics
    raw_bytes = sum(int(r.size_bytes or 0) for r in rows)
    unique_bytes = 0
    duplicate_files = 0
    duplicate_bytes = 0
    for k, members in groups.items():
        sz = int(members[0].size_bytes or 0)
        unique_bytes += sz
        if len(members) > 1:
            duplicate_files += len(members) - 1
            duplicate_bytes += sz * (len(members) - 1)

    clusters_map: Dict[str, Dict[str, Any]] = {}
    for r in rows:
        b = r.top_bucket or "(root)"
        c = clusters_map.setdefault(b, {
            "name": b,
            "is_basement": bool(r.is_basement),
            "total_files": 0,
            "raw_bytes": 0,
            "unique_only_files": 0,
            "unique_only_bytes": 0,
            "duplicate_files": 0,
            "duplicate_bytes": 0,
            "already_upper_floor": 0,
            "promoted_count": 0,
        })
        sz = int(r.size_bytes or 0)
        c["total_files"] += 1
        c["raw_bytes"] += sz
        if not r.is_basement:
            c["already_upper_floor"] += 1
        if "usb-canonical" in (r.tags_json or ""):
            c["promoted_count"] += 1

        members = groups.get(content_key[r.id], [r])
        other_clusters = {m.top_bucket for m in members if m.id != r.id}
        has_upper_twin = any((not m.is_basement) and m.id != r.id for m in members)
        if len(members) == 1:
            c["unique_only_files"] += 1
            c["unique_only_bytes"] += sz
        else:
            # Count as redundant if duplicated inside this cluster or already present on an upper floor
            if has_upper_twin or (len(other_clusters) > 0) or (members[0].id != r.id):
                c["duplicate_files"] += 1
                c["duplicate_bytes"] += sz
            else:
                c["unique_only_files"] += 1
                c["unique_only_bytes"] += sz

    clusters = sorted(clusters_map.values(), key=lambda x: (-x["raw_bytes"], -x["total_files"]))
    for c in clusters:
        c["raw_mb"] = round(c["raw_bytes"] / (1024 * 1024), 2)
        c["unique_only_mb"] = round(c["unique_only_bytes"] / (1024 * 1024), 2)
        c["duplicate_mb"] = round(c["duplicate_bytes"] / (1024 * 1024), 2)

    snap = {
        "rows": rows,
        "content_key": content_key,
        "groups": groups,
        "summary": {
            "total_drive_files": len(rows),
            "unique_content_files": len(groups),
            "duplicate_files": duplicate_files,
            "raw_bytes": raw_bytes,
            "raw_mb": round(raw_bytes / (1024 * 1024), 1),
            "unique_usb_bytes": unique_bytes,
            "unique_usb_mb": round(unique_bytes / (1024 * 1024), 1),
            "saved_bytes": duplicate_bytes,
            "saved_mb": round(duplicate_bytes / (1024 * 1024), 1),
            "compression_pct": round((duplicate_bytes / raw_bytes) * 100.0, 1) if raw_bytes > 0 else 0.0,
        },
        "clusters": clusters,
    }
    _CLUSTER_AUDIT_CACHE[ckey] = (time.monotonic(), snap)
    return snap


def build_surgical_cluster_audit(
    db,
    *,
    cluster: str = "",
    mode: str = "unique_only",
    q: str = "",
    limit: int = 100,
) -> Dict[str, Any]:
    """Return per-cluster surgical inspection data so Matthew can review unique documents
    hiding inside pre-existing backup clusters, condense noise, and promote gems to upper floors."""
    snap = _compute_drive_dedup_snapshot(db)
    rows: List[LibbyCatalogItem] = snap["rows"]
    content_key: Dict[int, str] = snap["content_key"]
    groups: Dict[str, List[LibbyCatalogItem]] = snap["groups"]

    target_cluster = (cluster or "").strip()
    term = (q or "").strip().lower()

    # Default to the largest Basement/backup cluster if none picked so Matthew sees actionable items right away
    if not target_cluster and snap["clusters"]:
        b_clust = next((c for c in snap["clusters"] if c["is_basement"] and c["unique_only_files"] > 0), snap["clusters"][0])
        target_cluster = b_clust["name"]

    inspected: List[Dict[str, Any]] = []
    for r in rows:
        if target_cluster and target_cluster != "ALL" and (r.top_bucket or "(root)") != target_cluster:
            continue
        clean_p = _strip_source_prefix(r.rel_path, "drive_file")
        if term and term not in r.name.lower() and term not in clean_p.lower():
            continue

        members = groups.get(content_key[r.id], [r])
        copy_count = len(members)
        is_unique = copy_count == 1
        if mode == "unique_only" and not is_unique:
            continue
        if mode == "duplicates" and is_unique:
            continue

        # Ask SME_Taxonomy_Archivist where this file WOULD live on an upper floor if rescued from backup!
        suggested = classify_artifact("", filename=r.name, folder="", rel_path=r.name)
        if suggested["is_basement"]:
            suggested = {
                "floor_id": "F6",
                "floor_code": "PH · F6",
                "space_id": "ph_cabinet",
                "space_name": "Master Verified Proof & Index Cabinet",
                "tags": suggested["tags"],
            }

        try:
            tags = json.loads(r.tags_json or "[]")
        except Exception:
            tags = []

        inspected.append({
            "id": r.id,
            "name": r.name,
            "path": clean_p,
            "top_bucket": r.top_bucket,
            "ext": r.ext,
            "size_bytes": int(r.size_bytes or 0),
            "size_kb": round((r.size_bytes or 0) / 1024, 1),
            "copy_count": copy_count,
            "is_unique": is_unique,
            "is_basement": bool(r.is_basement),
            "current_floor": r.floor_code,
            "current_space": r.space_name,
            "suggested_floor_id": suggested["floor_id"],
            "suggested_floor_code": suggested["floor_code"],
            "suggested_space_id": suggested["space_id"],
            "suggested_space_name": suggested["space_name"],
            "tags": tags,
            "promoted": "usb-canonical" in tags,
            "duplicate_paths": [
                _strip_source_prefix(m.rel_path, "drive_file")
                for m in members if m.id != r.id
            ][:4],
        })

    inspected.sort(key=lambda x: (x["promoted"], -x["size_bytes"], x["name"].lower()))
    return {
        "ok": True,
        "summary": snap["summary"],
        "clusters": snap["clusters"],
        "selected_cluster": target_cluster,
        "mode": mode,
        "total_matched": len(inspected),
        "items": inspected[: min(max(1, limit), 250)],
    }


def promote_catalog_item(
    db,
    item_id: int,
    *,
    floor_id: Optional[str] = None,
    space_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Non-destructively promote a unique document from a Basement/backup cluster into
    its canonical Upper-Floor High-Rise Office/Cabinet and tag it `usb-canonical`."""
    item = db.query(LibbyCatalogItem).filter(LibbyCatalogItem.id == int(item_id)).first()
    if not item:
        raise FileNotFoundError(f"Catalog item {item_id} not found")

    if space_id and space_id in _SPACE_MAP:
        fl, sp = _SPACE_MAP[space_id]
    elif floor_id and floor_id.upper() in _FLOOR_MAP:
        fl = _FLOOR_MAP[floor_id.upper()]
        sp = fl["spaces"][0]
    else:
        sug = classify_artifact("", filename=item.name, folder="", rel_path=item.name)
        fl, sp = _SPACE_MAP.get(sug["space_id"], (_FLOOR_MAP["F6"], _FLOOR_MAP["F6"]["spaces"][2]))
        if fl["id"] == "B1":
            fl, sp = _SPACE_MAP["ph_cabinet"]

    try:
        tags = json.loads(item.tags_json or "[]")
    except Exception:
        tags = []
    for t in ("usb-canonical", "promoted-from-cluster"):
        if t not in tags:
            tags.append(t)

    item.floor_id = fl["id"]
    item.floor_code = fl["code"]
    item.space_id = sp["id"]
    item.space_type = sp["type"]
    item.space_name = sp["name"]
    item.is_basement = fl["id"] == "B1"
    item.tags_json = json.dumps(tags, ensure_ascii=False)
    db.commit()

    invalidate_highrise_cache()
    _CLUSTER_AUDIT_CACHE.clear()
    return {
        "ok": True,
        "id": item.id,
        "name": item.name,
        "path": _strip_source_prefix(item.rel_path, item.source),
        "floor_id": item.floor_id,
        "floor_code": item.floor_code,
        "space_id": item.space_id,
        "space_name": item.space_name,
        "tags": tags,
    }

