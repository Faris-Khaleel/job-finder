from __future__ import annotations

import threading
import time
from datetime import UTC, date, datetime, timedelta

import pytest

from app.config import Settings
from app.providers.base import (
    JobSearchQuery,
    ProviderError,
    ProviderUnavailable,
)
from app.providers.jobspy import (
    JobSpyJobProvider,
    job_matches_location,
    map_jobspy_row,
)


class FakeFrame:
    def __init__(self, rows: list[dict], attrs: dict | None = None):
        self.rows = rows
        self.attrs = attrs or {}

    def to_dict(self, orient: str = "records") -> list[dict]:
        assert orient == "records"
        return self.rows


def _settings(**overrides) -> Settings:
    values = {
        "_env_file": None,
        "jobspy_enabled": True,
        "jobspy_sites": "bayt,linkedin,indeed,glassdoor",
        "jobspy_rate_limit_per_minute": 1000,
        "jobspy_timeout_seconds": 1.0,
        "jobspy_max_retries": 0,
        "jobspy_backoff_seconds": 0.0,
        "jobspy_max_concurrency": 2,
        "jobspy_fetch_description": False,
        "respect_robots_txt": True,
    }
    values.update(overrides)
    return Settings(**values)


def _row(**overrides) -> dict:
    base = {
        "id": "job-123",
        "site": "bayt",
        "job_url": "https://www.bayt.com/en/uae/jobs/qa-engineer-123/",
        "job_url_direct": None,
        "title": "QA Automation Engineer",
        "company": "Acme Labs",
        "location": "Dubai, United Arab Emirates",
        "date_posted": date(2026, 12, 15),
        "job_type": "fulltime",
        "salary_source": "direct_data",
        "interval": "yearly",
        "min_amount": 20000.0,
        "max_amount": 30000.0,
        "currency": "AED",
        "is_remote": False,
        "job_level": "Mid-Senior level",
        "job_function": "Engineering",
        "description": "Own API and UI test automation.",
        "company_url": "https://www.bayt.com/en/uae/companies/acme-123/",
        "company_url_direct": "https://acme.example",
        "skills": ["Python", "Playwright", "python"],
        "experience_range": "3-5 years",
        "work_from_home_type": "Hybrid",
        "emails": None,
        "company_industry": "Fintech",
        "vacancy_count": float("nan"),
    }
    base.update(overrides)
    return base


def _provider(settings=None, **kwargs) -> JobSpyJobProvider:
    settings = settings or _settings()
    kwargs.setdefault("robots_check", lambda url: True)
    kwargs.setdefault("sleep_fn", lambda seconds: None)
    return JobSpyJobProvider(settings=settings, **kwargs)


def test_map_jobspy_row_preserves_fields_and_unknowns() -> None:
    record = map_jobspy_row(_row(), "bayt")
    assert record is not None
    assert record.title == "QA Automation Engineer"
    assert record.company_name == "Acme Labs"
    assert record.provider == "jobspy"
    assert record.board == "bayt"
    assert record.source == "jobspy:bayt"
    assert record.external_id == "job-123"
    assert record.url.startswith("https://www.bayt.com/")
    assert record.location_city == "Dubai"
    assert record.location_country == "United Arab Emirates"
    assert record.posted_at == datetime(2026, 12, 15, tzinfo=UTC)
    assert record.employment_type == "full-time"
    assert record.salary_min == 20000.0
    assert record.salary_max == 30000.0
    assert record.salary_currency == "AED"
    assert record.salary_interval == "yearly"
    assert record.workplace_type == "Hybrid"
    assert record.seniority == "Mid-Senior level"
    assert record.skills == ["Python", "Playwright"]
    assert record.experience_range == "3-5 years"
    assert record.description == "Own API and UI test automation."
    assert record.company_url == "https://acme.example"
    assert record.company_domain is None
    assert record.expires_at is None
    assert record.raw["jobspy"]["company_industry"] == "Fintech"
    assert record.raw["jobspy"]["vacancy_count"] is None


def test_map_jobspy_row_rejects_rows_without_title_or_url_and_handles_missing() -> None:
    assert map_jobspy_row(_row(title="   "), "bayt") is None
    assert map_jobspy_row(_row(job_url=None, job_url_direct=None), "bayt") is None
    fallback = map_jobspy_row(_row(job_url=None, job_url_direct="https://example.com/job"), "bayt")
    assert fallback is not None and fallback.url == "https://example.com/job"

    sparse = {
        "title": "SDET",
        "job_url": "https://example.com/sdet",
        "company": None,
        "location": float("nan"),
        "date_posted": "NaT",
        "min_amount": "nan",
        "max_amount": None,
        "skills": None,
        "is_remote": True,
        "job_type": "contract",
    }
    record = map_jobspy_row(sparse, "linkedin")
    assert record is not None
    assert record.company_name is None
    assert record.location is None
    assert record.posted_at is None
    assert record.salary_min is None
    assert record.skills is None
    assert record.workplace_type == "remote"
    assert record.employment_type == "contract"


def test_disabled_provider_is_unavailable_and_reports_health() -> None:
    settings = _settings(jobspy_enabled=False)
    provider = _provider(settings)
    assert not provider.enabled()
    health = provider.health_check()
    assert health.healthy is False
    assert "JOBSPY_ENABLED" in health.detail
    with pytest.raises(ProviderUnavailable):
        provider.search(JobSearchQuery(search_term="QA Engineer", location="Dubai, UAE"))


def test_enabled_health_lists_configured_sites_without_network() -> None:
    provider = _provider(_settings(jobspy_sites="bayt, ziprecruiter, madeup"))
    health = provider.health_check()
    assert health.healthy is True
    assert "bayt" in health.detail
    assert "zip_recruiter" in health.detail
    assert "unsupported=madeup" in health.detail


def test_robots_gate_blocks_disallowed_sites_before_any_scrape_call() -> None:
    calls: list[dict] = []
    checked: list[str] = []

    def scrape(**kwargs):
        calls.append(kwargs)
        return FakeFrame([_row()])

    def robots(url: str) -> bool:
        checked.append(url)
        return "bayt.com" in url

    provider = _provider(scrape_fn=scrape, robots_check=robots)
    query = JobSearchQuery(
        search_term="QA Automation Engineer",
        location="Dubai, UAE",
        sites=["bayt", "linkedin", "indeed", "glassdoor"],
    )
    result = provider.search(query)
    assert set(result.blocked) == {"linkedin", "indeed", "glassdoor"}
    assert len(result.jobs) == 1
    assert result.jobs[0].board == "bayt"
    # Only Bayt's scraper was invoked; blocked sites never reached JobSpy.
    assert len(calls) == 1
    assert calls[0]["site_name"] == "bayt"
    assert len(checked) == 4
    assert result.stats["by_site"]["bayt"]["jobs"] == 1
    assert result.stats["by_site"]["bayt"]["requests"] == 1
    assert result.stats["sites_run"] == ["bayt"]


def test_bayt_kwargs_omit_robots_disallowed_filter_params() -> None:
    calls: list[dict] = []

    def scrape(**kwargs):
        calls.append(kwargs)
        return FakeFrame([])

    provider = _provider(scrape_fn=scrape)
    provider.search(
        JobSearchQuery(
            search_term="QA Automation Engineer",
            location="Dubai, UAE",
            sites=["bayt"],
            results_wanted=25,
            offset=10,
            hours_old=24,
            is_remote=True,
            fetch_description=False,
        )
    )
    assert len(calls) == 1
    kwargs = calls[0]
    assert kwargs["site_name"] == "bayt"
    assert kwargs["results_wanted"] == 25
    assert kwargs["offset"] == 10
    assert kwargs["fetch_description"] is False
    assert kwargs["is_remote"] is None
    assert kwargs["hours_old"] is None
    assert kwargs["job_type"] is None
    assert kwargs["easy_apply"] is None


def test_non_bayt_sites_receive_supported_parameters() -> None:
    calls: list[dict] = []

    def scrape(**kwargs):
        calls.append(kwargs)
        return FakeFrame([])

    provider = _provider(scrape_fn=scrape)
    provider.search(
        JobSearchQuery(
            search_term="SDET",
            location="Dubai, UAE",
            sites=["indeed", "linkedin"],
            hours_old=72,
            is_remote=True,
            country_indeed="United Arab Emirates",
            fetch_description=True,
        )
    )
    by_site = {call["site_name"]: call for call in calls}
    assert by_site["indeed"]["country_indeed"] == "United Arab Emirates"
    assert by_site["indeed"]["hours_old"] == 72
    assert by_site["indeed"]["is_remote"] is True
    assert by_site["indeed"]["fetch_description"] is True
    assert by_site["linkedin"]["hours_old"] == 72
    assert "country_indeed" not in by_site["linkedin"]


def test_bayt_age_filter_is_applied_locally_when_hours_old_is_set() -> None:
    now = datetime.now(UTC)
    fresh = _row(
        job_url="https://www.bayt.com/en/uae/jobs/fresh/",
        date_posted=now - timedelta(hours=2),
    )
    stale = _row(
        job_url="https://www.bayt.com/en/uae/jobs/stale/",
        date_posted=now - timedelta(days=5),
    )
    unknown = _row(job_url="https://www.bayt.com/en/uae/jobs/unknown/", date_posted=None)
    provider = _provider(scrape_fn=lambda **kwargs: FakeFrame([fresh, stale, unknown]))
    result = provider.search(
        JobSearchQuery(
            search_term="QA Engineer",
            location="Dubai, UAE",
            sites=["bayt"],
            hours_old=24,
        )
    )
    urls = {job.url for job in result.jobs}
    assert urls == {
        "https://www.bayt.com/en/uae/jobs/fresh/",
        "https://www.bayt.com/en/uae/jobs/unknown/",
    }


def test_partial_failure_is_isolated_and_usage_is_recorded_per_site() -> None:
    usage: list[dict] = []

    def scrape(**kwargs):
        if kwargs["site_name"] == "bayt":
            return FakeFrame([_row()])
        raise ProviderError("upstream blocked")

    provider = _provider(scrape_fn=scrape, usage_recorder=lambda **kw: usage.append(kw))
    result = provider.search(
        JobSearchQuery(
            search_term="QA Automation Engineer",
            location="Dubai, UAE",
            sites=["bayt", "linkedin"],
        )
    )
    assert len(result.jobs) == 1
    assert result.jobs[0].board == "bayt"
    assert "linkedin" in result.errors
    assert "upstream blocked" in result.errors["linkedin"]
    operations = {(item["provider"], item["operation"]): item for item in usage}
    assert operations[("jobspy", "search_bayt")]["success"] is True
    assert operations[("jobspy", "search_linkedin")]["success"] is False
    assert "upstream blocked" in operations[("jobspy", "search_linkedin")]["error"]
    assert operations[("jobspy", "search_linkedin")]["requests"] == 1


def test_retries_with_backoff_and_reports_exhausted_attempts() -> None:
    attempts = {"count": 0, "fail_until": 2}
    sleeps: list[float] = []
    usage: list[dict] = []

    def scrape(**kwargs):
        attempts["count"] += 1
        if attempts["count"] <= attempts["fail_until"]:
            raise RuntimeError("temporary")
        return FakeFrame([_row()])

    settings = _settings(jobspy_max_retries=2, jobspy_backoff_seconds=0.5)
    provider = _provider(
        settings,
        scrape_fn=scrape,
        sleep_fn=sleeps.append,
        usage_recorder=lambda **kw: usage.append(kw),
    )
    ok = provider.search(JobSearchQuery(search_term="QA", location="Dubai, UAE", sites=["bayt"]))
    assert attempts["count"] == 3
    assert sleeps == [0.5, 1.0]
    assert len(ok.jobs) == 1
    assert not ok.errors
    assert usage[-1]["requests"] == 3
    assert usage[-1]["success"] is True

    attempts = {"count": 0, "fail_until": 99}
    sleeps.clear()
    usage.clear()
    failed = provider.search(
        JobSearchQuery(search_term="QA", location="Dubai, UAE", sites=["bayt"])
    )
    assert attempts["count"] == 3
    assert not failed.jobs
    assert "temporary" in failed.errors["bayt"]
    assert usage[-1]["success"] is False


def test_jobspy_attrs_errors_with_partial_rows_are_preserved() -> None:
    frame = FakeFrame(
        [_row()],
        attrs={"errors": {"bayt": "page 2 failed"}, "warnings": {"bayt": ["slow"]}},
    )
    usage: list[dict] = []
    provider = _provider(scrape_fn=lambda **kw: frame, usage_recorder=lambda **kw: usage.append(kw))
    result = provider.search(
        JobSearchQuery(search_term="QA", location="Dubai, UAE", sites=["bayt"])
    )
    assert len(result.jobs) == 1
    assert result.errors["bayt"] == "page 2 failed"
    assert result.stats["warnings"]["bayt"] == ["slow"]
    assert usage[-1]["success"] is False


def test_timeout_aborts_wait_and_returns_site_error() -> None:
    def scrape(**kwargs):
        time.sleep(0.35)
        return FakeFrame([_row()])

    settings = _settings(jobspy_timeout_seconds=0.05, jobspy_max_retries=0)
    provider = _provider(settings, scrape_fn=scrape)
    started = time.monotonic()
    result = provider.search(
        JobSearchQuery(search_term="QA", location="Dubai, UAE", sites=["bayt"])
    )
    elapsed = time.monotonic() - started
    assert elapsed < 0.25
    assert "timed out" in result.errors["bayt"]
    assert result.jobs == []


def test_cancellation_prevents_further_scrape_calls() -> None:
    calls: list[dict] = []
    provider = _provider(scrape_fn=lambda **kw: calls.append(kw) or FakeFrame([_row()]))
    result = provider.search(
        JobSearchQuery(
            search_term="QA",
            location="Dubai, UAE",
            sites=["bayt"],
            cancel_check=lambda: True,
        )
    )
    assert calls == []
    assert result.stats["cancelled"] is True
    assert result.errors["bayt"] == "cancelled"


def test_unknown_sites_are_reported_without_calling_jobspy() -> None:
    calls: list[dict] = []
    provider = _provider(scrape_fn=lambda **kw: calls.append(kw) or FakeFrame([]))
    result = provider.search(
        JobSearchQuery(search_term="QA", location="Dubai, UAE", sites=["madeup"])
    )
    assert calls == []
    assert "unsupported" in result.errors["madeup"]


def test_sites_run_concurrently_up_to_configured_limit() -> None:
    lock = threading.Lock()
    state = {"active": 0, "max_active": 0}
    barrier = threading.Barrier(2, timeout=2)

    def scrape(**kwargs):
        with lock:
            state["active"] += 1
            state["max_active"] = max(state["max_active"], state["active"])
        try:
            barrier.wait()
            time.sleep(0.02)
        finally:
            with lock:
                state["active"] -= 1
        return FakeFrame([])

    provider = _provider(
        _settings(jobspy_max_concurrency=2),
        scrape_fn=scrape,
    )
    result = provider.search(
        JobSearchQuery(
            search_term="QA",
            location="Dubai, UAE",
            sites=["bayt", "linkedin"],
        )
    )
    assert state["max_active"] == 2
    assert set(result.stats["by_site"]) == {"bayt", "linkedin"}
    assert not result.errors


def test_location_guard_drops_foreign_rows_when_board_ignores_location() -> None:
    assert job_matches_location("Dubai, United Arab Emirates", "Dubai, UAE") is True
    assert job_matches_location("Abu Dhabi, United Arab Emirates", "Dubai, UAE") is False
    assert job_matches_location("Al Kuwait, Kuwait", "Dubai, UAE") is False
    assert job_matches_location("Kuhsan, Afghanistan", "UAE") is False
    assert job_matches_location("Abu Dhabi, UAE", "UAE") is True
    assert job_matches_location("Remote - EMEA", "Dubai, UAE") is True
    assert job_matches_location(None, "Dubai, UAE") is True
    assert job_matches_location("London, United Kingdom", "London") is True

    def scrape(**kwargs):
        return FakeFrame(
            [
                _row(),
                _row(
                    id="job-kuwait",
                    job_url="https://www.bayt.com/en/kuwait/jobs/qc-engineer-1/",
                    location="Al Kuwait, Kuwait",
                ),
            ]
        )

    provider = _provider(scrape_fn=scrape)
    result = provider.search(
        JobSearchQuery(
            search_term="QA Automation Engineer",
            location="Dubai, UAE",
            sites=["bayt"],
            results_wanted=10,
        )
    )
    assert len(result.jobs) == 1
    assert result.jobs[0].location == "Dubai, United Arab Emirates"
    assert result.stats["by_site"]["bayt"]["raw_rows"] == 2
