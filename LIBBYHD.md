# Libby: the LibbyHD edition of Odysseus

This fork adds a thin, modular **LibbyHD** layer on top of upstream Odysseus so
upstream fixes keep merging cleanly. Odysseus is AGPL-3.0; keep `LICENSE` and
upstream credits intact.

## North Star Architecture

*"The dashboard is a visual surface. It is not the brain."*
*"Capture first. Classify later. Never delete raw."*

1. **Messy Input First (`/home` — Libby Commons Front Door):** Drop natural text, voice transcripts, screenshots, photos, or PDFs with zero dropdowns or slash commands.
2. **Intent Router (`services/libby_router.py`):** Hashes attachments (SHA-256), runs RapidOCR + Gallery ingest on images, applies learned correction rules first, infers Office Room / Person / Case / Event Type / Duration / Direct Cost, explicitly surfaces uncertainty (including twin-mention separation checks), and creates a `pending` Triage Item without silently mutating the Event Ledger.
3. **1-Tap Confirm or Correct & Teach:** Confirm promotes the item into the canonical Event Ledger + paired Cost/Burden Ledger; correcting with a trigger phrase persists a `LibbyCorrectionRule` so Libby automatically routes future similar inputs accurately.
4. **Office Rooms (Call-Forward) & Witness Bench:** 9 dedicated Office Rooms each open a 10-point Call-Forward Dossier; 4 SME Witnesses (`SME_Libby`, `SME_Care_Chronology`, `SME_Benefits_Advocacy`, `SME_Records_Dispute`) carry explicit `can_testify` / `cannot_testify` scope.
5. **Full-Screen Sky Node Brain & Nonverbal Handoff Mode:** Interactive constellation of Systems, People, Office Rooms, and Witnesses; calm high-contrast Nonverbal Handoff cards for clinic, hospital, and caseworker visits.

## What the LibbyHD layer adds

| Area | Files |
| --- | --- |
| Libby Commons Front Door at `/home` (Messy-Input Drop Zone + Voice + File/Screenshot Intake, Live Triage Queue with Confirm / Correct & Teach / Keep Raw Only, 9 iPad-first Office Room Cards with Call-Forward Drawer, Full-Screen Sky Node Brain canvas, Nonverbal Handoff Mode overlay, Live Context Strip) | `static/libby/home.*`, `app.py` |
| Intent Router, Office Rooms, Witness Bench, Sky Constellation & Nonverbal Handoff Engine | `services/libby_router.py`, `routes/libbyhd_routes.py`, `core/database.py` |
| LibbyHD Command Center at `/libbyhd` (Live FamilyOS Knowledge Graph Queues & Cases, Callum vs. Finnley Separate Care & Feed Timers/Ratios, Event & Cost/Burden Ledger with multi-level review + audit trail, Rule 6 5-point gated Packet Builder, Witness Bench & Self-Learning Rules) | `static/libby/command.*`, `services/libbyhd_service.py`, `routes/libbyhd_routes.py`, `core/database.py` |
| Gallery Cloud, Search & Share (Google Photos Picker API, Google Drive Bridge, Google Takeout `.zip`/folder importer with JSON sidecars, Immich CLIP connector, local RapidOCR + hybrid semantic search, public & password-protected `/share/gallery/{token}` links) | `services/google_media.py`, `routes/gallery_media_routes.py`, `static/js/galleryIntegrations.js`, `static/js/gallery.js` |
| Libby branding, ink+gold theme & SOUL.md-aligned Libby persona | `static/index.html`, `static/login.html`, `static/manifest.json`, `static/js/presets.js`, `static/js/theme.js` |

## Governance Rules Enforced in Code

- **Capture First, Never Delete Raw:** Raw messy inputs stay in `libby_triage_items` with SHA-256 attachment hashes; dismissing keeps the raw record without polluting the Event Ledger.
- **Strict Twin Separation:** Callum (`USER-003`, Baby A · left) and Finnley (`USER-004`, Baby B · right) are stored and calculated separately; API validation rejects merged `"twins"` / `"both"` records, and messy text mentioning both twins triggers an explicit uncertainty warning before confirmation.
- **Rule 3 (Cost/Burden by Default):** Every captured `EVT-*` record automatically creates a paired `COST-*` record where unknown costs remain `NULL` / `required_to_confirm` (never `$0`).
- **Rule 4 & 5 (Source Discipline & Verbatim Quotes):** Every record carries an explicit source status (`source_supported`, `intake_reported`, `required_to_confirm`, `do_not_send`, etc.) and preserves severity language verbatim.
- **Rule 6 & 7 (Approval Gate & Privacy):** External packet export requires all 5 approval gate checks (`sme_reviewed`, `sources_verified`, `approver_signed`, `redaction_checked`, `consent_granted`), automatically strips `do_not_send` records, and logs an immutable `LibbyAuditLog` entry.

## Running & Testing

- **Live Libby (managed on Kellsie-Laptop):** `http://localhost:7000/home` and `http://localhost:7000/libbyhd`
- **Dev / test server port:** Always use **port `7001`** (`APP_PORT=7001`) so port `7000` stays reserved for live Libby.
- **Tests:**
  ```sh
  venv/Scripts/python.exe -m pytest tests/test_gallery_google_media.py tests/test_libbyhd_command.py -v
  ```
