"""Scoped API keys stored as SHA-256 hashes.

The bootstrap env ``ADMIN_API_KEY`` remains the full-scope operator key. Keys
created here return their plaintext exactly once and never store it.
"""

from __future__ import annotations

import hashlib
import secrets
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import ApiKey
from app.services.audit import record_audit

ALL_API_SCOPES = (
    "jobs:write",
    "applications:approve",
    "applications:submit",
    "email:send",
    "settings:write",
    "secrets:manage",
    "api_keys:manage",
)


def hash_api_key(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _aware(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def create_api_key(
    db: Session,
    *,
    name: str,
    scopes: list[str] | None = None,
    actor_id: str = "operator",
    expires_at: datetime | None = None,
) -> tuple[ApiKey, str]:
    clean_name = (name or "").strip()
    if not clean_name:
        raise ValueError("name is required")
    requested = [scope.strip() for scope in (scopes or ALL_API_SCOPES) if scope.strip()]
    invalid = [scope for scope in requested if scope not in ALL_API_SCOPES and scope != "*"]
    if invalid:
        raise ValueError(f"unknown scope(s): {', '.join(invalid)}")
    token = f"lf_{secrets.token_urlsafe(32)}"
    prefix = token[:10]
    row = ApiKey(
        name=clean_name,
        key_prefix=prefix,
        key_hash=hash_api_key(token),
        scopes=requested,
        expires_at=expires_at,
    )
    db.add(row)
    db.flush()
    record_audit(
        db,
        action="api_key.created",
        entity_type="api_key",
        entity_id=row.id,
        actor_id=actor_id,
        payload={"name": clean_name, "prefix": prefix, "scopes": requested},
    )
    return row, token


def authenticate_api_key(db: Session, token: str | None) -> ApiKey | None:
    if not token:
        return None
    digest = hash_api_key(token)
    row = db.scalar(select(ApiKey).where(ApiKey.key_hash == digest))
    if row is None or row.revoked_at is not None:
        return None
    expires = _aware(row.expires_at)
    if expires is not None and expires <= datetime.now(UTC):
        return None
    row.last_used_at = datetime.now(UTC)
    db.flush()
    return row


def revoke_api_key(db: Session, row: ApiKey, *, actor_id: str = "operator") -> ApiKey:
    now = datetime.now(UTC)
    row.revoked_at = now
    db.flush()
    record_audit(
        db,
        action="api_key.revoked",
        entity_type="api_key",
        entity_id=row.id,
        actor_id=actor_id,
        payload={"name": row.name, "prefix": row.key_prefix},
        created_at=now,
    )
    return row


def api_key_payload(row: ApiKey, *, plaintext: str | None = None) -> dict[str, Any]:
    data = {
        "id": str(row.id),
        "name": row.name,
        "key_prefix": row.key_prefix,
        "scopes": row.scopes or [],
        "revoked_at": row.revoked_at.isoformat() if row.revoked_at else None,
        "expires_at": row.expires_at.isoformat() if row.expires_at else None,
        "last_used_at": row.last_used_at.isoformat() if row.last_used_at else None,
        "created_at": row.created_at.isoformat() if row.created_at else None,
    }
    if plaintext is not None:
        data["key"] = plaintext
    return data


__all__ = [
    "ALL_API_SCOPES",
    "api_key_payload",
    "authenticate_api_key",
    "create_api_key",
    "hash_api_key",
    "revoke_api_key",
]
