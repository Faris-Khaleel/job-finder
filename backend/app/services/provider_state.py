"""Per-provider circuit breaker backed by ``provider_state``.

A provider that fails ``threshold`` consecutive times opens its circuit for
``cooldown`` seconds; discovery skips it until then (half-open trial after).
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import ProviderState

DEFAULT_FAILURE_THRESHOLD = 3
DEFAULT_COOLDOWN_SECONDS = 15 * 60


def _aware(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def get_provider_state(db: Session, provider: str) -> ProviderState:
    state = db.scalar(select(ProviderState).where(ProviderState.provider == provider))
    if state is None:
        state = ProviderState(provider=provider, status="unknown")
        db.add(state)
        db.flush()
    return state


def record_provider_success(
    db: Session, provider: str, *, now: datetime | None = None
) -> ProviderState:
    now = now or datetime.now(UTC)
    state = get_provider_state(db, provider)
    state.status = "healthy"
    state.last_success_at = now
    state.consecutive_failures = 0
    state.circuit_open_until = None
    state.last_error = None
    db.flush()
    return state


def record_provider_failure(
    db: Session,
    provider: str,
    error: str,
    *,
    now: datetime | None = None,
    threshold: int = DEFAULT_FAILURE_THRESHOLD,
    cooldown_seconds: int = DEFAULT_COOLDOWN_SECONDS,
) -> ProviderState:
    now = now or datetime.now(UTC)
    state = get_provider_state(db, provider)
    state.status = "degraded"
    state.last_error_at = now
    state.last_error = error[:1000]
    state.consecutive_failures = int(state.consecutive_failures or 0) + 1
    if state.consecutive_failures >= threshold:
        state.circuit_open_until = now + timedelta(seconds=cooldown_seconds)
        state.status = "circuit_open"
    db.flush()
    return state


def is_circuit_open(db: Session, provider: str, *, now: datetime | None = None) -> bool:
    now = now or datetime.now(UTC)
    state = db.scalar(select(ProviderState).where(ProviderState.provider == provider))
    if state is None:
        return False
    until = _aware(state.circuit_open_until)
    return bool(until and until > now)


def provider_state_payload(state: ProviderState) -> dict:
    return {
        "provider": state.provider,
        "status": state.status,
        "last_success_at": state.last_success_at.isoformat() if state.last_success_at else None,
        "last_error_at": state.last_error_at.isoformat() if state.last_error_at else None,
        "last_error": state.last_error,
        "consecutive_failures": state.consecutive_failures,
        "circuit_open_until": (
            state.circuit_open_until.isoformat() if state.circuit_open_until else None
        ),
        "updated_at": state.updated_at.isoformat() if state.updated_at else None,
    }
