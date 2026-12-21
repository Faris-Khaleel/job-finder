from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import (
    AppSetting,
    Company,
    CompanyWatchlist,
    JobOpening,
    ProviderState,
)
from app.pipeline.stages import (
    StageResult,
    stage_scheduled_discovery,
    stage_watchlist_discovery,
)
from app.services.automation_policy import set_emergency_stop
from app.services.schedules import watchlist_rows

NOW = datetime.now(UTC)
RSS = """<?xml version="1.0"?>
<rss version="2.0"><channel>
  <item><title>QA Automation Engineer</title><link>https://acme.ae/jobs/qa-1</link>
    <description>Python Playwright automation in Dubai.</description><guid>qa-1</guid></item>
</channel></rss>"""


def _company(db: Session, name: str = "Acme", **overrides) -> Company:
    base = dict(
        name=name,
        normalized_name=name.lower(),
        domain=f"{name.lower()}.ae",
        website_url=f"https://{name.lower()}.ae",
        careers_url=f"https://{name.lower()}.ae/careers",
        review_status="approved",
    )
    base.update(overrides)
    company = Company(**base)
    db.add(company)
    db.flush()
    return company


def test_scheduled_discovery_halted_by_emergency_stop(db: Session) -> None:
    set_emergency_stop(db, True, actor_id="tester", reason="test")
    providers = SimpleNamespace(settings=None)
    task = SimpleNamespace(payload={"job_search": False, "ats": False, "feeds": False})
    result = stage_scheduled_discovery(db, providers, task)
    assert result.stats == {"halted": True}
    assert result.next_tasks == []


def test_scheduled_discovery_polls_configured_feeds_and_enqueues_scoring(db: Session) -> None:
    db.add(
        AppSetting(
            key="job_feeds",
            value={"feeds": [{"url": "https://acme.ae/jobs.rss", "company_name": "Acme"}]},
        )
    )
    db.flush()
    providers = SimpleNamespace(
        settings=None,
        feed_fetcher=lambda url: (
            200,
            RSS,
            "application/rss+xml",
            url,
        ),
    )
    task = SimpleNamespace(
        payload={
            "job_search": False,
            "ats": False,
            "feeds": True,
            "backfill_descriptions": False,
        }
    )
    result = stage_scheduled_discovery(db, providers, task)
    assert result.stats["feeds"] == 1
    assert result.stats["feeds_ok"] == 1
    assert result.stats["jobs_new"] == 1
    assert result.stats["duplicates_prevented"] == 0
    assert any(run["stage"] == "score_jobs" for run in result.next_tasks)

    job = db.scalar(select(JobOpening))
    assert job is not None
    assert job.provider == "feed"
    assert job.title == "QA Automation Engineer"
    state = db.scalar(select(ProviderState).where(ProviderState.provider == "feed"))
    assert state is not None
    assert state.status == "healthy"
    assert state.last_success_at is not None


def test_scheduled_discovery_records_failed_feeds_honestly(db: Session) -> None:
    db.add(
        AppSetting(
            key="job_feeds",
            value={"feeds": [{"url": "https://acme.ae/jobs.rss", "company_name": "Acme"}]},
        )
    )
    db.flush()
    providers = SimpleNamespace(
        settings=None,
        feed_fetcher=lambda url: (503, "", "text/plain", url),
    )
    task = SimpleNamespace(
        payload={
            "job_search": False,
            "ats": False,
            "feeds": True,
            "backfill_descriptions": False,
        }
    )
    result = stage_scheduled_discovery(db, providers, task)
    assert result.stats["feeds"] == 1
    assert result.stats["feeds_failed"] == 1
    assert result.stats["feeds_ok"] == 0
    assert result.stats["jobs_new"] == 0
    assert result.stats["errors"]
    assert result.next_tasks == []
    assert db.scalars(select(JobOpening)).all() == []
    state = db.scalar(select(ProviderState).where(ProviderState.provider == "feed"))
    assert state is not None
    assert state.consecutive_failures == 1
    assert state.status == "degraded"


def test_watchlist_discovery_enforces_interval_and_queues_scoring(
    db: Session, monkeypatch
) -> None:
    company = _company(db, "Acme")
    row = CompanyWatchlist(
        company_id=company.id,
        priority="high",
        enabled=True,
        check_interval_minutes=60,
    )
    db.add(row)
    db.flush()

    calls: list[str] = []

    def fake_discover_jobs(db_, providers_, task):
        calls.append(str(task.company_id))
        return StageResult(
            stats={"jobs": 2, "new": 1, "duplicates_prevented": 1, "deactivated": 0}
        )

    monkeypatch.setattr("app.pipeline.stages.stage_discover_jobs", fake_discover_jobs)
    providers = SimpleNamespace(settings=None)
    task = SimpleNamespace(payload={"max_companies": 10, "profile_id": "profile-1"})
    result = stage_watchlist_discovery(db, providers, task)
    assert result.stats["watchlist"] == 1
    assert result.stats["due"] == 1
    assert result.stats["checked"] == 1
    assert result.stats["jobs_seen"] == 2
    assert result.stats["jobs_new"] == 1
    assert result.stats["jobs_merged"] == 1
    assert result.stats["duplicates_prevented"] == 1
    assert result.next_tasks == [{"stage": "score_jobs", "payload": {"profile_id": "profile-1"}}]
    assert len(calls) == 1
    refreshed = watchlist_rows(db)[0]
    assert refreshed.last_checked_at is not None

    # Same tick again: interval not elapsed, so the company is skipped.
    second = stage_watchlist_discovery(db, providers, task)
    assert second.stats["skipped_interval"] == 1
    assert second.stats["checked"] == 0
    assert second.next_tasks == []

    # After the interval passes it is polled again.
    row.last_checked_at = NOW - timedelta(minutes=61)
    db.flush()
    third = stage_watchlist_discovery(db, providers, task)
    assert third.stats["checked"] == 1
    assert len(calls) == 2


def test_watchlist_discovery_ignores_paused_rows_and_halted_state(db: Session, monkeypatch) -> None:
    company = _company(db, "Acme")
    db.add(
        CompanyWatchlist(
            company_id=company.id,
            priority="urgent",
            enabled=False,
            check_interval_minutes=60,
        )
    )
    db.flush()
    providers = SimpleNamespace(settings=None)
    task = SimpleNamespace(payload={})
    result = stage_watchlist_discovery(db, providers, task)
    assert result.stats["watchlist"] == 0
    assert result.stats["checked"] == 0

    set_emergency_stop(db, True, actor_id="tester", reason="test")
    halted = stage_watchlist_discovery(db, providers, task)
    assert halted.stats == {"halted": True}
