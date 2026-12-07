"""Lane routing and the human-verification gate. Pure logic, no file writes except via the caller."""
from __future__ import annotations

LANES = {
    "USER-000": "Libby (system and agent records)",
    "USER-001": "Matthew Herbert",
    "USER-002": "Kellsie Hnatejko",
    "USER-003": "Callum (Baby A)",
    "USER-004": "Finnley (Baby B)",
}
REQUIRED_KEYS = ("id", "lane", "type", "status", "source_uri", "created", "human_verified")


class RecordError(ValueError):
    """Raised when a record breaks a rule. The caller should stage it for review, not promote it."""


def parse_frontmatter(text: str) -> dict:
    """Parse a simple YAML frontmatter block (key: value lines) at the top of a Markdown file."""
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        raise RecordError("missing frontmatter")
    meta: dict = {}
    for line in lines[1:]:
        if line.strip() == "---":
            return meta
        if ":" not in line:
            continue
        key, _, value = line.partition(":")
        value = value.strip().strip('"').strip("'")
        if value.lower() in ("true", "false"):
            value = value.lower() == "true"
        meta[key.strip()] = value
    raise RecordError("frontmatter not closed")


def route_record(meta: dict) -> str:
    """Return the single lane for a record, or raise if it is missing, unknown, or spans lanes."""
    lane = meta.get("lane")
    if isinstance(lane, str) and "," in lane:
        raise RecordError("multi-lane record: send to collision review")
    if lane not in LANES:
        raise RecordError(f"unknown lane: {lane!r}")
    missing = [k for k in REQUIRED_KEYS if k not in meta]
    if missing:
        raise RecordError("missing keys: " + ", ".join(missing))
    return lane


def can_promote(meta: dict) -> bool:
    """A record may be promoted only if it is routed to one lane and a human has verified it."""
    route_record(meta)
    return meta.get("human_verified") is True and meta.get("status") == "verified"


def approve(meta: dict, approver: str) -> dict:
    """Return a copy marked verified by a named human. The approver must be a non-empty name."""
    if not approver or not approver.strip():
        raise RecordError("approver name required")
    route_record(meta)
    out = dict(meta)
    out["human_verified"] = True
    out["status"] = "verified"
    out["verified_by"] = approver.strip()
    return out
