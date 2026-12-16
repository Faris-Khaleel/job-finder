from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Campaign, CampaignCompany, JobOpening, JobSource
from app.providers.base import JobRecord
from app.services.dedupe import find_or_create_company
from app.services.jobs import (
    canonicalize_job_url,
    derive_company_domain,
    expire_stale_jobs,
    ingest_job_record,
    job_fields_from_record,
    normalize_employment_type,
    normalize_workplace,
)


def _record(**overrides) -> JobRecord:
    base = dict(
        title="QA Automation Engineer",
        url="https://www.bayt.com/en/uae/jobs/qa-automation-engineer-123/",
        location="Dubai, UAE",
        company_name="Acme Labs",
        provider="jobspy",
        board="bayt",
        external_id="bayt-123",
        company_domain=None,
        company_url="https://acme.ae",
        apply_url="https://acme.ae/careers/123",
        description="Own API and UI automation.",
        workplace_type="Hybrid",
        employment_type="fulltime",
        salary_min=30000.0,
        salary_max=20000.0,
        salary_currency="AED",
        salary_interval="monthly",
        skills=["Python", "Playwright", "python"],
        experience_range="3-5 years",
        posted_at=datetime(2026, 12, 15, tzinfo=UTC),
        source="jobspy:bayt",
        raw={"jobspy": {"id": "bayt-123"}},
    )
    base.update(overrides)
    return JobRecord(**base)


def test_job_fields_normalise_and_preserve_unknowns() -> None:
    fields = job_fields_from_record(_record())
    assert fields["title"] == "QA Automation Engineer"
    assert fields["provider"] == "jobspy"
    assert fields["board"] == "bayt"
    assert fields["external_id"] == "bayt-123"
    assert fields["location_city"] == "Dubai"
    assert fields["location_country"] == "United Arab Emirates"
    assert fields["workplace_type"] == "hybrid"
    assert fields["employment_type"] == "full-time"
    assert fields["salary_min"] == 20000.0
    assert fields["salary_max"] == 30000.0
    assert fields["skills"] == ["Python", "Playwright"]
    assert fields["department"] == "quality_assurance"
    assert fields["posted_at"] == datetime(2026, 12, 15, tzinfo=UTC)
    with pytest.raises(ValueError):
        job_fields_from_record(_record(title=" "))
    with pytest.raises(ValueError):
        job_fields_from_record(_record(url="   "))
    sparse = job_fields_from_record(
        JobRecord(title="SDET", url="https://example.com/jobs/9", location=None)
    )
    assert sparse["provider"] == "unknown"
    assert sparse["location_city"] is None
    assert sparse["location_country"] is None
    assert sparse["salary_min"] is None
    assert sparse["skills"] is None


def test_normalize_helpers() -> None:
    assert normalize_workplace("Work From Home") == "remote"
    assert normalize_workplace("on-site") == "onsite"
    assert normalize_workplace("Hybrid working") == "hybrid"
    assert normalize_employment_type("Full-time") == "full-time"
    assert normalize_employment_type("intern") == "internship"
    assert normalize_employment_type("Permanent") == "Permanent"
    assert normalize_employment_type(None) is None


def test_canonicalize_job_url_keeps_identity_query_and_strips_tracking() -> None:
    url = "https://WWW.Bayt.com/en/jobs/123//?jk=abc&utm_source=newsletter"
    out = canonicalize_job_url(url)
    assert out == "https://bayt.com/en/jobs/123?jk=abc"
    assert canonicalize_job_url("") is None


def test_derive_company_domain_ignores_job_boards_and_news_hosts() -> None:
    assert derive_company_domain(None, "https://www.bayt.com/en/uae/companies/acme/") is None
    assert derive_company_domain(None, "https://www.linkedin.com/company/acme") is None
    assert derive_company_domain(None, "https://careers.acme.ae/about") == "acme.ae"
    assert derive_company_domain("https://www.acme.ae", None) == "acme.ae"


def test_ingest_is_idempotent_and_preserves_per_provider_sources(db: Session) -> None:
    first = ingest_job_record(db, _record())
    assert first is not None
    assert first.created_job is True
    assert first.created_source is True
    assert first.company_created is True
    assert first.job.company_id is not None
    assert first.source.apply_url == "https://acme.ae/careers/123"

    again = ingest_job_record(db, _record(description="Updated description"))
    assert again is not None
    assert again.job.id == first.job.id
    assert again.source.id == first.source.id
    assert again.created_job is False
    assert again.created_source is False
    assert again.job.description == "Own API and UI automation."
    assert db.scalars(select(JobOpening)).all().__len__() == 1
    assert db.scalars(select(JobSource)).all().__len__() == 1
    assert again.job.last_seen_at >= first.job.last_seen_at


def test_cross_provider_same_role_merges_and_keeps_distinct_sources(db: Session) -> None:
    bayt = ingest_job_record(
        db,
        _record(
            url="https://www.bayt.com/en/uae/jobs/qa-automation-123/",
            external_id="bayt-123",
        ),
    )
    assert bayt is not None
    job_id = bayt.job.id
    linkedin = ingest_job_record(
        db,
        _record(
            provider="jobspy",
            board="linkedin",
            source="jobspy:linkedin",
            external_id="li-999",
            url="https://ae.linkedin.com/jobs/view/999/",
            company_url=None,
            company_domain="acme.ae",
            title="QA Automation Engineer",
            location="Dubai, United Arab Emirates",
            posted_at=datetime(2026, 12, 16, tzinfo=UTC),
        ),
    )
    assert linkedin is not None
    assert linkedin.job.id == job_id
    assert linkedin.created_job is False
    assert linkedin.merged is True
    assert len(linkedin.job.sources) == 2
    assert {s.board for s in linkedin.job.sources} == {"bayt", "linkedin"}
    assert {s.external_id for s in linkedin.job.sources} == {"bayt-123", "li-999"}
    assert {s.url for s in linkedin.job.sources} == {
        "https://bayt.com/en/uae/jobs/qa-automation-123",
        "https://ae.linkedin.com/jobs/view/999",
    }
    assert linkedin.job.posted_at == datetime(2026, 12, 15, tzinfo=UTC)


def test_distinct_roles_cities_and_stale_postings_do_not_merge(db: Session) -> None:
    base = ingest_job_record(db, _record())
    assert base is not None

    different_title = ingest_job_record(
        db,
        _record(
            title="Senior QA Automation Engineer",
            external_id="bayt-lead",
            url="https://www.bayt.com/en/uae/jobs/senior-qa-automation-engineer/",
        ),
    )
    different_city = ingest_job_record(
        db,
        _record(
            location="Abu Dhabi, UAE",
            external_id="bayt-abu",
            url="https://www.bayt.com/en/uae/jobs/qa-automation-engineer-abu/",
        ),
    )
    stale = ingest_job_record(
        db,
        _record(
            provider="jobspy",
            board="linkedin",
            external_id="li-old",
            url="https://ae.linkedin.com/jobs/view/old/",
            posted_at=datetime(2026, 9, 1, tzinfo=UTC),
        ),
    )
    assert different_title and different_title.job.id != base.job.id
    assert different_city and different_city.job.id != base.job.id
    assert stale and stale.job.id != base.job.id
    assert len(db.scalars(select(JobOpening)).all()) == 4


def test_same_provider_different_external_id_is_not_merged(db: Session) -> None:
    first = ingest_job_record(db, _record())
    assert first is not None
    second = ingest_job_record(
        db,
        _record(
            external_id="bayt-456",
            url="https://www.bayt.com/en/uae/jobs/qa-automation-engineer-456/",
        ),
    )
    assert second is not None
    assert second.created_job is True
    assert second.job.id != first.job.id


def test_inactive_old_job_is_not_merged(db: Session) -> None:
    first = ingest_job_record(db, _record())
    assert first is not None
    first.job.is_active = False
    db.flush()
    second = ingest_job_record(
        db,
        _record(
            provider="jobspy",
            board="linkedin",
            external_id="li-777",
            url="https://ae.linkedin.com/jobs/view/777/",
            posted_at=datetime(2026, 12, 14, tzinfo=UTC),
        ),
    )
    assert second is not None
    assert second.created_job is True
    assert second.job.id != first.job.id


def test_ingest_skips_records_missing_company_when_new(db: Session) -> None:
    missing_company = _record(company_name=None)
    assert ingest_job_record(db, missing_company) is None
    placeholder_company = _record(company_name="—", company_url=None, company_domain=None)
    assert ingest_job_record(db, placeholder_company) is None
    assert db.scalars(select(JobOpening)).all() == []


def test_pending_company_is_promoted_when_domain_is_later_learned(db: Session) -> None:
    first, created = find_or_create_company(
        db, name="Acme Labs", domain=None, source_url="https://www.bayt.com/en/uae/jobs/1/"
    )
    assert created is True
    assert first.domain.startswith("pending-")
    second, created_again = find_or_create_company(
        db, name="Acme Labs", domain="https://acme.ae/about", source_url="https://bayt.com/x"
    )
    db.flush()
    assert created_again is False
    assert second.id == first.id
    assert second.domain == "acme.ae"
    assert len(db.scalars(select(JobOpening)).all()) == 0
    # A genuinely different real domain is never merged into the promoted row.
    third, created_third = find_or_create_company(
        db, name="Acme Labs", domain="acme.com", source_url="https://bayt.com/y"
    )
    assert created_third is True
    assert third.id != first.id


def test_ingest_attaches_company_to_campaign(db: Session) -> None:
    campaign = Campaign(name="UAE QA", target_country="United Arab Emirates")
    db.add(campaign)
    db.flush()
    result = ingest_job_record(db, _record(), campaign=campaign)
    assert result is not None
    link = db.scalar(
        select(CampaignCompany).where(
            CampaignCompany.campaign_id == campaign.id,
            CampaignCompany.company_id == result.job.company_id,
        )
    )
    assert link is not None
    assert link.status == "discovered"


def test_expire_stale_jobs_deactivates_jobs_and_sources_idempotently(db: Session) -> None:
    now = datetime(2026, 12, 17, tzinfo=UTC)
    fresh = ingest_job_record(db, _record(), now=now)
    old = ingest_job_record(
        db,
        _record(
            external_id="bayt-old",
            url="https://www.bayt.com/en/uae/jobs/old/",
            title="QA Lead",
            posted_at=now - timedelta(days=40),
        ),
        now=now - timedelta(days=20),
    )
    expiring = ingest_job_record(
        db,
        _record(
            external_id="bayt-exp",
            url="https://www.bayt.com/en/uae/jobs/expiring/",
            title="SDET",
            expires_at=now - timedelta(days=1),
        ),
        now=now,
    )
    assert fresh and old and expiring
    stats = expire_stale_jobs(db, now=now, freshness_days=14)
    db.flush()
    assert fresh.job.is_active is True
    assert old.job.is_active is False
    assert old.source.is_active is False
    assert expiring.job.is_active is False
    assert expiring.source.is_active is False
    assert stats["expired_jobs"] == 2
    again = expire_stale_jobs(db, now=now, freshness_days=14)
    assert again == {"expired_jobs": 0, "expired_sources": 0}
    # Keep import used for explicit source checks.
    assert isinstance(old.job.sources[0], JobSource)


def test_reused_source_attaches_company_to_a_second_campaign(db: Session) -> None:
    first_campaign = Campaign(name="First campaign", target_country="United Arab Emirates")
    second_campaign = Campaign(name="Second campaign", target_country="United Arab Emirates")
    db.add_all([first_campaign, second_campaign])
    db.flush()
    record = _record()
    first = ingest_job_record(db, record, campaign=first_campaign)
    assert first is not None and first.company_created is True
    second = ingest_job_record(db, record, campaign=second_campaign)
    assert second is not None
    assert second.job.id == first.job.id
    assert second.created_job is False
    assert second.created_source is False
    links = db.scalars(
        select(CampaignCompany).where(CampaignCompany.company_id == first.job.company_id)
    ).all()
    assert {link.campaign_id for link in links} == {first_campaign.id, second_campaign.id}
