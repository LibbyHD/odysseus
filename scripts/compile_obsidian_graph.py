"""
compile_obsidian_graph.py
Living Obsidian Vault Compiler for FAMILYOS_KNOWLEDGE_GRAPH.
1. Injects verified [[wikilinks]] to REAL canonical vault notes (01_PEOPLE, 02_CASES,
   03_ORGANIZATIONS, 04_DOMAINS, 05_PROJECTS, 07_TIMELINE) into every note in 11_TRANSCRIPTS/
   using idempotent <!-- AUTO-LINKS:START --> markers.
2. Auto-populates categorized <!-- AUTO-EVIDENCE:START --> evidence rollups at the bottom
   of every core Case, Person, Organization, and Domain note (strictly honoring SOUL.md:
   Callum vs Finnley separation, and zero Kellsie-private links inside ODSP/Rogers notes).
3. Auto-generates monthly 07_TIMELINE/YYYY-MM.md rollups so timeline navigation comes alive.
4. Mirrors non-Kellsie updates to E:\\LibbyHD_USB_BUNDLE\\00_OBSIDIAN_VAULT.
"""

import json
import logging
import re
import sys
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional, Set, Tuple

LIBBY_DIR = Path(__file__).resolve().parent.parent
if str(LIBBY_DIR) not in sys.path:
    sys.path.insert(0, str(LIBBY_DIR))

logging.basicConfig(level=logging.INFO, format="%(asctime)s [GRAPH-COMPILER] %(levelname)s %(message)s")
logger = logging.getLogger("libby.graph_compiler")

VAULT = Path(r"C:\Users\15192\familyos\libby\data\personal_docs\MyDrive_docs\FAMILYOS_KNOWLEDGE_GRAPH")
USB_VAULT = Path(r"E:\LibbyHD_USB_BUNDLE\00_OBSIDIAN_VAULT")

AUTO_LINKS_RE = re.compile(r"\n*<!-- AUTO-LINKS:START -->.*?<!-- AUTO-LINKS:END -->\n*", re.S)
AUTO_EVIDENCE_RE = re.compile(r"\n*<!-- AUTO-EVIDENCE:START -->.*?<!-- AUTO-EVIDENCE:END -->\n*", re.S)
DATE_YM_RE = re.compile(r"\b(202[0-6]-(?:0[1-9]|1[0-2]))\b")

# Strict SOUL.md entity rules -> REAL canonical note stems in VAULT
FINNLEY_RE = re.compile(r"(?:^|[^a-z0-9])(?:finnley|finley|baby[\s_-]*b)(?:[^a-z0-9]|$)", re.I)
CALLUM_RE = re.compile(r"(?:^|[^a-z0-9])(?:callum|baby[\s_-]*a)(?:[^a-z0-9]|$)", re.I)
KELLSIE_RE = re.compile(r"(?:^|[^a-z0-9])kellsie(?:[^a-z0-9]|$)", re.I)

STRICT_NO_KELLSIE_TARGETS = {
    "ODSP and Disability Supports",
    "ODSP",
    "MCCSS",
    "Rogers Dispute",
}


def _detect_entities(name: str, text: str, rel_posix: str) -> Tuple[List[str], Optional[str], bool]:
    """Return (canonical_note_stems, YYYY-MM or None, is_kellsie_private)."""
    head = f"{name}\n{text[:4500]}"
    low = head.lower()
    targets: List[str] = []

    def add(stem: str):
        if stem not in targets:
            targets.append(stem)

    is_kellsie = bool(KELLSIE_RE.search(name)) or "kellsie_private" in low or "kellsie private" in low or "f4_kellsie_office" in low

    # People (strict separation!)
    if FINNLEY_RE.search(head) or any(k in low for k in ("svt", "propranolol", "supraventricular")):
        add("Finnley Hnatejko-Herbert")
        add("Finnley SVT")
        if any(k in low for k in ("respite", "dtc", "monitoring", "care intensity", "feed", "chok", "regurg")):
            add("Finnley Care Intensity Accessible Monitoring DTC and Respite")
        add("Health and Clinical")
    if CALLUM_RE.search(head):
        add("Callum Hnatejko-Herbert")
        add("Health and Clinical")
    if is_kellsie or KELLSIE_RE.search(head):
        add("Kellsie Hnatejko")

    # Cases & Organizations
    if any(k in low for k in ("odsp", "mccss", "social assistance", "caseworker", "disability support", "traverse", "obia")):
        add("ODSP and Disability Supports")
        add("ODSP")
        if "mccss" in low:
            add("MCCSS")
        add("Benefits and Financial Recovery")
    if any(k in low for k in ("dtc", "ssah", "disability tax", "receipt", "cost", "reimburse", "expense", "financial")):
        add("Benefits and Financial Recovery")
        add("Financial Opportunities")
    if any(k in low for k in ("rogers", "ccts", "shaw", "telecom")):
        add("Rogers Dispute")
        add("Records and Evidence")
    if any(k in low for k in ("formula", "nutramigen", "alimentum", "similac", "enfamil", "pharmacy", "prescription")):
        add("Twin Formula Supply Chain")
        if "hespeler" in low:
            add("Hespeler Pharmacy")
        if "shoppers" in low:
            add("Shoppers Drug Mart")
    if any(k in low for k in ("mcmaster", "hhsc", "mch")):
        add("McMaster Children's Hospital")
        add("Health and Clinical")
    if "netto" in low:
        add("Dr Netto")
        add("Health and Clinical")
    if any(k in low for k in ("foi", "mfippa", "mto", "advocacy", "ombudsman", "legal", "lawyer", "complaint")):
        add("Records and Advocacy")
        add("Records and Evidence")
    if any(k in low for k in ("hospital", "cmh", "preston medical", "mychart", "clinic", "ultrasound", "mri", "doctor", "pediatric", "paediatric", "vaccine")):
        add("Health and Clinical")
    if any(k in low for k in ("recipe", "grocery", "dinner", "meal", "food")):
        add("Family Food")
        add("Family Food Command Center")
    if any(k in low for k in ("nursery", "camera", "reolink", "3d print", "home assistant")):
        add("Home and Technology")
        if "nursery" in low:
            add("Nursery Technology")
    if any(k in low for k in ("libby", "obsidian", "highrise", "familyos")):
        add("LibbyHD")

    # Ensure zero orphan transcripts
    if not targets:
        if "IOS_MESSAGES" in rel_posix:
            add("Family Operations")
        else:
            add("Records and Evidence")
        add("Matthew Herbert")

    # Extract YYYY-MM date for timeline linking
    m_ym = DATE_YM_RE.search(name) or DATE_YM_RE.search(text[:800])
    ym = m_ym.group(1) if m_ym else None

    return targets, ym, is_kellsie


def _category_for(rel_posix: str) -> str:
    if "/OTTER_AUDIO/" in rel_posix:
        return "Otter.ai Meetings"
    if "/IOS_CALL_NOTES/" in rel_posix:
        return "iOS Call Recordings & Notes"
    if "/IOS_AUDIO/" in rel_posix:
        return "iOS Voice Memo Transcripts"
    if "/OCR_PROMOTED_PROOFS/" in rel_posix:
        return "OCR Promoted Proof Digests"
    if "/IOS_MESSAGES/" in rel_posix:
        return "iPhone Message Threads"
    if "IOS_CALL_HISTORY_LOG" in rel_posix:
        return "Call History & Logs"
    return "Transcripts & Logs"


def run_compile() -> Dict[str, int]:
    tx_root = VAULT / "11_TRANSCRIPTS"
    timeline_root = VAULT / "07_TIMELINE"
    timeline_root.mkdir(parents=True, exist_ok=True)

    # Index all real canonical entity notes in 01_PEOPLE..05_PROJECTS
    canonical_paths: Dict[str, Path] = {}
    for folder in ("01_PEOPLE", "02_CASES", "03_ORGANIZATIONS", "04_DOMAINS", "05_PROJECTS"):
        fdir = VAULT / folder
        if fdir.exists():
            for md in fdir.glob("*.md"):
                canonical_paths[md.stem] = md

    logger.info("Loaded %d canonical entity/case/org/domain notes.", len(canonical_paths))

    # Map canonical_stem -> category -> list[(note_stem, rel_posix, ym)]
    backlinks: Dict[str, Dict[str, List[Tuple[str, str, str]]]] = defaultdict(lambda: defaultdict(list))
    # Map YYYY-MM -> category -> list[(note_stem, rel_posix, is_kellsie)]
    timeline_entries: Dict[str, Dict[str, List[Tuple[str, str, bool]]]] = defaultdict(lambda: defaultdict(list))

    notes_linked = 0
    all_tx_mds = sorted(tx_root.rglob("*.md"))
    logger.info("Compiling wikilinks across %d notes in 11_TRANSCRIPTS/…", len(all_tx_mds))

    for md in all_tx_mds:
        rel_posix = md.relative_to(VAULT).as_posix()
        try:
            raw = md.read_text(encoding="utf-8", errors="ignore")
        except Exception:
            continue

        targets, ym, is_kellsie = _detect_entities(md.stem, raw, rel_posix)
        valid_targets = [t for t in targets if t in canonical_paths]
        if not valid_targets:
            valid_targets = ["Records and Evidence"] if "Records and Evidence" in canonical_paths else []

        # Build compact auto-links footer block
        link_tokens = [f"[[{t}]]" for t in valid_targets]
        if ym:
            link_tokens.append(f"[[07_TIMELINE/{ym}|{ym}]]")

        block = (
            "\n\n<!-- AUTO-LINKS:START -->\n"
            f"> **Linked Vault Nodes:** {' · '.join(link_tokens)}\n"
            "<!-- AUTO-LINKS:END -->\n"
        )
        cleaned = AUTO_LINKS_RE.sub("", raw).rstrip()
        updated = cleaned + block
        if updated != raw:
            md.write_text(updated, encoding="utf-8")
            notes_linked += 1
            # Mirror non-Kellsie transcripts to USB if USB copy exists
            if not is_kellsie:
                usb_md = USB_VAULT / rel_posix
                if usb_md.exists():
                    try:
                        usb_md.write_text(updated, encoding="utf-8")
                    except Exception:
                        pass

        cat = _category_for(rel_posix)
        for t in valid_targets:
            # Strict SOUL.md guardrail: NEVER surface Kellsie Private notes inside ODSP/Rogers notes
            if is_kellsie and t in STRICT_NO_KELLSIE_TARGETS:
                continue
            backlinks[t][cat].append((md.stem, rel_posix, ym or ""))

        if ym and (cat != "iPhone Message Threads" or any(t in ("Finnley SVT", "ODSP and Disability Supports", "Rogers Dispute", "Records and Advocacy", "Twin Formula Supply Chain") for t in valid_targets)):
            timeline_entries[ym][cat].append((md.stem, rel_posix, is_kellsie))

    # 2. Populate <!-- AUTO-EVIDENCE:START --> inside every canonical entity/case/org/domain note
    canonical_updated = 0
    for stem, cpath in sorted(canonical_paths.items()):
        cats = backlinks.get(stem)
        if not cats:
            continue
        try:
            raw = cpath.read_text(encoding="utf-8", errors="ignore")
        except Exception:
            continue

        total_linked = sum(len(v) for v in cats.values())
        sec_lines = [
            "",
            "",
            "<!-- AUTO-EVIDENCE:START -->",
            f"## Auto-Linked Evidence & Transcripts ({total_linked:,} notes)",
            f"_Compiled automatically on {datetime.now().strftime('%Y-%m-%d %H:%M')} from Otter.ai, iOS Call Recordings, Voice Memos, OCR Proofs, and iPhone Messages._",
            "",
        ]
        order = [
            "OCR Promoted Proof Digests",
            "Otter.ai Meetings",
            "iOS Call Recordings & Notes",
            "iOS Voice Memo Transcripts",
            "iPhone Message Threads",
            "Call History & Logs",
            "Transcripts & Logs",
        ]
        for cname in order:
            items = cats.get(cname)
            if not items:
                continue
            # Sort newest first, cap display at 45 per category so notes stay crisp
            items_sorted = sorted(items, key=lambda x: (x[2], x[0]), reverse=True)
            sec_lines.append(f"### {cname} ({len(items_sorted)})")
            for n_stem, n_rel, n_ym in items_sorted[:45]:
                prefix = f"`{n_ym}` · " if n_ym else ""
                sec_lines.append(f"- {prefix}[[{n_rel[:-3]}|{n_stem}]]")
            if len(items_sorted) > 45:
                sec_lines.append(f"- _…and {len(items_sorted) - 45} more in `11_TRANSCRIPTS/`_")
            sec_lines.append("")
        sec_lines.append("<!-- AUTO-EVIDENCE:END -->")
        sec_lines.append("")

        cleaned = AUTO_EVIDENCE_RE.sub("", raw).rstrip()
        updated = cleaned + "\n".join(sec_lines)
        if updated != raw:
            cpath.write_text(updated, encoding="utf-8")
            canonical_updated += 1
            # Mirror non-Kellsie canonical notes to USB
            if stem != "Kellsie Hnatejko":
                usb_c = USB_VAULT / cpath.relative_to(VAULT)
                usb_c.parent.mkdir(parents=True, exist_ok=True)
                try:
                    usb_c.write_text(updated, encoding="utf-8")
                except Exception:
                    pass

    # 3. Generate/update monthly 07_TIMELINE/YYYY-MM.md pages
    timelines_written = 0
    for ym, cats in sorted(timeline_entries.items(), reverse=True):
        tpath = timeline_root / f"{ym}.md"
        existing_raw = tpath.read_text(encoding="utf-8", errors="ignore") if tpath.exists() else ""

        non_kellsie_lines = [
            "<!-- AUTO-EVIDENCE:START -->",
            f"## Chronological Activity Log — {ym}",
            f"> Linked Hub: [[00_HOME/DASHBOARD|Dashboard]] · [[00_HOME/MASTER_TOC|Master TOC]]",
            "",
        ]
        full_lines = list(non_kellsie_lines)

        for cname in sorted(cats.keys()):
            items = sorted(cats[cname], key=lambda x: x[0])
            full_lines.append(f"### {cname} ({len(items)})")
            nk_items = [x for x in items if not x[2]]
            if nk_items:
                non_kellsie_lines.append(f"### {cname} ({len(nk_items)})")
            for n_stem, n_rel, is_k in items[:60]:
                full_lines.append(f"- [[{n_rel[:-3]}|{n_stem}]]")
                if not is_k:
                    non_kellsie_lines.append(f"- [[{n_rel[:-3]}|{n_stem}]]")
            if len(items) > 60:
                full_lines.append(f"- _…and {len(items) - 60} more_")
            full_lines.append("")
            if nk_items:
                non_kellsie_lines.append("")

        full_lines.append("<!-- AUTO-EVIDENCE:END -->")
        non_kellsie_lines.append("<!-- AUTO-EVIDENCE:END -->")

        if existing_raw:
            base = AUTO_EVIDENCE_RE.sub("", existing_raw).rstrip()
        else:
            base = "\n".join([
                "---",
                f'title: "Timeline — {ym}"',
                "type: timeline_month",
                f'month: "{ym}"',
                "tags: [timeline, monthly-rollup]",
                "---",
                f"# Timeline — {ym}",
            ])

        full_md = base + "\n\n" + "\n".join(full_lines) + "\n"
        tpath.write_text(full_md, encoding="utf-8")
        timelines_written += 1

        usb_t = USB_VAULT / "07_TIMELINE" / f"{ym}.md"
        usb_t.parent.mkdir(parents=True, exist_ok=True)
        usb_t.write_text(base + "\n\n" + "\n".join(non_kellsie_lines) + "\n", encoding="utf-8")

    # Invalidate vault cache
    try:
        from services.libby_workspace import _invalidate_vault_cache
        _invalidate_vault_cache()
    except Exception:
        pass

    result = {
        "transcript_notes_linked": notes_linked,
        "canonical_notes_populated": canonical_updated,
        "monthly_timelines_written": timelines_written,
    }
    logger.info("Graph compile complete: %s", json.dumps(result))
    print(json.dumps(result, indent=2))
    return result


if __name__ == "__main__":
    run_compile()
