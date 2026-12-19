from __future__ import annotations

import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import Settings
from app.models import (
    Campaign,
    CampaignCompany,
    CandidateCV,
    CandidateProfile,
    Company,
    DiscoveryRun,
    DiscoveryTask,
    JobMatch,
    JobOpening,
    JobSource,
)
from app.pipeline.runner import create_run
from app.pipeline.stages import (
    STAGES,
    stage_discover_job_listings,
    stage_enrich_company,
    stage_expire_jobs,
    stage_score_job_contacts,
    stage_score_jobs,
)
from app.providers.base import (
    JobRecord,
    JobSearchProvider,
    JobSearchQuery,
    JobSearchResult,
    ProviderHealth,
    ScrapedPage,
)
from app.services.job_discovery import build_job_search_plan, discover_jobs_with_provider


class FakeJobSearch(JobSearchProvider):
    name = "jobspy"

    def __init__(self, results: dict[str, JobSearchResult] | None = None, enabled: bool = True):
        super().__init__()
        self.results = results or {}
        self.enabled_flag = enabled
        self.queries: list[JobSearchQuery] = []

    def enabled(self) -> bool:
        return self.enabled_flag

    def health_check(self) -> ProviderHealth:
        return ProviderHealth(self.name, True, "fake")

    def search(self, query: JobSearchQuery) -> JobSearchResult:
        self.queries.append(query)
        if query.search_term in self.results and isinstance(
            self.results[query.search_term], Exception
        ):
            raise self.results[query.search_term]  # type: ignore[return-value]
        return self.results.get(query.search_term, JobSearchResult())


def _record(**overrides) -> JobRecord:
    base = dict(
        title="QA Automation Engineer",
        url="https://www.bayt.com/en/uae/jobs/qa-123/",
        location="Dubai, UAE",
        provider="jobspy",
        board="bayt",
        external_id="qa-123",
        company_name="Acme Labs",
        company_url="https://acme.ae",
        description="Python API test automation",
        workplace_type="Hybrid",
        employment_type="fulltime",
        skills=["Python", "Playwright"],
        experience_range="3-5 years",
        posted_at=datetime.now(UTC) - timedelta(hours=1),
        source="jobspy:bayt",
        raw={"jobspy": {"id": "qa-123"}},
    )
    base.update(overrides)
    return JobRecord(**base)


def _campaign(db: Session, **overrides) -> Campaign:
    base = dict(
        name="UAE QA",
        target_country="United Arab Emirates",
        target_cities=["Dubai", "Abu Dhabi", "Remote UAE-eligible"],
        target_titles=[
            "QA Automation Engineer",
            "SDET",
            "Software Engineer",
            "Python Developer",
        ],
        job_boards=["bayt", "linkedin"],
        job_search_terms=None,
        jobs_per_query=7,
        job_age_hours=48,
        job_enrichment_enabled=False,
        status="active",
        discovery_frequency="manual",
    )
    base.update(overrides)
    campaign = Campaign(**base)
    db.add(campaign)
    db.flush()
    return campaign


def _task(run_id=None, payload=None, company_id=None):
    return SimpleNamespace(
        run_id=run_id or uuid.uuid4(),
        company_id=company_id,
        payload=payload or {},
    )


def test_build_search_plan_uses_campaign_config_and_bounds_queries() -> None:
    campaign = Campaign(
        name="UAE",
        target_country="United Arab Emirates",
        target_cities=["Dubai", "Abu Dhabi", "Ras Al Khaimah", "Remote UAE-eligible"],
        target_titles=["QA Automation Engineer", "SDET", "Software Engineer"],
        job_boards=["bayt"],
        jobs_per_query=12,
        job_age_hours=24,
    )
    settings = Settings(_env_file=None, job_discovery_max_queries_per_run=6)
    plan = build_job_search_plan(campaign, settings=settings)
    assert len(plan) == 6
    # First pass covers every title once before repeating any title.
    assert [item["search_term"] for item in plan[:3]] == [
        "QA Automation Engineer",
        "SDET",
        "Software Engineer",
    ]
    assert [item["location"] for item in plan[:3]] == [
        "Dubai, UAE",
        "Abu Dhabi, UAE",
        "Ras Al Khaimah, UAE",
    ]
    assert plan[3]["location"] == "Abu Dhabi, UAE"
    remote = next(item for item in plan if item["is_remote"])
    assert remote["display_location"] == "Remote UAE-eligible"
    assert remote["location"] == "UAE"
    assert remote["hours_old"] == 24
    assert remote["results_wanted"] == 12
    assert remote["sites"] == ["bayt"]
    assert build_job_search_plan(None, settings=settings) == []


def test_discover_jobs_isolates_failures_and_ingests_campaign_records(db: Session) -> None:
    campaign = _campaign(db)
    now = datetime(2026, 12, 17, tzinfo=UTC)
    fake = FakeJobSearch(
        results={
            "QA Automation Engineer": JobSearchResult(
                jobs=[
                    _record(),
                    _record(
                        title="Stale Job",
                        external_id="stale-1",
                        url="https://www.bayt.com/en/uae/jobs/stale-1/",
                        posted_at=now - timedelta(days=10),
                    ),
                    _record(company_name=None, external_id="noc-1", url="https://bayt.com/noc"),
                ],
                errors={"linkedin": "robots"},
                blocked={"indeed": "robots.txt disallows"},
            ),
            "SDET": RuntimeError("board timeout"),
            "Software Engineer": JobSearchResult(),
            "Python Developer": JobSearchResult(),
        }
    )
    outcome = discover_jobs_with_provider(
        db,
        fake,
        campaign=campaign,
        now=now,
        settings=Settings(
            _env_file=None,
            job_discovery_max_queries_per_run=4,
            job_dedupe_window_days=30,
        ),
    )
    assert outcome.stats["queries"] == 4
    assert outcome.stats["jobs_returned"] == 3
    assert outcome.stats["jobs_new"] == 1
    assert outcome.stats["sources_new"] == 1
    assert outcome.stats["skipped_stale"] == 1
    assert outcome.stats["skipped_missing_company"] == 1
    assert outcome.stats["errors"] == 2  # one query exception + one board error map
    assert outcome.stats["blocked"] == 1
    assert outcome.blocked == {"indeed": "robots.txt disallows"}
    assert "RuntimeError" in outcome.errors["SDET:Abu Dhabi, UAE"]
    assert len(outcome.new_company_ids) == 1
    job = db.scalar(select(JobOpening))
    assert job is not None
    assert job.title == "QA Automation Engineer"
    assert job.location_city == "Dubai"
    assert job.company_id == outcome.new_company_ids[0]
    link = db.scalar(
        select(CampaignCompany).where(
            CampaignCompany.campaign_id == campaign.id,
            CampaignCompany.company_id == job.company_id,
        )
    )
    assert link is not None
    assert fake.queries[0].results_wanted == 7
    assert fake.queries[0].hours_old == 48
    assert fake.queries[0].sites == ["bayt", "linkedin"]

    # Re-running the same query is idempotent for canonical jobs and sources.
    again = discover_jobs_with_provider(
        db,
        fake,
        campaign=campaign,
        now=now,
        settings=Settings(_env_file=None, job_discovery_max_queries_per_run=1),
    )
    assert again.stats["jobs_new"] == 0
    assert again.stats["jobs_merged"] == 1
    assert len(db.scalars(select(JobOpening)).all()) == 1
    assert len(db.scalars(select(JobSource)).all()) == 1


def test_discover_jobs_respects_cancel_and_disabled_provider(db: Session) -> None:
    campaign = _campaign(db)
    fake = FakeJobSearch(results={"QA Automation Engineer": JobSearchResult()})
    cancelled = discover_jobs_with_provider(db, fake, campaign=campaign, cancel_check=lambda: True)
    assert cancelled.stats["queries"] == 0
    assert cancelled.note == "cancelled"
    assert fake.queries == []

    disabled = FakeJobSearch(enabled=False)
    outcome = discover_jobs_with_provider(db, disabled, campaign=campaign)
    assert outcome.note.startswith("job search provider disabled")
    assert outcome.stats["queries"] == 0


def test_discover_job_listings_stage_enqueues_scoring_and_company_enrichment(db: Session) -> None:
    campaign = _campaign(db, job_enrichment_enabled=True, contact_discovery_enabled=False)
    run = DiscoveryRun(campaign_id=campaign.id, status="running", stage="discover_job_listings")
    db.add(run)
    db.flush()
    fake = FakeJobSearch(
        results={
            "QA Automation Engineer": JobSearchResult(jobs=[_record()]),
            "SDET": JobSearchResult(
                jobs=[
                    _record(
                        title="SDET",
                        external_id="sdet-1",
                        url="https://www.linkedin.com/jobs/view/sdet-1/",
                        board="linkedin",
                        source="jobspy:linkedin",
                        company_url=None,
                        company_domain="acme.ae",
                    )
                ]
            ),
        }
    )
    bundle = SimpleNamespace(
        job_search=fake,
        settings=Settings(_env_file=None, job_discovery_max_queries_per_run=2),
    )
    task = _task(run.id, {"campaign_id": str(campaign.id)})
    result = stage_discover_job_listings(db, bundle, task)
    assert result.stats["queries"] == 2
    assert result.stats["jobs_new"] == 2  # SDET is a distinct title, not merged
    assert result.stats["new_companies"] == 1
    stages = [item["stage"] for item in result.next_tasks]
    assert stages[0] == "score_jobs"
    assert "enrich_company" in stages
    enrich = next(item for item in result.next_tasks if item["stage"] == "enrich_company")
    assert enrich["company_id"] is not None
    assert enrich["payload"]["campaign_id"] == str(campaign.id)
    assert enrich["payload"]["contact_discovery_enabled"] is False
    assert len(db.scalars(select(JobOpening)).all()) == 2

    # Campaign without search config returns a clean note.
    empty_campaign = _campaign(
        db,
        name="Empty",
        target_titles=None,
        job_search_terms=None,
        keywords=None,
    )
    empty_bundle = SimpleNamespace(job_search=fake, settings=None)
    empty = stage_discover_job_listings(
        db, empty_bundle, _task(run.id, {"campaign_id": str(empty_campaign.id)})
    )
    assert empty.note == "no job search terms configured"


def test_score_jobs_and_contacts_stages(db: Session) -> None:
    campaign = _campaign(db, job_enrichment_enabled=False)
    now = datetime(2026, 12, 17, tzinfo=UTC)
    fake = FakeJobSearch(results={"QA Automation Engineer": JobSearchResult(jobs=[_record()])})
    bundle = SimpleNamespace(job_search=fake, settings=Settings(_env_file=None))
    run = DiscoveryRun(campaign_id=campaign.id, status="running", stage="discover_job_listings")
    db.add(run)
    db.flush()
    discover = stage_discover_job_listings(
        db, bundle, _task(run.id, {"campaign_id": str(campaign.id)})
    )
    assert discover.stats["jobs_new"] == 1
    job = db.scalar(select(JobOpening))
    assert job is not None

    profile = CandidateProfile(
        name="Faris",
        summary="QA engineer with Python and Playwright API automation.",
        current_title="QA Automation Engineer",
        years_experience=5.0,
        target_titles=["QA Automation Engineer"],
        target_locations=["Dubai"],
        target_countries=["United Arab Emirates"],
        work_modes=["hybrid", "remote", "onsite"],
        skills=["Python", "Playwright", "API Testing"],
        is_active=True,
    )
    db.add(profile)
    db.flush()
    db.add(
        CandidateCV(
            profile_id=profile.id,
            name="QA CV",
            version="v1",
            target_roles=["QA Automation Engineer"],
            keywords=["Playwright", "Python"],
            skills=["Python", "Playwright"],
            is_active=True,
            is_default=True,
        )
    )
    db.flush()
    score_result = stage_score_jobs(
        db,
        SimpleNamespace(settings=Settings(_env_file=None)),
        _task(run.id, {"campaign_id": str(campaign.id)}),
    )
    assert score_result.stats["profiles"] == 1
    assert score_result.stats["scored"] == 1
    assert score_result.stats["passed"] == 1
    match = db.scalar(select(JobMatch))
    assert match is not None
    assert match.score > 60
    assert job.relevance_score == match.score
    assert [task["stage"] for task in score_result.next_tasks] == ["score_job_contacts"]

    company = db.get(Company, job.company_id)
    from app.models import Person

    db.add(
        Person(
            full_name="Aisha Khan",
            normalized_name="aisha khan",
            current_title="QA Manager",
            current_company_id=company.id,
            department="quality_assurance",
            seniority="manager",
            review_status="approved",
            outreach_status="approved",
            confidence=0.8,
        )
    )
    db.flush()
    contacts_result = stage_score_job_contacts(
        db,
        SimpleNamespace(settings=Settings(_env_file=None, job_contacts_per_job=5)),
        _task(run.id, {"campaign_id": str(campaign.id)}),
    )
    assert contacts_result.stats["jobs"] == 1
    assert contacts_result.stats["contacts"] == 1

    # Campaign min_job_score overrides the match threshold for the run.
    campaign.min_job_score = 100.0
    db.flush()
    strict_result = stage_score_jobs(
        db,
        SimpleNamespace(settings=Settings(_env_file=None)),
        _task(run.id, {"campaign_id": str(campaign.id)}),
    )
    assert strict_result.stats["scored"] == 1
    assert strict_result.stats["passed"] == 0
    db.refresh(match)
    assert match.breakdown["threshold"] == 100.0
    assert match.breakdown["passed_threshold"] is False
    campaign.min_job_score = None
    db.flush()

    # No active profiles is an honest no-op.
    profile.is_active = False
    db.flush()
    none_result = stage_score_jobs(
        db, SimpleNamespace(settings=Settings(_env_file=None)), _task(run.id)
    )
    assert none_result.note == "no active candidate profiles"

    # Expire stage deactivates stale jobs and expires pre-application rows.
    job.last_seen_at = now - timedelta(days=60)
    db.flush()
    expire_result = stage_expire_jobs(
        db,
        SimpleNamespace(settings=Settings(_env_file=None)),
        _task(run.id, {"freshness_days": 14}),
    )
    assert expire_result.stats["expired_jobs"] == 1
    assert job.is_active is False


def test_create_run_passes_custom_payload_for_adhoc_job_discovery(db: Session) -> None:
    run = create_run(
        db,
        start_stage="discover_job_listings",
        payload={"search_terms": ["SDET"], "locations": ["Dubai"]},
        triggered_by="mcp",
    )
    db.flush()
    task = db.scalar(select(DiscoveryTask).where(DiscoveryTask.run_id == run.id))
    assert task is not None
    assert task.stage == "discover_job_listings"
    assert task.payload == {
        "search_terms": ["SDET"],
        "locations": ["Dubai"],
    }
    assert "discover_job_listings" in STAGES
    assert "score_jobs" in STAGES
    assert "score_job_contacts" in STAGES
    assert "expire_jobs" in STAGES


class ThreadedCancelSearch(FakeJobSearch):
    def search(self, query: JobSearchQuery) -> JobSearchResult:
        self.queries.append(query)
        if query.cancel_check is not None:
            with ThreadPoolExecutor(max_workers=4) as pool:
                results = list(pool.map(lambda _: query.cancel_check(), range(8)))
            assert all(result is False for result in results)
        return JobSearchResult(jobs=[_record()])


def test_stage_cancel_check_is_safe_for_concurrent_provider_workers(db: Session) -> None:
    campaign = _campaign(db, job_enrichment_enabled=False)
    run = DiscoveryRun(campaign_id=campaign.id, status="running", stage="discover_job_listings")
    db.add(run)
    db.flush()
    provider = ThreadedCancelSearch()
    bundle = SimpleNamespace(
        job_search=provider,
        settings=Settings(_env_file=None, job_discovery_max_queries_per_run=1),
    )
    result = stage_discover_job_listings(
        db,
        bundle,
        _task(run.id, {"campaign_id": str(campaign.id)}),
    )
    assert result.stats["jobs_new"] == 1
    assert provider.queries and provider.queries[0].cancel_check is not None


def test_enrich_company_respects_contact_discovery_flag(db: Session) -> None:
    company = Company(
        name="Acme Labs",
        normalized_name="acme labs",
        domain="acme.ae",
        website_url="https://acme.ae",
        status="discovered",
    )
    db.add(company)
    db.flush()

    html = (
        '<html><head><title>Acme Labs</title><meta name="description" '
        'content="Acme Labs builds reliable fintech software for UAE customers.">'
        "</head><body><h1>Acme Labs</h1><p>Acme Labs builds software in Dubai.</p>"
        '<a href="/about">About</a></body></html>'
    )

    def fetch(url: str) -> ScrapedPage:
        return ScrapedPage(
            url=url,
            final_url=url,
            status_code=200,
            html=html,
            text="Acme Labs builds reliable fintech software for UAE customers in Dubai.",
            markdown="Acme Labs builds reliable fintech software for UAE customers in Dubai.",
            links=["https://acme.ae/about"],
        )

    bundle = SimpleNamespace(
        settings=Settings(_env_file=None, max_pages_per_company=0, freshness_days=30),
        search=SimpleNamespace(usage_recorder=None),
        fetch=fetch,
    )
    enabled = stage_enrich_company(
        db,
        bundle,
        _task(company_id=company.id, payload={"contact_discovery_enabled": True}),
    )
    assert [task["stage"] for task in enabled.next_tasks] == ["discover_people"]
    disabled = stage_enrich_company(
        db,
        bundle,
        _task(company_id=company.id, payload={"contact_discovery_enabled": False}),
    )
    assert disabled.next_tasks == []
    assert disabled.note == "contact discovery disabled by campaign"
