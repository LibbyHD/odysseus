# LibbyHD Backend & Frontend Changelog

All notable changes made to the LibbyHD edition of Odysseus (`C:\Users\15192\familyos\libby`), branch `libbyhd/gallery-google`.

## 2026-11-30

### Otter.ai & iOS Audio Recordings Workflow + Local `faster-whisper` Transcription Daemon
- **Complete Audio Evidence Integration (`services/libby_media_ingest.py`, `services/libby_highrise.py`):**
  - Zero-copy indexed all **`273` audio recordings** (`181` iOS Voice Memos/Calls from `E:\00_SYSTEM\openclaw\workspace\audio_pipeline`, `89` Otter.ai consolidated `.mp3`s from `G:\My Drive\AUDIO_EVIDENCE_CONSOLIDATED__PRESERVE_ORIGINALS`, and `3` loose `G:\My Drive` calls) into `libby_master_toc` (`33,358` total items) with on-demand browser playback (`▶ Play` via `/api/libbyhd/media/preview`) and `🎙 Audio & Otter.ai` filtering in the Front Desk Master TOC.
  - Promoted all **`181` existing iOS audio transcripts** into canonical Obsidian notes (`11_TRANSCRIPTS/IOS_AUDIO/*.md`) following `99_META/AUDIO_TRANSCRIPT_ONTOLOGY.md` (with `[[wikilinks]]`, High-Rise floor/space tags, and mirrored to `E:\LibbyHD_USB_BUNDLE\00_OBSIDIAN_VAULT\11_TRANSCRIPTS\IOS_AUDIO\`).
- **Resumable Local `faster-whisper` Transcription Worker (`scripts/transcribe_untranscribed_audio.py`):**
  - Uses pre-installed `E:\00_SYSTEM\tools\whisper-env` (`faster-whisper` CPU `int8`, `BELOW_NORMAL_PRIORITY_CLASS`) to transcribe all `92` untranscribed Otter.ai & Drive audio files into `E:\LibbyHD_Media_Vault\audio_transcripts\` + Obsidian `11_TRANSCRIPTS/OTTER_AUDIO/*.md` with SHA-256 provenance and live progress in `audio_transcribe_progress.json`.
  - Updated `/home` Front Desk UI (`static/libby/workspace.{html,js}`) and bumped SW cache (`static/sw.js`) to `odysseus-v1170-libbyhd-audio-otter`.

### Approved Merged High-Rise (`PH · F7 → B2`), Zero-Copy Google Photos & Tier-1 USB Bundle Exporter
- **Approved 7-Floor + 2-Basement High-Rise (`services/libby_highrise.py`):**
  - Implemented `MERGED_HIGHRISE_BLUEPRINT.md`: `PH · F7` Penthouse/Binders, `F6` Paediatric Wing (strict Callum vs. Finnley separation), `F5` Advocacy/Benefits/Cost-Burden, `F4` Health/Kellsie Private HARD WALL/CMH Diagnostic Imaging, `F3` Records/Rogers/Audio/BlueBubbles (`871` contacts moved out of `01_PEOPLE`), `F2` Household/Food/Home Tech, `F1` Lobby/Front Desk Master TOC/Google Photos OCR Desk/`06_AI_TEAM` (loads all 10 authored SME skills live), `B1` Basement Vault (backups, dev junk, duplicates, `do_not_send`), and `B2` Deep Cold Storage (`E:\`).
- **Zero-Copy Google Photos Takeout + OneDrive + CMH Media Indexer & `E:\` RapidOCR Stager (`services/libby_media_ingest.py`, `routes/libbyhd_routes.py`):**
  - Zero-copy indexed **`32,904` total items** (`6,989` Drive files, `1,636` folders, `1,053` Obsidian notes, **`22,126` photos/screenshots/CMH scans**, **`1,100` videos**) in **9.09s** with **0 MB extracted onto `C:\`**.
  - Added on-demand photo streaming (`GET /api/libbyhd/media/preview`) directly from `G:\My Drive\Takeout` ZIP, `OneDrive\Pictures`, or `E:\CMH DIAGNOSTIC IMAGES`, plus background RapidOCR screenshot staging onto `E:\LibbyHD_Media_Vault\` (`POST /api/libbyhd/highrise/photos/stage-ocr`).
- **Tier-1 Portable Advocacy USB Stick Bundle Exporter (`POST /api/libbyhd/highrise/export-usb`):**
  - Deduplicates upper-floor docs + Obsidian vault (`1,937` files = **`345.68 MB`**), excluding Kellsie Private Suite (`1,515` files) by default, Basement/dev junk (`4,576` files), and `do_not_send`, exporting cleanly to `E:\LibbyHD_USB_BUNDLE\`.
  - Added resumable standalone low-priority RapidOCR daemon (`scripts/stage_ocr_all_screenshots.py`) staging all `12,218` PNG screenshots + WebP thumbnails onto `E:\LibbyHD_Media_Vault\` with live `ocr_progress.json` telemetry surfaced at `/api/libbyhd/highrise/photos/status`.
  - Updated `/home` High-Rise UI (`static/libby/workspace.{html,js}`) and bumped SW cache (`static/sw.js`) to `odysseus-v1169-libbyhd-blueprint-f7-b2`.

### Front Desk Master TOC, Full Recursive Drive Ingestion & Surgical Cluster USB Condenser
- **Persistent SQLite Master Catalog (`LibbyCatalogItem` / `libby_master_toc` in `core/database.py`):**
  - Added full recursive ingestion (`ingest_all_drive_and_vault` in `services/libby_highrise.py`) indexing ALL `6,989` Google Drive files, `1,636` Drive folders, and `1,052` Obsidian notes (`9,677` total items in ~2.4s) into SQLite AND auto-generating `00_HOME/MASTER_TOC.md` in Obsidian.
  - Added `Front Desk — Master Table of Contents` (`f1_master_toc`) on Floor 1 Lobby, isolated all device backups/clones (`RAW_BACKUP_*`, `LAPTOP_BACKUP_*`, `MAC_COMPLETE_BACKUPS`, `iCloud_CLONE_*`, `LIBBYRAW_EXT_BACKUP_*`) cleanly into Basement Vault `B1`, and isolated `KELLSIE-MACBOOK` behind the Floor 3 Kellsie privacy wall.
- **Surgical Pre-Existing Cluster Audit & USB-Stick Condenser (`services/libby_highrise.py`, `routes/libbyhd_routes.py`, `static/libby/workspace.*`):**
  - New endpoints: `GET /api/libbyhd/toc`, `POST /api/libbyhd/highrise/ingest`, `GET /api/libbyhd/highrise/ingest/status`, `GET /api/libbyhd/highrise/clusters`, `POST /api/libbyhd/highrise/promote`.
  - Exact size+SHA-256 deduplication across all Drive clusters (`1,418.3 MB` raw → `1,033.9 MB` unique, eliminating `2,408` exact duplicate files / `384.4 MB` noise) with per-cluster unique-gem inspection and 1-click non-destructive **⬆ Promote to High-Rise** (`#usb-canonical`).
  - Added 3 sub-modes inside `🏢 High-Rise` (`🏢 Building Floors`, `📖 Front Desk Master TOC`, `🔬 Surgical Cluster & USB Condenser`) and bumped SW cache to `odysseus-v1168-libbyhd-master-toc`.

### LibbyHD High-Rise Building Architecture, `SME_Taxonomy_Archivist` & Clean Concentric Mind Map
- **Sorting, Tagging & High-Rise Filing SME (`SME_Taxonomy_Archivist` in `services/libby_router.py`, `services/libby_highrise.py`):**
  - Added `SME_Taxonomy_Archivist` as the 5th Witness on the Witness Bench with explicit `can_testify` / `cannot_testify` guardrails (non-destructive filing, quarantines `(1)` duplicates and `RAW_BACKUP_*` clutter to Basement Vault `B1` instead of deleting raw originals, enforces strict Callum vs. Finnley separation, Kellsie/ODSP wall, and `do_not_send` privacy lock).
  - New endpoints in `routes/libbyhd_routes.py`: `GET /api/libbyhd/highrise`, `POST /api/libbyhd/taxonomy/classify`, `POST /api/libbyhd/taxonomy/tag-note`, and `POST /api/libbyhd/highrise/blueprint`.
- **Interactive 7-Floor High-Rise Building UI (`🏢 High-Rise` in `static/libby/workspace.{html,css,js}`):**
  - Multi-floor ecosystem view (`PH · F6` Executive Boardroom, `F5` Paediatric Care Wing with separated Callum & Finnley suites, `F4` Advocacy/ODSP/SSAH/DTC, `F3` Medical & Kellsie Care Relief, `F2` Rogers/FOI/Finance, `F1` Lobby/Triage/Sorting Desk/Chat Audit Cabinet, `B1` Basement Raw Vault & Quarantine) with typed **Offices**, **Boardrooms**, **Conference Rooms**, and **File Cabinets**, live real-data counts, inline **Auto-Sort & Tag** tester, one-click non-destructive YAML note tagging, Mind Map focus links, and an inline **Paste ChatGPT Blueprint** importer (`00_HOME/HIGHRISE_BLUEPRINT.md`).
- **Structured Concentric Connected Mind Map + Node Inspector (`services/libby_workspace.py`, `static/libby/workspace.*`):**
  - Replaced tangled spring cloud with deterministic non-overlapping concentric rings (Hub → 4 People → Rooms + Obsidian Folder Clusters + Clean Drive Hubs → Progressive Drill-Down Notes), curved Bézier edges, crisp pill-backed labels, automatic default hiding of `RAW_BACKUP_*` and `(1)` duplicates, and a slide-in **Node Inspector Drawer** (`✦ Expand Cluster`, `Open`, clickable connected neighbors).
  - Bumped service worker cache (`static/sw.js`) to `odysseus-v1167-libbyhd-highrise`.

### Fast Boot, Interactive Connected Mind Map, Advocate Presenter & Live Connectors
- **Fixed 4-minute startup freeze (`src/personal_docs.py`, `src/app_initializer.py`):** `PersonalDocsManager` now supports `defer_refresh=True` (enabled at server startup) so Libby binds port `7000` in seconds while refreshing the keyword fallback index quietly in a background daemon thread (ChromaDB `48,642` chunks stay ready immediately).
- **Complete Connected LibbyHD Mind Map (`services/libby_workspace.py`, `routes/workspace_routes.py`, `static/libby/workspace.*`):**
  - New `GET /api/workspace/mindmap` uniting real Obsidian `[[wikilink]]` notes (`1,052` notes / `471` edges), People (`Matthew`, `Kellsie`, `Callum`, `Finnley`), Office Rooms, and Synced Drive folders automatically with zero manual entry.
  - Interactive HTML5 Canvas force layout with mouse-wheel zoom, click-drag pan, draggable nodes, 1-hop hover glow, layer filters (`All`, `People & Rooms`, `Obsidian Notes`, `Drive`, `All Vault Notes`), and click-to-open.
- **Redesigned Navigation Bar & Beside-Me Advocate Presenter (`/home`):**
  - Clean 2-pane layout (`✦ Mind Map`, `📝 Notes`, `📁 Drive`, `🛡 Advocate`, `📥 Triage`, `🔌 Connectors`, `🖼 Photos`, `⚙ Command`) giving full screen space while the shared floating Libby Chat Widget + 🚩 Flag Button overlay cleanly.
  - **🛡 Advocate Presenter Mode:** Calm large-type clinic/caseworker screen with **🔊 Speak for Me**, automatic Privacy Shield (strips `do_not_send`), **🖨 Print / Save PDF**, and **Instant Proof Finder** (`GET /api/libbyhd/proof`).
  - **🔌 Live Connectors Panel (`GET /api/libbyhd/connectors`):** Live status cards across Obsidian, ChromaDB, MyDrive_docs, Gemini/Groq/Ollama AI, Google Photos/Drive OAuth, Gmail/Calendar, SearXNG, and `libby.libbyhd.org` tunnel with 1-click setup links.
- **Floating Chat Widget Enhancements (`static/libby/chat-widget.*`):** Added **🎙 Voice** dictation and **Proof** (`/proof <query>`) clickable primary-artifact cards directly inside the floating chat widget.

### Damaged-File Crash Protection & Auto-Populated Node Graph
- **Skip damaged files during indexing instead of crashing:**
  - `src/personal_docs.py`: wrapped `extract_office_text()` and per-file indexing inside `load_personal_index()` in `try/except`, logging a warning and continuing cleanly when a corrupt `.pdf`, `.docx`, `.doc`, or unreadable file is encountered.
  - `src/markitdown_runtime.py`: hardened `_extract_docx_native()` to catch all ZIP/zlib/XML errors cleanly.
  - `src/rag_vector.py`: updated `index_personal_documents()` to extract `.doc`/`.docx`/Office files via `extract_office_text()` instead of opening binary Office files as UTF-8 text, and added `errors="replace"` on plain-text reads.
- **Auto-populated Node Graph (zero manual entry):**
  - `services/libby_router.py`: `build_constellation_graph()` now automatically merges top connected notes and `[[wikilink]]` edges from `FAMILYOS_KNOWLEDGE_GRAPH` (`1,052` notes / `471` edges live).
  - `services/libby_workspace.py`: full interactive Obsidian `[[wikilink]]` graph at `/api/workspace/vault/graph` and `/home` (`✦ Graph` tab).

### Floating Chat Widget, On-Screen Agent Control & Flag System (`5d9c11aa`)
- **Part 1 — Floating Libby Chat Widget (`static/libby/chat-widget.css`, `static/libby/chat-widget.js`, `src/app_helpers.py`):**
  - Auto-injected with CSP nonce on every Libby page (except `/login`), hidden on full `/` chat page unless a tool overlay (Library, Gallery, Notes, etc.) is open.
  - 56 px draggable icon snapping to nearest left/right edge; 380 × 560 draggable/resizable desktop window (`min 320 × 400`); 85% full-width bottom sheet on phones (`< 640px`).
  - Reuses existing Odysseus `/api/chat_stream`, `/api/history/{sid}`, `/api/sessions`, `/api/session`, `/api/upload`, `/api/chat/stop/{sid}`, and `currentSessionId` across pages.
  - Keyboard shortcuts `Ctrl+/` (open & focus), `Esc` (collapse), unread reply badge, safe `try/catch` `localStorage` persistence.
- **Part 2 — Watchable On-Screen Agent Control & Approved Folders (`services/libby_agent_control.py`, `routes/libbyhd_routes.py`, `static/js/presets.js`):**
  - `window.LibbyPageAgent` (`navigate`, `scroll`, `click`, `fill`, `select`, `read_page`) with animated Libby pointer, 600 ms highlight ring, caption pill, `Fast` toggle, `Stop` button, inline Confirm/Cancel cards for risky steps, and secret/password field handoff (*"Your turn: enter it here"*).
  - Every action logged to `libby_audit_logs` via `POST /api/libbyhd/agent-actions/log`.
  - Approved Folders allow-list (`data/personal_docs` default) with strict `os.path.realpath` enforcement refusing `..`, symlinks, and external paths for `/api/libbyhd/files/{list,read,write,move}` + UI in `/libbyhd#witnesses`.
- **Part 3 — Flag Button & Feedback Queue (`core/database.py`, `routes/libbyhd_routes.py`, `static/libby/command.*`):**
  - New `libby_feedback` table, `POST/GET /api/libbyhd/feedback`, `PATCH /api/libbyhd/feedback/{id}`, `GET /api/libbyhd/feedback/screenshot/{id}`, and `GET /api/libbyhd/feedback/export.md`.
  - Stacked 🚩 Flag button (`Ctrl+Shift+F`) with element picker + Whole page option + `html2canvas@1.4.1` screenshots saved under `data/feedback/`.
  - `/libbyhd#feedback` tab with thumbnails, status/resolved_by editing, and `?libby_flag=<id>` highlight marker on return.

### Unified Obsidian + Google Drive + Chat Workspace (`5d9c11aa`)
- Added `services/libby_workspace.py`, `routes/workspace_routes.py`, and `static/libby/workspace.{html,css,js}` merging editable Obsidian `FAMILYOS_KNOWLEDGE_GRAPH` notes (`[[wikilinks]]` + backlinks + live graph), read-only `MyDrive_docs` + Live Drive browser/preview (PDF, DOCX, images, audio), and persistent chat + hands-free voice controller.

## 2026-11-29
- Rebuilt LibbyHD North Star Front Door (`/commons`), Intent Router, Triage Queue, Self-Learning Correction Rules, Office Rooms Call-Forward Dossiers, Witness Bench, and Nonverbal Handoff Mode (`e7a4255b`).
- Built LibbyHD Command Center (`/libbyhd`), SOUL.md Event + paired Cost/Burden ledgers, strict Callum vs. Finnley separation & care ratio math, and Rule 6 5-point gated Packet Builder (`16ac37ce`).
- Added Google Photos Picker, Google Drive Bridge, Takeout importer, Immich connector, RapidOCR/hybrid search, and public/password-protected Gallery share links (`d9ccb977`).
