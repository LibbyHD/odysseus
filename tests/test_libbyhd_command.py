"""Tests for LibbyHD Command Center: SOUL.md Event/Cost Ledgers, strict twin separation,
care ratio math, Knowledge Graph reader, unified search, and Rule 6 approval gates."""

from __future__ import annotations

import hashlib
import io

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from core.database import Base
from routes.libbyhd_routes import setup_libbyhd_routes


@pytest.fixture()
def libby_client(tmp_path, monkeypatch):
    db_file = tmp_path / "test_libbyhd.db"
    engine = create_engine(f"sqlite:///{db_file.as_posix()}", connect_args={"check_same_thread": False})
    TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    Base.metadata.create_all(bind=engine)

    # Create a miniature realistic FamilyOS Knowledge Graph in tmp_path
    kg = tmp_path / "FAMILYOS_KNOWLEDGE_GRAPH"
    (kg / "00_HOME").mkdir(parents=True)
    (kg / "02_CASES").mkdir(parents=True)
    (kg / "00_HOME" / "NOW.md").write_text(
        "---\ntype: view\n---\n# NOW\n\n"
        "| Priority | Task | Case | Owner | Waiting on |\n"
        "|---|---|---|---|---|\n"
        "| URGENT | [[TASK-FINNLEY-001]] | [[Finnley Care]] | Matthew/Kellsie | Cardiology schedule |\n",
        encoding="utf-8",
    )
    (kg / "00_HOME" / "WAITING ON.md").write_text(
        "# WAITING ON\n- **Hespeler Pharmacy** — Formula refill confirmation.\n",
        encoding="utf-8",
    )
    (kg / "02_CASES" / "Finnley SVT.md").write_text(
        "# Finnley SVT\n- Cardiology monitoring plan clarification pending.\n",
        encoding="utf-8",
    )

    monkeypatch.setenv("AUTH_ENABLED", "false")
    monkeypatch.setenv("LIBBYHD_GRAPH_DIR", str(kg))
    monkeypatch.setattr("routes.libbyhd_routes.SessionLocal", TestingSessionLocal)
    img_dir = tmp_path / "generated_images"
    img_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr("services.google_media.get_gallery_dir", lambda: img_dir)
    monkeypatch.setattr("services.google_media.compute_text_embedding", lambda _t: None)

    app = FastAPI()
    app.include_router(setup_libbyhd_routes())
    return TestClient(app)


def test_strict_twin_separation_and_auto_cost_record(libby_client):
    # Merged "twins" record MUST be rejected
    bad = libby_client.post("/api/libbyhd/events", json={
        "person_id": "TWINS",
        "event_type": "feed",
        "summary": "Merged feed attempt",
    })
    assert bad.status_code == 400
    assert "never be merged" in bad.json()["detail"].lower()

    # Household feed MUST be rejected
    bad_hh = libby_client.post("/api/libbyhd/events", json={
        "person_id": "HOUSEHOLD",
        "event_type": "feed",
        "summary": "Unassigned feed",
    })
    assert bad_hh.status_code == 400

    # Valid Finnley event preserves verbatim quote + creates paired COST record with required_to_confirm
    res = libby_client.post("/api/libbyhd/events", json={
        "person_id": "USER-004",
        "case_id": "FINNLEY_CARE",
        "event_type": "feed",
        "summary": "Slow paced feed with mild regurgitation",
        "verbatim_quote": "I'm drowning trying to keep up with these feeds",
        "duration_minutes": 45,
        "care_flags": {"choking": True, "svt_check": True},
    })
    assert res.status_code == 200
    ev = res.json()["event"]
    assert ev["event_id"].startswith("EVT-FINNLEY_CARE-")
    assert ev["verbatim_quote"] == "I'm drowning trying to keep up with these feeds"
    assert ev["cost"]["cost_id"].startswith("COST-FINNLEY_CARE-")
    assert ev["cost"]["money_amount"] is None  # unknown is NULL, never 0
    assert ev["cost"]["pain_impact"] == "required_to_confirm"


def test_callum_vs_finnley_care_ratio_calculation(libby_client):
    # Log Callum (USER-003): 20 min feed
    r1 = libby_client.post("/api/libbyhd/events", json={
        "person_id": "USER-003", "case_id": "CALLUM", "event_type": "feed",
        "summary": "Callum bottle feed", "duration_minutes": 20,
    })
    assert r1.status_code == 200

    # Log Finnley (USER-004): 50 min feed + choking flag
    r2 = libby_client.post("/api/libbyhd/events", json={
        "person_id": "USER-004", "case_id": "FINNLEY_CARE", "event_type": "feed",
        "summary": "Finnley paced feed", "duration_minutes": 50,
        "care_flags": {"choking": True},
    })
    assert r2.status_code == 200

    # Log caregiver coverage: 120 min
    r3 = libby_client.post("/api/libbyhd/events", json={
        "person_id": "USER-002", "case_id": "KELLSIE", "event_type": "coverage",
        "contact": "Grandparent", "duration_minutes": 120, "summary": "Protected rest block",
    })
    assert r3.status_code == 200

    ratios = libby_client.get("/api/libbyhd/care/ratios?days=7").json()
    assert ratios["callum"]["feed_minutes"] == 20
    assert ratios["finnley"]["feed_minutes"] == 50
    assert ratios["finnley"]["choking_or_regurg_count"] == 1
    assert ratios["ratios"]["finnley_to_callum_avg_feed"] == 2.5
    assert ratios["ratios"]["finnley_to_callum_total_care"] == 2.5
    assert ratios["coverage"]["hours"] == 2.0


def test_review_workflow_rule6_gate_and_do_not_send_exclusion(libby_client):
    # Create one shareable event and one private do_not_send event
    ev1 = libby_client.post("/api/libbyhd/events", json={
        "person_id": "USER-001", "case_id": "ODSP", "event_type": "call",
        "summary": "Traverse intake coordination call",
        "verbatim_quote": "We need written accommodation confirmation",
        "source_status": "source_supported", "source_id": "SRC-CALL-001",
        "cost": {"money_amount": 12.50, "time_minutes": 30},
    }).json()["event"]

    libby_client.post("/api/libbyhd/events", json={
        "person_id": "USER-001", "case_id": "ODSP", "event_type": "observation",
        "summary": "Private strategy note — never send externally",
        "source_status": "do_not_send",
    })

    # Review & approve ev1
    rev = libby_client.post(f"/api/libbyhd/events/{ev1['event_id']}/review", json={
        "review_status": "approved", "actor": "Matthew",
    })
    assert rev.status_code == 200
    assert rev.json()["event"]["review_status"] == "approved"

    # Draft preview works without 5-point gate and strips do_not_send
    draft = libby_client.post("/api/libbyhd/packets/export", json={
        "mode": "draft_preview", "case_id": "ODSP", "title": "Traverse Brief",
    })
    assert draft.status_code == 200
    d_body = draft.json()
    assert d_body["included_count"] == 1
    assert d_body["excluded_do_not_send"] == 1
    assert "Private strategy note" not in d_body["markdown"]
    assert "We need written accommodation confirmation" in d_body["markdown"]

    # Final export blocked if any Rule 6 gate is unchecked
    blocked = libby_client.post("/api/libbyhd/packets/export", json={
        "mode": "final_export", "case_id": "ODSP", "title": "Traverse Brief",
        "gates": {"sme_reviewed": True, "sources_verified": True},
    })
    assert blocked.status_code == 400
    assert "approval gate" in blocked.json()["detail"].lower()

    # Final export succeeds with all 5 gates and writes audit log
    final = libby_client.post("/api/libbyhd/packets/export", json={
        "mode": "final_export", "case_id": "ODSP", "title": "Traverse Brief",
        "recipient": "Traverse Independence",
        "gates": {
            "sme_reviewed": True, "sources_verified": True,
            "approver_signed": True, "redaction_checked": True, "consent_granted": True,
        },
    })
    assert final.status_code == 200
    assert "APPROVED EXTERNAL PACKET" in final.json()["markdown"]

    audit = libby_client.get("/api/libbyhd/audit").json()["entries"]
    assert any(a["action"] == "exported_packet" for a in audit)


def test_knowledge_graph_search_and_home_summary(libby_client):
    g = libby_client.get("/api/libbyhd/graph").json()
    assert g["available"] is True
    assert len(g["queues"]["now"]["table"]) == 1
    assert g["cases"][0]["title"] == "Finnley SVT"

    sr = libby_client.get("/api/libbyhd/search", params={"q": "Cardiology"}).json()
    assert sr["ok"] is True
    assert len(sr["graph"]) >= 1

    hs = libby_client.get("/api/libbyhd/home-summary").json()
    assert hs["ok"] is True
    assert hs["graph"]["available"] is True
    assert len(hs["graph"]["urgent_now"]) == 1


def test_messy_intake_routing_uncertainty_and_no_silent_mutation(libby_client):
    # Messy Finnley text with duration, choking language, and dollar amount
    r = libby_client.post("/api/libbyhd/intake", json={
        "text": "Finnley choked halfway through a 45 min paced feed and we paid $18.50 for hospital parking",
        "channel": "front_door",
    })
    assert r.status_code == 200
    item = r.json()["item"]
    assert item["status"] == "pending"
    assert item["inferred_room"] == "finnley_care"
    assert item["inferred_person_id"] == "USER-004"
    assert item["proposed"]["duration_minutes"] == 45
    assert item["proposed"]["money_amount"] == 18.5
    assert item["proposed"]["care_flags"]["choking"] is True

    # CRITICAL North Star rule: messy intake must NOT mutate Event Ledger silently
    events_before = libby_client.get("/api/libbyhd/events").json()["events"]
    assert len(events_before) == 0

    # Mentioning BOTH twins triggers explicit twin-separation uncertainty warning
    twin_r = libby_client.post("/api/libbyhd/intake", json={
        "text": "The twins both had rough feeds this morning — Callum 20 min and Finnley 50 min",
    })
    assert twin_r.status_code == 200
    twin_item = twin_r.json()["item"]
    assert any("callum" in u.lower() and "finnley" in u.lower() for u in twin_item["uncertainty_notes"])


def test_triage_confirm_self_learning_rule_and_auto_reapplication(libby_client):
    # Drop an ambiguous nickname/codephrase that defaults to household_ops
    r1 = libby_client.post("/api/libbyhd/intake", json={
        "text": "Called Dr. Patel's front desk at 2pm, on hold 35 min about the letter",
    })
    assert r1.status_code == 200
    trg1 = r1.json()["item"]
    assert trg1["status"] == "pending"

    # Correct it to Matthew Medical + teach Libby the phrase "dr. patel"
    conf = libby_client.post(f"/api/libbyhd/triage/{trg1['triage_id']}/confirm", json={
        "room_id": "matthew_medical",
        "person_id": "USER-001",
        "case_id": "MATTHEW",
        "event_type": "call",
        "learn_phrase": "dr. patel",
        "learn_reason": "Dr. Patel is Matthew's specialist clinic",
    })
    assert conf.status_code == 200
    body = conf.json()
    assert body["event"]["person_id"] == "USER-001"
    assert body["event"]["case_id"] == "MATTHEW"
    assert body["event"]["cost"]["cost_id"].startswith("COST-MATTHEW-")
    assert body["learned_rule"] is not None
    assert body["learned_rule"]["trigger_phrase"] == "dr. patel"

    # Verify rule is listed in /rules
    rules_before = libby_client.get("/api/libbyhd/rules").json()["rules"]
    assert len(rules_before) == 1
    rule_id = rules_before[0]["id"]

    # Subsequent messy input containing "Dr. Patel" automatically routes via the learned rule!
    r2 = libby_client.post("/api/libbyhd/intake", json={
        "text": "Left another voicemail for Dr. Patel office asking for faxed summary",
    })
    assert r2.status_code == 200
    trg2 = r2.json()["item"]
    assert trg2["inferred_room"] == "matthew_medical"
    assert trg2["inferred_person_id"] == "USER-001"
    assert trg2["inferred_case_id"] == "MATTHEW"
    assert rule_id in trg2["matched_rules"]

    # Delete rule works cleanly
    del_r = libby_client.delete(f"/api/libbyhd/rules/{rule_id}")
    assert del_r.status_code == 200
    assert len(libby_client.get("/api/libbyhd/rules").json()["rules"]) == 0


def test_triage_multipart_screenshot_sha256_and_dismiss_keeps_raw(libby_client, monkeypatch):
    # Create a tiny valid PNG in memory and stub OCR so test runs fast & deterministic
    im = Image.new("RGB", (48, 32), color=(20, 40, 80))
    buf = io.BytesIO()
    im.save(buf, format="PNG")
    png_bytes = buf.getvalue()
    expected_sha = hashlib.sha256(png_bytes).hexdigest()

    monkeypatch.setattr("services.google_media.extract_ocr_text", lambda _b: "Rogers Invoice Total $142.00")

    r = libby_client.post(
        "/api/libbyhd/intake",
        data={"text": "Screenshot from billing portal", "channel": "drop"},
        files={"file": ("rogers_bill.png", png_bytes, "image/png")},
    )
    assert r.status_code == 200
    item = r.json()["item"]
    assert item["attachment_sha256"] == expected_sha
    assert item["attachment_gallery_id"] is not None
    assert "Rogers Invoice" in item["attachment_ocr_text"]
    assert item["inferred_room"] == "rogers_dispute"
    assert item["proposed"]["money_amount"] == 142.0

    # Dismissing preserves raw in triage table without promoting to Event Ledger
    dis = libby_client.post(f"/api/libbyhd/triage/{item['triage_id']}/dismiss")
    assert dis.status_code == 200
    pending = libby_client.get("/api/libbyhd/triage?status=pending").json()["items"]
    assert all(x["triage_id"] != item["triage_id"] for x in pending)
    all_items = libby_client.get("/api/libbyhd/triage?status=all").json()["items"]
    assert any(x["triage_id"] == item["triage_id"] and x["status"] == "dismissed" for x in all_items)
    assert len(libby_client.get("/api/libbyhd/events").json()["events"]) == 0


def test_office_rooms_dossier_witness_bench_constellation_and_handoff(libby_client):
    # Seed one Finnley event so room counts & dossier reflect live data
    libby_client.post("/api/libbyhd/events", json={
        "person_id": "USER-004",
        "case_id": "FINNLEY_CARE",
        "event_type": "feed",
        "summary": "Upright paced feed 40 min",
        "duration_minutes": 40,
        "verbatim_quote": "Took 40 minutes upright with two pauses",
    })

    # 1. Office Rooms listing
    rooms = libby_client.get("/api/libbyhd/rooms").json()["rooms"]
    assert len(rooms) == 9
    finn_room = next(r for r in rooms if r["id"] == "finnley_care")
    assert finn_room["event_count"] == 1

    # 2. 10-point Call-Forward Room Dossier
    dossier = libby_client.get("/api/libbyhd/rooms/finnley_care").json()
    assert dossier["ok"] is True
    assert dossier["room"]["id"] == "finnley_care"
    assert "privacy_boundary" in dossier
    assert len(dossier["events"]) == 1
    assert len(dossier["witnesses"]) >= 1

    # 3. Witness Bench (includes SME_Taxonomy_Archivist)
    witnesses = libby_client.get("/api/libbyhd/witnesses").json()["witnesses"]
    assert len(witnesses) == 5
    assert any(w["sme_id"] == "SME_Taxonomy_Archivist" for w in witnesses)
    for w in witnesses:
        assert len(w["can_testify"]) >= 1
        assert len(w["cannot_testify"]) >= 1

    # 4. Sky Node Brain Constellation
    constellation = libby_client.get("/api/libbyhd/constellation").json()
    assert constellation["ok"] is True
    groups = {n["group"] for n in constellation["nodes"]}
    assert {"system", "person", "room", "witness"}.issubset(groups)
    assert len(constellation["edges"]) >= 10

    # 5. Nonverbal Handoff Mode (Finnley Clinic & Matthew Advocacy)
    hf_finn = libby_client.get("/api/libbyhd/handoff", params={"mode": "finnley_clinic"}).json()
    assert hf_finn["ok"] is True
    assert "finnley" in hf_finn["title"].lower()
    assert len(hf_finn["bullets"]) >= 2

    hf_matt = libby_client.get("/api/libbyhd/handoff", params={"mode": "matthew_advocacy"}).json()
    assert hf_matt["ok"] is True
    assert "matthew" in hf_matt["title"].lower()
    assert len(hf_matt["bullets"]) >= 2
