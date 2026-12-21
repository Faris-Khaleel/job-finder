"""Asia/Dubai schedules with idempotent, non-overlapping runs.

Recurrences are evaluated in the schedule's timezone (default Asia/Dubai) and
stored as UTC. A unique ``(schedule_id, scheduled_for)`` constraint on
``discovery_runs`` guarantees a crashed worker cannot double-fire a slot.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models import CompanyWatchlist, DiscoveryRun, Schedule
from app.services.audit import record_audit

DEFAULT_TIMEZONE = "Asia/Dubai"
SCHEDULE_KINDS = (
    "discovery",
    "watchlist",
    "expiry",
    "autopilot",
    "reconcile",
    "email_sync",
    "daily_summary",
)
WATCHLIST_PRIORITIES = ("urgent", "high", "normal", "low")
_PRIORITY_RANK = {name: index for index, name in enumerate(WATCHLIST_PRIORITIES)}
STAGE_BY_KIND = {
    "discovery": "scheduled_discovery",
    "watchlist": "watchlist_discovery",
    "expiry": "expire_jobs",
    "autopilot": "autopilot_submissions",
    "reconcile": "reconcile_submissions",
    "email_sync": "email_sync",
    "daily_summary": "daily_summary",
}

DEFAULT_SCHEDULES: tuple[dict[str, Any], ...] = (
    {
        "name": "Job discovery",
        "kind": "discovery",
        "recurrence": {"kind": "interval", "minutes": 180, "anchor": "00:00"},
        "config": {
            "job_search": True,
            "ats": True,
            "feeds": True,
            "backfill_descriptions": True,
            "max_companies": 40,
            "max_backfill": 25,
        },
    },
    {
        "name": "Priority company poll",
        "kind": "watchlist",
        "recurrence": {"kind": "interval", "minutes": 60, "anchor": "00:00"},
        "config": {"max_companies": 50},
    },
    {
        "name": "Expired cleanup",
        "kind": "expiry",
        "recurrence": {"kind": "daily", "time": "02:00"},
        "config": {},
    },
    {
        "name": "Autopilot submissions",
        "kind": "autopilot",
        "recurrence": {"kind": "interval", "minutes": 30, "anchor": "00:00"},
        "config": {"limit": 10},
    },
    {
        "name": "Reconcile uncertain submissions",
        "kind": "reconcile",
        "recurrence": {"kind": "interval", "minutes": 15, "anchor": "00:00"},
        "config": {},
    },
    {
        "name": "Email sync",
        "kind": "email_sync",
        "recurrence": {"kind": "interval", "minutes": 30, "anchor": "00:00"},
        "config": {"limit": 100},
    },
    {
        "name": "Daily summary",
        "kind": "daily_summary",
        "recurrence": {"kind": "daily", "time": "08:00"},
        "config": {},
    },
)


def _aware(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def _parse_hhmm(value: str | None, default: tuple[int, int] = (0, 0)) -> tuple[int, int]:
    if not value:
        return default
    try:
        hour, minute = str(value).split(":", 1)
        h, m = int(hour), int(minute)
        if 0 <= h <= 23 and 0 <= m <= 59:
            return h, m
    except (ValueError, TypeError):
        pass
    return default


def validate_recurrence(recurrence: dict[str, Any] | None) -> dict[str, Any]:
    """Validate and normalise a schedule recurrence (interval or daily)."""
    if not isinstance(recurrence, dict) or not recurrence:
        raise ValueError("recurrence must be an object")
    kind = str(recurrence.get("kind") or "interval").lower()
    if kind not in {"interval", "daily"}:
        raise ValueError("recurrence kind must be 'interval' or 'daily'")
    out = dict(recurrence)
    out["kind"] = kind
    if kind == "interval":
        try:
            minutes = int(recurrence.get("minutes"))
        except (TypeError, ValueError) as exc:
            raise ValueError("interval recurrence requires an integer 'minutes'") from exc
        if minutes < 5 or minutes > 24 * 60:
            raise ValueError("interval minutes must be between 5 and 1440")
        out["minutes"] = minutes
        if recurrence.get("anchor") is not None:
            anchor = str(recurrence["anchor"])
            try:
                hour_text, minute_text = anchor.split(":", 1)
                hour, minute = int(hour_text), int(minute_text)
            except (ValueError, TypeError) as exc:
                raise ValueError("anchor must be HH:MM") from exc
            if not (0 <= hour <= 23 and 0 <= minute <= 59):
                raise ValueError("anchor must be HH:MM")
            out["anchor"] = f"{hour:02d}:{minute:02d}"
    else:
        time_text = str(recurrence.get("time") or "02:00")
        try:
            hour_text, minute_text = time_text.split(":", 1)
            hour, minute = int(hour_text), int(minute_text)
        except (ValueError, TypeError) as exc:
            raise ValueError("daily recurrence requires time HH:MM") from exc
        if not (0 <= hour <= 23 and 0 <= minute <= 59):
            raise ValueError("daily recurrence requires time HH:MM")
        out["time"] = f"{hour:02d}:{minute:02d}"
    return out


def compute_next_run(
    recurrence: dict[str, Any] | None,
    timezone: str = DEFAULT_TIMEZONE,
    *,
    after: datetime | None = None,
) -> datetime | None:
    """Return the next UTC run strictly after ``after``."""
    recurrence = recurrence or {}
    after = _aware(after) or datetime.now(UTC)
    try:
        tz = ZoneInfo(timezone or DEFAULT_TIMEZONE)
    except Exception:
        tz = ZoneInfo(DEFAULT_TIMEZONE)
    local_after = after.astimezone(tz)
    kind = str(recurrence.get("kind") or "interval").lower()

    if kind == "daily":
        hour, minute = _parse_hhmm(recurrence.get("time"), (2, 0))
        candidate = local_after.replace(hour=hour, minute=minute, second=0, microsecond=0)
        if candidate <= local_after:
            candidate += timedelta(days=1)
        return candidate.astimezone(UTC)

    # interval (anchored or rolling)
    minutes = int(recurrence.get("minutes") or 60)
    if minutes <= 0:
        return None
    anchor = recurrence.get("anchor")
    if anchor:
        hour, minute = _parse_hhmm(str(anchor), (0, 0))
        local_midnight = local_after.replace(hour=0, minute=0, second=0, microsecond=0)
        anchor_today = local_midnight.replace(hour=hour, minute=minute)
        base = anchor_today if anchor_today <= local_after else anchor_today - timedelta(days=1)
        step = timedelta(minutes=minutes)
        elapsed = local_after - base
        steps = int(elapsed.total_seconds() // step.total_seconds()) + 1
        candidate = base + step * steps
        while candidate <= local_after:
            candidate += step
        return candidate.astimezone(UTC)

    return (after + timedelta(minutes=minutes)).replace(microsecond=0)


def _recompute_next(schedule: Schedule, *, after: datetime | None = None) -> datetime | None:
    if not schedule.enabled:
        return None
    return compute_next_run(
        schedule.recurrence or {},
        schedule.timezone or DEFAULT_TIMEZONE,
        after=after,
    )


def ensure_default_schedules(db: Session, *, now: datetime | None = None) -> list[Schedule]:
    """Create the default POC schedules once; returns all schedules."""
    now = now or datetime.now(UTC)
    existing = {s.name: s for s in db.scalars(select(Schedule)).all()}
    created = False
    for spec in DEFAULT_SCHEDULES:
        if spec["name"] in existing:
            continue
        schedule = Schedule(
            name=spec["name"],
            kind=spec["kind"],
            timezone=DEFAULT_TIMEZONE,
            recurrence=dict(spec["recurrence"]),
            config=dict(spec["config"]),
            enabled=True,
            next_run_at=compute_next_run(spec["recurrence"], DEFAULT_TIMEZONE, after=now),
            created_by="system",
            updated_by="system",
        )
        db.add(schedule)
        created = True
    if created:
        db.flush()
    return list(db.scalars(select(Schedule).order_by(Schedule.created_at.asc())).all())


def create_schedule(
    db: Session,
    *,
    name: str,
    kind: str,
    recurrence: dict[str, Any],
    timezone: str = DEFAULT_TIMEZONE,
    enabled: bool = True,
    config: dict[str, Any] | None = None,
    actor_id: str = "api",
    now: datetime | None = None,
) -> Schedule:
    if kind not in SCHEDULE_KINDS:
        raise ValueError(f"unknown schedule kind '{kind}'")
    if db.scalar(select(Schedule).where(Schedule.name == name)):
        raise ValueError("schedule name already exists")
    if timezone != DEFAULT_TIMEZONE:
        raise ValueError("POC schedules must use Asia/Dubai")
    recurrence = validate_recurrence(recurrence)
    now = now or datetime.now(UTC)
    schedule = Schedule(
        name=name,
        kind=kind,
        timezone=timezone,
        recurrence=dict(recurrence),
        config=dict(config or {}),
        enabled=enabled,
        paused_at=None if enabled else now,
        next_run_at=(compute_next_run(recurrence, timezone, after=now) if enabled else None),
        created_by=actor_id,
        updated_by=actor_id,
    )
    db.add(schedule)
    db.flush()
    record_audit(
        db,
        action="schedule.created",
        entity_type="schedule",
        entity_id=schedule.id,
        actor_id=actor_id,
        payload={
            "name": schedule.name,
            "kind": schedule.kind,
            "recurrence": schedule.recurrence,
            "enabled": schedule.enabled,
        },
    )
    return schedule


def update_schedule(
    db: Session,
    schedule: Schedule,
    changes: dict[str, Any],
    *,
    actor_id: str = "api",
    now: datetime | None = None,
) -> Schedule:
    now = now or datetime.now(UTC)
    applied: dict[str, Any] = {}
    if "recurrence" in changes and changes["recurrence"] is not None:
        schedule.recurrence = validate_recurrence(changes["recurrence"])
        applied["recurrence"] = schedule.recurrence
    if "config" in changes and changes["config"] is not None:
        schedule.config = dict(changes["config"])
        applied["config"] = schedule.config
    if "timezone" in changes and changes["timezone"] is not None:
        if changes["timezone"] != DEFAULT_TIMEZONE:
            raise ValueError("POC schedules must use Asia/Dubai")
        schedule.timezone = changes["timezone"]
        applied["timezone"] = schedule.timezone
    if "enabled" in changes and changes["enabled"] is not None:
        desired = bool(changes["enabled"])
        if desired != schedule.enabled or (desired and schedule.paused_at is not None):
            schedule.enabled = desired
            schedule.paused_at = None if desired else now
            applied["enabled"] = desired
    if applied:
        schedule.updated_by = actor_id
        schedule.next_run_at = _recompute_next(schedule, after=now)
        record_audit(
            db,
            action="schedule.updated",
            entity_type="schedule",
            entity_id=schedule.id,
            actor_id=actor_id,
            payload={"changes": applied},
        )
    db.flush()
    return schedule


def pause_schedule(
    db: Session, schedule: Schedule, *, actor_id: str = "api", now: datetime | None = None
) -> Schedule:
    return update_schedule(db, schedule, {"enabled": False}, actor_id=actor_id, now=now)


def resume_schedule(
    db: Session, schedule: Schedule, *, actor_id: str = "api", now: datetime | None = None
) -> Schedule:
    now = now or datetime.now(UTC)
    schedule.enabled = True
    schedule.paused_at = None
    schedule.next_run_at = _recompute_next(schedule, after=now)
    schedule.updated_by = actor_id
    record_audit(
        db,
        action="schedule.resumed",
        entity_type="schedule",
        entity_id=schedule.id,
        actor_id=actor_id,
        payload={"next_run_at": schedule.next_run_at.isoformat() if schedule.next_run_at else None},
    )
    db.flush()
    return schedule


def _active_run_for_schedule(db: Session, schedule_id: uuid.UUID) -> DiscoveryRun | None:
    return db.scalar(
        select(DiscoveryRun)
        .where(
            DiscoveryRun.schedule_id == schedule_id,
            DiscoveryRun.status.in_(["pending", "running"]),
        )
        .limit(1)
    )


def _create_scheduled_run(
    db: Session,
    schedule: Schedule,
    *,
    triggered_by: str,
    scheduled_for: datetime | None,
    actor_id: str | None = None,
) -> tuple[DiscoveryRun | None, bool]:
    from app.pipeline.runner import create_run

    stage = STAGE_BY_KIND.get(schedule.kind)
    if not stage:
        return None, False
    try:
        with db.begin_nested():
            run = create_run(
                db,
                triggered_by=triggered_by,
                start_stage=stage,
                payload=dict(schedule.config or {}),
                schedule_id=schedule.id,
                scheduled_for=scheduled_for,
                run_kind=schedule.kind,
            )
    except IntegrityError:
        return None, False
    if actor_id:
        record_audit(
            db,
            action="schedule.run_created",
            entity_type="schedule",
            entity_id=schedule.id,
            actor_id=actor_id,
            payload={
                "run_id": str(run.id),
                "triggered_by": triggered_by,
                "scheduled_for": scheduled_for.isoformat() if scheduled_for else None,
            },
        )
    return run, True


def schedule_due_runs(
    db: Session,
    *,
    now: datetime | None = None,
    limit: int = 20,
) -> list[uuid.UUID]:
    """Create runs for due schedules; idempotent and never overlapping."""
    from app.services.automation_policy import automation_halted

    now = now or datetime.now(UTC)
    if automation_halted(db):
        return []
    created: list[uuid.UUID] = []
    schedules = db.scalars(
        select(Schedule).where(Schedule.enabled.is_(True)).order_by(Schedule.created_at.asc())
    ).all()
    for schedule in schedules:
        if len(created) >= limit:
            break
        due_at = _aware(schedule.next_run_at)
        if due_at is None or due_at > now:
            continue
        if _active_run_for_schedule(db, schedule.id) is not None:
            # No overlap: leave next_run_at due so the slot runs when the
            # active run finishes.
            continue
        slot = due_at
        run, ok = _create_scheduled_run(db, schedule, triggered_by="scheduler", scheduled_for=slot)
        if not ok:
            # Slot already used (crash recovery): advance without duplicating.
            pass
        else:
            created.append(run.id)
        schedule.last_run_at = now
        next_at = compute_next_run(
            schedule.recurrence or {}, schedule.timezone or DEFAULT_TIMEZONE, after=slot
        )
        # Skip missed slots without creating catch-up storms.
        guard = 0
        while next_at is not None and next_at <= now and guard < 500:
            next_at = compute_next_run(
                schedule.recurrence or {}, schedule.timezone or DEFAULT_TIMEZONE, after=next_at
            )
            guard += 1
        schedule.next_run_at = next_at
    db.flush()
    return created


def run_schedule_now(
    db: Session,
    schedule: Schedule,
    *,
    actor_id: str = "api",
    now: datetime | None = None,
) -> DiscoveryRun:
    from app.services.automation_policy import automation_halted

    if automation_halted(db):
        raise ValueError("automation is stopped by the global emergency stop")
    now = now or datetime.now(UTC)
    if _active_run_for_schedule(db, schedule.id) is not None:
        raise ValueError("schedule already has an active run")
    run, ok = _create_scheduled_run(
        db, schedule, triggered_by="manual", scheduled_for=None, actor_id=actor_id
    )
    if not ok or run is None:
        raise ValueError("could not create run for schedule")
    schedule.last_run_at = now
    schedule.updated_by = actor_id
    db.flush()
    return run


def schedule_runs(db: Session, schedule_id: uuid.UUID, *, limit: int = 50) -> list[DiscoveryRun]:
    return list(
        db.scalars(
            select(DiscoveryRun)
            .where(DiscoveryRun.schedule_id == schedule_id)
            .order_by(DiscoveryRun.created_at.desc())
            .limit(limit)
        ).all()
    )


def watchlist_rows(db: Session) -> list[CompanyWatchlist]:
    rows = list(db.scalars(select(CompanyWatchlist)).all())
    rows.sort(
        key=lambda row: (
            _PRIORITY_RANK.get((row.priority or "normal").lower(), len(_PRIORITY_RANK)),
            row.created_at or datetime.min.replace(tzinfo=UTC),
            str(row.id),
        )
    )
    return rows
