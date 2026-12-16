"""Provider contracts.

Every external capability sits behind one of these interfaces so providers can
be swapped without touching the pipeline. Providers must:

* declare capabilities, so the pipeline can pick a working provider;
* expose a health check that never raises;
* respect timeouts and rate limits;
* record usage and cost through a passed-in recorder;
* fail with typed errors so tasks can retry or fall back.
"""

from __future__ import annotations

import abc
import contextlib
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any


class ProviderError(RuntimeError):
    """Base error for provider failures."""


class ProviderUnavailable(ProviderError):
    """Provider is not configured, not running, or missing a credential."""


class ProviderRateLimited(ProviderError):
    """Provider asked us to slow down; callers should back off."""


class ProviderBlocked(ProviderError):
    """Target refused access (robots, auth wall, CAPTCHA). Never bypass."""


@dataclass
class SearchResult:
    url: str
    title: str = ""
    snippet: str = ""
    engine: str | None = None
    rank: int = 0


@dataclass
class ScrapedPage:
    url: str
    final_url: str
    status_code: int
    html: str = ""
    text: str = ""
    markdown: str = ""
    title: str = ""
    links: list[str] = field(default_factory=list)
    provider: str = "native"
    fetched_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    blocked: bool = False
    error: str | None = None

    @property
    def ok(self) -> bool:
        return 200 <= self.status_code < 300 and not self.error and len(self.text) > 40


@dataclass
class DiscoveredCompany:
    name: str
    domain: str | None
    url: str | None
    source_url: str
    source_type: str = "web"
    snippet: str = ""
    confidence: float = 0.4
    industry: str | None = None
    city: str | None = None

    @property
    def sort_key(self) -> tuple[float, str]:
        return (-self.confidence, self.name.lower())


@dataclass
class DiscoveredPerson:
    full_name: str
    title: str | None
    profile_url: str | None
    source_url: str
    snippet: str = ""
    confidence: float = 0.45
    linkedin_url: str | None = None
    email: str | None = None
    location: str | None = None
    location_country: str | None = None
    location_is_uae: bool | None = None


@dataclass
class ContactCandidate:
    value: str
    classification: str
    source_url: str | None
    provider: str
    confidence: float
    is_public: bool = False


@dataclass
class VerificationOutcome:
    value: str
    classification: str
    checks: list[dict[str, Any]] = field(default_factory=list)
    provider: str = "local"
    cost_usd: float = 0.0
    detail: str = ""

    @property
    def is_mailbox_verified(self) -> bool:
        return self.classification == "provider_verified"


@dataclass
class JobRecord:
    title: str
    url: str
    location: str | None = None
    department: str | None = None
    source: str | None = None
    posted_at: datetime | None = None
    raw: dict[str, Any] | None = None
    # Extended, optional fields. Existing ATS/careers providers leave these
    # unset; board providers fill what the source actually published. Unknown
    # values stay None, never guessed.
    provider: str | None = None
    board: str | None = None
    external_id: str | None = None
    company_name: str | None = None
    company_domain: str | None = None
    company_url: str | None = None
    apply_url: str | None = None
    description: str | None = None
    location_city: str | None = None
    location_country: str | None = None
    workplace_type: str | None = None
    employment_type: str | None = None
    seniority: str | None = None
    salary_min: float | None = None
    salary_max: float | None = None
    salary_currency: str | None = None
    salary_interval: str | None = None
    skills: list[str] | None = None
    experience_range: str | None = None
    expires_at: datetime | None = None


@dataclass
class JobSearchQuery:
    search_term: str
    location: str | None = None
    sites: list[str] = field(default_factory=list)
    results_wanted: int = 15
    hours_old: int | None = None
    country_indeed: str = "United Arab Emirates"
    is_remote: bool = False
    fetch_description: bool = False
    offset: int = 0
    cancel_check: Callable[[], bool] | None = None


@dataclass
class JobSearchResult:
    jobs: list[JobRecord] = field(default_factory=list)
    stats: dict[str, Any] = field(default_factory=dict)
    errors: dict[str, str] = field(default_factory=dict)
    blocked: dict[str, str] = field(default_factory=dict)


@dataclass
class ProviderHealth:
    name: str
    healthy: bool
    detail: str = ""
    latency_ms: int | None = None
    checked_at: datetime = field(default_factory=lambda: datetime.now(UTC))


class RateLimiter:
    """Simple thread-safe sliding-window limiter (requests per minute)."""

    def __init__(self, per_minute: int):
        self.per_minute = max(1, per_minute)
        self._events: list[float] = []
        self._lock = threading.Lock()

    def acquire(self) -> None:
        while True:
            with self._lock:
                now = time.monotonic()
                cutoff = now - 60.0
                self._events = [t for t in self._events if t > cutoff]
                if len(self._events) < self.per_minute:
                    self._events.append(now)
                    return
                wait = self._events[0] + 60.0 - now
            time.sleep(min(max(wait, 0.05), 5.0))


UsageRecorder = Callable[..., None]  # (provider, operation, latency_ms, success, cost, error)


class BaseProvider(abc.ABC):
    name: str = "base"
    capabilities: tuple[str, ...] = ()
    paid: bool = False

    def __init__(
        self,
        *,
        timeout: float = 20.0,
        rate_limit_per_minute: int = 30,
        usage_recorder: UsageRecorder | None = None,
        run_id: Any = None,
    ):
        self.timeout = timeout
        self.limiter = RateLimiter(rate_limit_per_minute)
        self.usage_recorder = usage_recorder
        self.run_id = run_id

    @abc.abstractmethod
    def health_check(self) -> ProviderHealth: ...

    def enabled(self) -> bool:
        return True

    def record_usage(
        self,
        operation: str,
        *,
        latency_ms: int | None = None,
        success: bool = True,
        cost: float = 0.0,
        error: str | None = None,
        requests: int = 1,
    ) -> None:
        if not self.usage_recorder:
            return
        # Usage tracking must never break the pipeline.
        with contextlib.suppress(Exception):
            self.usage_recorder(
                provider=self.name,
                operation=operation,
                latency_ms=latency_ms,
                success=success,
                cost=cost,
                error=error,
                requests=requests,
                run_id=self.run_id,
            )

    def timed(self, operation: str):
        provider = self

        class _Timer:
            def __enter__(self):
                self.start = time.monotonic()
                return self

            def __exit__(self, exc_type, exc, tb):
                latency = int((time.monotonic() - self.start) * 1000)
                provider.record_usage(
                    operation,
                    latency_ms=latency,
                    success=exc is None,
                    error=str(exc) if exc else None,
                )
                return False

        return _Timer()


class SearchProvider(BaseProvider):
    capabilities = ("search",)

    @abc.abstractmethod
    def search(
        self,
        query: str,
        *,
        limit: int = 10,
        language: str | None = "en",
        engines: list[str] | None = None,
    ) -> list[SearchResult]: ...


class ScrapingProvider(BaseProvider):
    capabilities = ("scrape",)

    @abc.abstractmethod
    def scrape(self, url: str, *, render: bool | None = None) -> ScrapedPage: ...


class CompanyDiscoveryProvider(BaseProvider):
    capabilities = ("company_discovery",)

    @abc.abstractmethod
    def discover(self, criteria: Any) -> list[DiscoveredCompany]: ...


class CompanyEnrichmentProvider(BaseProvider):
    capabilities = ("company_enrichment",)

    @abc.abstractmethod
    def enrich(self, company: Any, pages: list[ScrapedPage]) -> dict[str, Any]: ...


class PeopleDiscoveryProvider(BaseProvider):
    capabilities = ("people_discovery",)

    @abc.abstractmethod
    def discover(
        self, company: Any, target_titles: list[str] | None = None
    ) -> list[DiscoveredPerson]: ...


class ContactEnrichmentProvider(BaseProvider):
    capabilities = ("contact_enrichment",)

    @abc.abstractmethod
    def enrich(
        self, person: Any, company: Any, known_emails: list[str] | None = None
    ) -> list[ContactCandidate]: ...


class ContactVerificationProvider(BaseProvider):
    capabilities = ("contact_verification",)

    @abc.abstractmethod
    def verify(self, email: str) -> VerificationOutcome: ...


class JobDiscoveryProvider(BaseProvider):
    capabilities = ("job_discovery",)

    @abc.abstractmethod
    def discover(self, company: Any) -> list[JobRecord]: ...


class JobSearchProvider(BaseProvider):
    """Campaign-driven job board search (not scoped to one company)."""

    capabilities = ("job_search",)

    @abc.abstractmethod
    def search(self, query: JobSearchQuery) -> JobSearchResult: ...


class LLMProvider(BaseProvider):
    capabilities = ("llm",)

    @abc.abstractmethod
    def complete_json(self, prompt: str, schema_hint: str) -> dict[str, Any] | None: ...
