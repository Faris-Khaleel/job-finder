from __future__ import annotations

from datetime import UTC, datetime, timedelta

from app.enums import OutreachStatus, ReviewStatus
from app.models import Company, Evidence, Person, ProviderUsage
from app.services.retention import purge_expired


def _person(db, **kwargs):
    defaults = dict(
        full_name="Test Person",
        normalized_name="test person",
        review_status=ReviewStatus.NEEDS_REVIEW.value,
        outreach_status=OutreachStatus.NOT_ELIGIBLE.value,
        discovered_at=datetime.now(UTC),
    )
    defaults.update(kwargs)
    person = Person(**defaults)
    db.add(person)
    db.flush()
    return person


def test_purge_removes_stale_unreviewed_people_and_their_evidence(db) -> None:
    now = datetime.now(UTC)
    stale = _person(db, full_name="Stale Rose", freshness_expires_at=now - timedelta(days=1))
    fresh = _person(db, full_name="Fresh Rose", freshness_expires_at=now + timedelta(days=30))
    db.add(
        Evidence(
            entity_type="person",
            entity_id=stale.id,
            field="title",
            value="QA Manager",
            source_url="https://example.com",
        )
    )
    db.commit()

    report = purge_expired(db, now=now, retention_days=365)
    db.commit()

    assert report.people_deleted == 1
    assert report.evidence_rows_deleted == 1
    assert db.get(Person, stale.id) is None
    assert db.get(Person, fresh.id) is not None


def test_approved_people_survive_freshness_expiry_until_hard_retention(db) -> None:
    now = datetime.now(UTC)
    old_approved = _person(
        db,
        full_name="Approved Old",
        review_status=ReviewStatus.APPROVED.value,
        outreach_status=OutreachStatus.APPROVED.value,
        freshness_expires_at=now - timedelta(days=10),
        discovered_at=now - timedelta(days=400),
    )
    recently_approved = _person(
        db,
        full_name="Approved Fresh",
        review_status=ReviewStatus.APPROVED.value,
        outreach_status=OutreachStatus.APPROVED.value,
        freshness_expires_at=now - timedelta(days=10),
        discovered_at=now - timedelta(days=10),
    )
    db.commit()

    report = purge_expired(db, now=now, retention_days=365)
    db.commit()

    assert report.people_deleted == 1
    assert db.get(Person, old_approved.id) is None
    assert db.get(Person, recently_approved.id) is not None


def test_purge_keeps_suppressed_people_and_dry_run_changes_nothing(db) -> None:
    now = datetime.now(UTC)
    suppressed = _person(
        db,
        full_name="Suppressed Person",
        suppressed=True,
        freshness_expires_at=now - timedelta(days=5),
    )
    stale = _person(db, full_name="Stale Two", freshness_expires_at=now - timedelta(days=5))
    db.add(
        ProviderUsage(
            provider="searxng",
            operation="search",
            created_at=now - timedelta(days=400),
        )
    )
    db.add(
        Company(
            name="Old Co",
            normalized_name="old co",
            domain="old.example",
            status="enriched",
            freshness_expires_at=now - timedelta(days=1),
        )
    )
    db.commit()

    preview = purge_expired(db, now=now, retention_days=365, dry_run=True)
    assert preview.people_deleted == 1
    assert preview.provider_usage_deleted == 1
    assert preview.companies_marked_stale == 1
    assert db.get(Person, stale.id) is not None

    report = purge_expired(db, now=now, retention_days=365)
    db.commit()
    assert report.people_deleted == 1
    assert report.provider_usage_deleted == 1
    assert report.companies_marked_stale == 1
    assert db.get(Person, stale.id) is None
    assert db.get(Person, suppressed.id) is not None
    assert db.query(ProviderUsage).count() == 0
    assert db.query(Company).filter_by(status="stale").count() == 1


def test_suppressed_person_is_deleted_after_hard_retention_but_suppression_stays(db) -> None:
    from app.models import Campaign, CampaignContact, SuppressionEntry

    now = datetime.now(UTC)
    old = now - timedelta(days=400)
    company = Company(name="Old Co 2", normalized_name="old co 2", domain="old2.example")
    campaign = Campaign(name="Old Campaign")
    person = _person(
        db,
        full_name="Suppressed Old",
        suppressed=True,
        discovered_at=old,
        freshness_expires_at=now - timedelta(days=300),
    )
    db.add_all(
        [
            company,
            campaign,
            SuppressionEntry(
                type="person", value="Suppressed Old", normalized_value="suppressed old"
            ),
        ]
    )
    db.flush()
    db.add(CampaignContact(campaign_id=campaign.id, person_id=person.id, company_id=company.id))
    db.commit()
    report = purge_expired(db, now=now, retention_days=365)
    db.commit()
    assert report.people_deleted == 1
    assert db.get(Person, person.id) is None
    assert db.query(SuppressionEntry).count() == 1
    assert db.query(CampaignContact).count() == 0
