from __future__ import annotations

from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import Settings
from app.models import (
    ApplicationEvent,
    AppSetting,
    Company,
    JobApplication,
    JobOpening,
    JobSource,
    Person,
)
from app.services.applications import create_application
from app.services.automation import (
    MAINTENANCE_SUMMARY_KEY,
    application_pipeline_counts,
    last_maintenance_summary,
    run_maintenance,
)

NOW = datetime(2026, 12, 17, 9, 0, tzinfo=UTC)


def _company(db: Session, name: str = "Acme") -> Company:
    company = Company(
        name=name,
        normalized_name=name.lower(),
        domain=f"{name.lower()}.ae",
        review_status="approved",
    )
    db.add(company)
    db.flush()
    return company


def _job(db: Session, company: Company, **overrides) -> JobOpening:
    base = dict(
        company_id=company.id,
        title="QA Automation Engineer",
        url=f"https://www.bayt.com/en/uae/jobs/{company.name.lower()}-qa/",
        provider="jobspy",
        board="bayt",
        external_id="qa-1",
        is_active=True,
        last_seen_at=NOW,
        posted_at=NOW - timedelta(days=1),
    )
    base.update(overrides)
    job = JobOpening(**base)
    db.add(job)
    db.flush()
    return job


def test_maintenance_expires_jobs_and_applications_and_marks_followups(db: Session) -> None:
    company = _company(db)
    fresh = _job(db, company)
    stale = _job(
        db,
        company,
        external_id="stale",
        url="https://www.bayt.com/en/uae/jobs/stale/",
        title="Old SDET",
        last_seen_at=NOW - timedelta(days=30),
    )
    db.add(
        JobSource(
            job_id=fresh.id,
            provider="jobspy",
            board="bayt",
            external_id="qa-1",
            url=fresh.url,
            title=fresh.title,
            last_seen_at=NOW - timedelta(days=30),
            is_active=True,
        )
    )
    db.add(
        JobSource(
            job_id=fresh.id,
            provider="jobspy",
            board="bayt",
            external_id="qa-2",
            url="https://www.bayt.com/en/uae/jobs/qa-2/",
            title=fresh.title,
            last_seen_at=NOW,
            is_active=True,
        )
    )
    db.flush()

    due_app = create_application(
        db,
        job=fresh,
        status="applied",
        applied_at=NOW - timedelta(days=4),
        follow_up_at=NOW - timedelta(days=1),
        occurred_at=NOW - timedelta(days=4),
    )
    future_app = create_application(
        db, job=stale, status="shortlisted", occurred_at=NOW - timedelta(days=2)
    )
    db.flush()

    settings = Settings(_env_file=None, job_freshness_days=14)
    summary = run_maintenance(db, now=NOW, settings=settings)
    assert summary["expired_jobs"] == 1
    assert summary["expired_sources"] == 1
    assert summary["expired_applications"] == 1
    assert summary["followups_marked"] == 1
    assert summary["pending_followups"] == 1
    assert summary["pending_followup_ids"] == [str(due_app.id)]

    assert fresh.is_active is True
    assert stale.is_active is False
    assert due_app.status == "follow_up_required"
    assert future_app.status == "expired"
    assert future_app.closed_at is not None
    events = db.scalars(
        select(ApplicationEvent).where(ApplicationEvent.application_id == due_app.id)
    ).all()
    assert [event.kind for event in events] == ["created", "status_change"]
    assert events[-1].to_status == "follow_up_required"
    assert events[-1].created_by == "system"
    stored = db.get(AppSetting, MAINTENANCE_SUMMARY_KEY)
    assert stored is not None
    assert stored.value["expired_jobs"] == 1
    assert last_maintenance_summary(db)["pending_followups"] == 1
    assert application_pipeline_counts(db) == {"follow_up_required": 1, "expired": 1}

    # A second tick is idempotent: nothing new expires or changes status.
    again = run_maintenance(db, now=NOW + timedelta(hours=1), settings=settings)
    assert again["expired_jobs"] == 0
    assert again["expired_sources"] == 0
    assert again["expired_applications"] == 0
    assert again["followups_marked"] == 0
    assert again["pending_followups"] == 1
    assert last_maintenance_summary(db)["ran_at"] == (NOW + timedelta(hours=1)).isoformat()
    assert db.scalars(select(JobApplication)).all().__len__() == 2
    assert db.scalars(select(Person)).all() == []


def test_maintenance_does_not_touch_suppressed_followup_statuses(db: Session) -> None:
    company = _company(db, name="Beta")
    job = _job(
        db,
        company,
        url="https://www.bayt.com/en/uae/jobs/beta-qa/",
        external_id="beta-1",
    )
    interview = create_application(
        db,
        job=job,
        status="interview_scheduled",
        interview_at=NOW + timedelta(days=1),
        follow_up_at=NOW - timedelta(hours=1),
        occurred_at=NOW - timedelta(days=1),
    )
    rejected_job = _job(
        db,
        company,
        url="https://www.bayt.com/en/uae/jobs/beta-qa-2/",
        external_id="beta-2",
    )
    rejected = create_application(
        db,
        job=rejected_job,
        status="rejected",
        follow_up_at=NOW - timedelta(days=1),
        occurred_at=NOW - timedelta(days=3),
    )
    summary = run_maintenance(db, now=NOW, settings=Settings(_env_file=None, job_freshness_days=14))
    assert interview.status == "follow_up_required"
    assert rejected.status == "rejected"
    assert summary["followups_marked"] == 1
    assert summary["pending_followups"] == 1
