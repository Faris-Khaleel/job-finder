"""Discovery stages.

Each stage is a pure-ish function of (db, providers, task) that may enqueue
follow-up tasks. Stages are independently executable, resumable and idempotent:
unique idempotency keys prevent duplicate work when a task is retried.
"""

from __future__ import annotations

import json
import re
import threading
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.enums import (
    CLASSIFICATION_RANK,
    ContactClassification,
    Department,
    OutreachStatus,
    ReviewStatus,
    Seniority,
)
from app.models import (
    AppSetting,
    Campaign,
    CampaignCompany,
    CampaignContact,
    Company,
    CompanyDomain,
    CompanyLocation,
    ContactMethod,
    ContactVerification,
    EmploymentHistory,
    HiringSignal,
    JobOpening,
    Person,
    ProfessionalProfile,
)
from app.pipeline.context import ProviderBundle
from app.providers.base import DiscoveredPerson, ScrapedPage
from app.providers.discovery import DiscoveryCriteria, SearchEngineCompanyDiscovery
from app.providers.email import is_role_email
from app.providers.jobs import parse_jobs_from_careers_page
from app.providers.people import profile_mentions_company
from app.services.dedupe import (
    add_evidence,
    find_or_create_company,
    find_or_create_person,
)
from app.services.normalize import (
    find_uae_city,
    is_non_company_host,
    mentions_uae,
    normalize_company_name,
    normalize_email,
    normalize_name,
    normalize_url,
)
from app.services.scoring import ScoringContext, score_person
from app.services.site import pick_pages
from app.services.suppression import (
    email_suppressed,
    person_suppression_reason,
    reconcile_person_suppression,
)
from app.services.titles import classify_title, matches_target_title


@dataclass
class StageResult:
    stats: dict[str, Any] = field(default_factory=dict)
    next_tasks: list[dict[str, Any]] = field(default_factory=list)
    note: str | None = None


def utcnow() -> datetime:
    return datetime.now(UTC)


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------


def _max_evidence_confidence(db: Session, entity_type: str, entity_id, field_name: str) -> float:
    from app.models import Evidence

    rows = db.scalars(
        select(Evidence.confidence).where(
            Evidence.entity_type == entity_type,
            Evidence.entity_id == entity_id,
            Evidence.field == field_name,
        )
    ).all()
    return max(rows) if rows else 0.0


def apply_company_field(
    db: Session,
    company: Company,
    field_name: str,
    value: Any,
    *,
    confidence: float,
    source_url: str | None,
    provider: str,
    run_id=None,
    snippet: str = "",
) -> bool:
    """Write a company field only if it is new or better evidenced."""
    if value in (None, "", []):
        return False
    current = getattr(company, field_name, None)
    prior = _max_evidence_confidence(db, "company", company.id, field_name)
    if current not in (None, "", []) and confidence < prior:
        return False
    if current == value:
        return False
    setattr(company, field_name, value)
    add_evidence(
        db,
        entity_type="company",
        entity_id=company.id,
        field=field_name,
        value=str(value)[:2000],
        source_url=source_url,
        source_type=provider,
        snippet=snippet,
        confidence=confidence,
        run_id=run_id,
    )
    return True


def _get_campaign(db: Session, payload: dict[str, Any] | None) -> Campaign | None:
    """Load the campaign from a JSON task payload (UUIDs arrive as strings)."""
    raw = (payload or {}).get("campaign_id")
    if not raw:
        return None
    if not isinstance(raw, uuid.UUID):
        try:
            raw = uuid.UUID(str(raw))
        except ValueError:
            return None
    return db.get(Campaign, raw)


def _company_domains(db: Session, company: Company) -> list[str]:
    domains = [company.domain]
    rows = db.scalars(
        select(CompanyDomain.domain).where(CompanyDomain.company_id == company.id)
    ).all()
    return [d for d in {*domains, *rows} if d]


def _record_page_evidence(db: Session, company: Company, page: ScrapedPage, page_type: str, run_id):
    add_evidence(
        db,
        entity_type="company",
        entity_id=company.id,
        field=f"page:{page_type}",
        value=page.url,
        source_url=page.final_url,
        source_type=page.provider,
        snippet=(page.title or "")[:300],
        confidence=0.8,
        run_id=run_id,
    )


def _ensure_location(
    db: Session, company: Company, city: str | None, country: str | None, url: str | None
):
    if not city and not country:
        return
    existing = db.scalar(
        select(CompanyLocation).where(
            CompanyLocation.company_id == company.id,
            CompanyLocation.city == city,
            CompanyLocation.country == country,
        )
    )
    if existing:
        return
    db.add(
        CompanyLocation(
            company_id=company.id,
            city=city,
            country=country,
            is_uae=(country or "").lower() in {"united arab emirates", "uae", "ae"}
            or city in {"Dubai", "Abu Dhabi", "Sharjah", "Ajman", "Al Ain"},
            source_url=url,
            kind="hq" if company.hq_city in (None, city) else "office",
        )
    )


# ---------------------------------------------------------------------------
# Stage: discover companies
# ---------------------------------------------------------------------------


def stage_discover_companies(db: Session, providers: ProviderBundle, task) -> StageResult:
    payload = task.payload or {}
    campaign = _get_campaign(db, payload)
    stats = {
        "queries": 0,
        "candidates": 0,
        "created": 0,
        "duplicates": 0,
        "enqueued": 0,
        "attached_companies": 0,
    }

    criteria = DiscoveryCriteria(
        country=campaign.target_country if campaign else "United Arab Emirates",
        cities=(
            campaign.target_cities
            if campaign and campaign.target_cities
            else ["Dubai", "Abu Dhabi"]
        ),
        industries=(campaign.industries if campaign and campaign.industries else None),
        keywords=(campaign.keywords if campaign else None),
        max_companies=campaign.max_companies if campaign else 25,
        extra_queries=(campaign.company_filters or {}).get("extra_queries") if campaign else None,
    )

    campaign_limit = campaign.max_companies if campaign else 25
    next_tasks: list[dict[str, Any]] = []
    enqueued_ids: set[Any] = set()

    # A campaign that already has companies attached (seeded, hand-picked or
    # discovered earlier) runs those companies. Search discovery is only a
    # cold-start fallback: for a curated campaign it mostly returns job boards
    # and listicles, which used to fill the run with junk companies.
    attached: list[Company] = []
    if campaign:
        attached = (
            db.execute(
                select(Company)
                .join(CampaignCompany, CampaignCompany.company_id == Company.id)
                .where(CampaignCompany.campaign_id == campaign.id)
                .order_by(CampaignCompany.added_at)
            )
            .scalars()
            .all()
        )
        stats["attached_companies"] = len(attached)

    if attached or (
        campaign and campaign.company_filters and campaign.company_filters.get("no_discovery")
    ):
        candidates = []
    else:
        discovery = SearchEngineCompanyDiscovery(
            providers.search, usage_recorder=providers.search.usage_recorder, run_id=task.run_id
        )
        candidates = discovery.discover(criteria)
        stats["queries"] = len(discovery.build_queries(criteria))
        stats["candidates"] = len(candidates)

    for candidate in candidates:
        if stats["enqueued"] >= campaign_limit:
            break
        if candidate.domain and is_non_company_host(candidate.domain):
            continue
        company, created = find_or_create_company(
            db,
            name=candidate.name,
            domain=candidate.domain,
            website_url=candidate.url if candidate.domain else None,
            source_url=candidate.source_url,
            source_type=candidate.source_type,
            confidence=candidate.confidence,
        )
        if created:
            stats["created"] += 1
        else:
            stats["duplicates"] += 1
            if company.confidence < candidate.confidence:
                company.confidence = candidate.confidence
        if campaign:
            exists = db.scalar(
                select(CampaignCompany).where(
                    CampaignCompany.campaign_id == campaign.id,
                    CampaignCompany.company_id == company.id,
                )
            )
            if not exists:
                db.add(
                    CampaignCompany(
                        campaign_id=campaign.id, company_id=company.id, status="discovered"
                    )
                )
        stats["enqueued"] += 1
        enqueued_ids.add(company.id)
        next_tasks.extend(_company_tasks(company, campaign))

    for company in attached:
        if stats["enqueued"] >= campaign_limit:
            break
        if company.id in enqueued_ids:
            continue
        enqueued_ids.add(company.id)
        stats["enqueued"] += 1
        next_tasks.extend(_company_tasks(company, campaign))

    if campaign and (campaign.job_search_terms or campaign.target_titles or campaign.keywords):
        next_tasks.append(
            {
                "stage": "discover_job_listings",
                "payload": {"campaign_id": str(campaign.id)},
            }
        )

    db.flush()
    return StageResult(stats=stats, next_tasks=next_tasks)


def _company_tasks(company: Company, campaign: Campaign | None) -> list[dict[str, Any]]:
    base = {"campaign_id": str(campaign.id) if campaign else None}
    return [
        {
            "stage": "enrich_company",
            "task_type": "enrich_company",
            "company_id": company.id,
            "payload": base,
        },
        {
            "stage": "discover_jobs",
            "task_type": "discover_jobs",
            "company_id": company.id,
            "payload": base,
        },
    ]


# ---------------------------------------------------------------------------
# Stage: enrich company
# ---------------------------------------------------------------------------


def stage_enrich_company(db: Session, providers: ProviderBundle, task) -> StageResult:
    company = db.get(Company, task.company_id)
    if not company:
        return StageResult(note="company missing")
    settings = providers.settings
    stats = {"pages_fetched": 0, "fields": 0, "people_page_links": 0}
    pages: list[ScrapedPage] = []

    homepage_url = company.website_url or f"https://{company.domain}"
    try:
        home = providers.fetch(homepage_url)
    except Exception as exc:
        raise RuntimeError(f"homepage fetch failed for {homepage_url}: {exc}") from exc
    if not home.ok:
        raise RuntimeError(f"homepage fetch failed for {homepage_url}: {home.error or 'not ok'}")
    home.page_type = "home"  # type: ignore[attr-defined]
    pages.append(home)
    stats["pages_fetched"] += 1
    _record_page_evidence(db, company, home, "home", task.run_id)

    # Follow redirects: tabby.ai -> tabby.ai/en-AE etc.
    if home.final_url and normalize_url(home.final_url):
        company.website_url = home.final_url
    # Some sites render navigation client-side, leaving a static fetch with no
    # usable links. Use same-site search results to recover the key pages.
    if len(home.links) < 5:
        from urllib.parse import urlparse

        site_host = urlparse(home.final_url).hostname or company.domain or ""
        extra: list[str] = []
        for query in (
            f"site:{site_host} about",
            f"site:{site_host} team",
            f"site:{site_host} careers",
            f"site:{site_host} contact",
        ):
            try:
                for result in providers.search.search(query, limit=5):
                    host = (urlparse(result.url).hostname or "").lower()
                    if host == site_host or host.endswith("." + site_host):
                        extra.append(result.url)
            except Exception:
                continue
        home.links = list(dict.fromkeys([*home.links, *extra]))
    picked = pick_pages(home.final_url, home.links, company.domain, settings.max_pages_per_company)
    stats["people_page_links"] = len(picked)
    for page_type, url in picked:
        try:
            page = providers.fetch(url)
        except Exception:
            continue
        if not page.ok:
            continue
        page.page_type = page_type  # type: ignore[attr-defined]
        pages.append(page)
        stats["pages_fetched"] += 1
        _record_page_evidence(db, company, page, page_type, task.run_id)

    # Extract company facts deterministically.
    from app.providers.enrichment import WebsiteCompanyEnrichment

    enricher = WebsiteCompanyEnrichment(
        usage_recorder=providers.search.usage_recorder, run_id=task.run_id
    )
    enrich = enricher.enrich(company, pages)
    fields = enrich.get("fields", {})
    for field_name, value in fields.items():
        if field_name in {"name"}:
            continue
        written = apply_company_field(
            db,
            company,
            field_name,
            value,
            confidence=next(
                (e["confidence"] for e in enrich["evidence"] if e["field"] == field_name), 0.5
            ),
            source_url=next(
                (e["source_url"] for e in enrich["evidence"] if e["field"] == field_name), home.url
            ),
            provider="website_enrichment",
            run_id=task.run_id,
        )
        stats["fields"] += int(written)

    # A missing description stays missing. Dumping the whole page body here used
    # to leak nav/footer markdown ("# #1 Super app... ![LocationPin](...)") into
    # a field that is presented as a factual description.

    for loc in enrich.get("locations", []):
        _ensure_location(db, company, loc.get("city"), loc.get("country"), loc.get("source_url"))

    company.last_enriched_at = utcnow()
    company.last_verified_at = utcnow()
    company.freshness_expires_at = utcnow() + timedelta(days=providers.settings.freshness_days)
    if company.confidence < enrich.get("confidence", 0.4):
        company.confidence = enrich.get("confidence", company.confidence)
    if company.status in {"discovered", "stale"}:
        company.status = "enriched"

    # Cache pages on the instance for the people stage in this same process;
    # the people stage re-fetches only if absent (e.g. after a restart).
    task.payload = {
        **(task.payload or {}),
        "page_urls": [(getattr(p, "page_type", "other"), p.url) for p in pages],
    }
    payload = task.payload or {}
    contact_discovery = payload.get("contact_discovery_enabled")
    if contact_discovery is None:
        campaign = _get_campaign(db, payload)
        contact_discovery = campaign.contact_discovery_enabled if campaign else True
    next_tasks: list[dict[str, Any]] = []
    if contact_discovery:
        next_tasks.append(
            {
                "stage": "discover_people",
                "task_type": "discover_people",
                "company_id": company.id,
                "payload": {
                    "campaign_id": payload.get("campaign_id"),
                    "page_urls": task.payload["page_urls"],
                },
            }
        )
    db.flush()
    return StageResult(
        stats=stats,
        next_tasks=next_tasks,
        note=None if contact_discovery else "contact discovery disabled by campaign",
    )


# ---------------------------------------------------------------------------
# Stage: discover jobs and hiring signals
# ---------------------------------------------------------------------------


def _external_careers_link(links: list[str], domain: str | None) -> str | None:
    """Pick one non-aggregator careers portal linked from the careers page."""
    from urllib.parse import urlparse

    blocked = {
        "linkedin.com",
        "indeed.com",
        "glassdoor.com",
        "bayt.com",
        "naukrigulf.com",
        "gulftalent.com",
        "facebook.com",
        "twitter.com",
        "x.com",
        "instagram.com",
        "youtube.com",
    }
    for link in links:
        parsed = urlparse(link)
        host = (parsed.hostname or "").lower()
        if not host:
            continue
        if any(host == b or host.endswith("." + b) for b in blocked):
            continue
        same = domain and (host == domain or host.endswith("." + domain))
        if same:
            continue
        if not (host.startswith("careers.") or host.startswith("jobs.") or ".careers." in host):
            continue
        # Skip direct postings; we want the board itself.
        if re.search(r"(^|/)(job|jobs|posting|postings|detail)/", parsed.path or "", re.I):
            continue
        return link
    return None


def stage_discover_jobs(db: Session, providers: ProviderBundle, task) -> StageResult:
    company = db.get(Company, task.company_id)
    if not company:
        return StageResult(note="company missing")
    stats = {"jobs": 0, "new": 0, "ats": None}

    careers_url = company.careers_url
    careers_page: ScrapedPage | None = None
    if careers_url:
        try:
            careers_page = providers.fetch(careers_url)
        except Exception:
            careers_page = None

    if careers_page is None:
        candidates_urls = []
        if company.domain and ".invalid" not in company.domain:
            candidates_urls.append(f"https://careers.{company.domain}")
            candidates_urls.extend(
                f"https://{company.domain}{path}"
                for path in ("/careers", "/jobs", "/company/careers")
            )
        for url in candidates_urls:
            try:
                candidate = providers.fetch(url)
            except Exception:
                continue
            if candidate.ok and len(candidate.text) > 400:
                careers_page = candidate
                company.careers_url = candidate.final_url
                break

    # Careers pages often hand off to a dedicated portal on another host
    # (e.g. talabat.com/careers -> careers.deliveryhero.com/talabat).
    if careers_page is not None:
        portal = _external_careers_link(careers_page.links, company.domain)
        if portal:
            try:
                portal_page = providers.fetch(portal)
                if portal_page.ok:
                    careers_page = portal_page
                    company.careers_url = portal_page.final_url
            except Exception:
                pass

    jobs = []
    if providers.jobs:
        # Some careers pages embed the board with JavaScript; a rendered pass
        # exposes the ATS links that a static fetch cannot see.
        from app.providers.jobs import detect_ats

        has_ats = bool(careers_page and detect_ats(careers_page.html, careers_page.links))
        if careers_page and not has_ats and providers.renderer is not None:
            try:
                rendered = providers.renderer.scrape(careers_page.final_url)
                if rendered.ok:
                    careers_page = rendered
            except Exception:
                pass
        jobs = providers.jobs.discover_for_company(
            domain=company.domain,
            careers_url=careers_url or (careers_page.final_url if careers_page else None),
            careers_html=careers_page.html if careers_page else "",
            careers_links=careers_page.links if careers_page else [],
        )
    if not jobs and careers_page:
        jobs = parse_jobs_from_careers_page(careers_page.html, careers_page.final_url)

    if jobs and providers.jobs:
        # identify which ATS supplied them (for reporting)
        stats["ats"] = jobs[0].source

    from app.services.job_lifecycle import close_job
    from app.services.jobs import ingest_job_record

    stats.update({"new": 0, "duplicates_prevented": 0, "sources_new": 0, "deactivated": 0})
    seen_urls: set[str] = set()
    seen_source_ids: set[Any] = set()
    for job in jobs[:500]:
        if not job.title or not job.url:
            continue
        ingested = ingest_job_record(
            db, job, company=company, now=utcnow(), actor="ats", extractor="ats:board"
        )
        if ingested is None:
            continue
        seen_urls.add(ingested.source.url)
        seen_urls.add(ingested.job.url)
        seen_source_ids.add(ingested.source.id)
        if ingested.created_job:
            stats["new"] += 1
        if ingested.created_source:
            stats["sources_new"] += 1
        if ingested.duplicate_prevented:
            stats["duplicates_prevented"] += 1
    stats["jobs"] = len(jobs)

    if jobs and careers_page is not None and careers_page.ok:
        rows = db.scalars(select(JobOpening).where(JobOpening.company_id == company.id)).all()
        for row in rows:
            if row.url in seen_urls or not row.is_active:
                continue
            other_live = any(
                source.is_active and source.id not in seen_source_ids for source in row.sources
            )
            if other_live:
                continue
            if close_job(
                db,
                row,
                "absent from refreshed company careers/ATS listing",
                status="closed",
                actor="ats",
                now=utcnow(),
                deactivate_sources=True,
            ):
                stats["deactivated"] += 1

    if jobs:
        signal_url = careers_page.final_url if careers_page else None
        existing_signal = db.scalar(
            select(HiringSignal).where(
                HiringSignal.company_id == company.id,
                HiringSignal.kind == "job_postings",
                HiringSignal.url == signal_url,
            )
        )
        detail = ", ".join(sorted({j.title for j in jobs})[:10])[:2000]
        strength = min(1.0, 0.4 + len(jobs) / 20)
        if existing_signal:
            existing_signal.title = f"{len(jobs)} open role(s)"
            existing_signal.detail = detail
            existing_signal.strength = strength
            existing_signal.observed_at = utcnow()
        else:
            db.add(
                HiringSignal(
                    company_id=company.id,
                    kind="job_postings",
                    title=f"{len(jobs)} open role(s)",
                    detail=detail,
                    url=signal_url,
                    strength=strength,
                    observed_at=utcnow(),
                )
            )
        # A UAE role is a strong signal; capture remote eligibility at company level.
        if (
            any("remote" in (j.location or "").lower() for j in jobs)
            and company.remote_hiring is None
        ):
            company.remote_hiring = True
        if company.status in {"discovered", "enriched"}:
            company.status = "qualified"

    db.flush()
    return StageResult(stats=stats)


# ---------------------------------------------------------------------------
# Stage: discover people
# ---------------------------------------------------------------------------


def stage_discover_people(db: Session, providers: ProviderBundle, task) -> StageResult:
    company = db.get(Company, task.company_id)
    if not company:
        return StageResult(note="company missing")
    campaign = _get_campaign(db, task.payload)
    target_titles = campaign.target_titles if campaign and campaign.target_titles else None
    stats = {
        "site_people": 0,
        "search_people": 0,
        "new": 0,
        "updated": 0,
        "foreign_location_skipped": 0,
    }

    # --- 1. company pages (team/leadership/about) ------------------------
    page_urls = (task.payload or {}).get("page_urls") or []
    pages: list[ScrapedPage] = []
    for page_type, url in page_urls:
        if page_type not in {"team", "about", "leadership", "home", "careers"}:
            continue
        try:
            page = providers.fetch(url)
        except Exception:
            continue
        page.page_type = page_type  # type: ignore[attr-defined]
        pages.append(page)

    site_candidates: list[DiscoveredPerson] = []
    if providers.people_site and pages:
        company._pages = pages  # type: ignore[attr-defined]
        site_candidates = providers.people_site.discover(company, target_titles)
    stats["site_people"] = len(site_candidates)

    # --- 2. public search snippets --------------------------------------
    search_candidates: list[DiscoveredPerson] = []
    if providers.people_search:
        try:
            search_candidates = providers.people_search.discover(company, target_titles)
        except Exception:
            search_candidates = []
    stats["search_people"] = len(search_candidates)

    # Search results must name the company in the title/snippet. The provider
    # already filters, and this second pass keeps the stage safe for any
    # provider implementation, including future ones.
    filtered_search: list[DiscoveredPerson] = [
        person for person in search_candidates if profile_mentions_company(person, company.name)
    ]

    seen_keys: set[str] = set()
    company_key = normalize_company_name(company.name)
    company_tokens = {t for t in company_key.split() if len(t) > 2}
    company_country_is_uae = (company.hq_country or "").strip().lower() in {
        "",
        "ae",
        "uae",
        "united arab emirates",
    }
    for candidate in [*site_candidates, *filtered_search]:
        # Reject profiles that are really the company page or a person merely
        # *named* like the company (e.g. "Tabby Miller" for Tabby).
        normalized_person = normalize_name(candidate.full_name)
        if normalized_person in company_tokens:
            continue
        if normalized_person.split() and normalized_person.split()[0] in company_tokens:
            continue
        if (
            company_country_is_uae
            and candidate.location_is_uae is False
            and candidate.location_country
            and candidate.location_country.lower() != "united arab emirates"
            and not mentions_uae(candidate.snippet)
        ):
            stats["foreign_location_skipped"] += 1
            continue
        match = classify_title(candidate.title or "")
        if (
            campaign
            and campaign.target_titles
            and not matches_target_title(candidate.title or "", campaign.target_titles)
        ):
            continue
        key = normalize_name(candidate.full_name)
        if not key or key in seen_keys:
            continue
        if person_suppression_reason(
            db,
            full_name=candidate.full_name,
            company=company,
            emails=[candidate.email] if candidate.email else None,
        ):
            stats["suppressed_skipped"] = stats.get("suppressed_skipped", 0) + 1
            continue
        if candidate.email and is_role_email(candidate.email):
            candidate.email = None
        seen_keys.add(key)

        person, created = find_or_create_person(
            db,
            full_name=candidate.full_name,
            company=company,
            profile_url=candidate.profile_url,
            linkedin_url=candidate.linkedin_url,
            title=candidate.title,
        )
        if created:
            stats["new"] += 1
        else:
            stats["updated"] += 1

        # Corroboration raises confidence; single-source profiles stay modest.
        boosted = candidate.confidence
        sources = db.scalars(
            select(ProfessionalProfile).where(ProfessionalProfile.person_id == person.id)
        ).all()
        if len(sources) > 1:
            boosted = min(0.92, boosted + 0.12)
        if candidate.email:
            boosted = min(0.95, boosted + 0.05)

        if candidate.title and (person.current_title is None or boosted >= person.confidence):
            person.current_title = candidate.title
            person.title_normalized = normalize_name(candidate.title)
            person.department = match.department.value
            person.seniority = match.seniority.value
        person.confidence = max(person.confidence, boosted)
        person.freshness_expires_at = utcnow() + timedelta(days=providers.settings.freshness_days)
        person.headline = (candidate.snippet or person.headline or "")[:500] or None
        city = find_uae_city(candidate.location or candidate.snippet)
        if city and not person.location_city:
            person.location_city = city
            person.location_country = "United Arab Emirates"
        elif candidate.location_country and not person.location_country:
            person.location_country = candidate.location_country
        if candidate.linkedin_url and not person.linkedin_url:
            person.linkedin_url = candidate.linkedin_url
        if candidate.email:
            _upsert_contact(
                db,
                person,
                candidate.email,
                classification=ContactClassification.PUBLICLY_PUBLISHED.value,
                source_url=candidate.source_url,
                provider="people_discovery",
                confidence=0.85,
                is_public=True,
            )
        add_evidence(
            db,
            entity_type="person",
            entity_id=person.id,
            field="title",
            value=candidate.title,
            source_url=candidate.source_url,
            source_type="company_site" if candidate in site_candidates else "search_snippet",
            snippet=candidate.snippet,
            confidence=candidate.confidence,
            run_id=task.run_id,
        )

        current = db.scalar(
            select(EmploymentHistory).where(
                EmploymentHistory.person_id == person.id,
                EmploymentHistory.company_id == company.id,
                EmploymentHistory.is_current.is_(True),
            )
        )
        if current is None:
            db.add(
                EmploymentHistory(
                    person_id=person.id,
                    company_id=company.id,
                    title=(candidate.title or "Unknown")[:255],
                    department=match.department.value,
                    seniority=match.seniority.value,
                    is_current=True,
                    source_url=candidate.source_url,
                    confidence=candidate.confidence,
                )
            )
        elif candidate.title and candidate.confidence > current.confidence:
            current.title = candidate.title[:255]
            current.confidence = candidate.confidence
            current.source_url = candidate.source_url

    if stats["new"] or stats["updated"]:
        task.payload = {**(task.payload or {}), "people_touched": True}
    db.flush()
    return StageResult(
        stats=stats,
        next_tasks=[
            {
                "stage": "enrich_contacts",
                "task_type": "enrich_contacts",
                "company_id": company.id,
                "payload": {
                    "campaign_id": (task.payload or {}).get("campaign_id"),
                    "page_urls": page_urls,
                },
            }
        ],
    )


def _upsert_contact(
    db: Session,
    person: Person,
    email: str,
    *,
    classification: str,
    source_url: str | None,
    provider: str,
    confidence: float,
    is_public: bool,
) -> ContactMethod | None:
    normalized = normalize_email(email)
    if not normalized:
        raise ValueError(f"invalid email {email}")
    if person.suppressed:
        return None
    company = db.get(Company, person.current_company_id) if person.current_company_id else None
    if email_suppressed(db, normalized, company=company):
        reconcile_person_suppression(db, person)
        return None
    existing = db.scalar(
        select(ContactMethod).where(
            ContactMethod.person_id == person.id,
            ContactMethod.type == "email",
            ContactMethod.normalized_value == normalized,
        )
    )
    rank_new = CLASSIFICATION_RANK[ContactClassification(classification)]
    if existing:
        rank_old = CLASSIFICATION_RANK[ContactClassification(existing.classification)]
        if rank_new > rank_old or (rank_new == rank_old and confidence > existing.confidence):
            existing.classification = classification
            existing.source_url = source_url or existing.source_url
            existing.provider = provider
            existing.confidence = confidence
        existing.is_public = existing.is_public or is_public
        return existing
    method = ContactMethod(
        person_id=person.id,
        type="email",
        value=normalized,
        normalized_value=normalized,
        classification=classification,
        source_url=source_url,
        provider=provider,
        confidence=confidence,
        is_public=is_public,
    )
    db.add(method)
    db.flush()
    return method


# ---------------------------------------------------------------------------
# Stage: enrich + verify contacts
# ---------------------------------------------------------------------------


def stage_enrich_contacts(db: Session, providers: ProviderBundle, task) -> StageResult:
    company = db.get(Company, task.company_id)
    if not company:
        return StageResult(note="company missing")
    stats = {"people": 0, "public_emails": 0, "inferred": 0}

    # Collect published addresses from the company's pages once.
    known_emails: list[dict[str, str]] = []
    page_urls = (task.payload or {}).get("page_urls") or []
    if not page_urls:
        # rebuild from evidence so the stage works after a restart
        from app.models import Evidence

        rows = db.scalars(
            select(Evidence).where(
                Evidence.entity_type == "company",
                Evidence.entity_id == company.id,
                Evidence.field.like("page:%"),
            )
        ).all()
        page_urls = [(row.field.split(":", 1)[1], row.value or "") for row in rows]
    for page_type, url in page_urls:
        if page_type not in {"team", "about", "contact", "home", "careers"}:
            continue
        try:
            page = providers.fetch(url)
        except Exception:
            continue
        from app.services.normalize import extract_emails

        for email in [*extract_emails(page.html), *extract_emails(page.text)]:
            known_emails.append({"email": email, "source_url": page.url})

    people = db.scalars(select(Person).where(Person.current_company_id == company.id)).all()
    for person in people:
        stats["people"] += 1
        if person.suppressed or person_suppression_reason(db, person):
            reconcile_person_suppression(db, person)
            continue
        if providers.public_email:
            for candidate in providers.public_email.enrich(person, company, known_emails):
                _upsert_contact(
                    db,
                    person,
                    candidate.value,
                    classification=candidate.classification,
                    source_url=candidate.source_url,
                    provider=candidate.provider,
                    confidence=candidate.confidence,
                    is_public=True,
                )
                stats["public_emails"] += 1
        if providers.pattern_email:
            existing = db.scalars(
                select(ContactMethod).where(ContactMethod.person_id == person.id)
            ).all()
            if not any(m.classification != ContactClassification.INVALID.value for m in existing):
                for candidate in providers.pattern_email.enrich(person, company, known_emails):
                    _upsert_contact(
                        db,
                        person,
                        candidate.value,
                        classification=candidate.classification,
                        source_url=candidate.source_url,
                        provider=candidate.provider,
                        confidence=candidate.confidence,
                        is_public=False,
                    )
                    stats["inferred"] += 1
    db.flush()
    return StageResult(
        stats=stats,
        next_tasks=[
            {
                "stage": "verify_contacts",
                "task_type": "verify_contacts",
                "company_id": company.id,
                "payload": {"campaign_id": (task.payload or {}).get("campaign_id")},
            }
        ],
    )


def merge_verification_classification(current: str, outcome: str, *, inferred: bool = False) -> str:
    """Apply a verification verdict without losing provenance.

    Pattern-inferred contacts never become exportable on an MX-only check: an
    inferred address stays ``inferred`` even when the domain has valid MX (or
    when SMTP accepts it). Only invalid/catch-all verification is recorded as a
    stricter negative signal. Non-inferred contacts keep the old ordering rule.
    """
    if inferred:
        if outcome in {
            ContactClassification.INVALID.value,
            ContactClassification.CATCH_ALL.value,
        }:
            return outcome
        return ContactClassification.INFERRED.value
    rank_new = CLASSIFICATION_RANK[ContactClassification(outcome)]
    rank_old = CLASSIFICATION_RANK[ContactClassification(current)]
    # Never downgrade published evidence to a weaker verdict unless invalid.
    if outcome == ContactClassification.INVALID.value or rank_new > rank_old:
        return outcome
    return current


def stage_verify_contacts(db: Session, providers: ProviderBundle, task) -> StageResult:
    company = db.get(Company, task.company_id)
    if not company:
        return StageResult(note="company missing")
    stats = {"checked": 0, "verified": 0, "domain_validated": 0, "invalid": 0, "catch_all": 0}

    methods = db.scalars(
        select(ContactMethod)
        .join(Person, Person.id == ContactMethod.person_id)
        .where(Person.current_company_id == company.id, ContactMethod.type == "email")
    ).all()
    for method in methods:
        if method.last_checked_at:
            checked = method.last_checked_at
            if checked.tzinfo is None:
                checked = checked.replace(tzinfo=UTC)
            if (utcnow() - checked) < timedelta(days=30):
                continue
        outcome = providers.verifier.verify(method.value)
        stats["checked"] += 1
        method.classification = merge_verification_classification(
            method.classification,
            outcome.classification,
            inferred=method.provider == "pattern_inference"
            or method.classification == ContactClassification.INFERRED.value,
        )
        method.last_checked_at = utcnow()
        if method.classification == ContactClassification.PROVIDER_VERIFIED.value:
            method.verified_at = utcnow()
            stats["verified"] += 1
        elif method.classification == ContactClassification.DOMAIN_VALIDATED.value:
            stats["domain_validated"] += 1
        elif method.classification == ContactClassification.INVALID.value:
            stats["invalid"] += 1
        elif method.classification == ContactClassification.CATCH_ALL.value:
            stats["catch_all"] += 1
        for check in outcome.checks:
            db.add(
                ContactVerification(
                    contact_method_id=method.id,
                    check=check.get("check", "unknown"),
                    result=str(check.get("result", ""))[:40],
                    detail=check.get("detail"),
                    provider=outcome.provider,
                    cost_usd=outcome.cost_usd,
                )
            )
    db.flush()
    return StageResult(
        stats=stats,
        next_tasks=[
            {
                "stage": "score_contacts",
                "task_type": "score_contacts",
                "company_id": company.id,
                "payload": {"campaign_id": (task.payload or {}).get("campaign_id")},
            }
        ],
    )


# ---------------------------------------------------------------------------
# Stage: score contacts
# ---------------------------------------------------------------------------


def _open_jobs_context(db: Session, company: Company) -> tuple[int, dict[str, int], float]:
    jobs = db.scalars(
        select(JobOpening).where(
            JobOpening.company_id == company.id, JobOpening.is_active.is_(True)
        )
    ).all()
    by_dept: dict[str, int] = {}
    for job in jobs:
        dept = job.department or "other"
        by_dept[dept] = by_dept.get(dept, 0) + 1
    signal = db.scalar(
        select(HiringSignal)
        .where(HiringSignal.company_id == company.id)
        .order_by(HiringSignal.observed_at.desc())
    )
    return len(jobs), by_dept, signal.strength if signal else 0.0


def _operator_overrides(db: Session) -> dict[str, Any]:
    row = db.get(AppSetting, "overrides")
    return dict(row.value) if row and row.value else {}


def stage_score_contacts(db: Session, providers: ProviderBundle, task) -> StageResult:
    payload = task.payload or {}
    campaign = _get_campaign(db, payload)
    company = db.get(Company, task.company_id)
    if not company:
        return StageResult(note="company missing")

    stats = {"scored": 0, "selected": 0, "eligible": 0, "below_threshold": 0}
    total_jobs, jobs_by_dept, signal_strength = _open_jobs_context(db, company)
    ctx = ScoringContext(
        target_cities=list(campaign.target_cities or []) if campaign else [],
        target_country=campaign.target_country if campaign else "United Arab Emirates",
        company_country=company.hq_country,
        company_city=company.hq_city,
        open_jobs_total=total_jobs,
        open_jobs_by_department=jobs_by_dept,
        hiring_signal_strength=signal_strength,
    )
    weights = (
        (campaign.scoring_config or {}).get("weights")
        if campaign and campaign.scoring_config
        else None
    )
    overrides = _operator_overrides(db)
    if not weights:
        weights = overrides.get("scoring_weights") or providers.settings.weights()

    people = db.scalars(select(Person).where(Person.current_company_id == company.id)).all()
    scored: list[tuple[float, Person, Any]] = []
    for person in people:
        if person.suppressed:
            continue
        dept = Department(person.department)
        seniority = Seniority(person.seniority)
        match = classify_title(person.current_title or "")
        breakdown = score_person(
            department=dept,
            seniority=seniority,
            employment_confidence=person.confidence,
            city=person.location_city,
            country=person.location_country,
            is_people_manager=match.is_people_manager,
            ctx=ctx,
            weights=weights,
        )
        person.relevance_score = round(breakdown.total, 2)
        person.hiring_influence = breakdown.hiring_influence
        person.review_status = (
            ReviewStatus.NEEDS_REVIEW.value
            if person.review_status == ReviewStatus.PENDING.value
            else person.review_status
        )
        add_evidence(
            db,
            entity_type="person",
            entity_id=person.id,
            field="relevance_score",
            value=str(breakdown.total),
            source_url=None,
            source_type="scoring",
            snippet=json.dumps(breakdown.as_dict()),
            confidence=0.9,
            run_id=task.run_id,
        )
        scored.append((breakdown.total, person, breakdown))
        stats["scored"] += 1

    scored.sort(key=lambda item: item[0], reverse=True)
    per_company = (
        campaign.contacts_per_company
        if campaign
        else int(
            overrides.get(
                "default_contacts_per_company",
                providers.settings.default_contacts_per_company,
            )
        )
    )
    min_relevance = _min_relevance_score(campaign, overrides, providers.settings)
    stats["below_threshold"] = sum(1 for score, _, _ in scored if score < min_relevance)
    selected = _select_contacts(scored, per_company, min_score=min_relevance)
    stats["selected"] = len(selected)

    if campaign:
        for rank, (total, person, _) in enumerate(selected, start=1):
            existing = db.scalar(
                select(CampaignContact).where(
                    CampaignContact.campaign_id == campaign.id,
                    CampaignContact.person_id == person.id,
                )
            )
            if existing:
                existing.relevance_score = total
                existing.confidence = person.confidence
                existing.rank = rank
                continue
            db.add(
                CampaignContact(
                    campaign_id=campaign.id,
                    person_id=person.id,
                    company_id=company.id,
                    relevance_score=total,
                    confidence=person.confidence,
                    rank=rank,
                    status="candidate",
                )
            )
        # Pipeline-owned review state for anyone not selected this run. Human
        # approvals are preserved; suppression is never touched.
        selected_ids = {person.id for _, person, _ in selected}
        for contact in db.scalars(
            select(CampaignContact).where(
                CampaignContact.campaign_id == campaign.id,
                CampaignContact.company_id == company.id,
            )
        ).all():
            if contact.person_id not in selected_ids:
                db.delete(contact)
        for _, person, _ in scored:
            if person.id in selected_ids or person.suppressed:
                continue
            if person.outreach_status == OutreachStatus.NEEDS_REVIEW.value:
                person.outreach_status = OutreachStatus.NOT_ELIGIBLE.value

    for _, person, _ in selected:
        methods = db.scalars(
            select(ContactMethod).where(ContactMethod.person_id == person.id)
        ).all()
        best_rank = max(
            (CLASSIFICATION_RANK[ContactClassification(m.classification)] for m in methods),
            default=0,
        )
        has_channel = best_rank >= CLASSIFICATION_RANK[ContactClassification.DOMAIN_VALIDATED]
        if person.review_status == ReviewStatus.APPROVED.value and has_channel:
            person.outreach_status = OutreachStatus.APPROVED.value
            stats["eligible"] += 1
        else:
            person.outreach_status = OutreachStatus.NEEDS_REVIEW.value

    db.flush()
    return StageResult(stats=stats)


def _min_relevance_score(campaign: Campaign | None, overrides: dict[str, Any], settings) -> float:
    if campaign and campaign.scoring_config:
        configured = campaign.scoring_config.get("min_relevance_score")
        if configured is not None:
            return float(configured)
    if overrides.get("min_relevance_score") is not None:
        return float(overrides["min_relevance_score"])
    return float(settings.min_relevance_score)


def _select_contacts(
    scored: list[tuple[float, Person, Any]], limit: int, *, min_score: float = 0.0
) -> list[tuple[float, Person, Any]]:
    """Top-N by relevance, with a score floor so weak affiliations are not attached."""
    if limit <= 0:
        return []
    eligible = [item for item in scored if item[0] >= min_score]
    selected = eligible[:limit]
    if len(selected) < 3:
        return selected
    # Ensure a recruiter/HR contact is represented when one is credible.
    has_hr = any(
        p.department == Department.HUMAN_RESOURCES.value and score >= 35 for score, p, _ in selected
    )
    if not has_hr:
        hr = next(
            (
                item
                for item in eligible
                if item[1].department == Department.HUMAN_RESOURCES.value and item[0] >= 35
            ),
            None,
        )
        if hr and hr not in selected:
            selected = [*selected[: limit - 1], hr]
    return selected[:limit]


# ---------------------------------------------------------------------------
# Stage: job board search, candidate matching and job-contact scoring
# ---------------------------------------------------------------------------


def _stage_campaign(db: Session, payload: dict[str, Any] | None) -> Campaign | None:
    return _get_campaign(db, payload)


def _payload_job_ids(payload: dict[str, Any]) -> list[uuid.UUID] | None:
    raw = payload.get("job_ids")
    if raw is None:
        return None
    out: list[uuid.UUID] = []
    for value in raw:
        try:
            out.append(value if isinstance(value, uuid.UUID) else uuid.UUID(str(value)))
        except ValueError:
            continue
    return out


def stage_discover_job_listings(db: Session, providers: ProviderBundle, task) -> StageResult:
    from app.models import DiscoveryRun
    from app.services.job_discovery import discover_jobs_with_provider

    payload = dict(task.payload or {})
    campaign = _stage_campaign(db, payload)
    if payload.get("campaign_id") and campaign is None:
        return StageResult(note="campaign missing")
    if providers.job_search is None:
        return StageResult(note="job search provider not configured")

    # JobSpy calls cancel_check from its per-site worker threads. A SQLAlchemy
    # Session is not thread-safe, so serialize these short reads with a lock.
    cancel_lock = threading.Lock()

    def _cancelled() -> bool:
        if not getattr(task, "run_id", None):
            return False
        with cancel_lock:
            return bool(
                db.scalar(
                    select(DiscoveryRun.cancel_requested).where(DiscoveryRun.id == task.run_id)
                )
            )

    outcome = discover_jobs_with_provider(
        db,
        providers.job_search,
        campaign=campaign,
        overrides=payload,
        settings=getattr(providers, "settings", None),
        cancel_check=_cancelled,
    )
    stats = dict(outcome.stats)
    if outcome.errors:
        stats["error_details"] = outcome.errors
    if outcome.blocked:
        stats["blocked_details"] = outcome.blocked
    if outcome.new_company_ids:
        stats["new_companies"] = len(outcome.new_company_ids)

    next_tasks: list[dict[str, Any]] = []
    if not stats.get("cancelled") and stats.get("queries", 0) > 0:
        score_payload: dict[str, Any] = {}
        if campaign is not None:
            score_payload["campaign_id"] = str(campaign.id)
        if payload.get("profile_id"):
            score_payload["profile_id"] = str(payload["profile_id"])
        next_tasks.append({"stage": "score_jobs", "payload": score_payload})

    enrich_enabled = bool(payload.get("enrich_new_companies"))
    if campaign is not None and campaign.job_enrichment_enabled:
        enrich_enabled = True
    if not stats.get("cancelled") and enrich_enabled and outcome.new_company_ids:
        cap = int(payload.get("max_enrich_companies") or 20)
        contact_discovery = (
            bool(campaign.contact_discovery_enabled)
            if campaign is not None
            else bool(payload.get("contact_discovery_enabled", True))
        )
        for company_id in outcome.new_company_ids[: max(0, cap)]:
            next_tasks.append(
                {
                    "stage": "enrich_company",
                    "company_id": company_id,
                    "payload": {
                        **({"campaign_id": str(campaign.id)} if campaign else {}),
                        "source": "job_board_discovery",
                        "contact_discovery_enabled": contact_discovery,
                    },
                }
            )
    return StageResult(stats=stats, next_tasks=next_tasks, note=outcome.note)


def stage_score_jobs(db: Session, providers: ProviderBundle, task) -> StageResult:
    from app.models import CandidateProfile
    from app.services.job_discovery import campaign_job_ids
    from app.services.job_matching import score_active_jobs

    payload = dict(task.payload or {})
    campaign = _stage_campaign(db, payload)
    settings = providers.settings if providers is not None else None
    profiles: list[Any] = []
    if payload.get("profile_id"):
        try:
            profile = db.get(CandidateProfile, uuid.UUID(str(payload["profile_id"])))
        except ValueError:
            profile = None
        if profile is not None:
            profiles = [profile]
    if not profiles:
        profiles = list(
            db.scalars(select(CandidateProfile).where(CandidateProfile.is_active.is_(True))).all()
        )
    if not profiles:
        return StageResult(stats={"profiles": 0, "scored": 0}, note="no active candidate profiles")

    job_ids = _payload_job_ids(payload)
    if job_ids is None and campaign is not None:
        job_ids = campaign_job_ids(db, campaign.id)
        if not job_ids:
            return StageResult(
                stats={"profiles": len(profiles), "scored": 0},
                note="campaign has no active jobs to score",
            )
    limit = int(payload.get("limit") or 500)
    llm = None
    if settings is not None and settings.candidate_llm_enabled and settings.ollama_enabled:
        from app.providers.llm import OllamaProvider

        llm = OllamaProvider()

    threshold = payload.get("min_job_score")
    if threshold is None and campaign is not None:
        threshold = campaign.min_job_score
    if threshold is not None:
        threshold = float(threshold)

    totals = {"scored": 0, "passed": 0, "disqualified": 0}
    weighted_score = 0.0
    for profile in profiles:
        result = score_active_jobs(
            db,
            profile,
            job_ids=job_ids,
            llm=llm,
            limit=limit,
            threshold=threshold,
            settings=settings,
            queue_approval=True,
        )
        for key in totals:
            totals[key] += int(result.get(key, 0) or 0)
        weighted_score += float(result.get("avg_score", 0.0) or 0.0) * int(
            result.get("scored", 0) or 0
        )
    scored = totals["scored"]
    stats = {
        "profiles": len(profiles),
        **totals,
        "avg_score": round(weighted_score / scored, 1) if scored else 0.0,
    }
    next_tasks: list[dict[str, Any]] = []
    if scored:
        contact_payload: dict[str, Any] = {}
        if campaign is not None:
            contact_payload["campaign_id"] = str(campaign.id)
        if job_ids is not None:
            contact_payload["job_ids"] = [str(job_id) for job_id in job_ids[:500]]
        next_tasks.append({"stage": "score_job_contacts", "payload": contact_payload})
        from app.config import get_settings

        effective_settings = settings or get_settings()
        if effective_settings.cv_tailoring_enabled:
            tailor_payload: dict[str, Any] = {}
            if campaign is not None:
                tailor_payload["campaign_id"] = str(campaign.id)
            if payload.get("profile_id"):
                tailor_payload["profile_id"] = str(payload["profile_id"])
            next_tasks.append({"stage": "tailor_cvs", "payload": tailor_payload})
    return StageResult(stats=stats, next_tasks=next_tasks)


def stage_score_job_contacts(db: Session, providers: ProviderBundle, task) -> StageResult:
    from app.services.job_contacts import score_contacts_for_jobs
    from app.services.job_discovery import campaign_job_ids

    payload = dict(task.payload or {})
    campaign = _stage_campaign(db, payload)
    job_ids = _payload_job_ids(payload)
    if job_ids is None and campaign is not None:
        job_ids = campaign_job_ids(db, campaign.id)
        if not job_ids:
            return StageResult(stats={"jobs": 0, "contacts": 0}, note="no active jobs")
    limit = payload.get("limit")
    stats = score_contacts_for_jobs(
        db,
        job_ids=job_ids,
        limit=int(limit) if limit is not None else None,
        settings=providers.settings if providers is not None else None,
    )
    return StageResult(stats=stats)


def stage_tailor_cvs(db: Session, providers: ProviderBundle, task) -> StageResult:
    from app.config import get_settings
    from app.services.cv_tailoring import tailor_batch

    payload = dict(task.payload or {})
    settings = (getattr(providers, "settings", None) if providers is not None else None) or (
        get_settings()
    )
    if not settings.cv_tailoring_enabled:
        return StageResult(stats={"generated": 0}, note="cv tailoring disabled")
    campaign = _stage_campaign(db, payload)
    profile_id = None
    if payload.get("profile_id"):
        try:
            profile_id = uuid.UUID(str(payload["profile_id"]))
        except ValueError:
            profile_id = None
    limit = payload.get("limit")
    if limit is None:
        limit = settings.cv_tailoring_max_per_run
    outcome = tailor_batch(
        db,
        campaign=campaign,
        profile_id=profile_id,
        limit=int(limit),
        force=bool(payload.get("force", False)),
        settings=settings,
    )
    return StageResult(stats=dict(outcome["stats"]))


def _aware_dt(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def _feed_entries(db: Session, payload: dict[str, Any]) -> list[dict[str, Any]]:
    from app.services.job_intake import feeds_from_config

    raw = payload.get("feeds")
    if isinstance(raw, list):
        return feeds_from_config({"feeds": raw})
    if payload.get("feed_urls"):
        return feeds_from_config({"feeds": payload["feed_urls"]})
    row = db.get(AppSetting, "job_feeds")
    value = row.value if row else None
    if isinstance(value, list):
        return feeds_from_config({"feeds": value})
    if isinstance(value, dict):
        return feeds_from_config(value)
    return []


def _scheduled_company_ids(db: Session, limit: int) -> list[Any]:
    from app.models import JobOpening

    active_company_ids = select(JobOpening.company_id).where(JobOpening.is_active.is_(True))
    stmt = (
        select(Company.id)
        .where((Company.careers_url.is_not(None)) | (Company.id.in_(active_company_ids)))
        .order_by(Company.updated_at.desc())
        .limit(max(0, limit))
    )
    return list(db.scalars(stmt).all())


def stage_scheduled_discovery(db: Session, providers: ProviderBundle, task) -> StageResult:
    """Three-hourly discovery: JobSpy, ATS/careers polling, feeds and backfill."""
    from types import SimpleNamespace

    from app.config import get_settings
    from app.services.automation_policy import automation_halted
    from app.services.job_discovery import discover_jobs_with_provider
    from app.services.job_intake import backfill_descriptions, poll_configured_feeds
    from app.services.provider_state import (
        is_circuit_open,
        record_provider_failure,
        record_provider_success,
    )

    if automation_halted(db):
        return StageResult(stats={"halted": True}, note="halted by global emergency stop")
    payload = dict(task.payload or {})
    settings = getattr(providers, "settings", None) or get_settings()
    now = utcnow()
    stats: dict[str, Any] = {
        "companies_polled": 0,
        "companies_failed": 0,
        "jobs_seen": 0,
        "jobs_new": 0,
        "jobs_merged": 0,
        "duplicates_prevented": 0,
        "jobs_closed": 0,
        "feeds": 0,
        "feeds_ok": 0,
        "feeds_failed": 0,
        "backfill": {},
    }
    errors: list[str] = []

    # 1. Job-board discovery (JobSpy/Bayt). Provider state and circuit breaker
    # live in discover_jobs_with_provider.
    if payload.get("job_search", True):
        job_search = getattr(providers, "job_search", None)
        if job_search is None:
            stats["job_search"] = "not_configured"
        else:
            outcome = discover_jobs_with_provider(
                db,
                job_search,
                campaign=None,
                overrides=payload,
                now=now,
                settings=settings,
            )
            stats["job_search_queries"] = int(outcome.stats.get("queries", 0) or 0)
            for key in ("jobs_new", "jobs_merged", "duplicates_prevented"):
                stats[key] += int(outcome.stats.get(key, 0) or 0)
            if outcome.blocked:
                stats["blocked_boards"] = sorted(outcome.blocked)
            if outcome.errors:
                stats["job_search_errors"] = len(outcome.errors)
                errors.extend(
                    f"job_search: {value}"[:300] for value in list(outcome.errors.values())[:10]
                )
            if outcome.note:
                stats["job_search_note"] = outcome.note

    # 2. Company ATS / careers polling.
    if payload.get("ats", True) and not automation_halted(db):
        if is_circuit_open(db, "ats", now=now):
            stats["ats_circuit_open"] = True
        else:
            limit = int(payload.get("max_companies") or 40)
            company_ids = _scheduled_company_ids(db, limit)
            for company_id in company_ids:
                if automation_halted(db):
                    break
                company = db.get(Company, company_id)
                if company is None:
                    continue
                stats["companies_polled"] += 1
                try:
                    sub = stage_discover_jobs(db, providers, SimpleNamespace(company_id=company.id))
                except Exception as exc:
                    stats["companies_failed"] += 1
                    errors.append(f"{company.name}: {type(exc).__name__}: {exc}"[:300])
                    record_provider_failure(db, "ats", f"{company.name}: {exc}", now=now)
                    continue
                record_provider_success(db, "ats", now=now)
                stats["jobs_seen"] += int(sub.stats.get("jobs", 0) or 0)
                stats["jobs_new"] += int(sub.stats.get("new", 0) or 0)
                stats["duplicates_prevented"] += int(sub.stats.get("duplicates_prevented", 0) or 0)
                stats["jobs_closed"] += int(sub.stats.get("deactivated", 0) or 0)
                if int(sub.stats.get("jobs", 0) or 0):
                    # Discovered jobs counted as merged when not new; approximate
                    # via source totals for reporting.
                    stats["jobs_merged"] += max(
                        0,
                        int(sub.stats.get("jobs", 0) or 0) - int(sub.stats.get("new", 0) or 0),
                    )

    # 3. Configured RSS/Atom/JSON feeds.
    if payload.get("feeds", True) and not automation_halted(db):
        feeds = _feed_entries(db, payload)
        fetcher = getattr(providers, "feed_fetcher", None)
        feed_result = poll_configured_feeds(db, feeds, fetcher=fetcher, now=now)
        for key in (
            "feeds",
            "feeds_ok",
            "feeds_failed",
            "jobs_new",
            "jobs_merged",
            "duplicates_prevented",
            "sources_missing",
            "jobs_closed",
        ):
            stats[key] = int(stats.get(key, 0) or 0) + int(feed_result.get(key, 0) or 0)
        for entry in feed_result.get("errors", []) or []:
            errors.append(f"feed {entry.get('url')}: {entry.get('error')}"[:300])
        if stats["feeds"]:
            if stats["feeds_ok"]:
                record_provider_success(db, "feed", now=now)
            elif stats["feeds_failed"]:
                record_provider_failure(db, "feed", "all configured feeds failed", now=now)

    # 4. Bounded description backfill for thin postings.
    if payload.get("backfill_descriptions", True) and not automation_halted(db):
        backfill = backfill_descriptions(
            db,
            limit=int(payload.get("max_backfill") or 25),
            fetcher=getattr(providers, "detail_fetcher", None),
            now=now,
        )
        stats["backfill"] = backfill
        stats["backfill_updated"] = int(backfill.get("updated", 0) or 0)

    if errors:
        stats["errors"] = errors[:20]

    next_tasks: list[dict[str, Any]] = []
    discovered = stats["jobs_new"] + stats["jobs_merged"]
    if not automation_halted(db) and (
        discovered or int(stats.get("backfill", {}).get("updated", 0) or 0)
    ):
        score_payload: dict[str, Any] = {}
        if payload.get("profile_id"):
            score_payload["profile_id"] = str(payload["profile_id"])
        next_tasks.append({"stage": "score_jobs", "payload": score_payload})
    return StageResult(stats=stats, next_tasks=next_tasks)


def stage_watchlist_discovery(db: Session, providers: ProviderBundle, task) -> StageResult:
    """Hourly polling for priority companies with per-row interval enforcement."""
    from types import SimpleNamespace

    from app.services.automation_policy import automation_halted

    if automation_halted(db):
        return StageResult(stats={"halted": True}, note="halted by global emergency stop")
    payload = dict(task.payload or {})
    limit = int(payload.get("max_companies") or 50)
    now = utcnow()
    stats: dict[str, Any] = {
        "watchlist": 0,
        "due": 0,
        "checked": 0,
        "skipped_interval": 0,
        "missing_company": 0,
        "jobs_seen": 0,
        "jobs_new": 0,
        "jobs_merged": 0,
        "duplicates_prevented": 0,
        "jobs_closed": 0,
    }
    errors: list[str] = []
    from app.services.schedules import watchlist_rows

    rows = [row for row in watchlist_rows(db) if row.enabled]
    stats["watchlist"] = len(rows)
    for row in rows[:limit]:
        if automation_halted(db):
            break
        company = db.get(Company, row.company_id)
        if company is None:
            stats["missing_company"] += 1
            continue
        last = _aware_dt(row.last_checked_at)
        interval = max(1, int(row.check_interval_minutes or 60))
        if last is not None and now - last < timedelta(minutes=interval):
            stats["skipped_interval"] += 1
            continue
        stats["due"] += 1
        row.last_checked_at = now
        try:
            sub = stage_discover_jobs(db, providers, SimpleNamespace(company_id=company.id))
        except Exception as exc:
            errors.append(f"{company.name}: {type(exc).__name__}: {exc}"[:300])
            continue
        stats["checked"] += 1
        seen = int(sub.stats.get("jobs", 0) or 0)
        new = int(sub.stats.get("new", 0) or 0)
        stats["jobs_seen"] += seen
        stats["jobs_new"] += new
        stats["jobs_merged"] += max(0, seen - new)
        stats["duplicates_prevented"] += int(sub.stats.get("duplicates_prevented", 0) or 0)
        stats["jobs_closed"] += int(sub.stats.get("deactivated", 0) or 0)
    if errors:
        stats["errors"] = errors[:20]
    next_tasks: list[dict[str, Any]] = []
    if not automation_halted(db) and (stats["jobs_new"] or stats["jobs_merged"]):
        score_payload: dict[str, Any] = {}
        if payload.get("profile_id"):
            score_payload["profile_id"] = str(payload["profile_id"])
        next_tasks.append({"stage": "score_jobs", "payload": score_payload})
    return StageResult(stats=stats, next_tasks=next_tasks)


def stage_expire_jobs(db: Session, providers: ProviderBundle, task) -> StageResult:
    from app.services.applications import expire_applications_for_inactive_jobs
    from app.services.audit import record_audit
    from app.services.jobs import expire_stale_jobs

    payload = dict(task.payload or {})
    freshness = payload.get("freshness_days")
    stats = expire_stale_jobs(db, freshness_days=int(freshness) if freshness is not None else None)
    stats["expired_applications"] = expire_applications_for_inactive_jobs(db)
    record_audit(
        db,
        action="jobs.expiry_run",
        entity_type="schedule",
        actor_type="automation",
        actor_id="system",
        payload=stats,
    )
    return StageResult(stats=stats)


def stage_autopilot_submissions(db: Session, providers: ProviderBundle, task) -> StageResult:
    """Policy-gated autopilot processing for profiles in ``autopilot`` mode.

    Every application must pass the full truth table before any channel is
    called. When the global autopilot flag is off this stage is a no-op.
    """
    from app.models import CandidateProfile, JobApplication
    from app.services.audit import record_audit
    from app.services.automation_policy import automation_halted, get_policy
    from app.services.submission import submit_application

    if automation_halted(db):
        return StageResult(stats={"halted": True}, note="halted by global emergency stop")
    policy = get_policy(db)
    payload = dict(task.payload or {})
    stats: dict[str, Any] = {
        "autopilot_enabled": bool(policy.autopilot_enabled),
        "profiles": 0,
        "considered": 0,
        "submitted": 0,
        "blocked": 0,
        "manual_handoff": 0,
        "uncertain": 0,
    }
    if not policy.autopilot_enabled:
        return StageResult(stats=stats, note="autopilot disabled by policy")
    stmt = select(CandidateProfile).where(
        CandidateProfile.is_active.is_(True),
        CandidateProfile.application_mode == "autopilot",
    )
    if payload.get("profile_id"):
        stmt = stmt.where(CandidateProfile.id == payload["profile_id"])
    profiles = list(db.scalars(stmt).all())
    stats["profiles"] = len(profiles)
    limit = int(payload.get("limit") or 10)
    blocked_samples: list[dict[str, Any]] = []
    for profile in profiles:
        if automation_halted(db):
            break
        apps = list(
            db.scalars(
                select(JobApplication)
                .where(JobApplication.profile_id == profile.id)
                .where(JobApplication.approval_status.in_(["awaiting_approval", "approved"]))
                .where(JobApplication.submission_status.in_(["none", "ready", "failed"]))
                .order_by(JobApplication.updated_at.asc())
                .limit(limit)
            ).all()
        )
        for application in apps:
            if automation_halted(db):
                break
            if stats["considered"] >= limit * max(1, len(profiles)):
                break
            stats["considered"] += 1
            result = submit_application(
                db,
                application,
                actor_id="autopilot",
                actor_type="automation",
                mode="autopilot",
            )
            if result.state == "succeeded":
                stats["submitted"] += 1
            elif result.state == "manual_handoff":
                stats["manual_handoff"] += 1
            elif result.state == "uncertain":
                stats["uncertain"] += 1
            elif result.state == "blocked":
                stats["blocked"] += 1
                if len(blocked_samples) < 10:
                    blocked_samples.append(
                        {
                            "application_id": str(application.id),
                            "job_id": str(application.job_id),
                            "failed_gates": result.gates.failed_gates if result.gates else [],
                            "blockers": result.gates.blockers if result.gates else [],
                        }
                    )
            else:
                stats["blocked"] += 1
            db.flush()
    if blocked_samples:
        stats["blocked_samples"] = blocked_samples
    record_audit(
        db,
        action="autopilot.run",
        entity_type="schedule",
        actor_type="automation",
        actor_id="autopilot",
        payload={"stats": stats, "profile_id": payload.get("profile_id")},
    )
    return StageResult(stats=stats)


def stage_reconcile_submissions(db: Session, providers: ProviderBundle, task) -> StageResult:
    from app.services.audit import record_audit
    from app.services.automation_policy import automation_halted
    from app.services.submission import reconcile_pending_submissions

    if automation_halted(db):
        return StageResult(stats={"halted": True}, note="halted by global emergency stop")
    stats = reconcile_pending_submissions(db, now=utcnow(), actor_id="reconcile")
    record_audit(
        db,
        action="applications.reconcile_run",
        entity_type="schedule",
        actor_type="automation",
        actor_id="reconcile",
        payload=stats,
    )
    return StageResult(stats=stats)


def stage_email_sync(db: Session, providers: ProviderBundle, task) -> StageResult:
    from app.models import EmailAccount
    from app.services.automation_policy import automation_halted
    from app.services.email_platform import sync_account

    if automation_halted(db):
        return StageResult(stats={"halted": True}, note="halted by global emergency stop")
    payload = dict(task.payload or {})
    stmt = select(EmailAccount).where(EmailAccount.enabled.is_(True))
    if payload.get("account_id"):
        stmt = stmt.where(EmailAccount.id == payload["account_id"])
    accounts = list(db.scalars(stmt).all())
    stats: dict[str, Any] = {
        "accounts": len(accounts),
        "messages_new": 0,
        "linked": 0,
        "confirmations": 0,
        "interviews_suggested": 0,
        "errors": [],
    }
    for account in accounts:
        if automation_halted(db):
            break
        outcome = sync_account(
            db,
            account,
            connector=getattr(providers, "email_connector", None),
            http_factory=getattr(providers, "http_factory", None),
            imap_factory=getattr(providers, "imap_factory", None),
            now=utcnow(),
        )
        for key in ("messages_new", "linked", "confirmations", "interviews_suggested"):
            stats[key] += int(outcome.get(key, 0) or 0)
        if outcome.get("error"):
            stats["errors"].append({"account_id": str(account.id), "error": outcome["error"]})
    return StageResult(stats=stats)


def stage_daily_summary(db: Session, providers: ProviderBundle, task) -> StageResult:
    from app.services.audit import record_audit
    from app.services.email_platform import build_daily_summary

    payload = dict(task.payload or {})
    result = build_daily_summary(db, summary_date=payload.get("summary_date"))
    record_audit(
        db,
        action="daily_summary.generated",
        entity_type="daily_summary",
        entity_id=result["summary_date"],
        actor_type="automation",
        actor_id="daily_summary",
        payload={"summary_date": result["summary_date"]},
    )
    return StageResult(
        stats={
            "summary_date": result["summary_date"],
            "awaiting_approval": result["payload"]["awaiting_approval"],
            "submitted": result["payload"]["submitted"],
            "submission_uncertain": result["payload"]["submission_uncertain"],
            "needs_reply_threads": result["payload"]["needs_reply_threads"],
        }
    )


# ---------------------------------------------------------------------------
# Registry
# ---------------------------------------------------------------------------

STAGES: dict[str, Callable[[Session, ProviderBundle, Any], StageResult]] = {
    "discover_companies": stage_discover_companies,
    "enrich_company": stage_enrich_company,
    "discover_jobs": stage_discover_jobs,
    "discover_job_listings": stage_discover_job_listings,
    "scheduled_discovery": stage_scheduled_discovery,
    "watchlist_discovery": stage_watchlist_discovery,
    "autopilot_submissions": stage_autopilot_submissions,
    "reconcile_submissions": stage_reconcile_submissions,
    "email_sync": stage_email_sync,
    "daily_summary": stage_daily_summary,
    "score_jobs": stage_score_jobs,
    "score_job_contacts": stage_score_job_contacts,
    "tailor_cvs": stage_tailor_cvs,
    "expire_jobs": stage_expire_jobs,
    "discover_people": stage_discover_people,
    "enrich_contacts": stage_enrich_contacts,
    "verify_contacts": stage_verify_contacts,
    "score_contacts": stage_score_contacts,
}
