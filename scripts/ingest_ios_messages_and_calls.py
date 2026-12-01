"""
ingest_ios_messages_and_calls.py
Ingests all iPhone SMS/iMessage threads from E:\\Guest\\Messages (iMazing CSV exports)
and E:\\Guest\\Call History (728 call logs) into:
1. Canonical Obsidian notes in FAMILYOS_KNOWLEDGE_GRAPH/11_TRANSCRIPTS/IOS_MESSAGES/
   and 11_TRANSCRIPTS/IOS_CALL_HISTORY_LOG.md
2. libby_master_toc (SQLite Master Catalog) with High-Rise floor/space routing
3. Strictly enforces SOUL.md privacy boundaries:
   - Kellsie Hnatejko threads route to F4 `f4_kellsie_office` (USER-002) and NEVER mirror to USB
   - Pure 2FA/OTP shortcode spam threads are skipped from vault clutter
   - Non-image document attachments (PDF/DOCX/PPTX) inside message folders are cataloged too.
"""

import csv
import json
import logging
import re
import sys
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Tuple

LIBBY_DIR = Path(__file__).resolve().parent.parent
if str(LIBBY_DIR) not in sys.path:
    sys.path.insert(0, str(LIBBY_DIR))

logging.basicConfig(level=logging.INFO, format="%(asctime)s [IOS-MSG] %(levelname)s %(message)s")
logger = logging.getLogger("libby.ios_messages")

MESSAGES_DIR = Path(r"E:\Guest\Messages")
CALL_HISTORY_CSV = Path(r"E:\Guest\Call History\Call History - 2026-05-19 15 19 02.csv")
VAULT_DIR = Path(r"C:\Users\15192\familyos\libby\data\personal_docs\MyDrive_docs\FAMILYOS_KNOWLEDGE_GRAPH")
OUT_MSG_DIR = VAULT_DIR / "11_TRANSCRIPTS" / "IOS_MESSAGES"
USB_MSG_DIR = Path(r"E:\LibbyHD_USB_BUNDLE\00_OBSIDIAN_VAULT\11_TRANSCRIPTS\IOS_MESSAGES")

OTP_RE = re.compile(
    r"\b(?:verification code|one[- ]time|security code|passcode|otp|2fa|do not share this code|is your code|sign[- ]in code)\b",
    re.I,
)
IMPORTANT_SENDER_RE = re.compile(
    r"(?:rogers|odsp|mccss|pharmacy|shoppers|hespeler|clinic|hospital|mcmaster|cmh|preston|doctor|dr\.|medical|dental|mychart|ccts|cra|service ontario|libby|kellsie|mom|dad|nikki|herbriens|travers|obia|respite|paediatric|pediatric)",
    re.I,
)
DOC_ATTACHMENT_EXTS = {".pdf", ".docx", ".doc", ".xlsx", ".xls", ".pptx", ".txt", ".csv"}


def _is_shortcode(name: str) -> bool:
    clean = re.sub(r"[^0-9]", "", name)
    return bool(clean) and len(clean) <= 6 and not re.search(r"[a-zA-Z]", name)


def _safe_filename(name: str) -> str:
    return re.sub(r'[\\/:*?"<>|]+', "_", name).strip(" ._")[:110]


def _classify_thread(session_name: str, sample_text: str) -> Tuple[str, str, str, str, str, str, bool]:
    """Return (floor_id, floor_code, space_id, space_type, space_name, person_id, is_kellsie)."""
    low_name = session_name.lower()
    low = f"{session_name} {sample_text[:5000]}".lower()

    if "kellsie" in low_name or "+15192222770" in low_name:
        return ("F4", "F4", "f4_kellsie_office", "office", "Kellsie Private & Care Relief Suite", "USER-002", True)
    if re.search(r"(?:^|[^a-z0-9])(?:finnley|finley|baby[\s_-]*b)(?:[^a-z0-9]|$)", low) or any(
        k in low for k in ("svt", "propranolol", "cardiology", "nicu")
    ):
        return ("F6", "F6", "f6_finnley_office", "office", "Finnley Suite (Baby B · Right)", "USER-004", False)
    if re.search(r"(?:^|[^a-z0-9])(?:callum|baby[\s_-]*a)(?:[^a-z0-9]|$)", low):
        return ("F6", "F6", "f6_callum_office", "office", "Callum Suite (Baby A · Left)", "USER-003", False)
    if any(k in low for k in ("odsp", "mccss", "caseworker", "social assistance", "traverse", "obia")):
        return ("F5", "F5", "f5_odsp_office", "office", "ODSP / MCCSS / Traverse / OBIA Office", "USER-001", False)
    if any(k in low for k in ("rogers", "ccts", "shaw", "billing dispute")):
        return ("F3", "F3", "f3_rogers_office", "office", "Rogers / CCTS Dispute Office", "USER-001", False)
    if any(k in low for k in ("foi", "mfippa", "mto", "lawyer", "legal", "ombudsman")):
        return ("F3", "F3", "f3_dispute_conf", "conference", "FOI / MFIPPA / MTO & Legal Conference Room", "USER-001", False)
    if any(k in low for k in ("pharmacy", "shoppers", "hespeler", "formula", "prescription")):
        return ("F6", "F6", "f6_formula_cabinet", "cabinet", "Formula & Pharmacy File Cabinet", "HOUSEHOLD", False)
    if any(k in low for k in ("hospital", "cmh", "mcmaster", "preston medical", "mychart", "appointment", "doctor", "clinic", "dental")):
        return ("F4", "F4", "f4_matthew_office", "office", "Matthew Medical & OH@Home Office", "USER-001", False)
    return ("F3", "F3", "f3_comms_cabinet", "cabinet", "BlueBubbles Messages & Contacts Cabinet", "HOUSEHOLD", False)


def _ingest_call_history(db) -> int:
    from core.database import LibbyCatalogItem

    if not CALL_HISTORY_CSV.exists():
        logger.warning("Call history CSV not found: %s", CALL_HISTORY_CSV)
        return 0

    rows: List[Dict[str, str]] = []
    with CALL_HISTORY_CSV.open("r", encoding="utf-8-sig", errors="ignore") as f:
        for r in csv.DictReader(f):
            rows.append({k.strip(): (v or "").strip() for k, v in r.items() if k})

    by_contact: Dict[str, List[Dict[str, str]]] = defaultdict(list)
    for r in rows:
        contact = r.get("Contact") or r.get("Number") or "Unknown"
        by_contact[contact].append(r)

    def _build_md(exclude_kellsie: bool) -> str:
        filtered = [
            r for r in rows
            if not (exclude_kellsie and ("kellsie" in (r.get("Contact") or "").lower() or "5192222770" in (r.get("Number") or "")))
        ]
        lines = [
            "---",
            'title: "iPhone Call History Log (728 Calls)"',
            "type: ios_call_history",
            "highrise_floor: F3",
            "highrise_space: f3_comms_cabinet",
            f"call_count: {len(filtered)}",
            f"updated_at: {datetime.now().isoformat(timespec='seconds')}",
            "tags: [ios, call-history, phone-log, records]",
            "---",
            "# iPhone Call History Log",
            "",
            f"> Exported from iPhone (`E:\\Guest\\Call History`). Total logged calls: **{len(filtered)}**.",
            "> Linked Domains: [[Records and Evidence]] · [[Records and Advocacy]] · [[Health and Clinical]] · [[ODSP and Disability Supports]] · [[Rogers Dispute]]",
            "",
            "## Top Contacts Summary",
            "| Contact | Number | Calls |",
            "|---|---|---:|",
        ]
        c_summary = sorted(by_contact.items(), key=lambda kv: -len(kv[1]))
        for cname, clist in c_summary[:60]:
            if exclude_kellsie and ("kellsie" in cname.lower() or "5192222770" in cname):
                continue
            num = clist[0].get("Number", "")
            lines.append(f"| {cname} | `{num}` | {len(clist)} |")

        lines.extend(["", "## Chronological Call Log", "| Date | Type | Duration | Contact | Number | Service |", "|---|---|---|---|---|---|"])
        for r in sorted(filtered, key=lambda x: x.get("Date", ""), reverse=True):
            lines.append(
                f"| {r.get('Date','')} | {r.get('Call type','')} | {r.get('Duration','')} | {r.get('Contact','')} | `{r.get('Number','')}` | {r.get('Service','')} |"
            )
        lines.append("")
        return "\n".join(lines)

    full_md = _build_md(exclude_kellsie=False)
    out_path = VAULT_DIR / "11_TRANSCRIPTS" / "IOS_CALL_HISTORY_LOG.md"
    out_path.write_text(full_md, encoding="utf-8")

    # USB sanitized copy (strictly excluding Kellsie personal calls)
    usb_path = Path(r"E:\LibbyHD_USB_BUNDLE\00_OBSIDIAN_VAULT\11_TRANSCRIPTS\IOS_CALL_HISTORY_LOG.md")
    usb_path.parent.mkdir(parents=True, exist_ok=True)
    usb_path.write_text(_build_md(exclude_kellsie=True), encoding="utf-8")

    rel_key = "11_TRANSCRIPTS/IOS_CALL_HISTORY_LOG.md"
    st = out_path.stat()
    existing = db.query(LibbyCatalogItem).filter(LibbyCatalogItem.rel_path == rel_key).first()
    if not existing:
        db.add(LibbyCatalogItem(
            source="obsidian_note",
            rel_path=rel_key,
            name="IOS_CALL_HISTORY_LOG.md",
            parent_dir="11_TRANSCRIPTS",
            top_bucket="11_TRANSCRIPTS",
            ext=".md",
            size_bytes=st.st_size,
            modified_at=datetime.now().isoformat(timespec="seconds"),
            floor_id="F3",
            floor_code="F3",
            space_id="f3_comms_cabinet",
            space_type="cabinet",
            space_name="BlueBubbles Messages & Contacts Cabinet",
            room_id="records_disputes",
            person_id="HOUSEHOLD",
            tags_json=json.dumps(["ios", "call-history", "phone-log", "records"]),
            privacy_flags_json="[]",
            is_basement=False,
        ))
    else:
        existing.size_bytes = st.st_size
        existing.modified_at = datetime.now().isoformat(timespec="seconds")

    logger.info("Generated IOS_CALL_HISTORY_LOG.md covering %d calls.", len(rows))
    return len(rows)


def run_ingest() -> Dict[str, int]:
    from sqlalchemy import text as sql_text
    from core.database import LibbyCatalogItem, SessionLocal

    OUT_MSG_DIR.mkdir(parents=True, exist_ok=True)
    USB_MSG_DIR.mkdir(parents=True, exist_ok=True)

    db = SessionLocal()
    try:
        try:
            db.execute(sql_text("PRAGMA journal_mode=WAL"))
            db.execute(sql_text("PRAGMA busy_timeout=30000"))
        except Exception:
            pass

        calls_logged = _ingest_call_history(db)

        folders = sorted([d for d in MESSAGES_DIR.iterdir() if d.is_dir()], key=lambda x: x.name, reverse=True)
        logger.info("Scanning %d iPhone message thread folders in %s…", len(folders), MESSAGES_DIR)

        threads_ingested = 0
        notes_written = 0
        messages_total = 0
        otp_skipped = 0
        kellsie_notes = 0
        doc_attachments = 0

        for folder in folders:
            csvs = list(folder.glob("Messages - *.csv"))
            if not csvs:
                continue
            csv_path = csvs[0]

            # Parse messages from CSV
            msgs_by_year: Dict[str, List[Tuple[str, str, str]]] = defaultdict(list)
            session_name = folder.name.split(" - ", 1)[-1].strip() if " - " in folder.name else folder.name
            sample_parts: List[str] = []
            otp_hits = 0
            total_in_thread = 0

            try:
                with csv_path.open("r", encoding="utf-8-sig", errors="ignore") as f:
                    reader = csv.DictReader(f)
                    for r in reader:
                        txt = (r.get("Text") or "").strip()
                        att = (r.get("Attachment") or "").strip()
                        if not txt and not att:
                            continue
                        total_in_thread += 1
                        dt_str = (r.get("Message Date") or "").strip()
                        year = dt_str[:4] if len(dt_str) >= 4 and dt_str[:4].isdigit() else "Undated"
                        mtype = (r.get("Type") or "").strip()
                        sender = "Matthew" if mtype == "Outgoing" else ((r.get("Sender Name") or r.get("Sender ID") or session_name).strip())
                        body = txt
                        if att:
                            body = f"{body} [Attachment: {att}]".strip()
                        if OTP_RE.search(txt):
                            otp_hits += 1
                        if len(sample_parts) < 40:
                            sample_parts.append(body[:200])
                        msgs_by_year[year].append((dt_str[:16], sender, body))
            except Exception as exc:
                logger.warning("CSV parse error %s: %s", csv_path.name, exc)
                continue

            if total_in_thread == 0:
                continue

            sample_blob = " ".join(sample_parts)
            # Filter pure 2FA/OTP shortcode spam unless important sender/medical/agency
            if _is_shortcode(session_name) and not IMPORTANT_SENDER_RE.search(f"{session_name} {sample_blob}"):
                if otp_hits >= max(1, int(total_in_thread * 0.4)) or total_in_thread <= 4:
                    otp_skipped += 1
                    continue

            fl_id, fl_code, sp_id, sp_type, sp_name, person_id, is_kellsie = _classify_thread(session_name, sample_blob)
            threads_ingested += 1
            messages_total += total_in_thread

            # Write one clean Markdown note per year (or single note if <= 250 messages total)
            if total_in_thread <= 250:
                buckets = [("ALL", [m for yr in sorted(msgs_by_year.keys()) for m in msgs_by_year[yr]])]
            else:
                buckets = [(yr, msgs_by_year[yr]) for yr in sorted(msgs_by_year.keys(), reverse=True)]

            for bucket_label, mlist in buckets:
                suffix = "" if bucket_label == "ALL" else f"_{bucket_label}"
                md_name = _safe_filename(f"MSG_{session_name}{suffix}") + ".md"
                first_dt = mlist[0][0] if mlist else ""
                last_dt = mlist[-1][0] if mlist else ""

                tags = ["ios-message", "sms-imessage", fl_id.lower()]
                if is_kellsie:
                    tags.append("kellsie-private")

                lines = [
                    "---",
                    f'title: "iPhone Messages — {session_name} ({bucket_label})"',
                    "type: ios_message_thread",
                    f'contact: "{session_name}"',
                    f'period: "{bucket_label}"',
                    f'date_start: "{first_dt}"',
                    f'date_end: "{last_dt}"',
                    f"message_count: {len(mlist)}",
                    f"highrise_floor: {fl_id}",
                    f"highrise_space: {sp_id}",
                    f"privacy: {'kellsie_private' if is_kellsie else 'standard'}",
                    f"tags: {json.dumps(tags)}",
                    f'original_source: "{csv_path}"',
                    "---",
                    f"# iPhone Messages — {session_name}" + ("" if bucket_label == "ALL" else f" ({bucket_label})"),
                    "",
                    f"**Messages:** {len(mlist)} · **Range:** `{first_dt}` → `{last_dt}` · **High-Rise:** `{fl_code} · {sp_name}`",
                    "",
                    "## Conversation Log",
                    "",
                ]
                for dt_s, sender, body in mlist:
                    clean_body = body.replace("\r\n", "\n").replace("\n", " / ")
                    lines.append(f"- **[{dt_s}] {sender}:** {clean_body}")
                lines.append("")

                md_text = "\n".join(lines)
                out_md = OUT_MSG_DIR / md_name
                out_md.write_text(md_text, encoding="utf-8")
                notes_written += 1

                # Mirror ONLY non-Kellsie threads to USB bundle
                if is_kellsie:
                    kellsie_notes += 1
                    usb_maybe = USB_MSG_DIR / md_name
                    if usb_maybe.exists():
                        usb_maybe.unlink()
                else:
                    try:
                        (USB_MSG_DIR / md_name).write_text(md_text, encoding="utf-8")
                    except Exception:
                        pass

                rel_key = f"11_TRANSCRIPTS/IOS_MESSAGES/{md_name}"
                st = out_md.stat()
                existing = db.query(LibbyCatalogItem).filter(LibbyCatalogItem.rel_path == rel_key).first()
                if not existing:
                    db.add(LibbyCatalogItem(
                        source="obsidian_note",
                        rel_path=rel_key,
                        name=md_name,
                        parent_dir="11_TRANSCRIPTS/IOS_MESSAGES",
                        top_bucket="11_TRANSCRIPTS",
                        ext=".md",
                        size_bytes=st.st_size,
                        modified_at=last_dt or datetime.now().isoformat(timespec="seconds"),
                        floor_id=fl_id,
                        floor_code=fl_code,
                        space_id=sp_id,
                        space_type=sp_type,
                        space_name=sp_name,
                        room_id="kellsie_private_wall" if is_kellsie else "records_disputes",
                        person_id=person_id,
                        tags_json=json.dumps(tags),
                        privacy_flags_json=json.dumps(["kellsie_private"] if is_kellsie else []),
                        is_basement=False,
                    ))
                else:
                    existing.size_bytes = st.st_size
                    existing.modified_at = last_dt or datetime.now().isoformat(timespec="seconds")

            # Also catalog real document attachments (PDF/DOCX/PPTX) inside the message folder
            for att_f in folder.iterdir():
                if not att_f.is_file():
                    continue
                if att_f.name.startswith("Messages - "):
                    continue
                ext = att_f.suffix.lower()
                if ext in DOC_ATTACHMENT_EXTS:
                    att_key = f"ios:msg_att::{folder.name}/{att_f.name}"
                    if not db.query(LibbyCatalogItem).filter(LibbyCatalogItem.rel_path == att_key).first():
                        st = att_f.stat()
                        db.add(LibbyCatalogItem(
                            source="drive_file",
                            rel_path=att_key,
                            name=att_f.name,
                            parent_dir=f"E:/Guest/Messages/{folder.name}",
                            top_bucket="IOS_MESSAGE_ATTACHMENTS",
                            ext=ext,
                            size_bytes=st.st_size,
                            modified_at=datetime.fromtimestamp(st.st_mtime).isoformat(timespec="seconds"),
                            floor_id=fl_id,
                            floor_code=fl_code,
                            space_id=sp_id,
                            space_type=sp_type,
                            space_name=sp_name,
                            room_id="kellsie_private_wall" if is_kellsie else "records_disputes",
                            person_id=person_id,
                            tags_json=json.dumps(["ios-attachment", ext.lstrip("."), fl_id.lower()]),
                            privacy_flags_json=json.dumps(["kellsie_private"] if is_kellsie else []),
                            is_basement=False,
                        ))
                        doc_attachments += 1

        db.commit()
        summary = {
            "calls_logged": calls_logged,
            "threads_ingested": threads_ingested,
            "notes_written": notes_written,
            "messages_total": messages_total,
            "otp_threads_skipped": otp_skipped,
            "kellsie_private_notes_sealed": kellsie_notes,
            "doc_attachments_cataloged": doc_attachments,
        }
        logger.info("FINISHED iPhone Messages & Call History ingest: %s", json.dumps(summary))
        print(json.dumps(summary, indent=2))
        return summary
    finally:
        db.close()


if __name__ == "__main__":
    run_ingest()
