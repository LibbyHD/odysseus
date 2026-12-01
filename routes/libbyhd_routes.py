"""LibbyHD canonical routes: Knowledge Graph views, One-Tap Event/Cost Capture,
Callum vs Finnley Care Ratios, Multi-level Review, Unified Search & Gated Export."""

from __future__ import annotations

import json
import logging
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import FileResponse, PlainTextResponse, Response

from core.database import (
    GalleryImage,
    GalleryShare,
    LibbyAuditLog,
    LibbyCorrectionRule,
    LibbyCostRecord,
    LibbyEvent,
    LibbyFeedback,
    LibbyTriageItem,
    SessionLocal,
)
from services.libby_agent_control import (
    agent_list_dir,
    agent_move_file,
    agent_read_file,
    agent_write_file,
    check_connectors_health,
    create_feedback_item,
    export_feedback_markdown,
    find_instant_proofs,
    get_approved_folders,
    get_feedback_dir,
    list_chat_transcripts,
    list_feedback_items,
    log_agent_action,
    log_chat_turn_to_drive,
    save_approved_folders,
    update_feedback_item,
)
from services.libby_highrise import (
    apply_taxonomy_tags_to_note,
    build_highrise_directory,
    build_surgical_cluster_audit,
    build_usb_bundle,
    classify_artifact,
    get_ingest_status,
    ingest_all_drive_and_vault,
    promote_catalog_item,
    query_master_toc,
    save_highrise_blueprint,
)
from services.libby_media_ingest import (
    get_photo_stage_status,
    read_media_bytes_safe,
    start_background_screenshot_ocr_staging,
)
from services.libby_router import (
    OFFICE_ROOMS,
    WITNESS_BENCH,
    build_constellation_graph,
    build_nonverbal_handoff,
    build_room_dossier,
    confirm_triage_item,
    list_office_rooms_status,
    route_messy_input,
    triage_to_dict,
)
from services.libbyhd_service import (
    LIBBY_CASES,
    LIBBY_PEOPLE,
    VALID_REVIEW_STATUSES,
    VALID_SOURCE_STATUSES,
    _write_audit,
    build_evidence_packet,
    compute_care_ratios,
    cost_to_dict,
    create_libby_event,
    event_to_dict,
    load_graph_overview,
    search_knowledge_graph,
)
from src.auth_helpers import _auth_disabled, require_user

logger = logging.getLogger(__name__)


def _caller(request: Request) -> Optional[str]:
    user = require_user(request)
    return user if user else None


def _owner_q(q, model_cls, user: Optional[str]):
    if user:
        return q.filter(model_cls.owner == user)
    if _auth_disabled():
        return q
    return q.filter(False)


def setup_libbyhd_routes() -> APIRouter:
    router = APIRouter(prefix="/api/libbyhd", tags=["libbyhd"])

    @router.get("/meta")
    async def libbyhd_meta(request: Request):
        _caller(request)
        return {
            "ok": True,
            "people": list(LIBBY_PEOPLE.values()),
            "cases": LIBBY_CASES,
            "source_statuses": list(VALID_SOURCE_STATUSES),
            "review_statuses": list(VALID_REVIEW_STATUSES),
        }

    # ------------------------------------------------------------------
    # Live FamilyOS Knowledge Graph Views & Search
    # ------------------------------------------------------------------

    @router.get("/graph")
    async def libbyhd_graph(request: Request):
        _caller(request)
        return load_graph_overview()

    @router.get("/search")
    async def libbyhd_unified_search(
        request: Request,
        q: str = Query(""),
        limit: int = Query(12, ge=1, le=40),
    ):
        """Instant unified search across Knowledge Graph, LibbyHD Events, and Gallery (tags/OCR)."""
        user = _caller(request)
        term = (q or "").strip()
        if not term:
            return {"ok": True, "query": "", "graph": [], "events": [], "photos": []}

        graph_hits = search_knowledge_graph(term, limit=limit)

        db = SessionLocal()
        try:
            from sqlalchemy import or_
            like = f"%{term}%"
            ev_q = _owner_q(
                db.query(LibbyEvent).filter(LibbyEvent.is_active == True),
                LibbyEvent,
                user,
            ).filter(or_(
                LibbyEvent.summary.ilike(like),
                LibbyEvent.verbatim_quote.ilike(like),
                LibbyEvent.contact.ilike(like),
                LibbyEvent.case_id.ilike(like),
                LibbyEvent.event_id.ilike(like),
                LibbyEvent.notes.ilike(like),
            )).order_by(LibbyEvent.occurred_at.desc()).limit(limit).all()

            photo_q = _owner_q(
                db.query(GalleryImage).filter(GalleryImage.is_active == True),
                GalleryImage,
                user,
            ).filter(or_(
                GalleryImage.prompt.ilike(like),
                GalleryImage.tags.ilike(like),
                GalleryImage.ai_tags.ilike(like),
                GalleryImage.ocr_text.ilike(like),
            )).order_by(GalleryImage.created_at.desc()).limit(limit).all()

            return {
                "ok": True,
                "query": term,
                "graph": graph_hits,
                "events": [event_to_dict(e) for e in ev_q],
                "photos": [
                    {
                        "id": p.id,
                        "url": f"/api/generated-image/{p.filename}",
                        "title": p.prompt or p.filename,
                        "source": getattr(p, "source", None) or "local",
                        "ocr_snippet": (getattr(p, "ocr_text", None) or "")[:160],
                    }
                    for p in photo_q
                ],
            }
        finally:
            db.close()

    # ------------------------------------------------------------------
    # One-Tap Event & Auto Cost/Burden Ledger
    # ------------------------------------------------------------------

    @router.get("/events")
    async def list_libby_events(
        request: Request,
        person_id: Optional[str] = Query(None),
        case_id: Optional[str] = Query(None),
        event_type: Optional[str] = Query(None),
        review_status: Optional[str] = Query(None),
        source_status: Optional[str] = Query(None),
        limit: int = Query(100, ge=1, le=500),
    ):
        user = _caller(request)
        db = SessionLocal()
        try:
            q = _owner_q(
                db.query(LibbyEvent).filter(LibbyEvent.is_active == True),
                LibbyEvent,
                user,
            )
            if person_id:
                q = q.filter(LibbyEvent.person_id == person_id.strip().upper())
            if case_id:
                q = q.filter(LibbyEvent.case_id == case_id.strip().upper())
            if event_type:
                q = q.filter(LibbyEvent.event_type == event_type.strip().lower())
            if review_status:
                q = q.filter(LibbyEvent.review_status == review_status.strip().lower())
            if source_status:
                q = q.filter(LibbyEvent.source_status == source_status.strip().lower())

            events = q.order_by(LibbyEvent.occurred_at.desc()).limit(limit).all()
            evt_ids = [e.event_id for e in events]
            costs_map: Dict[str, LibbyCostRecord] = {}
            if evt_ids:
                for c in db.query(LibbyCostRecord).filter(LibbyCostRecord.event_id.in_(evt_ids)).all():
                    costs_map[c.event_id] = c

            return {
                "ok": True,
                "total": len(events),
                "events": [event_to_dict(e, costs_map.get(e.event_id)) for e in events],
            }
        finally:
            db.close()

    @router.post("/events")
    async def post_libby_event(request: Request):
        user = _caller(request)
        payload = await request.json()
        db = SessionLocal()
        try:
            record = create_libby_event(db, user, payload)
            return {"ok": True, "event": record}
        except ValueError as exc:
            raise HTTPException(400, str(exc))
        finally:
            db.close()

    @router.post("/events/{event_id}/review")
    async def review_libby_event(request: Request, event_id: str):
        user = _caller(request)
        data = await request.json()
        new_status = (data.get("review_status") or "").strip().lower()
        if new_status not in VALID_REVIEW_STATUSES:
            raise HTTPException(400, f"Invalid review_status '{new_status}'")
        actor = (data.get("actor") or user or "Matthew").strip()
        reason = (data.get("reason") or "").strip()

        db = SessionLocal()
        try:
            evt = _owner_q(
                db.query(LibbyEvent).filter(LibbyEvent.event_id == event_id, LibbyEvent.is_active == True),
                LibbyEvent,
                user,
            ).first()
            if not evt:
                raise HTTPException(404, "Event not found")
            prev = evt.review_status
            evt.review_status = new_status
            if new_status == "reviewed":
                evt.reviewer = actor
                evt.reviewed_at = datetime.utcnow()
            elif new_status == "approved":
                evt.approver = actor
                evt.approved_at = datetime.utcnow()
            if data.get("source_status") in VALID_SOURCE_STATUSES:
                evt.source_status = data["source_status"]
            if data.get("source_id") is not None:
                evt.source_id = str(data["source_id"]).strip()[:64]
            if data.get("sme_assigned"):
                evt.sme_assigned = str(data["sme_assigned"]).strip()[:64]

            _write_audit(
                db,
                user,
                "event",
                evt.event_id,
                new_status,
                actor=actor,
                reason=reason or f"Status changed {prev} -> {new_status}",
            )
            db.commit()
            cost = db.query(LibbyCostRecord).filter(LibbyCostRecord.event_id == evt.event_id).first()
            return {"ok": True, "event": event_to_dict(evt, cost)}
        finally:
            db.close()

    @router.patch("/costs/{cost_id}")
    async def patch_libby_cost(request: Request, cost_id: str):
        user = _caller(request)
        data = await request.json()
        db = SessionLocal()
        try:
            cost = _owner_q(
                db.query(LibbyCostRecord).filter(LibbyCostRecord.cost_id == cost_id),
                LibbyCostRecord,
                user,
            ).first()
            if not cost:
                raise HTTPException(404, "Cost record not found")
            for num_field in ("money_amount", "travel_km", "parking_amount"):
                if num_field in data:
                    val = data[num_field]
                    setattr(cost, num_field, None if val in (None, "") else float(val))
            if "time_minutes" in data:
                val = data["time_minutes"]
                cost.time_minutes = None if val in (None, "") else int(val)
            for str_field in ("cost_type", "pain_impact", "fatigue_impact", "sleep_impact", "meal_impact", "caregiver_impact", "proof_status", "notes"):
                if str_field in data and data[str_field] is not None:
                    setattr(cost, str_field, str(data[str_field]).strip())

            _write_audit(
                db,
                user,
                "cost",
                cost.cost_id,
                "updated",
                actor=(data.get("actor") or user or "Matthew"),
                reason="Updated cost/burden fields",
            )
            db.commit()
            return {"ok": True, "cost": cost_to_dict(cost)}
        finally:
            db.close()

    @router.delete("/events/{event_id}")
    async def archive_libby_event(request: Request, event_id: str):
        user = _caller(request)
        db = SessionLocal()
        try:
            evt = _owner_q(
                db.query(LibbyEvent).filter(LibbyEvent.event_id == event_id, LibbyEvent.is_active == True),
                LibbyEvent,
                user,
            ).first()
            if not evt:
                raise HTTPException(404, "Event not found")
            evt.is_active = False
            _write_audit(db, user, "event", evt.event_id, "archived", actor=user or "Matthew")
            db.commit()
            return {"ok": True, "event_id": event_id}
        finally:
            db.close()

    # ------------------------------------------------------------------
    # Separate Callum vs Finnley Care & Feeding Ratios
    # ------------------------------------------------------------------

    @router.get("/care/ratios")
    async def libbyhd_care_ratios(
        request: Request,
        days: int = Query(7, ge=0, le=365),
    ):
        user = _caller(request)
        db = SessionLocal()
        try:
            events = _owner_q(
                db.query(LibbyEvent).filter(
                    LibbyEvent.is_active == True,
                    LibbyEvent.person_id.in_(("USER-003", "USER-004", "USER-001", "USER-002", "HOUSEHOLD")),
                ),
                LibbyEvent,
                user,
            ).all()
            return {"ok": True, **compute_care_ratios(events, days=days)}
        finally:
            db.close()

    # ------------------------------------------------------------------
    # Audit Log & Gated Clinician/Caseworker Packet Builder (Rule 6)
    # ------------------------------------------------------------------

    @router.get("/audit")
    async def libbyhd_audit_log(request: Request, limit: int = Query(50, ge=1, le=200)):
        user = _caller(request)
        db = SessionLocal()
        try:
            rows = _owner_q(db.query(LibbyAuditLog), LibbyAuditLog, user).order_by(LibbyAuditLog.created_at.desc()).limit(limit).all()
            return {
                "ok": True,
                "entries": [
                    {
                        "id": r.id,
                        "target_type": r.target_type,
                        "target_id": r.target_id,
                        "action": r.action,
                        "actor": r.actor,
                        "reason": r.reason,
                        "created_at": r.created_at.isoformat() if r.created_at else None,
                    }
                    for r in rows
                ],
            }
        finally:
            db.close()

    @router.post("/packets/export")
    async def libbyhd_export_packet(request: Request):
        user = _caller(request)
        data = await request.json()
        mode = (data.get("mode") or "draft_preview").strip().lower()
        if mode not in ("draft_preview", "final_export"):
            raise HTTPException(400, "mode must be draft_preview or final_export")

        case_id = (data.get("case_id") or "").strip().upper() or None
        person_id = (data.get("person_id") or "").strip().upper() or None
        title = (data.get("title") or "").strip() or "LibbyHD Clinician / Caseworker Brief"
        recipient = (data.get("recipient") or "").strip()
        gates = data.get("gates") or {}

        db = SessionLocal()
        try:
            q = _owner_q(
                db.query(LibbyEvent).filter(LibbyEvent.is_active == True),
                LibbyEvent,
                user,
            )
            if case_id:
                q = q.filter(LibbyEvent.case_id == case_id)
            if person_id:
                q = q.filter(LibbyEvent.person_id == person_id)
            events = q.order_by(LibbyEvent.occurred_at.asc()).all()
            evt_ids = [e.event_id for e in events]
            costs_map: Dict[str, LibbyCostRecord] = {}
            if evt_ids:
                for c in db.query(LibbyCostRecord).filter(LibbyCostRecord.event_id.in_(evt_ids)).all():
                    costs_map[c.event_id] = c

            try:
                result = build_evidence_packet(
                    events,
                    costs_map,
                    title=title,
                    recipient=recipient,
                    case_id=case_id,
                    person_id=person_id,
                    mode=mode,
                    gates=gates,
                )
            except ValueError as exc:
                raise HTTPException(400, str(exc))

            if mode == "final_export":
                _write_audit(
                    db,
                    user,
                    "packet_export",
                    case_id or person_id or "ALL",
                    "exported_packet",
                    actor=(data.get("actor") or user or "Matthew"),
                    reason=f"Approved export to {recipient or 'external recipient'} ({result['included_count']} records)",
                    meta={"gates": gates, "title": title},
                )
                db.commit()
            return result
        finally:
            db.close()

    # ------------------------------------------------------------------
    # Compact Summary for /home Board (Photos + Shares + Capture counts)
    # ------------------------------------------------------------------

    @router.get("/home-summary")
    async def libbyhd_home_summary(request: Request):
        user = _caller(request)
        db = SessionLocal()
        try:
            photo_q = _owner_q(
                db.query(GalleryImage).filter(GalleryImage.is_active == True),
                GalleryImage,
                user,
            )
            total_photos = photo_q.count()
            recent_photos = photo_q.order_by(GalleryImage.created_at.desc()).limit(4).all()

            share_q = db.query(GalleryShare).filter(GalleryShare.is_active == True)
            if user:
                share_q = share_q.filter(GalleryShare.owner == user)
            active_shares = share_q.count()

            ev_q = _owner_q(
                db.query(LibbyEvent).filter(LibbyEvent.is_active == True),
                LibbyEvent,
                user,
            )
            all_events = ev_q.order_by(LibbyEvent.occurred_at.desc()).all()
            pending_review = sum(1 for e in all_events if e.review_status in ("captured", "processed"))
            ratios = compute_care_ratios(all_events, days=7)
            graph = load_graph_overview()
            now_rows = (graph.get("queues", {}).get("now") or {}).get("table") or []
            urgent_now = [r for r in now_rows if (r.get("priority") or "").upper() in ("URGENT", "HIGH")][:4]
            waiting_on = (graph.get("queues", {}).get("waiting_on") or {}).get("bullets") or []

            return {
                "ok": True,
                "photos": {
                    "total": total_photos,
                    "active_shares": active_shares,
                    "recent": [
                        {
                            "id": p.id,
                            "url": f"/api/generated-image/{p.filename}",
                            "title": p.prompt or p.filename,
                            "source": getattr(p, "source", None) or "local",
                        }
                        for p in recent_photos
                    ],
                },
                "events": {
                    "total": len(all_events),
                    "pending_review": pending_review,
                    "recent": [event_to_dict(e) for e in all_events[:4]],
                },
                "care_ratios": ratios,
                "graph": {
                    "available": graph.get("available", False),
                    "urgent_now": urgent_now,
                    "waiting_on": waiting_on[:3],
                    "case_count": len(graph.get("cases") or []),
                },
            }
        finally:
            db.close()

    # ------------------------------------------------------------------
    # North Star: Messy Input -> Intent Router -> Triage Queue & Learning
    # ------------------------------------------------------------------

    @router.post("/intake")
    async def libbyhd_messy_intake(request: Request):
        """Accept natural messy text, voice transcript, screenshot, or file (JSON or multipart).

        Never mutates the Event Ledger silently — creates a pending Triage Item with
        inferred room/person/case/uncertainty for 1-tap Confirm or Correct & Learn.
        """
        user = _caller(request)
        ctype = (request.headers.get("content-type") or "").lower()
        raw_text = ""
        channel = "front_door"
        hint_room = None
        att_name = None
        att_bytes = None
        att_mime = None

        if "multipart/form-data" in ctype:
            form = await request.form()
            raw_text = str(form.get("text") or "")
            channel = str(form.get("channel") or "drop")
            hint_room = str(form.get("hint_room") or "").strip() or None
            file = form.get("file")
            if file and hasattr(file, "read"):
                att_bytes = await file.read()
                att_name = getattr(file, "filename", None) or "attachment"
                att_mime = getattr(file, "content_type", None)
        else:
            data = await request.json()
            raw_text = str(data.get("text") or "")
            channel = str(data.get("channel") or "front_door")
            hint_room = (data.get("hint_room") or "").strip() or None

        db = SessionLocal()
        try:
            item = route_messy_input(
                db,
                user,
                raw_text,
                channel=channel,
                attachment_name=att_name,
                attachment_bytes=att_bytes,
                attachment_mime=att_mime,
                hint_room=hint_room,
            )
            return {"ok": True, "item": item}
        except ValueError as exc:
            raise HTTPException(400, str(exc))
        finally:
            db.close()

    @router.get("/triage")
    async def libbyhd_list_triage(
        request: Request,
        status: str = Query("pending"),
        limit: int = Query(50, ge=1, le=200),
    ):
        user = _caller(request)
        db = SessionLocal()
        try:
            q = _owner_q(db.query(LibbyTriageItem), LibbyTriageItem, user)
            if status and status != "all":
                q = q.filter(LibbyTriageItem.status == status)
            rows = q.order_by(LibbyTriageItem.created_at.desc()).limit(limit).all()
            return {"ok": True, "items": [triage_to_dict(r) for r in rows]}
        finally:
            db.close()

    @router.post("/triage/{triage_id}/confirm")
    async def libbyhd_confirm_triage(request: Request, triage_id: str):
        user = _caller(request)
        try:
            overrides = await request.json()
        except Exception:
            overrides = {}
        db = SessionLocal()
        try:
            item = _owner_q(
                db.query(LibbyTriageItem).filter(LibbyTriageItem.triage_id == triage_id),
                LibbyTriageItem,
                user,
            ).first()
            if not item:
                raise HTTPException(404, "Triage item not found")
            return confirm_triage_item(db, user, item, overrides=overrides)
        except ValueError as exc:
            raise HTTPException(400, str(exc))
        finally:
            db.close()

    @router.post("/triage/{triage_id}/dismiss")
    async def libbyhd_dismiss_triage(request: Request, triage_id: str):
        """Archive a pending triage item without deleting the raw captured record."""
        user = _caller(request)
        db = SessionLocal()
        try:
            item = _owner_q(
                db.query(LibbyTriageItem).filter(LibbyTriageItem.triage_id == triage_id),
                LibbyTriageItem,
                user,
            ).first()
            if not item:
                raise HTTPException(404, "Triage item not found")
            item.status = "dismissed"
            item.resolved_at = datetime.utcnow()
            _write_audit(db, user, "triage", triage_id, "dismissed", actor=user or "Matthew", reason="Raw kept; not promoted to ledger")
            db.commit()
            return {"ok": True, "triage_id": triage_id}
        finally:
            db.close()

    @router.get("/rules")
    async def libbyhd_list_rules(request: Request):
        user = _caller(request)
        db = SessionLocal()
        try:
            rows = _owner_q(
                db.query(LibbyCorrectionRule).filter(LibbyCorrectionRule.is_active == True),
                LibbyCorrectionRule,
                user,
            ).order_by(LibbyCorrectionRule.times_applied.desc(), LibbyCorrectionRule.created_at.desc()).all()
            return {
                "ok": True,
                "rules": [
                    {
                        "id": r.id,
                        "trigger_phrase": r.trigger_phrase,
                        "target_room": r.target_room,
                        "target_person_id": r.target_person_id,
                        "target_case_id": r.target_case_id,
                        "target_event_type": r.target_event_type,
                        "reason": r.reason,
                        "times_applied": r.times_applied or 0,
                    }
                    for r in rows
                ],
            }
        finally:
            db.close()

    @router.delete("/rules/{rule_id}")
    async def libbyhd_delete_rule(request: Request, rule_id: str):
        user = _caller(request)
        db = SessionLocal()
        try:
            r = _owner_q(
                db.query(LibbyCorrectionRule).filter(LibbyCorrectionRule.id == rule_id),
                LibbyCorrectionRule,
                user,
            ).first()
            if not r:
                raise HTTPException(404, "Rule not found")
            r.is_active = False
            db.commit()
            return {"ok": True, "id": rule_id}
        finally:
            db.close()

    # ------------------------------------------------------------------
    # Office Rooms (Call-Forward), Witness Bench, Sky Brain & Handoff
    # ------------------------------------------------------------------

    @router.get("/rooms")
    async def libbyhd_list_rooms(request: Request):
        user = _caller(request)
        db = SessionLocal()
        try:
            return {"ok": True, "rooms": list_office_rooms_status(db, user)}
        finally:
            db.close()

    @router.get("/rooms/{room_id}")
    async def libbyhd_get_room(request: Request, room_id: str):
        user = _caller(request)
        db = SessionLocal()
        try:
            return build_room_dossier(db, user, room_id)
        except ValueError as exc:
            raise HTTPException(404, str(exc))
        finally:
            db.close()

    @router.get("/witnesses")
    async def libbyhd_witness_bench(request: Request):
        user = _caller(request)
        db = SessionLocal()
        try:
            ev_q = _owner_q(db.query(LibbyEvent).filter(LibbyEvent.is_active == True), LibbyEvent, user)
            counts: Dict[str, int] = {}
            for e in ev_q.all():
                counts[e.sme_assigned] = counts.get(e.sme_assigned, 0) + 1
            witnesses = [{**w, "assigned_count": counts.get(w["sme_id"], 0)} for w in WITNESS_BENCH]
            return {"ok": True, "witnesses": witnesses}
        finally:
            db.close()

    @router.get("/constellation")
    async def libbyhd_constellation(request: Request):
        user = _caller(request)
        db = SessionLocal()
        try:
            return build_constellation_graph(db, user)
        finally:
            db.close()

    @router.get("/handoff")
    async def libbyhd_nonverbal_handoff(
        request: Request,
        mode: str = Query("matthew_advocacy"),
    ):
        user = _caller(request)
        db = SessionLocal()
        try:
            return build_nonverbal_handoff(db, user, mode=mode)
        finally:
            db.close()

    # ------------------------------------------------------------------
    # Part 2: On-Screen Agent Audit Log & Approved-Folders File Tools
    # ------------------------------------------------------------------

    @router.post("/agent-actions/log")
    async def libbyhd_log_agent_action(request: Request):
        user = _caller(request)
        data = await request.json()
        db = SessionLocal()
        try:
            return log_agent_action(
                db,
                user,
                page=str(data.get("page") or "/"),
                action=str(data.get("action") or "action"),
                target=str(data.get("target") or ""),
                result=str(data.get("result") or "ok"),
                actor=str(data.get("actor") or "LibbyAgent"),
            )
        finally:
            db.close()

    @router.get("/approved-folders")
    async def libbyhd_get_approved_folders(request: Request):
        _caller(request)
        return {"ok": True, "folders": get_approved_folders()}

    @router.put("/approved-folders")
    async def libbyhd_put_approved_folders(request: Request):
        user = _caller(request)
        data = await request.json()
        folders = data.get("folders")
        if not isinstance(folders, list):
            raise HTTPException(400, "Expected 'folders' list.")
        db = SessionLocal()
        try:
            saved = save_approved_folders(folders)
            log_agent_action(db, user, page="/libbyhd", action="update_approved_folders", target=f"{len(saved)} folders", result="saved", actor=user or "Matthew")
            return {"ok": True, "folders": saved}
        except ValueError as exc:
            raise HTTPException(400, str(exc))
        finally:
            db.close()

    @router.post("/files/list")
    async def libbyhd_files_list(request: Request):
        user = _caller(request)
        data = await request.json()
        db = SessionLocal()
        try:
            return agent_list_dir(db, user, str(data.get("path") or ""))
        except PermissionError as exc:
            raise HTTPException(403, str(exc))
        except FileNotFoundError as exc:
            raise HTTPException(404, str(exc))
        except ValueError as exc:
            raise HTTPException(400, str(exc))
        finally:
            db.close()

    @router.post("/files/read")
    async def libbyhd_files_read(request: Request):
        user = _caller(request)
        data = await request.json()
        db = SessionLocal()
        try:
            return agent_read_file(db, user, str(data.get("path") or ""))
        except PermissionError as exc:
            raise HTTPException(403, str(exc))
        except FileNotFoundError as exc:
            raise HTTPException(404, str(exc))
        except ValueError as exc:
            raise HTTPException(400, str(exc))
        finally:
            db.close()

    @router.post("/files/write")
    async def libbyhd_files_write(request: Request):
        user = _caller(request)
        data = await request.json()
        db = SessionLocal()
        try:
            return agent_write_file(db, user, str(data.get("path") or ""), str(data.get("content") or ""))
        except PermissionError as exc:
            raise HTTPException(403, str(exc))
        except ValueError as exc:
            raise HTTPException(400, str(exc))
        finally:
            db.close()

    @router.post("/files/move")
    async def libbyhd_files_move(request: Request):
        user = _caller(request)
        data = await request.json()
        db = SessionLocal()
        try:
            return agent_move_file(db, user, str(data.get("src") or ""), str(data.get("dst") or ""))
        except PermissionError as exc:
            raise HTTPException(403, str(exc))
        except FileNotFoundError as exc:
            raise HTTPException(404, str(exc))
        except ValueError as exc:
            raise HTTPException(400, str(exc))
        finally:
            db.close()

    # ------------------------------------------------------------------
    # Part 3: Flag Button & Feedback Storage + Markdown Export
    # ------------------------------------------------------------------

    @router.get("/feedback/export.md")
    async def libbyhd_export_feedback_md(request: Request):
        user = _caller(request)
        db = SessionLocal()
        try:
            md = export_feedback_markdown(db, user)
            return PlainTextResponse(md, media_type="text/markdown; charset=utf-8")
        finally:
            db.close()

    @router.get("/feedback/screenshot/{feedback_id}")
    async def libbyhd_feedback_screenshot(request: Request, feedback_id: str):
        user = _caller(request)
        db = SessionLocal()
        try:
            fb = _owner_q(db.query(LibbyFeedback).filter(LibbyFeedback.id == feedback_id), LibbyFeedback, user).first()
            if not fb or not fb.screenshot_path:
                raise HTTPException(404, "Screenshot not found")
            img_path = (get_feedback_dir() / Path(fb.screenshot_path).name).resolve()
            if not img_path.exists() or get_feedback_dir().resolve() not in img_path.parents:
                raise HTTPException(404, "Screenshot file missing")
            return FileResponse(str(img_path))
        finally:
            db.close()

    @router.get("/feedback")
    async def libbyhd_list_feedback(
        request: Request,
        status: str = Query("open"),
        limit: int = Query(200, ge=1, le=500),
    ):
        user = _caller(request)
        db = SessionLocal()
        try:
            return {"ok": True, "items": list_feedback_items(db, user, status=status, limit=limit)}
        finally:
            db.close()

    @router.post("/feedback")
    async def libbyhd_create_feedback(request: Request):
        user = _caller(request)
        payload = await request.json()
        db = SessionLocal()
        try:
            item = create_feedback_item(db, user, payload)
            return {"ok": True, "item": item}
        except ValueError as exc:
            raise HTTPException(400, str(exc))
        finally:
            db.close()

    @router.patch("/feedback/{feedback_id}")
    async def libbyhd_patch_feedback(request: Request, feedback_id: str):
        user = _caller(request)
        payload = await request.json()
        db = SessionLocal()
        try:
            item = update_feedback_item(db, user, feedback_id, payload)
            return {"ok": True, "item": item}
        except FileNotFoundError as exc:
            raise HTTPException(404, str(exc))
        except ValueError as exc:
            raise HTTPException(400, str(exc))
        finally:
            db.close()

    @router.get("/connectors")
    def libbyhd_connectors_health(request: Request):
        user = _caller(request)
        db = SessionLocal()
        try:
            return check_connectors_health(db, user)
        finally:
            db.close()

    @router.get("/proof")
    def libbyhd_instant_proof(
        request: Request,
        q: str = Query(""),
        advocate_safe: bool = Query(True),
        limit: int = Query(6, ge=1, le=20),
    ):
        user = _caller(request)
        db = SessionLocal()
        try:
            return find_instant_proofs(db, user, q, advocate_safe=advocate_safe, limit=limit)
        finally:
            db.close()

    @router.post("/chat-transcript")
    async def libbyhd_post_chat_transcript(request: Request):
        user = _caller(request)
        data = await request.json()
        db = SessionLocal()
        try:
            return log_chat_turn_to_drive(
                db,
                user,
                user_message=str(data.get("user_message") or ""),
                assistant_reply=str(data.get("assistant_reply") or ""),
                session_id=str(data.get("session_id") or ""),
                model=str(data.get("model") or ""),
                page_route=str(data.get("page_route") or "/"),
                status=str(data.get("status") or "ok"),
                error=str(data.get("error") or ""),
                latency_ms=data.get("latency_ms"),
            )
        finally:
            db.close()

    @router.get("/chat-transcripts")
    def libbyhd_list_chat_transcripts(request: Request):
        _caller(request)
        return list_chat_transcripts()

    # ------------------------------------------------------------------
    # High-Rise Building Spatial Directory & SME_Taxonomy_Archivist
    # ------------------------------------------------------------------

    @router.get("/highrise")
    def libbyhd_highrise_directory(request: Request):
        user = _caller(request)
        db = SessionLocal()
        try:
            return build_highrise_directory(db, user)
        finally:
            db.close()

    @router.post("/taxonomy/classify")
    async def libbyhd_taxonomy_classify(request: Request):
        _caller(request)
        data = await request.json()
        return classify_artifact(
            str(data.get("text") or ""),
            filename=str(data.get("filename") or ""),
            folder=str(data.get("folder") or ""),
            source_status=str(data.get("source_status") or ""),
        )

    @router.post("/taxonomy/tag-note")
    async def libbyhd_taxonomy_tag_note(request: Request):
        _caller(request)
        data = await request.json()
        path = str(data.get("path") or "").strip()
        if not path:
            raise HTTPException(400, "Note path is required")
        try:
            return apply_taxonomy_tags_to_note(path)
        except FileNotFoundError as exc:
            raise HTTPException(404, str(exc))
        except ValueError as exc:
            raise HTTPException(400, str(exc))

    @router.post("/highrise/blueprint")
    async def libbyhd_save_highrise_blueprint(request: Request):
        _caller(request)
        data = await request.json()
        try:
            return save_highrise_blueprint(str(data.get("content") or ""))
        except ValueError as exc:
            raise HTTPException(400, str(exc))

    @router.get("/toc")
    def libbyhd_front_desk_toc(
        request: Request,
        q: str = Query(""),
        floor_id: str = Query(""),
        space_id: str = Query(""),
        source: str = Query("all"),
        basement: str = Query("all"),
        ext: str = Query(""),
        bucket: str = Query(""),
        limit: int = Query(80, ge=1, le=250),
        offset: int = Query(0, ge=0),
    ):
        _caller(request)
        db = SessionLocal()
        try:
            return query_master_toc(
                db,
                q=q,
                floor_id=floor_id,
                space_id=space_id,
                source=source,
                basement=basement,
                ext=ext,
                bucket=bucket,
                limit=limit,
                offset=offset,
            )
        finally:
            db.close()

    @router.post("/highrise/ingest")
    def libbyhd_highrise_ingest(
        request: Request,
        vector_sync: bool = Query(False),
    ):
        _caller(request)
        db = SessionLocal()
        try:
            return ingest_all_drive_and_vault(db, write_toc_markdown=True, trigger_vector_sync=vector_sync)
        finally:
            db.close()

    @router.get("/highrise/ingest/status")
    def libbyhd_highrise_ingest_status(request: Request):
        _caller(request)
        return get_ingest_status()

    @router.get("/highrise/clusters")
    def libbyhd_highrise_clusters(
        request: Request,
        cluster: str = Query(""),
        mode: str = Query("unique_only"),
        q: str = Query(""),
        limit: int = Query(100, ge=1, le=250),
    ):
        _caller(request)
        db = SessionLocal()
        try:
            return build_surgical_cluster_audit(db, cluster=cluster, mode=mode, q=q, limit=limit)
        finally:
            db.close()

    @router.post("/highrise/promote")
    async def libbyhd_highrise_promote(request: Request):
        _caller(request)
        data = await request.json()
        db = SessionLocal()
        try:
            return promote_catalog_item(
                db,
                int(data.get("id") or 0),
                floor_id=data.get("floor_id"),
                space_id=data.get("space_id"),
            )
        except FileNotFoundError as exc:
            raise HTTPException(404, str(exc))
        except (TypeError, ValueError) as exc:
            raise HTTPException(400, str(exc))
        finally:
            db.close()

    @router.get("/media/preview")
    def libbyhd_media_preview(request: Request, path: str = Query("")):
        _caller(request)
        try:
            data, ctype, fname = read_media_bytes_safe(path)
            return Response(
                content=data,
                media_type=ctype,
                headers={"Content-Disposition": f'inline; filename="{fname}"', "Cache-Control": "private, max-age=3600"},
            )
        except FileNotFoundError as exc:
            raise HTTPException(404, str(exc))
        except ValueError as exc:
            raise HTTPException(400, str(exc))

    @router.post("/highrise/photos/stage-ocr")
    def libbyhd_stage_photos_ocr(
        request: Request,
        batch: int = Query(150, ge=1, le=1000),
    ):
        user = _caller(request)
        return start_background_screenshot_ocr_staging(batch_limit=batch, owner=user)

    @router.get("/highrise/photos/status")
    def libbyhd_photos_ocr_status(request: Request):
        _caller(request)
        return get_photo_stage_status()

    @router.get("/jobs/progress")
    def libbyhd_jobs_progress(request: Request):
        """Live progress for background workers (screenshot OCR + audio transcription)."""
        _caller(request)
        from services.libby_media_ingest import get_audio_transcribe_status

        def _job(key: str, label: str, st: dict, done_key: str = "processed", session_key: str = ""):
            total = int(st.get("total_target") or 0)
            done = int(st.get(done_key) or 0)
            running = bool(st.get("running"))
            eta_min = None
            try:
                started = datetime.fromisoformat(st.get("started_at")) if st.get("started_at") else None
                sess = int(st.get(session_key) or 0) if session_key else done
                if running and started and sess > 0 and total > done:
                    elapsed = (datetime.now() - started).total_seconds()
                    eta_min = int(round(elapsed / sess * (total - done) / 60))
            except Exception:
                pass
            return {
                "key": key,
                "label": label,
                "running": running,
                "status": st.get("status") or "idle",
                "done": done,
                "total": total,
                "percent": round(100.0 * done / total, 1) if total else 0.0,
                "last_file": st.get("last_file") or "",
                "errors": int(st.get("errors") or 0),
                "eta_minutes": eta_min,
            }

        jobs = [
            _job("ocr", "Screenshot OCR", get_photo_stage_status(), session_key="session_processed"),
            _job("audio", "Audio transcription", get_audio_transcribe_status()),
        ]
        return {"ok": True, "any_running": any(j["running"] for j in jobs), "jobs": jobs}

    @router.post("/highrise/export-usb")
    async def libbyhd_export_usb_bundle(request: Request):
        _caller(request)
        data = await request.json()
        db = SessionLocal()
        try:
            return build_usb_bundle(
                db,
                include_kellsie_private=bool(data.get("include_kellsie_private", False)),
                dry_run=bool(data.get("dry_run", True)),
            )
        finally:
            db.close()

    def _caller_or_bridge(request: Request) -> Optional[str]:
        import hmac, os
        expected = (os.environ.get("LIBBY_BRIDGE_KEY") or "").strip()
        provided = (request.headers.get("X-Libby-Bridge-Key") or "").strip()
        if expected and provided and hmac.compare_digest(expected, provided):
            return "matthew"
        return _caller(request)

    @router.get("/forum-context")
    def libbyhd_forum_context_ping(request: Request):
        """Lightweight auth & status check for unified Forum + Vault overlay."""
        user = _caller_or_bridge(request)
        return {"ok": True, "linked": True, "user": user or "matthew"}

    @router.post("/forum-context")
    async def libbyhd_forum_context(request: Request):
        """Unified read-only Vault context lookup (VectorRAG + 220 living Documents +
        9,731 OCR screenshots + Obsidian Knowledge Graph + Calendar) for the Backroom Forum."""
        user = _caller_or_bridge(request)
        try:
            payload = await request.json()
        except Exception:
            payload = {}
        query = str(payload.get("query") or "").strip()
        thread_title = str(payload.get("thread_title") or "").strip()
        search_q = query if len(query) >= 4 else f"{query} {thread_title}".strip()
        if not search_q:
            return {"ok": True, "linked": True, "vault_context": "", "hits": []}

        allow_kellsie = "kellsie" in search_q.lower()
        hits: List[Dict[str, str]] = []
        blocks: List[str] = []

        def _is_kellsie_private(text: str) -> bool:
            low = (text or "").lower()
            return ("f4_kellsie_office" in low) or ("kellsie_private" in low) or ("kellsie private" in low)

        import re as _re
        stop = {
            "what", "when", "where", "which", "about", "this", "that", "with", "from",
            "have", "does", "there", "their", "them", "they", "post", "thread", "forum",
            "todo", "list", "recap", "summary", "summarize", "reply", "draft", "please",
            "libby", "boards", "board", "check", "vault", "make", "create", "other",
            "week", "meeting", "last", "coming", "your", "mine", "into", "just",
            "otter", "audio", "recording", "transcript", "calendar", "calender", "appts", "appt",
        }
        all_words = _re.findall(r"[a-zA-Z0-9]{3,}", search_q.lower())
        terms = [t for t in all_words if t not in stop][:5]
        if not terms:
            terms = [t for t in all_words if len(t) >= 3][:4]

        # 1. ChromaDB VectorRAG (87k+ personal docs, Obsidian, Otter, iPhone Calls & Messages)
        try:
            from src.rag_singleton import get_rag_manager
            rag = get_rag_manager()
            if rag is not None:
                rag_hits = rag.search(search_q, k=6, owner=user or "matthew") or []
                for rh in rag_hits:
                    meta = rh.get("metadata") if isinstance(rh.get("metadata"), dict) else {}
                    src = str(
                        rh.get("source")
                        or meta.get("source")
                        or meta.get("filename")
                        or rh.get("title")
                        or rh.get("doc_id")
                        or "Vault"
                    )
                    snippet = str(rh.get("document") or rh.get("text") or rh.get("content") or "").strip()
                    if not snippet:
                        continue
                    if not allow_kellsie and (_is_kellsie_private(src) or _is_kellsie_private(snippet[:180])):
                        continue
                    clean_snip = " ".join(snippet.split())[:420]
                    blocks.append(f"[Vault RAG | {src}] {clean_snip}")
                    hits.append({
                        "source": "Vault RAG",
                        "title": Path(src).name if ("\\" in src or "/" in src) else src[:70],
                        "snippet": clean_snip[:140],
                        "url": "https://libby.libbyhd.org/library",
                    })
        except Exception as exc:
            logger.debug("forum-context RAG lookup skipped: %s", exc)

        # 2. Living Documents (Otter.ai transcripts, iOS Call Notes, Cases) + Calendar + OCR Screenshots
        db = SessionLocal()
        try:
            if terms:
                from sqlalchemy import or_, text as _sqlt
                # 2a. Living Document Library keyword search ranked by matched term count (skip YAML frontmatter)
                try:
                    score_expr = " + ".join([f"(CASE WHEN lower(title) LIKE :t{i} OR lower(current_content) LIKE :t{i} THEN 1 ELSE 0 END)" for i in range(len(terms))])
                    doc_conds = " OR ".join([f"(lower(title) LIKE :t{i} OR lower(current_content) LIKE :t{i})" for i in range(len(terms))])
                    params = {f"t{i}": f"%{t}%" for i, t in enumerate(terms)}
                    doc_rows = db.execute(
                        _sqlt(f"SELECT id, title, current_content, ({score_expr}) AS match_score FROM documents WHERE is_active=1 AND ({doc_conds}) ORDER BY match_score DESC, updated_at DESC LIMIT 4"),
                        params,
                    ).fetchall()
                    for did, dtitle, dbody, _mscore in doc_rows:
                        dtitle_s = str(dtitle or "Document")
                        dbody_s = str(dbody or "")
                        if not allow_kellsie and (_is_kellsie_private(dtitle_s) or _is_kellsie_private(dbody_s[:240])):
                            continue
                        # Strip YAML frontmatter so we show real content, not metadata header
                        body_no_fm = _re.sub(r"^---\s*\n[\s\S]*?\n---\s*\n?", "", dbody_s, count=1)
                        low_b = body_no_fm.lower()
                        pos = 0
                        for t in terms:
                            idx = low_b.find(t)
                            if idx >= 0:
                                pos = max(0, idx - 140)
                                break
                        clean_doc = " ".join(body_no_fm[pos:pos + 460].split())[:420]
                        if not clean_doc:
                            continue
                        blocks.append(f"[Vault Doc | {dtitle_s}] {clean_doc}")
                        hits.append({
                            "source": "Document",
                            "title": dtitle_s[:65],
                            "snippet": clean_doc[:140],
                            "url": "https://libby.libbyhd.org/library",
                        })
                except Exception as exc:
                    logger.debug("forum-context documents lookup skipped: %s", exc)

                # 2b. Calendar events
                try:
                    cal_conds = " OR ".join([f"(lower(summary) LIKE :t{i} OR lower(description) LIKE :t{i})" for i in range(len(terms))])
                    params = {f"t{i}": f"%{t}%" for i, t in enumerate(terms)}
                    cal_rows = db.execute(
                        _sqlt(f"SELECT summary, dtstart, location, description FROM calendar_events WHERE ({cal_conds}) ORDER BY dtstart DESC LIMIT 4"),
                        params,
                    ).fetchall()
                    for csum, cstart, cloc, cdesc in cal_rows:
                        line = f"{csum or ''} ({cstart or ''}) {cloc or ''} {str(cdesc or '')[:160]}".strip()
                        blocks.append(f"[Calendar] {line}")
                        hits.append({
                            "source": "Calendar",
                            "title": str(csum or "Event")[:65],
                            "snippet": line[:140],
                            "url": "https://libby.libbyhd.org/calendar",
                        })
                except Exception as exc:
                    logger.debug("forum-context calendar lookup skipped: %s", exc)

                # 2c. OCR Screenshots (9,731 indexed GalleryImage rows)
                q_img = db.query(GalleryImage).filter(GalleryImage.owner.in_(("admin", "matthew")))
                if not allow_kellsie:
                    q_img = q_img.filter(~GalleryImage.tags.ilike("%kellsie%"))
                conds = []
                for t in terms:
                    like = f"%{t}%"
                    conds.append(GalleryImage.caption.ilike(like))
                    conds.append(GalleryImage.tags.ilike(like))
                    conds.append(GalleryImage.prompt.ilike(like))
                rows = q_img.filter(or_(*conds)).order_by(GalleryImage.created_at.desc()).limit(4).all()
                for row in rows:
                    txt = (row.caption or row.prompt or "").strip()
                    if not txt:
                        continue
                    if not allow_kellsie and _is_kellsie_private(txt[:200]):
                        continue
                    clean_ocr = " ".join(txt.split())[:260]
                    blocks.append(f"[Photo OCR | {row.tags or row.filename}] {clean_ocr}")
                    hits.append({
                        "source": "Photo OCR",
                        "title": (row.filename or "Screenshot")[:60],
                        "snippet": clean_ocr[:140],
                        "url": "https://libby.libbyhd.org/gallery",
                    })
        except Exception as exc:
            logger.debug("forum-context DB lookup skipped: %s", exc)
        finally:
            db.close()

        # 3. Obsidian Knowledge Graph search
        try:
            kg_hits = search_knowledge_graph(search_q, limit=4) or []
            for kh in kg_hits:
                title = str(kh.get("title") or kh.get("path") or "Knowledge Note")
                snip = str(kh.get("snippet") or kh.get("excerpt") or "").strip()
                if not allow_kellsie and (_is_kellsie_private(title) or _is_kellsie_private(snip)):
                    continue
                if snip:
                    clean_kg = " ".join(snip.split())[:260]
                    blocks.append(f"[Obsidian Note | {title}] {clean_kg}")
                    hits.append({
                        "source": "Obsidian",
                        "title": title[:65],
                        "snippet": clean_kg[:140],
                        "url": "https://libby.libbyhd.org/workspace",
                    })
        except Exception as exc:
            logger.debug("forum-context KG lookup skipped: %s", exc)

        # Dedupe hits by title and cap total context cleanly
        seen_t = set()
        dedup_hits = []
        for h in hits:
            k = (h["source"], h["title"])
            if k not in seen_t:
                seen_t.add(k)
                dedup_hits.append(h)
        vault_context = "\n".join(blocks[:12])[:4400]
        return {
            "ok": True,
            "linked": True,
            "vault_context": vault_context,
            "hits": dedup_hits[:5],
        }

    return router
