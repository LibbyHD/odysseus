"""Natico lanes: strict per-person isolation and a human-verification gate for staged records.

Rules enforced here (from the v1.3 charter, adapted to Odysseus):
- Five lanes: USER-000 (Libby, system and agent records) and USER-001 to USER-004 (people). Each record belongs to exactly one lane.
- Staged records start with human_verified: false.
- Only a human approval can flip a record to verified. Promotion refuses anything unverified.
- Multi-person items are routed to collision review, never merged silently.
Nothing here deletes or moves source files.
"""
from .gate import LANES, parse_frontmatter, can_promote, approve, route_record, RecordError

__all__ = ["LANES", "parse_frontmatter", "can_promote", "approve", "route_record", "RecordError"]
