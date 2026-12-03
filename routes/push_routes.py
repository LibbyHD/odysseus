"""LibbyHD: Web Push notifications for the Libby home-screen app.

Phones subscribe from inside the installed Libby app (iOS 16.4+ Home Screen
web app, or any modern browser). Libby then shows banners with its own name and
icon. Nothing goes through a third-party relay service except the phone
platform's own push service (Apple / Google / Mozilla), which only ever sees
encrypted payloads.

Routes (all under /api/push):
  GET  /vapid-public-key   signed-in user: the public key for subscribe()
  POST /subscribe          signed-in user: store this device's subscription
  POST /unsubscribe        signed-in user: forget this device
  GET  /status             signed-in user: how many devices are subscribed
  POST /test               signed-in user: send a test banner to own devices
  POST /notify             server-to-server (X-Libby-Bridge-Key header):
                           {"title","body","url","tag","user"} -> banner

Keys and subscriptions live in data/push/ (private to this install).
"""
from __future__ import annotations

import base64
import json
import logging
import os
import threading
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, HTTPException, Request

from src.auth_helpers import get_current_user

logger = logging.getLogger(__name__)

DATA_DIR = Path(os.environ.get("ODYSSEUS_DATA_DIR", "data")) / "push"
KEY_FILE = DATA_DIR / "vapid_private.pem"
SUBS_FILE = DATA_DIR / "subscriptions.json"
VAPID_SUBJECT = os.environ.get("LIBBY_PUSH_SUBJECT", "https://libby.libbyhd.org")
_lock = threading.Lock()


def _ensure_keys() -> str:
    """Create the VAPID key pair once; return the public key (base64url, uncompressed point)."""
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ec

    DATA_DIR.mkdir(parents=True, exist_ok=True)
    if not KEY_FILE.exists():
        key = ec.generate_private_key(ec.SECP256R1())
        KEY_FILE.write_bytes(key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        ))
    key = serialization.load_pem_private_key(KEY_FILE.read_bytes(), password=None)
    raw = key.public_key().public_bytes(
        serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint
    )
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def _load_subs() -> List[Dict[str, Any]]:
    try:
        return json.loads(SUBS_FILE.read_text())
    except Exception:
        return []


def _save_subs(subs: List[Dict[str, Any]]) -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    tmp = SUBS_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(subs, indent=1))
    tmp.replace(SUBS_FILE)


def send_push(title: str, body: str, url: str = "/home", tag: Optional[str] = None,
              user: Optional[str] = None) -> Dict[str, int]:
    """Send a banner to every subscribed device (or only `user`'s). Drops dead subscriptions."""
    from pywebpush import WebPushException, webpush

    _ensure_keys()
    payload = json.dumps({"title": title or "Libby", "body": body or "", "url": url or "/home",
                          "tag": tag or None})
    sent = failed = removed = 0
    with _lock:
        subs = _load_subs()
        keep = []
        for s in subs:
            if user and s.get("user") != user:
                keep.append(s)
                continue
            try:
                webpush(
                    subscription_info=s["subscription"],
                    data=payload,
                    vapid_private_key=str(KEY_FILE),
                    vapid_claims={"sub": VAPID_SUBJECT},
                    ttl=86400,
                    headers={"Urgency": "high"},
                )
                sent += 1
                keep.append(s)
            except WebPushException as e:
                code = getattr(getattr(e, "response", None), "status_code", None)
                if code in (404, 410):
                    removed += 1  # device unsubscribed or app removed
                else:
                    failed += 1
                    keep.append(s)
                    logger.warning("push failed (%s)", code)
            except Exception:
                failed += 1
                keep.append(s)
                logger.warning("push failed", exc_info=True)
        if removed:
            _save_subs(keep)
    return {"sent": sent, "failed": failed, "removed": removed}


def setup_push_routes() -> APIRouter:
    router = APIRouter(prefix="/api/push", tags=["push"])

    def _user(request: Request) -> str:
        u = get_current_user(request)
        if not u or u == "api":
            raise HTTPException(401, "Sign in first")
        return u

    @router.get("/vapid-public-key")
    def vapid_public_key(request: Request):
        _user(request)
        return {"key": _ensure_keys()}

    @router.post("/subscribe")
    async def subscribe(request: Request):
        u = _user(request)
        data = await request.json()
        sub = data.get("subscription") or {}
        if not sub.get("endpoint") or not (sub.get("keys") or {}).get("p256dh"):
            raise HTTPException(400, "Invalid subscription")
        label = str(data.get("device") or "")[:80]
        with _lock:
            subs = [s for s in _load_subs() if s["subscription"].get("endpoint") != sub["endpoint"]]
            subs.append({"user": u, "device": label, "subscription": sub})
            _save_subs(subs)
        return {"ok": True, "devices": sum(1 for s in subs if s["user"] == u)}

    @router.post("/unsubscribe")
    async def unsubscribe(request: Request):
        u = _user(request)
        data = await request.json()
        ep = (data.get("endpoint") or "").strip()
        with _lock:
            subs = [s for s in _load_subs() if not (s["user"] == u and s["subscription"].get("endpoint") == ep)]
            _save_subs(subs)
        return {"ok": True}

    @router.get("/status")
    def status(request: Request):
        u = _user(request)
        return {"devices": sum(1 for s in _load_subs() if s["user"] == u)}

    @router.post("/test")
    def test(request: Request):
        u = _user(request)
        return send_push("Libby", "Notifications are on. You'll hear from me here.", "/home",
                         "libby-test", user=u)

    @router.post("/notify")
    async def notify(request: Request):
        # Reached only with a valid X-Libby-Bridge-Key (checked in AuthMiddleware)
        # or a signed-in session.
        if not getattr(request.state, "push_bridge", False):
            _user(request)
        data = await request.json()
        title = str(data.get("title") or "Libby")[:120]
        body = str(data.get("body") or "")[:1000]
        if not body:
            raise HTTPException(400, "body is required")
        return send_push(title, body, str(data.get("url") or "/home")[:300],
                         data.get("tag"), data.get("user"))

    return router
