"""AES-256-GCM secret store for email/account credentials.

Master key resolution order:

1. ``SECRET_KEY`` environment/config (base64 or raw passphrase hashed to 32
   bytes);
2. a local key file (default ``.artifacts/secrets.key``, mode ``0600``) that is
   generated on first use.

Secret values are write-only through the API: payloads return metadata only.
Decryption happens only in the service performing the outbound call.
"""

from __future__ import annotations

import base64
import hashlib
import os
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import Settings, get_settings
from app.models import Secret
from app.services.audit import record_audit


def _project_root() -> Path:
    return Path(__file__).resolve().parents[3]


def resolve_secret_key_file(settings: Settings | None = None) -> Path:
    settings = settings or get_settings()
    path = Path(settings.secret_key_file)
    if not path.is_absolute():
        path = _project_root() / path
    return path


def _master_key(settings: Settings | None = None) -> bytes:
    settings = settings or get_settings()
    raw = (settings.secret_key or "").strip()
    if raw:
        try:
            decoded = base64.urlsafe_b64decode(raw)
            if len(decoded) == 32:
                return decoded
        except Exception:
            pass
        return hashlib.sha256(raw.encode()).digest()
    path = resolve_secret_key_file(settings)
    if path.exists():
        text = path.read_text().strip()
        try:
            decoded = base64.urlsafe_b64decode(text)
            if len(decoded) == 32:
                return decoded
        except Exception:
            return hashlib.sha256(text.encode()).digest()
        return hashlib.sha256(text.encode()).digest()
    path.parent.mkdir(parents=True, exist_ok=True)
    key = os.urandom(32)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(base64.urlsafe_b64encode(key).decode())
    try:
        tmp.chmod(0o600)
        tmp.replace(path)
    except OSError:
        path.write_text(base64.urlsafe_b64encode(key).decode())
    return key


def encrypt_value(
    value: str,
    *,
    aad: str = "",
    settings: Settings | None = None,
) -> tuple[str, str]:
    """Return ``(ciphertext_b64, nonce_b64)`` for ``value``."""
    key = _master_key(settings)
    nonce = os.urandom(12)
    cipher = AESGCM(key)
    ciphertext = cipher.encrypt(nonce, value.encode(), aad.encode() or None)
    return (
        base64.urlsafe_b64encode(ciphertext).decode(),
        base64.urlsafe_b64encode(nonce).decode(),
    )


def decrypt_value(
    ciphertext_b64: str,
    nonce_b64: str,
    *,
    aad: str = "",
    settings: Settings | None = None,
) -> str:
    key = _master_key(settings)
    nonce = base64.urlsafe_b64decode(nonce_b64)
    ciphertext = base64.urlsafe_b64decode(ciphertext_b64)
    try:
        return AESGCM(key).decrypt(nonce, ciphertext, aad.encode() or None).decode()
    except Exception as exc:
        raise ValueError("secret could not be decrypted (key rotated or tampered)") from exc


def secret_aad(secret: Secret | str, name: str | None = None) -> str:
    if isinstance(secret, Secret):
        return secret.aad or f"secret:{secret.name}"
    return f"secret:{name or secret}"


def store_secret(
    db: Session,
    *,
    name: str,
    value: str | bytes | dict[str, Any],
    kind: str = "generic",
    scopes: list[str] | None = None,
    actor_id: str = "operator",
    settings: Settings | None = None,
) -> Secret:
    """Create or rotate a named secret. The value is never logged or returned."""
    import json

    if isinstance(value, dict):
        plain = json.dumps(value, sort_keys=True)
    elif isinstance(value, bytes):
        plain = value.decode()
    else:
        plain = str(value)
    if not plain:
        raise ValueError("secret value cannot be empty")
    aad = f"secret:{name}"
    ciphertext, nonce = encrypt_value(plain, aad=aad, settings=settings)
    row = db.scalar(select(Secret).where(Secret.name == name))
    now = datetime.now(UTC)
    if row is None:
        row = Secret(
            name=name,
            kind=kind,
            ciphertext=ciphertext,
            nonce=nonce,
            key_version=1,
            aad=aad,
            scopes=list(scopes or []),
            created_by=actor_id,
        )
        db.add(row)
        db.flush()
        action = "secret.created"
    else:
        row.ciphertext = ciphertext
        row.nonce = nonce
        row.kind = kind
        row.aad = aad
        row.scopes = list(scopes or [])
        row.rotated_at = now
        row.key_version = int(row.key_version or 1) + 1
        action = "secret.rotated"
    record_audit(
        db,
        action=action,
        entity_type="secret",
        entity_id=row.id,
        actor_id=actor_id,
        payload={"name": name, "kind": kind, "scopes": scopes or []},
        created_at=now,
    )
    db.flush()
    return row


def get_secret_row(db: Session, name: str) -> Secret | None:
    return db.scalar(select(Secret).where(Secret.name == name))


def get_secret_value(
    db: Session,
    name_or_row: str | Secret,
    *,
    actor_id: str | None = None,
    settings: Settings | None = None,
) -> str:
    row = name_or_row if isinstance(name_or_row, Secret) else get_secret_row(db, name_or_row)
    if row is None:
        missing = name_or_row if isinstance(name_or_row, str) else name_or_row.name
        raise KeyError(f"secret '{missing}' not found")
    try:
        value = decrypt_value(
            row.ciphertext,
            row.nonce,
            aad=secret_aad(row),
            settings=settings,
        )
    except ValueError:
        record_audit(
            db,
            action="secret.decrypt_failed",
            entity_type="secret",
            entity_id=row.id,
            actor_id=actor_id or "system",
            payload={"name": row.name},
        )
        raise
    row.last_used_at = datetime.now(UTC)
    db.flush()
    return value


def delete_secret(db: Session, row: Secret, *, actor_id: str = "operator") -> None:
    record_audit(
        db,
        action="secret.deleted",
        entity_type="secret",
        entity_id=row.id,
        actor_id=actor_id,
        payload={"name": row.name, "kind": row.kind},
    )
    db.delete(row)
    db.flush()


def secret_payload(row: Secret) -> dict[str, Any]:
    return {
        "id": str(row.id),
        "name": row.name,
        "kind": row.kind,
        "key_version": row.key_version,
        "scopes": row.scopes or [],
        "created_by": row.created_by,
        "rotated_at": row.rotated_at.isoformat() if row.rotated_at else None,
        "last_used_at": row.last_used_at.isoformat() if row.last_used_at else None,
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
    }


__all__ = [
    "decrypt_value",
    "delete_secret",
    "encrypt_value",
    "get_secret_row",
    "get_secret_value",
    "resolve_secret_key_file",
    "secret_aad",
    "secret_payload",
    "store_secret",
]
