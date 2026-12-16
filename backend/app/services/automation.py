"""Periodic maintenance: freshness expiry, follow-up state and summaries.

The worker calls this on its maintenance tick. Everything here is idempotent
so a crashed worker can safely retry the same tick: expired rows are skipped
once inactive, follow-up transitions only fire once, and the last summary is
stored in ``app_settings`` for observability/dashboard use.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from sqlalchemy.orm import Session

from app.config import Settings, get_settings
from app.models import AppSetting, JobApplication
from app.services.applications import (
    FOLLOWUP_EXCLUDED_STATUSES,
    expire_applications_for_inactive_jobs,
    list_pending_followups,
    mark_due_followups,
)
from app.services.jobs import expire_stale_jobs

MAINTENANCE_SUMMARY_KEY = "maintenance:last_run"


def run_maintenance(
    db: Session,
    *,
    now: datetime | None = None,
    settings: Settings | None = None,
    store_summary: bool = True,
    created_by: str = "system",
) -> dict[str, Any]:
    now = now or datetime.now(UTC)
    settings = settings or get_settings()
    job_stats = expire_stale_jobs(
        db, now=now, freshness_days=settings.job_freshness_days
    )
    expired_applications = expire_applications_for_inactive_jobs(
        db, now=now, created_by=created_by
    )
    followups_marked = mark_due_followups(db, now=now, created_by=created_by)
    pending = list_pending_followups(db, now=now, limit=500)
    summary: dict[str, Any] = {
        "ran_at": now.isoformat(),
        "expired_jobs": int(job_stats.get("expired_jobs", 0)),
        "expired_sources": int(job_stats.get("expired_sources", 0)),
        "expired_applications": expired_applications,
        "followups_marked": followups_marked,
        "pending_followups": len(pending),
        "pending_followup_ids": [str(app.id) for app in pending[:100]],
    }
    if store_summary:
        row = db.get(AppSetting, MAINTENANCE_SUMMARY_KEY)
        if row is None:
            row = AppSetting(key=MAINTENANCE_SUMMARY_KEY, value=summary)
            db.add(row)
        else:
            row.value = summary
        db.flush()
    return summary


def last_maintenance_summary(db: Session) -> dict[str, Any] | None:
    row = db.get(AppSetting, MAINTENANCE_SUMMARY_KEY)
    return dict(row.value) if row and row.value else None


def application_pipeline_counts(db: Session) -> dict[str, int]:
    from sqlalchemy import func, select

    rows = db.execute(
        select(JobApplication.status, func.count(JobApplication.id)).group_by(
            JobApplication.status
        )
    ).all()
    return {str(status): int(count) for status, count in rows}


__all__ = [
    "FOLLOWUP_EXCLUDED_STATUSES",
    "MAINTENANCE_SUMMARY_KEY",
    "application_pipeline_counts",
    "last_maintenance_summary",
    "run_maintenance",
]
