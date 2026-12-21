from __future__ import annotations

import json
import socket
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import (
    Company,
    DiscoveryRun,
    JobLifecycleEvent,
    JobOpening,
    JobSource,
)
from app.providers.base import JobRecord
from app.providers.jobs_feeds import (
    fetch_feed,
    parse_feed,
    parse_jsonld_job_postings,
    strip_html,
)
from app.services.job_intake import (
    IntakeError,
    backfill_job_description,
    extract_job_record,
    intake_job_url,
    poll_feed,
)
from app.services.job_lifecycle import (
    backfill_missing_job_hashes,
    close_job,
    job_fingerprint,
    lifecycle_rows,
    mark_job_verified,
    provenance_rows,
    refresh_job_hashes,
)
from app.services.jobs import ingest_job_record

NOW = datetime(2026, 12, 21, 9, 0, tzinfo=UTC)


@pytest.fixture(autouse=True)
def _public_dns(monkeypatch: pytest.MonkeyPatch) -> None:
    """Resolve test hostnames to a public address without touching the network."""

    def fake_getaddrinfo(host, port, *args, **kwargs):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", port or 0))]

    monkeypatch.setattr("app.services.safety.socket.getaddrinfo", fake_getaddrinfo)


def _utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def _company(db: Session, name: str = "Acme Fintech", domain: str | None = None) -> Company:
    company = Company(
        name=name,
        normalized_name=name.lower(),
        domain=domain or f"{name.lower().replace(' ', '')}.ae",
        review_status="approved",
        confidence=0.9,
    )
    db.add(company)
    db.flush()
    return company


def _record(**overrides) -> JobRecord:
    suffix = overrides.get("external_id") or uuid.uuid4().hex[:8]
    base = dict(
        title="QA Automation Engineer",
        url=f"https://www.bayt.com/en/uae/jobs/{suffix}/",
        location="Dubai, United Arab Emirates",
        provider="jobspy",
        board="bayt",
        external_id=suffix,
        company_name="Acme Fintech",
        company_url="https://acmefintech.ae",
        description=(
            "Own API and UI automation with Python, Playwright and CI/CD. "
            "Build reliable test frameworks and partner with backend engineers."
        ),
        workplace_type="hybrid",
        employment_type="full-time",
    )
    base.update(overrides)
    return JobRecord(**base)


def _html_jobposting_page(payload: dict) -> str:
    return (
        "<!doctype html><html><head>"
        f'<script type="application/ld+json">{json.dumps(payload)}</script>'
        "</head><body><h1>QA Automation Engineer</h1></body></html>"
    )


JSONLD_PAYLOAD = {
    "@context": "https://schema.org/",
    "@type": "JobPosting",
    "title": "Senior QA Automation Engineer",
    "description": (
        "<p>Build API and UI automation with Python and Playwright. "
        "This is a hybrid role in Dubai with a strong focus on test "
        "framework design, CI/CD pipelines and reliable regression suites.</p>"
    ),
    "datePosted": "2026-12-18",
    "validThrough": "2027-01-31T23:59:00Z",
    "employmentType": "FULL_TIME",
    "hiringOrganization": {
        "@type": "Organization",
        "name": "Careem",
        "sameAs": "https://www.careem.com",
    },
    "jobLocation": {
        "@type": "Place",
        "address": {
            "@type": "PostalAddress",
            "addressLocality": "Dubai",
            "addressCountry": "AE",
        },
    },
    "baseSalary": {
        "@type": "MonetaryAmount",
        "currency": "AED",
        "value": {
            "@type": "QuantitativeValue",
            "minValue": 25000,
            "maxValue": 32000,
            "unitText": "MONTH",
        },
    },
    "identifier": {"@type": "PropertyValue", "value": "careem-qa-1"},
}


def test_jsonld_jobposting_parser_extracts_structured_fields() -> None:
    html = _html_jobposting_page(JSONLD_PAYLOAD)
    records = parse_jsonld_job_postings(
        html, base_url="https://careers.careem.com/jobs/qa-1", company_name="Careem"
    )
    assert len(records) == 1
    record = records[0]
    assert record.title == "Senior QA Automation Engineer"
    assert record.company_name == "Careem"
    assert record.location_city == "Dubai"
    assert record.location_country == "AE"
    assert record.salary_min == 25000.0
    assert record.salary_max == 32000.0
    assert record.salary_currency == "AED"
    assert record.salary_interval == "monthly"
    assert record.external_id == "careem-qa-1"
    assert record.posted_at is not None and record.posted_at.year == 2026
    assert record.expires_at is not None and record.expires_at.year == 2027
    assert record.description and "<p>" not in record.description
    assert record.raw["jsonld"]["directApply"] is None


def test_jsonld_remote_flag_is_evidence_not_guess() -> None:
    payload = {
        "@type": "JobPosting",
        "title": "Remote QA Engineer",
        "jobLocationType": "TELECOMMUTE",
        "description": "Work from home on API testing.",
    }
    records = parse_jsonld_job_postings(
        _html_jobposting_page(payload), base_url="https://example.com/jobs/remote-qa"
    )
    assert records and records[0].workplace_type == "remote"


def test_generic_html_extraction_falls_back_without_inventing_fields() -> None:
    html = (
        "<html><head><title>QA Engineer - Acme</title></head><body>"
        "<main><h1>QA Automation Engineer</h1>"
        "<p>Own Python API test automation in Dubai.</p></main></body></html>"
    )
    record, extractor = extract_job_record(
        html, url="https://acme.ae/careers/qa-engineer", company_name="Acme"
    )
    assert extractor == "manual:generic-html"
    assert record is not None
    assert record.title == "QA Automation Engineer"
    assert record.company_name == "Acme"
    assert record.location is None
    assert record.salary_min is None


def test_feed_parsers_handle_json_and_rss() -> None:
    json_feed = {
        "version": "https://jsonfeed.org/version/1.1",
        "items": [
            {
                "id": "1",
                "title": "QA Automation Engineer",
                "url": "https://acme.ae/jobs/qa-1",
                "content_text": "<p>Python Playwright role</p>",
                "date_published": "2026-12-18T10:00:00Z",
            }
        ],
    }
    json_records = parse_feed(
        json.dumps(json_feed),
        feed_url="https://acme.ae/jobs.json",
        company_name="Acme",
        board="acme/jobs-json",
    )
    assert len(json_records) == 1
    assert json_records[0].url == "https://acme.ae/jobs/qa-1"
    assert json_records[0].description == "Python Playwright role"
    assert json_records[0].raw["extractor"] == "feed:json"

    rss = """<?xml version="1.0"?>
    <rss version="2.0"><channel><title>Acme Jobs</title>
      <item>
        <title>SDET</title>
        <link>https://acme.ae/jobs/sdet</link>
        <description>&lt;p&gt;Build test automation&lt;/p&gt;</description>
        <pubDate>Mon, 21 Dec 2026 08:00:00 GMT</pubDate>
        <guid>sdet-1</guid>
      </item>
    </channel></rss>"""
    rss_records = parse_feed(
        rss, feed_url="https://acme.ae/jobs.rss", company_name="Acme", board="acme/jobs-rss"
    )
    assert len(rss_records) == 1
    assert rss_records[0].title == "SDET"
    assert rss_records[0].location is None
    assert rss_records[0].description == "Build test automation"
    assert rss_records[0].raw["extractor"] == "feed:rss"
    stripped = strip_html("<p>Hello <b>world</b></p>")
    assert "Hello" in stripped and "world" in stripped and "<" not in stripped


def test_feed_fetch_marks_partial_or_invalid_feeds_incomplete() -> None:
    def failing(url: str):
        return (503, "", "text/html", url)

    failed = fetch_feed("https://acme.ae/jobs.rss", fetcher=failing, respect_robots=False)
    assert failed.complete is False
    assert failed.status_code == 503

    def no_items(url: str):
        return (200, json.dumps({"version": "1.1"}), "application/json", url)

    empty = fetch_feed("https://acme.ae/jobs.json", fetcher=no_items, respect_robots=False)
    assert empty.complete is False
    assert "no feed items" in (empty.error or "")

    def malformed(url: str):
        return (200, "not a feed at all", "text/plain", url)

    bad = fetch_feed("https://acme.ae/jobs", fetcher=malformed, respect_robots=False)
    assert bad.complete is False
    assert "unrecognised feed format" in (bad.error or "")

    def valid_empty(url: str):
        return (200, "<rss version='2.0'><channel></channel></rss>", "application/rss+xml", url)

    complete = fetch_feed("https://acme.ae/jobs.rss", fetcher=valid_empty, respect_robots=False)
    assert complete.complete is True
    assert complete.records == []


def test_fingerprint_content_hash_provenance_and_lifecycle_events(db: Session) -> None:
    result = ingest_job_record(db, _record(), now=NOW, actor="jobspy", extractor="jobspy:bayt")
    assert result is not None
    job = result.job
    assert result.created_job is True
    assert job.fingerprint == job_fingerprint(job)
    assert job.content_hash
    assert job.description_hash
    events = [row.event for row in lifecycle_rows(db, job.id)]
    assert "seen" in events
    provenance = provenance_rows(db, job.id)
    fields = {row.field for row in provenance}
    assert {"title", "location", "description", "workplace_type"}.issubset(fields)
    assert all(row.source_id == result.source.id for row in provenance)

    # Hash state is stable without changes and changes with description.
    old_content = job.content_hash
    changes = refresh_job_hashes(job, now=NOW)
    assert changes["content_changed"] is False
    job.description = (job.description or "") + " Additional responsibilities."
    changes = refresh_job_hashes(job, now=NOW)
    assert changes["content_changed"] is True
    assert job.content_hash != old_content


def test_history_tables_are_append_only(db: Session) -> None:
    result = ingest_job_record(db, _record(), now=NOW)
    assert result is not None
    event = db.scalar(
        select(JobLifecycleEvent).where(JobLifecycleEvent.job_id == result.job.id)
    )
    assert event is not None
    event.detail = {"tampered": True}
    with pytest.raises(ValueError, match="append-only"):
        db.flush()
    db.rollback()


def test_duplicate_prevention_across_providers_merges_sources(db: Session) -> None:
    company = _company(db)
    first = ingest_job_record(
        db,
        _record(provider="jobspy", board="bayt", external_id="b-1"),
        company=company,
        now=NOW,
    )
    assert first is not None and first.created_job is True
    second = ingest_job_record(
        db,
        _record(
            provider="ats",
            board="greenhouse:acme",
            external_id="gh-77",
            url="https://boards.greenhouse.io/acme/jobs/77",
        ),
        company=company,
        now=NOW + timedelta(minutes=5),
    )
    assert second is not None
    assert second.created_job is False
    assert second.merged is True
    assert second.duplicate_prevented is True
    assert second.job.id == first.job.id
    jobs = db.scalars(select(JobOpening).where(JobOpening.company_id == company.id)).all()
    assert len(jobs) == 1
    sources = db.scalars(select(JobSource).where(JobSource.job_id == first.job.id)).all()
    assert len(sources) == 2

    # Re-ingesting the same provider/external id is idempotent, not a new job
    # or source, and routine unchanged polls do not flood lifecycle events.
    before_events = len(lifecycle_rows(db, first.job.id))
    third = ingest_job_record(
        db,
        _record(provider="jobspy", board="bayt", external_id="b-1"),
        company=company,
        now=NOW + timedelta(hours=1),
    )
    assert third is not None
    assert third.created_job is False
    assert third.created_source is False
    assert third.merged is False
    # First explicit verification appends one event; a further unchanged
    # poll appends nothing.
    after_first = len(lifecycle_rows(db, first.job.id))
    assert after_first == before_events + 1
    assert _utc(third.job.last_verified_at) == NOW + timedelta(hours=1)
    fourth = ingest_job_record(
        db,
        _record(provider="jobspy", board="bayt", external_id="b-1"),
        company=company,
        now=NOW + timedelta(hours=2),
    )
    assert fourth is not None and fourth.created_source is False
    assert len(lifecycle_rows(db, first.job.id)) == after_first


def test_polling_absence_closes_only_after_threshold_and_incomplete_never_closes(
    db: Session,
) -> None:
    feed_url = "https://acme.ae/jobs.rss"
    rss_one = """<?xml version="1.0"?>
    <rss version="2.0"><channel>
      <item><title>QA Automation Engineer</title><link>https://acme.ae/jobs/qa-1</link>
        <description>Python Playwright automation in Dubai.</description><guid>qa-1</guid></item>
    </channel></rss>"""
    first = poll_feed(
        db,
        feed_url,
        company_name="Acme",
        fetcher=lambda url: (200, rss_one, "application/rss+xml", url),
        now=NOW,
    )
    assert first["complete"] is True
    source = db.scalar(select(JobSource).where(JobSource.provider == "feed"))
    assert source is not None
    job = db.get(JobOpening, source.job_id)
    assert job is not None

    # Incomplete/failed poll does not count toward missing polls.
    failed = poll_feed(
        db,
        feed_url,
        fetcher=lambda url: (500, "", "text/plain", url),
        now=NOW + timedelta(minutes=30),
    )
    assert failed["complete"] is False
    assert source.missing_polls == 0
    assert job.is_active is True

    # Fully successful empty feed polls count one missing poll each; the job
    # closes only after the threshold (3) is reached.
    def empty_feed(url: str):
        return (200, "<rss version='2.0'><channel></channel></rss>", "application/rss+xml", url)

    # First miss is never enough to close.
    first_miss = poll_feed(
        db,
        feed_url,
        fetcher=empty_feed,
        now=NOW + timedelta(hours=1),
    )
    assert first_miss["complete"] is True
    assert source.missing_polls == 1
    assert job.is_active is True
    assert job.status == "open"

    # Second consecutive fully-successful miss crosses the threshold (2).
    second_miss = poll_feed(
        db,
        feed_url,
        fetcher=empty_feed,
        now=NOW + timedelta(hours=2),
    )
    assert second_miss["complete"] is True
    assert source.status == "missing"
    assert source.is_active is False
    assert job.is_active is False
    assert job.status == "closed"
    assert "absent from source" in (job.close_reason or "")
    events = [row.event for row in lifecycle_rows(db, job.id)]
    assert "closed" in events


def test_backfill_404_closes_job_and_never_shortens_description(db: Session) -> None:
    result = ingest_job_record(
        db,
        _record(
            description=(
                "Detailed QA role covering API testing, UI automation with "
                "Playwright, CI/CD pipelines, test strategy and mentoring. "
            )
        ),
        now=NOW,
    )
    assert result is not None
    job = result.job
    original = job.description

    stale = backfill_job_description(
        db,
        job,
        fetcher=lambda url: (200, "<html><body><main><p>Short.</p></main></body></html>", url),
        now=NOW,
    )
    assert stale["outcome"] == "unchanged"
    assert job.description == original

    gone = backfill_job_description(
        db,
        job,
        fetcher=lambda url: (410, "", url),
        now=NOW + timedelta(hours=1),
    )
    assert gone["outcome"] == "gone"
    assert job.is_active is False
    assert job.status == "closed"
    assert result.source.status == "gone"
    assert result.source.http_status == 410


def test_repost_linking_on_reingest_after_close(db: Session) -> None:
    first = ingest_job_record(db, _record(external_id="old-1"), now=NOW)
    assert first is not None
    close_job(db, first.job, "removed from careers page", now=NOW + timedelta(days=1))

    second = ingest_job_record(
        db,
        _record(
            external_id="new-1",
            url="https://www.bayt.com/en/uae/jobs/new-1/",
        ),
        now=NOW + timedelta(days=10),
    )
    assert second is not None
    assert second.created_job is True
    assert second.job.id != first.job.id
    assert second.job.repost_of_id == first.job.id
    events = [row.event for row in lifecycle_rows(db, second.job.id)]
    assert "reposted" in events


def test_manual_intake_from_jsonld_page_creates_run_and_job(db: Session) -> None:
    html = _html_jobposting_page(JSONLD_PAYLOAD)
    result = intake_job_url(
        db,
        "https://careers.careem.com/jobs/qa-1",
        fetcher=lambda url: (200, html, url),
        now=NOW,
        respect_robots=False,
    )
    assert result.created_job is True
    assert result.extractor == "manual:jsonld"
    assert result.detected_ats is None
    assert result.job.title == "Senior QA Automation Engineer"
    assert result.job.location_city == "Dubai"
    assert result.job.salary_min == 25000.0
    assert result.source.provider == "manual"
    assert result.source.board == "manual"
    assert result.run.status == "completed"
    assert result.run.run_kind == "manual_intake"
    assert result.run.stats["extractor"] == "manual:jsonld"
    events = [row.event for row in lifecycle_rows(db, result.job.id)]
    assert "manual_intake" in events
    company = db.get(Company, result.job.company_id)
    assert company is not None and company.name == "Careem"

    # Same URL again is a duplicate-prevented merge.
    again = intake_job_url(
        db,
        "https://careers.careem.com/jobs/qa-1",
        fetcher=lambda url: (200, html, url),
        now=NOW + timedelta(hours=1),
        respect_robots=False,
    )
    assert again.created_job is False
    assert again.job.id == result.job.id
    assert len(db.scalars(select(JobOpening)).all()) == 1


def test_manual_intake_rejects_unsafe_gone_or_unattributable_urls(db: Session) -> None:
    with pytest.raises(IntakeError) as unsafe:
        intake_job_url(db, "http://127.0.0.1/jobs/qa", fetcher=lambda url: (200, "", url))
    assert unsafe.value.status_code == 422

    with pytest.raises(IntakeError) as gone:
        intake_job_url(
            db,
            "https://acme.ae/jobs/gone",
            fetcher=lambda url: (404, "", url),
            respect_robots=False,
        )
    assert "gone" in str(gone.value)
    assert gone.value.run_id is not None
    run = db.get(DiscoveryRun, gone.value.run_id)
    assert run is not None and run.status == "failed"

    html = "<html><body><h1>QA Engineer</h1><p>Python testing role in Dubai.</p></body></html>"
    with pytest.raises(IntakeError) as no_company:
        intake_job_url(
            db,
            "https://unknown-employer.ae/jobs/qa",
            fetcher=lambda url: (200, html, url),
            respect_robots=False,
        )
    assert "company_name" in str(no_company.value)


def test_manual_intake_detects_workday_as_manual_only(db: Session) -> None:
    html = (
        "<html><body><h1>QA Automation Engineer</h1>"
        "<p>Python API testing in Dubai.</p>"
        "<a href='https://acme.wd3.myworkdayjobs.com/en-US/careers/job/qa-1'>Apply</a>"
        "</body></html>"
    )
    result = intake_job_url(
        db,
        "https://acme.wd3.myworkdayjobs.com/en-US/careers/job/qa-1",
        company_name="Acme",
        fetcher=lambda url: (200, html, url),
        now=NOW,
        respect_robots=False,
    )
    assert result.detected_ats == "workday"
    assert result.extractor == "manual:generic-html"
    company = db.get(Company, result.job.company_id)
    assert company is not None and company.name == "Acme"


def test_poll_feed_ingests_and_reconciles(db: Session) -> None:
    feed_url = "https://acme.ae/jobs.rss"
    rss_two = """<?xml version="1.0"?>
    <rss version="2.0"><channel>
      <item><title>QA Automation Engineer</title><link>https://acme.ae/jobs/qa-1</link>
        <description>Python Playwright automation in Dubai.</description><guid>qa-1</guid></item>
      <item><title>SDET</title><link>https://acme.ae/jobs/sdet</link>
        <description>API test automation in Dubai.</description><guid>sdet-1</guid></item>
    </channel></rss>"""
    first = poll_feed(
        db,
        feed_url,
        company_name="Acme",
        fetcher=lambda url: (200, rss_two, "application/rss+xml", url),
        now=NOW,
    )
    assert first["complete"] is True
    assert first["items"] == 2
    assert first["jobs_new"] == 2
    assert first["sources_new"] == 2
    assert first["jobs_closed"] == 0

    # Poll with only one item: missing poll counted, nothing closed yet.
    rss_one = """<?xml version="1.0"?>
    <rss version="2.0"><channel>
      <item><title>QA Automation Engineer</title><link>https://acme.ae/jobs/qa-1</link>
        <description>Python Playwright automation in Dubai.</description><guid>qa-1</guid></item>
    </channel></rss>"""
    second = poll_feed(
        db,
        feed_url,
        company_name="Acme",
        fetcher=lambda url: (200, rss_one, "application/rss+xml", url),
        now=NOW + timedelta(hours=1),
    )
    assert second["complete"] is True
    assert second["jobs_new"] == 0
    assert second["jobs_merged"] == 1
    assert second["sources_missing"] == 0
    assert second["jobs_closed"] == 0

    # Failed poll never ages sources.
    failed = poll_feed(
        db,
        feed_url,
        company_name="Acme",
        fetcher=lambda url: (502, "", "text/plain", url),
        now=NOW + timedelta(hours=2),
    )
    assert failed["complete"] is False


def test_poll_feed_keeps_existing_job_open_while_other_source_active(db: Session) -> None:
    result = ingest_job_record(db, _record(), now=NOW)
    assert result is not None
    feed_url = "https://acme.ae/jobs.rss"
    other = JobSource(
        job_id=result.job.id,
        provider="feed",
        board="acme.ae/jobs-rss",
        external_id="other",
        url="https://acme.ae/jobs/other",
        title=result.job.title,
        is_active=True,
        status="active",
        last_seen_at=NOW,
    )
    db.add(other)
    db.flush()
    for hour in range(1, 5):
        poll_feed(
            db,
            feed_url,
            fetcher=lambda url: (
                200,
                "<rss version='2.0'><channel></channel></rss>",
                "application/rss+xml",
                url,
            ),
            now=NOW + timedelta(hours=hour),
        )
    assert result.job.is_active is True
    assert result.job.status == "open"
    assert other.is_active is False
    assert other.status == "missing"


def test_mark_job_verified_emits_events_only_on_meaningful_changes(db: Session) -> None:
    result = ingest_job_record(db, _record(), now=NOW)
    assert result is not None
    job = result.job
    source = result.source
    before = [row.event for row in lifecycle_rows(db, job.id)]

    # First verification after ingest appends one verified event.
    mark_job_verified(db, job, source, now=NOW + timedelta(hours=1))
    first_events = [row.event for row in lifecycle_rows(db, job.id)]
    assert first_events.count("verified") == 1
    assert len(first_events) == len(before) + 1

    # Routine unchanged poll updates timestamps but appends nothing.
    mark_job_verified(db, job, source, now=NOW + timedelta(hours=2))
    assert [row.event for row in lifecycle_rows(db, job.id)] == first_events

    # Content change emits another verified event with content_changed detail.
    mark_job_verified(
        db, job, source, now=NOW + timedelta(hours=3), content_changed=True
    )
    events = lifecycle_rows(db, job.id)
    assert len(events) == len(first_events) + 1
    assert events[0].event == "verified"
    assert events[0].detail["content_changed"] is True
    assert _utc(job.last_verified_at) == NOW + timedelta(hours=3)


def test_backfill_missing_job_hashes_fills_derived_state_only(db: Session) -> None:
    company = _company(db)
    job = JobOpening(
        company_id=company.id,
        title="QA Automation Engineer",
        location="Dubai, United Arab Emirates",
        location_city="Dubai",
        location_country="United Arab Emirates",
        url="https://acme.ae/jobs/legacy-qa",
        description="Short legacy description.",
        is_active=True,
        last_seen_at=NOW,
    )
    db.add(job)
    db.flush()
    assert job.fingerprint is None and job.content_hash is None

    stats = backfill_missing_job_hashes(db, now=NOW)
    assert stats == {"checked": 1, "updated": 1}
    assert job.fingerprint
    assert job.content_hash
    assert job.description_hash
    assert job.description_insufficient is True
    assert lifecycle_rows(db, job.id) == []
    assert provenance_rows(db, job.id) == []
    # A second run is a no-op.
    assert backfill_missing_job_hashes(db, now=NOW) == {"checked": 0, "updated": 0}
