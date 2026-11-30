# Libby: the LibbyHD edition of Odysseus

This fork adds a thin, modular **LibbyHD** layer on top of upstream Odysseus so
upstream fixes keep merging cleanly. Odysseus is AGPL-3.0; keep `LICENSE` and
upstream credits intact.

## What the LibbyHD layer adds

| Area | Files |
| --- | --- |
| LifeOS Home Board at `/home` (Person View switcher, One-Tap + Voice Capture, Now + Urgent Graph Queue, Today, Callum vs. Finnley separate stats + auto care ratio, Inbox + Waiting On, Interactive To-Dos, Photos & Cloud status, TV-remote/arrow-key nav) | `static/libby/home.*`, `app.py` |
| LibbyHD Command Center at `/libbyhd` (Live FamilyOS Knowledge Graph Queues & Cases, Callum vs. Finnley Separate Care & Feed Timers/Ratios, Event & Cost/Burden Ledger with multi-level review + audit trail, Rule 6 5-point gated Clinician/Caseworker Packet Builder) | `static/libby/command.*`, `services/libbyhd_service.py`, `routes/libbyhd_routes.py`, `core/database.py` |
| Gallery Cloud, Search & Share (Google Photos Picker API, Google Drive Bridge, Google Takeout `.zip`/folder importer with JSON sidecars, Immich CLIP connector, local RapidOCR + hybrid semantic search, public & password-protected `/share/gallery/{token}` links) | `services/google_media.py`, `routes/gallery_media_routes.py`, `static/js/galleryIntegrations.js`, `static/js/gallery.js` |
| Libby branding, ink+gold theme & SOUL.md-aligned Libby persona | `static/index.html`, `static/login.html`, `static/manifest.json`, `static/js/presets.js`, `static/js/theme.js` |

## Governance Rules Enforced in Code

- **Strict Twin Separation:** Callum (`USER-003`, Baby A · left) and Finnley (`USER-004`, Baby B · right) are stored and calculated separately; API validation rejects merged `"twins"` / `"both"` records.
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
