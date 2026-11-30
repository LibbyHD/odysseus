"""Tests for LibbyHD Command Center: SOUL.md Event/Cost Ledgers, strict twin separation,
care ratio math, Knowledge Graph reader, unified search, and Rule 6 approval gates."""

from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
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
