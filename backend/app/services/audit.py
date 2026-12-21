"""Append-only audit trail for human decisions and policy changes.

Payloads are redacted before storage so credentials/tokens can never leak into
the ledger. Rows are immutable via ORM guards in ``app.models``.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import AuditEvent

_SENSITIVE_KEY = re.compile(
    r"(password|passwd|secret|token|api[_-]?key|authorization|cookie|credential|session)",
    re.IGNORECASE,
)
_BEARER = re.compile(r"(?i)(bearer\s+)[A-Za-z0-9._~+/=-]+")


def redact_payload(value: Any, *, depth: int = 0) -> Any:
    """Return a JSON-safe copy with sensitive keys/values masked."""
    if depth > 6:
        return "…"
    if isinstance(value, dict):
        out: dict[str, Any] = {}
        for key, item in value.items():
            key_text = str(key)
            if _SENSITIVE_KEY.search(key_text):
                out[key_text] = "[redacted]"
            else:
                out[key_text] = redact_payload(item, depth=depth + 1)
        return out
    if isinstance(value, (list, tuple, set)):
        return [redact_payload(item, depth=depth + 1) for item in value]
    if isinstance(value, str):
        return _BEARER.sub(r"\1[redacted]", value)[:2000]
    if isinstance(value, (int, float, bool)) or value is None:
        return value
    return str(value)[:2000]


def record_audit(
    db: Session,
    *,
    action: str,
    entity_type: str,
    entity_id: Any = None,
    actor_type: str = "human",
    actor_id: str | None = None,
    payload: dict[str, Any] | None = None,
    created_at: datetime | None = None,
) -> AuditEvent:
    event = AuditEvent(
        actor_type=actor_type,
        actor_id=actor_id,
        action=action,
        entity_type=entity_type,
        entity_id=str(entity_id) if entity_id is not None else None,
        payload=redact_payload(payload or {}),
        created_at=created_at or datetime.now(UTC),
    )
    db.add(event)
    db.flush()
    return event


def list_audit_events(
    db: Session,
    *,
    entity_type: str | None = None,
    entity_id: str | None = None,
    action: str | None = None,
    limit: int = 200,
) -> list[AuditEvent]:
    stmt = select(AuditEvent)
    if entity_type:
        stmt = stmt.where(AuditEvent.entity_type == entity_type)
    if entity_id:
        stmt = stmt.where(AuditEvent.entity_id == str(entity_id))
    if action:
        stmt = stmt.where(AuditEvent.action == action)
    stmt = stmt.order_by(AuditEvent.created_at.desc(), AuditEvent.id.desc()).limit(limit)
    return list(db.scalars(stmt).all())
