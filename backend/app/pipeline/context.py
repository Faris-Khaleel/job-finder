from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from sqlalchemy.orm import Session

from app.config import Settings, get_settings
from app.db import SessionLocal
from app.models import ProviderUsage
from app.providers.base import ProviderBlocked, ScrapingProvider
from app.providers.email import (
    HunterVerifier,
    LocalEmailVerifier,
    PatternInferenceProvider,
    PublicSiteEmailProvider,
)
from app.providers.jobs import ATSJobDiscovery
from app.providers.jobspy import JobSpyJobProvider
from app.providers.people import CompanySitePeopleDiscovery, SearchProfilePeopleDiscovery
from app.providers.scraping import (
    Crawl4AIScrapingProvider,
    FirecrawlLocalScrapingProvider,
    NativeScrapingProvider,
    PlaywrightScrapingProvider,
)
from app.providers.search_searxng import SearXNGSearchProvider


def usage_recorder(provider: str, operation: str, **kwargs: Any) -> None:
    """Persist usage in its own session so a rollback never loses accounting."""
    session = SessionLocal()
    try:
        session.add(
            ProviderUsage(
                provider=provider,
                operation=operation,
                run_id=kwargs.get("run_id"),
                requests=kwargs.get("requests", 1) or 1,
                cost_usd=kwargs.get("cost", 0.0) or 0.0,
                latency_ms=kwargs.get("latency_ms"),
                success=kwargs.get("success", True),
                error=kwargs.get("error"),
            )
        )
        session.commit()
    except Exception:
        session.rollback()
    finally:
        session.close()


@dataclass
class ProviderBundle:
    search: SearXNGSearchProvider
    scraper: ScrapingProvider
    fallbacks: list[ScrapingProvider] = field(default_factory=list)
    renderer: PlaywrightScrapingProvider | None = None
    jobs: ATSJobDiscovery | None = None
    job_search: JobSpyJobProvider | None = None
    people_site: CompanySitePeopleDiscovery | None = None
    people_search: SearchProfilePeopleDiscovery | None = None
    public_email: PublicSiteEmailProvider | None = None
    pattern_email: PatternInferenceProvider | None = None
    verifier: LocalEmailVerifier | None = None
    paid_verifier: HunterVerifier | None = None
    settings: Settings = field(default_factory=get_settings)

    def fetch(self, url: str) -> Any:
        """Scrape with the primary provider and configured fallbacks."""
        errors: list[str] = []
        page = None
        for provider in [self.scraper, *self.fallbacks]:
            try:
                page = provider.scrape(url)
            except ProviderBlocked:
                # A robots/SSRF refusal is final: never try a fallback that
                # might bypass the same policy.
                raise
            except Exception as exc:
                errors.append(f"{provider.name}: {exc}")
                continue
            if page.ok and len(page.text) >= 250:
                return page
            errors.append(f"{provider.name}: thin content ({len(page.text)} chars)")
            if page is not None and page.blocked:
                raise ProviderBlocked(f"{provider.name}: blocked {url}")
        if page is None:
            raise RuntimeError(f"all scrapers failed for {url}: {'; '.join(errors)}")
        page.error = page.error or "; ".join(errors[-2:])
        return page


def build_providers(run_id: Any = None) -> ProviderBundle:
    settings = get_settings()
    recorder = usage_recorder

    search = SearXNGSearchProvider(usage_recorder=recorder, run_id=run_id)
    native = NativeScrapingProvider(usage_recorder=recorder, run_id=run_id)
    primary: ScrapingProvider = native
    fallbacks: list[ScrapingProvider] = []

    if settings.firecrawl_local_enabled:
        primary = FirecrawlLocalScrapingProvider(usage_recorder=recorder, run_id=run_id)
    renderer = None
    if settings.playwright_enabled:
        renderer = PlaywrightScrapingProvider(usage_recorder=recorder, run_id=run_id)
        fallbacks.append(renderer)
    if settings.crawl4ai_enabled:
        fallbacks.append(Crawl4AIScrapingProvider(usage_recorder=recorder, run_id=run_id))
    if native is not primary:
        fallbacks.append(native)

    verifier = LocalEmailVerifier(usage_recorder=recorder, run_id=run_id)
    people_engines = [e.strip() for e in settings.searxng_people_engines.split(",") if e.strip()]
    return ProviderBundle(
        search=search,
        scraper=primary,
        fallbacks=fallbacks,
        renderer=renderer,
        jobs=ATSJobDiscovery(usage_recorder=recorder, run_id=run_id),
        job_search=JobSpyJobProvider(usage_recorder=recorder, run_id=run_id),
        people_site=CompanySitePeopleDiscovery(usage_recorder=recorder, run_id=run_id),
        people_search=SearchProfilePeopleDiscovery(
            search,
            engines=people_engines or None,
            usage_recorder=recorder,
            run_id=run_id,
        ),
        public_email=PublicSiteEmailProvider(usage_recorder=recorder, run_id=run_id),
        pattern_email=PatternInferenceProvider(usage_recorder=recorder, run_id=run_id),
        verifier=verifier,
        paid_verifier=HunterVerifier(
            settings.hunter_api_key,
            enabled=settings.hunter_enabled,
            usage_recorder=recorder,
            run_id=run_id,
        ),
        settings=settings,
    )


def db_session() -> Session:
    return SessionLocal()
