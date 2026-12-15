"""Campaign scheduler.

Campaigns with a non-manual ``discovery_frequency`` become due when
``next_run_at`` passes (or, on first sight, when they have never run or their
last run is older than the interval). The worker calls
``schedule_due_campaigns`` on its maintenance tick; creating the run only
enqueues tasks, the worker executes them like any other run.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from app.models import Campaign, DiscoveryRun

FREQUENCY_INTERVALS: dict[str, timedelta] = {
    "hourly": timedelta(hours=1),
    "daily": timedelta(days=1),
    "weekly": timedelta(days=7),
    "monthly": timedelta(days=30),
}


def utcnow() -> datetime:
    return datetime.now(UTC)


def frequency_interval(frequency: str | None) -> timedelta | None:
    return FREQUENCY_INTERVALS.get((frequency or "").strip().lower())


def next_run_at(frequency: str, now: datetime) -> datetime | None:
    interval = frequency_interval(frequency)
    return now + interval if interval else None


def _as_aware(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def is_due(campaign: Campaign, now: datetime) -> bool:
    interval = frequency_interval(campaign.discovery_frequency)
    if interval is None:
        return False
    if campaign.next_run_at is not None:
        return _as_aware(campaign.next_run_at) <= now
    if campaign.last_run_at is not None:
        return _as_aware(campaign.last_run_at) + interval <= now
    return True


def schedule_due_campaigns(db: Session, *, now: datetime | None = None, limit: int = 20) -> list:
    """Create runs for due campaigns and advance their ``next_run_at``."""
    from app.pipeline.runner import create_run

    now = now or utcnow()
    created = []
    stmt = select(Campaign).where(Campaign.status == "active").order_by(Campaign.created_at)
    try:
        # Claim due campaigns one worker at a time on PostgreSQL.
        campaigns = db.scalars(stmt.with_for_update(skip_locked=True)).all()
    except (OperationalError, NotImplementedError):
        campaigns = db.scalars(stmt).all()
    for campaign in campaigns:
        if len(created) >= limit:
            break
        if not is_due(campaign, now):
            continue
        active_run = db.scalar(
            select(DiscoveryRun.id)
            .where(
                DiscoveryRun.campaign_id == campaign.id,
                DiscoveryRun.status.in_(["pending", "running"]),
            )
            .limit(1)
        )
        if active_run:
            # Never stack a second run while one is still in flight.
            continue
        run = create_run(db, campaign_id=campaign.id, triggered_by="scheduler")
        campaign.next_run_at = next_run_at(campaign.discovery_frequency, now)
        created.append(run.id)
    db.flush()
    return created
