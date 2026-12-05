"""Libby model router + learning logbook.

Local first (qwen2.5:1.5b on the Toshiba's Ollama). Escalate to Gemini only when
  (a) the task is tagged hard, (b) the local answer fails a check (empty, invalid JSON /
  tool call, caller's validator, or slower than LOCAL_TIMEOUT), or (c) forced.
Gemini is used ONLY if a key is in Windows Credential Manager under the generic
target "Libby/Gemini" (stored by Matthew himself; never in a file or in chat).
No key or no internet -> keep the local answer (or None) and flag it.

Every local failure and every escalation is one JSON line in
  data/learning/escalations.jsonl
and data/learning/weekly_counts.json keeps requests vs cloud per ISO week.
Before each local call, up to 3 similar past escalations that the cloud solved are
added as examples (keyword overlap), so the small model learns from them.

Added 2026-12-03 by Claude.
"""
from __future__ import annotations

import ctypes
import datetime as dt
import json
import re
import time
import urllib.error
import urllib.request
from ctypes import wintypes
from pathlib import Path
from typing import Callable, Optional

REPO = Path(__file__).resolve().parents[2]
LEARN_DIR = REPO / "data" / "learning"          # later: LIFE/libby/learning/
LOG = LEARN_DIR / "escalations.jsonl"
COUNTS = LEARN_DIR / "weekly_counts.json"

OLLAMA = "http://127.0.0.1:11434/api/chat"
LOCAL_MODEL = "qwen2.5:1.5b"
LOCAL_TIMEOUT = 90
GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions"
GEMINI_MODEL = "gemini-2.5-flash"
CRED_TARGET = "Libby/Gemini"


# ---------- encrypted key store (Windows Credential Manager, DPAPI-protected) ----------
class _CREDENTIAL(ctypes.Structure):
    _fields_ = [("Flags", wintypes.DWORD), ("Type", wintypes.DWORD), ("TargetName", wintypes.LPWSTR),
                ("Comment", wintypes.LPWSTR), ("LastWritten", wintypes.FILETIME),
                ("CredentialBlobSize", wintypes.DWORD), ("CredentialBlob", ctypes.POINTER(ctypes.c_ubyte)),
                ("Persist", wintypes.DWORD), ("AttributeCount", wintypes.DWORD), ("Attributes", ctypes.c_void_p),
                ("TargetAlias", wintypes.LPWSTR), ("UserName", wintypes.LPWSTR)]


def _gemini_key() -> Optional[str]:
    """Read the key from Credential Manager. Never logged, never written anywhere."""
    try:
        adv = ctypes.WinDLL("advapi32", use_last_error=True)
        p = ctypes.POINTER(_CREDENTIAL)()
        if not adv.CredReadW(CRED_TARGET, 1, 0, ctypes.byref(p)):   # 1 = CRED_TYPE_GENERIC
            return None
        try:
            blob = ctypes.string_at(p.contents.CredentialBlob, p.contents.CredentialBlobSize)
        finally:
            adv.CredFree(p)
        # cmdkey stores UTF-16; other tools may store UTF-8.
        for enc in ("utf-16-le", "utf-8"):
            try:
                k = blob.decode(enc).strip("\x00 \r\n")
                if k.isascii() and len(k) > 10:
                    return k
            except UnicodeDecodeError:
                pass
        return None
    except Exception:  # noqa: BLE001
        return None


def cloud_available() -> bool:
    return _gemini_key() is not None


# ---------- learning logbook ----------
def _words(s: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9]{4,}", (s or "").lower())}


def _examples(task: str, prompt: str, k: int = 3) -> list[dict]:
    if not LOG.exists():
        return []
    want = _words(task + " " + prompt)
    scored = []
    for line in LOG.read_text(encoding="utf-8", errors="replace").splitlines()[-2000:]:
        try:
            r = json.loads(line)
        except ValueError:
            continue
        if r.get("outcome") != "cloud_ok" or not r.get("cloud_output"):
            continue
        score = len(want & _words(r.get("task", "") + " " + r.get("prompt", "")))
        if score:
            scored.append((score, r))
    scored.sort(key=lambda x: -x[0])
    return [r for _, r in scored[:k]]


def _log(rec: dict) -> None:
    LEARN_DIR.mkdir(parents=True, exist_ok=True)
    with open(LOG, "a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")


def _count(cloud: bool) -> None:
    LEARN_DIR.mkdir(parents=True, exist_ok=True)
    wk = "%d-W%02d" % dt.date.today().isocalendar()[:2]
    try:
        data = json.loads(COUNTS.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        data = {}
    w = data.setdefault(wk, {"requests": 0, "cloud": 0})
    w["requests"] += 1
    w["cloud"] += int(cloud)
    w["cloud_share"] = round(w["cloud"] / w["requests"], 3)
    COUNTS.write_text(json.dumps(data, indent=2), encoding="utf-8")


# ---------- model calls ----------
def _post(url: str, body: dict, timeout: int, headers: Optional[dict] = None) -> dict:
    req = urllib.request.Request(url, data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json", **(headers or {})})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read())


def _local(messages: list, tools: Optional[list]) -> dict:
    body = {"model": LOCAL_MODEL, "stream": False, "messages": messages,
            "options": {"num_ctx": 2048, "temperature": 0}}
    if tools:
        body["tools"] = tools
    m = _post(OLLAMA, body, LOCAL_TIMEOUT)["message"]
    return {"text": (m.get("content") or "").strip(), "tool_calls": m.get("tool_calls")}


def _cloud(messages: list, tools: Optional[list], key: str) -> dict:
    body = {"model": GEMINI_MODEL, "messages": messages, "temperature": 0}
    if tools:
        body["tools"] = tools
    m = _post(GEMINI_URL, body, 120, {"Authorization": f"Bearer {key}"})["choices"][0]["message"]
    return {"text": (m.get("content") or "").strip(), "tool_calls": m.get("tool_calls")}


def _check(out: Optional[dict], expect: str, tools: Optional[list],
           validate: Optional[Callable[[dict], bool]]) -> Optional[str]:
    """Return a failure reason, or None if the output passes."""
    if out is None:
        return "no_output"
    if tools and expect == "tool_call":
        tc = out.get("tool_calls") or []
        names = {t["function"]["name"] for t in tools}
        if not tc or any(c.get("function", {}).get("name") not in names for c in tc):
            return "invalid_tool_call"
        return None
    if not out.get("text"):
        return "empty"
    if expect == "json":
        try:
            json.loads(out["text"])
        except ValueError:
            return "invalid_json"
    if validate and not validate(out):
        return "failed_validator"
    return None


def route(task: str, prompt: str, *, system: str = "", hard: bool = False, force_cloud: bool = False,
          expect: str = "text", tools: Optional[list] = None,
          validate: Optional[Callable[[dict], bool]] = None) -> dict:
    """Run a request local-first. Returns dict(output, source, escalated, reason, flagged, seconds)."""
    t0 = time.time()
    msgs = [{"role": "system", "content": system}] if system else []
    for ex in _examples(task, prompt):
        msgs += [{"role": "user", "content": ex["prompt"]}, {"role": "assistant", "content": ex["cloud_output"]}]
    msgs.append({"role": "user", "content": prompt})

    local_out, reason = None, None
    if hard:
        reason = "tagged_hard"
    elif force_cloud:
        reason = "forced"
    else:
        lt = time.time()
        try:
            local_out = _local(msgs, tools)
            reason = _check(local_out, expect, tools, validate)
        except (TimeoutError, urllib.error.URLError) as e:
            reason = "local_timeout" if "timed out" in str(e).lower() or isinstance(e, TimeoutError) else "local_error"
        except Exception:  # noqa: BLE001
            reason = "local_error"
        if reason is None and time.time() - lt > LOCAL_TIMEOUT:
            reason = "local_slow"

    if reason is None:
        _count(cloud=False)
        return {"output": local_out, "source": "local", "escalated": False, "reason": None,
                "flagged": False, "seconds": round(time.time() - t0, 1)}

    # Escalate.
    cloud_out, outcome, key = None, None, _gemini_key()
    if key is None:
        outcome = "no_cloud_key"
    else:
        try:
            cloud_out = _cloud(msgs, tools, key)
            outcome = "cloud_ok" if _check(cloud_out, expect, tools, validate) is None else "cloud_bad"
        except urllib.error.URLError:
            outcome = "no_internet"
        except Exception as e:  # noqa: BLE001
            outcome = f"cloud_error:{e.__class__.__name__}"
        finally:
            key = None
    used_cloud = outcome == "cloud_ok"
    _log({"ts": dt.datetime.now().isoformat(timespec="seconds"), "task": task, "prompt": prompt[:4000],
          "local_output": (local_out or {}).get("text") if local_out else None,
          "local_tool_calls": (local_out or {}).get("tool_calls") if local_out else None,
          "reason": reason, "cloud_output": cloud_out.get("text") if cloud_out else None,
          "outcome": outcome})
    _count(cloud=used_cloud)
    return {"output": cloud_out if used_cloud else local_out,
            "source": "cloud" if used_cloud else ("local" if local_out else "none"),
            "escalated": True, "reason": reason, "flagged": not used_cloud, "outcome": outcome,
            "seconds": round(time.time() - t0, 1)}
