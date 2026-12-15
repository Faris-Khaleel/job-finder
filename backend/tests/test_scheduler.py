from __future__ import annotations

from datetime import UTC, datetime, timedelta

from app.models import Campaign, DiscoveryRun, DiscoveryTask
from app.services.scheduler import is_due, next_run_at, schedule_due_campaigns


def _campaign(db, **kwargs) -> Campaign:
    defaults = dict(
        name="Nightly",
        target_country="United Arab Emirates",
        discovery_frequency="daily",
    )
    defaults.update(kwargs)
    campaign = Campaign(**defaults)
    db.add(campaign)
    db.flush()
    return campaign


def test_manual_campaigns_never_become_due() -> None:
    now = datetime.now(UTC)
    campaign = Campaign(name="Manual", discovery_frequency="manual")
    assert not is_due(campaign, now)
    assert next_run_at("manual", now) is None


def test_due_campaign_creates_one_run_and_advances_next_run(db) -> None:
    now = datetime.now(UTC)
    campaign = _campaign(db, next_run_at=now - timedelta(minutes=1))
    db.commit()

    created = schedule_due_campaigns(db, now=now)
    db.commit()
    assert len(created) == 1
    run = db.get(DiscoveryRun, created[0])
    assert run is not None
    assert run.campaign_id == campaign.id
    assert run.triggered_by == "scheduler"
    tasks = db.query(DiscoveryTask).filter_by(run_id=run.id).all()
    assert len(tasks) == 1

    db.refresh(campaign)
    assert campaign.next_run_at is not None
    assert campaign.next_run_at.replace(tzinfo=UTC) == now + timedelta(days=1)

    # Calling again at the same instant must not create a second run.
    assert schedule_due_campaigns(db, now=now) == []


def test_campaign_never_run_is_due_immediately_but_recent_run_is_not(db) -> None:
    now = datetime.now(UTC)
    fresh = _campaign(db, name="Never run")
    recent = _campaign(
        db, name="Recent", last_run_at=now - timedelta(hours=2), discovery_frequency="daily"
    )
    old = _campaign(
        db, name="Old", last_run_at=now - timedelta(days=2), discovery_frequency="daily"
    )
    db.commit()

    assert is_due(fresh, now)
    assert not is_due(recent, now)
    assert is_due(old, now)

    created = schedule_due_campaigns(db, now=now)
    assert len(created) == 2


def test_scheduler_does_not_stack_runs_for_an_in_flight_campaign(db) -> None:
    from app.models import DiscoveryRun

    now = datetime.now(UTC)
    campaign = _campaign(db, next_run_at=now - timedelta(minutes=1))
    db.flush()
    db.add(
        DiscoveryRun(
            campaign_id=campaign.id,
            status="running",
            stage="discover_companies",
            triggered_by="api",
        )
    )
    db.commit()
    assert schedule_due_campaigns(db, now=now) == []
