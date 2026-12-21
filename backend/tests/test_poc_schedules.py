from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Company, CompanyWatchlist, DiscoveryRun, DiscoveryTask
from app.services.automation_policy import set_emergency_stop
from app.services.schedules import (
    DEFAULT_TIMEZONE,
    compute_next_run,
    create_schedule,
    ensure_default_schedules,
    pause_schedule,
    resume_schedule,
    run_schedule_now,
    schedule_due_runs,
    update_schedule,
    validate_recurrence,
    watchlist_rows,
)

NOW = datetime(2026, 12, 21, 9, 0, tzinfo=UTC)  # 13:00 in Asia/Dubai


def _utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def test_default_schedules_are_asia_dubai_and_seven_kinds(db: Session) -> None:
    schedules = ensure_default_schedules(db, now=NOW)
    assert len(schedules) == 7
    by_kind = {schedule.kind: schedule for schedule in schedules}
    assert set(by_kind) == {
        "discovery",
        "watchlist",
        "expiry",
        "autopilot",
        "reconcile",
        "email_sync",
        "daily_summary",
    }
    for schedule in schedules:
        assert schedule.timezone == DEFAULT_TIMEZONE == "Asia/Dubai"
        assert schedule.enabled is True
        assert schedule.next_run_at is not None
    assert by_kind["discovery"].recurrence == {
        "kind": "interval",
        "minutes": 180,
        "anchor": "00:00",
    }
    assert by_kind["watchlist"].recurrence == {
        "kind": "interval",
        "minutes": 60,
        "anchor": "00:00",
    }
    assert by_kind["expiry"].recurrence == {"kind": "daily", "time": "02:00"}
    assert by_kind["reconcile"].recurrence["minutes"] == 15
    assert by_kind["autopilot"].recurrence["minutes"] == 30
    assert by_kind["email_sync"].recurrence["minutes"] == 30
    assert by_kind["daily_summary"].recurrence == {"kind": "daily", "time": "08:00"}
    # 13:00 Dubai anchored on 00:00 every 180 min -> 15:00 Dubai = 11:00 UTC.
    assert _utc(by_kind["discovery"].next_run_at) == datetime(2026, 12, 21, 11, 0, tzinfo=UTC)
    # 13:00 Dubai hourly -> 14:00 Dubai = 10:00 UTC.
    assert _utc(by_kind["watchlist"].next_run_at) == datetime(2026, 12, 21, 10, 0, tzinfo=UTC)
    # 02:00 Dubai next day = 2026-12-21 22:00 UTC.
    assert _utc(by_kind["expiry"].next_run_at) == datetime(2026, 12, 21, 22, 0, tzinfo=UTC)
    # 08:00 Dubai next day = 2026-12-22 04:00 UTC.
    assert _utc(by_kind["daily_summary"].next_run_at) == datetime(2026, 12, 22, 4, 0, tzinfo=UTC)
    # Calling again is idempotent.
    assert len(ensure_default_schedules(db, now=NOW + timedelta(hours=1))) == 7


def test_daily_recurrence_crosses_dubai_midnight_correctly() -> None:
    # 01:30 Dubai on Dec 22 is 21:30 UTC on Dec 21; next 02:00 Dubai is 22:00 UTC.
    after = datetime(2026, 12, 21, 21, 30, tzinfo=UTC)
    nxt = compute_next_run({"kind": "daily", "time": "02:00"}, "Asia/Dubai", after=after)
    assert nxt == datetime(2026, 12, 21, 22, 0, tzinfo=UTC)
    # Exactly at 02:00 Dubai the next run is strictly after.
    at = datetime(2026, 12, 21, 22, 0, tzinfo=UTC)
    assert compute_next_run({"kind": "daily", "time": "02:00"}, "Asia/Dubai", after=at) == datetime(
        2026, 12, 22, 22, 0, tzinfo=UTC
    )


def test_rolling_interval_and_anchored_interval() -> None:
    rolling = compute_next_run({"kind": "interval", "minutes": 45}, after=NOW)
    assert rolling == datetime(2026, 12, 21, 9, 45, tzinfo=UTC)
    # 09:30 UTC = 13:30 Dubai; anchor 00:00, 180 min -> 15:00 Dubai = 11:00 UTC.
    anchored = compute_next_run(
        {"kind": "interval", "minutes": 180, "anchor": "00:00"},
        "Asia/Dubai",
        after=datetime(2026, 12, 21, 9, 30, tzinfo=UTC),
    )
    assert anchored == datetime(2026, 12, 21, 11, 0, tzinfo=UTC)


def test_recurrence_validation_rejects_bad_input() -> None:
    with pytest.raises(ValueError):
        validate_recurrence({})
    with pytest.raises(ValueError):
        validate_recurrence({"kind": "weekly"})
    with pytest.raises(ValueError):
        validate_recurrence({"kind": "interval", "minutes": 1})
    with pytest.raises(ValueError):
        validate_recurrence({"kind": "interval", "minutes": 2000})
    with pytest.raises(ValueError):
        validate_recurrence({"kind": "interval", "minutes": 60, "anchor": "25:00"})
    with pytest.raises(ValueError):
        validate_recurrence({"kind": "daily", "time": "noon"})
    assert validate_recurrence({"kind": "daily", "time": "2:5"})["time"] == "02:05"
    assert validate_recurrence({"kind": "interval", "minutes": 60})["minutes"] == 60


def test_create_schedule_enforces_timezone_and_unique_name(db: Session) -> None:
    schedule = create_schedule(
        db,
        name="Nightly discovery",
        kind="discovery",
        recurrence={"kind": "daily", "time": "03:30"},
        now=NOW,
    )
    assert schedule.timezone == "Asia/Dubai"
    assert schedule.next_run_at == datetime(2026, 12, 21, 23, 30, tzinfo=UTC)
    with pytest.raises(ValueError):
        create_schedule(
            db,
            name="Nightly discovery",
            kind="discovery",
            recurrence={"kind": "interval", "minutes": 60},
            now=NOW,
        )
    with pytest.raises(ValueError):
        create_schedule(
            db,
            name="Wrong tz",
            kind="discovery",
            recurrence={"kind": "interval", "minutes": 60},
            timezone="UTC",
            now=NOW,
        )
    with pytest.raises(ValueError):
        create_schedule(
            db,
            name="Bad kind",
            kind="outreach",
            recurrence={"kind": "interval", "minutes": 60},
            now=NOW,
        )


def test_due_run_creation_is_idempotent_and_non_overlapping(db: Session) -> None:
    schedules = ensure_default_schedules(db, now=NOW)
    discovery = next(s for s in schedules if s.kind == "discovery")
    discovery.next_run_at = NOW - timedelta(minutes=10)
    db.flush()

    created = schedule_due_runs(db, now=NOW)
    assert len(created) == 1
    run = db.get(DiscoveryRun, created[0])
    assert run.schedule_id == discovery.id
    assert _utc(run.scheduled_for) == NOW - timedelta(minutes=10)
    assert run.run_kind == "discovery"
    assert run.triggered_by == "scheduler"
    task = db.scalar(select(DiscoveryTask).where(DiscoveryTask.run_id == run.id))
    assert task.stage == "scheduled_discovery"
    # Next slot is recomputed strictly after the previous slot.
    assert _utc(discovery.next_run_at) > NOW

    # Same timestamp again: nothing due, nothing duplicated.
    assert schedule_due_runs(db, now=NOW) == []

    # Even if next_run_at is forced to the same due slot, the unique
    # (schedule_id, scheduled_for) slot prevents a duplicate run.
    slot = run.scheduled_for
    discovery.next_run_at = slot
    db.flush()
    assert schedule_due_runs(db, now=NOW) == []
    assert (
        db.scalar(
            select(DiscoveryRun).where(
                DiscoveryRun.schedule_id == discovery.id,
                DiscoveryRun.scheduled_for == slot,
            )
        ).id
        == run.id
    )


def test_active_run_blocks_overlap_and_preserves_due_slot(db: Session) -> None:
    schedules = ensure_default_schedules(db, now=NOW)
    discovery = next(s for s in schedules if s.kind == "discovery")
    due_at = NOW - timedelta(minutes=5)
    discovery.next_run_at = due_at
    active = DiscoveryRun(
        status="running",
        stage="scheduled_discovery",
        schedule_id=discovery.id,
        run_kind="discovery",
    )
    db.add(active)
    db.flush()
    assert schedule_due_runs(db, now=NOW) == []
    assert _utc(discovery.next_run_at) == due_at
    # Finishing the active run allows the due slot to fire once.
    active.status = "completed"
    db.flush()
    created = schedule_due_runs(db, now=NOW)
    assert len(created) == 1
    assert created[0] != active.id
    assert _utc(discovery.next_run_at) > NOW


def test_missed_slots_are_skipped_without_catch_up_storm(db: Session) -> None:
    schedules = ensure_default_schedules(db, now=NOW)
    discovery = next(s for s in schedules if s.kind == "discovery")
    discovery.next_run_at = NOW - timedelta(days=1)
    db.flush()
    created = schedule_due_runs(db, now=NOW)
    assert len(created) == 1
    assert _utc(discovery.next_run_at) > NOW
    assert db.get(DiscoveryRun, created[0]) is not None
    assert len(db.scalars(select(DiscoveryRun)).all()) == 1


def test_pause_resume_and_update_schedule(db: Session) -> None:
    schedules = ensure_default_schedules(db, now=NOW)
    discovery = next(s for s in schedules if s.kind == "discovery")
    discovery.next_run_at = NOW - timedelta(minutes=1)
    db.flush()

    pause_schedule(db, discovery, actor_id="tester", now=NOW)
    assert discovery.enabled is False
    assert discovery.paused_at == NOW
    assert discovery.next_run_at is None
    assert schedule_due_runs(db, now=NOW) == []

    later = NOW + timedelta(minutes=30)
    resume_schedule(db, discovery, actor_id="tester", now=later)
    assert discovery.enabled is True
    assert discovery.paused_at is None
    assert discovery.next_run_at is not None
    assert _utc(discovery.next_run_at) > later

    updated = update_schedule(
        db,
        discovery,
        {"recurrence": {"kind": "interval", "minutes": 120}, "enabled": False},
        actor_id="tester",
        now=later,
    )
    assert updated.recurrence["minutes"] == 120
    assert updated.enabled is False
    assert updated.next_run_at is None


def test_run_now_is_manual_and_rejects_active_or_stopped(db: Session) -> None:
    schedules = ensure_default_schedules(db, now=NOW)
    watchlist = next(s for s in schedules if s.kind == "watchlist")
    run = run_schedule_now(db, watchlist, actor_id="operator", now=NOW)
    assert run.triggered_by == "manual"
    assert run.scheduled_for is None
    assert run.schedule_id == watchlist.id
    assert run.stage == "watchlist_discovery"

    with pytest.raises(ValueError):
        run_schedule_now(db, watchlist, actor_id="operator", now=NOW)

    run.status = "completed"
    db.flush()
    set_emergency_stop(db, True, actor_id="operator", reason="kill switch")
    with pytest.raises(ValueError):
        run_schedule_now(db, watchlist, actor_id="operator", now=NOW)
    watchlist.next_run_at = NOW - timedelta(minutes=1)
    db.flush()
    assert schedule_due_runs(db, now=NOW) == []


def test_watchlist_rows_sort_by_priority_then_age(db: Session) -> None:
    rows: list[Company] = []
    for name in ["LowCo", "UrgentCo", "NormalCo", "HighCo"]:
        company = Company(
            name=name,
            normalized_name=name.lower(),
            domain=f"{name.lower()}.ae",
            review_status="approved",
        )
        db.add(company)
        db.flush()
        rows.append(company)
    early = NOW - timedelta(hours=2)
    entries = [
        CompanyWatchlist(company_id=rows[0].id, priority="low", created_at=NOW),
        CompanyWatchlist(company_id=rows[1].id, priority="urgent", created_at=NOW),
        CompanyWatchlist(company_id=rows[2].id, priority="normal", created_at=early),
        CompanyWatchlist(company_id=rows[3].id, priority="high", created_at=NOW),
    ]
    db.add_all(entries)
    db.flush()
    ordered = watchlist_rows(db)
    assert [row.priority for row in ordered] == ["urgent", "high", "normal", "low"]
    assert [row.company_id for row in ordered] == [
        rows[1].id,
        rows[3].id,
        rows[2].id,
        rows[0].id,
    ]
