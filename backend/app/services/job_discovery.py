"""Campaign-driven job board discovery through the ``JobSearchProvider``.

Search configuration lives on the campaign (or an explicit task payload):
target titles/keywords become search terms, target cities become locations,
and job boards map to JobSpy sites. Nothing here hardcodes UAE locations or
titles, and every returned record still passes through ``ingest_job_record``
for normalization, cross-provider dedupe and provenance preservation.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy.orm import Session

from app.config import Settings, get_settings
from app.models import Campaign, JobOpening
from app.providers.base import (
    JobSearchProvider,
    JobSearchQuery,
    ProviderBlocked,
    ProviderUnavailable,
)
from app.services.jobs import ingest_job_record
from app.services.normalize import find_uae_city, mentions_uae


@dataclass
class JobDiscoveryOutcome:
    stats: dict[str, Any] = field(default_factory=dict)
    errors: dict[str, str] = field(default_factory=dict)
    blocked: dict[str, str] = field(default_factory=dict)
    new_company_ids: list[Any] = field(default_factory=list)
    note: str | None = None


def format_search_location(location: str, target_country: str | None, *, is_remote: bool) -> str:
    """Format a campaign location for JobSpy's board-specific parsing.

    JobSpy's Bayt scraper treats a single token as a country, so "Dubai" must
    be sent as "Dubai, UAE"; otherwise it requests /en/dubai/ and silently
    widens to all countries. Cities are therefore paired with their country
    when the campaign target country is the UAE.
    """
    location_text = str(location).strip()
    country_text = str(target_country or "").strip()
    country_is_uae = mentions_uae(country_text) or country_text.lower() in {
        "uae",
        "united arab emirates",
    }
    if is_remote:
        if country_is_uae:
            return "UAE"
        return country_text or location_text
    if country_is_uae:
        if location_text.lower() in {
            "uae",
            "u.a.e",
            "united arab emirates",
            "emirates",
            "remote uae",
            "remote uae-eligible",
        }:
            return "UAE"
        city = find_uae_city(location_text)
        if city:
            return f"{city}, UAE"
        if "," not in location_text:
            return f"{location_text}, UAE"
    return location_text


def _unique(values: list[Any]) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for raw in values or []:
        text = str(raw).strip()
        if not text:
            continue
        key = text.lower()
        if key in seen:
            continue
        seen.add(key)
        out.append(text)
    return out


def _split_sites(value: Any) -> list[str]:
    if isinstance(value, str):
        return _unique(value.split(","))
    return _unique(list(value or []))


def build_job_search_plan(
    campaign: Campaign | None,
    *,
    settings: Settings | None = None,
    overrides: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Return a bounded, de-duplicated list of search queries.

    Titles are round-robined across target locations so every configured
    title gets one search before any title gets a second city; the cap is
    configurable via ``JOB_DISCOVERY_MAX_QUERIES_PER_RUN`` (or task payload).
    """
    settings = settings or get_settings()
    overrides = overrides or {}
    campaign = campaign
    terms = _unique(
        list(overrides.get("search_terms") or [])
        or list((campaign.job_search_terms if campaign else None) or [])
        or list((campaign.target_titles if campaign else None) or [])
        or list((campaign.keywords if campaign else None) or [])
    )
    locations = _unique(
        list(overrides.get("locations") or [])
        or list((campaign.target_cities if campaign else None) or [])
        or ([campaign.target_country] if campaign and campaign.target_country else [])
    )
    if not locations:
        locations = ["United Arab Emirates"]
    sites = _split_sites(
        overrides.get("sites")
        or (campaign.job_boards if campaign else None)
        or settings.jobspy_sites
    )
    results_wanted = int(
        overrides.get("results_per_query")
        or (campaign.jobs_per_query if campaign else None)
        or settings.jobspy_results_per_query
    )
    results_wanted = max(1, min(100, results_wanted))
    age_hours_raw = overrides.get("job_age_hours")
    if age_hours_raw is None and campaign is not None:
        age_hours_raw = campaign.job_age_hours
    age_hours = settings.jobspy_max_age_days * 24 if age_hours_raw is None else int(age_hours_raw)
    max_queries = int(overrides.get("max_queries") or settings.job_discovery_max_queries_per_run)
    max_queries = max(1, max_queries)
    if not terms:
        return []

    country = (
        (overrides.get("country") or None)
        or (campaign.target_country if campaign else None)
        or "United Arab Emirates"
    )
    plan: list[dict[str, Any]] = []
    for offset in range(len(locations)):
        for index, term in enumerate(terms):
            location = locations[(index + offset) % len(locations)]
            remote = "remote" in location.lower()
            query_location = format_search_location(location, str(country), is_remote=remote)
            plan.append(
                {
                    "search_term": term,
                    "location": query_location,
                    "display_location": location,
                    "sites": list(sites),
                    "results_wanted": results_wanted,
                    "hours_old": age_hours if age_hours > 0 else None,
                    "is_remote": remote,
                    "max_age_hours": age_hours if age_hours > 0 else None,
                }
            )
            if len(plan) >= max_queries:
                return plan
    return plan


def _is_stale(
    record_posted_at: datetime | None, *, now: datetime, max_age_hours: int | None
) -> bool:
    if record_posted_at is None or not max_age_hours:
        return False
    posted = record_posted_at if record_posted_at.tzinfo else record_posted_at.replace(tzinfo=UTC)
    return posted < now - timedelta(hours=max_age_hours)


def discover_jobs_with_provider(
    db: Session,
    provider: JobSearchProvider | None,
    *,
    campaign: Campaign | None = None,
    overrides: dict[str, Any] | None = None,
    now: datetime | None = None,
    settings: Settings | None = None,
    cancel_check: Any | None = None,
) -> JobDiscoveryOutcome:
    settings = settings or get_settings()
    now = now or datetime.now(UTC)
    outcome = JobDiscoveryOutcome()
    stats: dict[str, Any] = {
        "queries": 0,
        "jobs_returned": 0,
        "jobs_new": 0,
        "jobs_merged": 0,
        "duplicates_prevented": 0,
        "sources_new": 0,
        "sources_updated": 0,
        "skipped_stale": 0,
        "skipped_missing_company": 0,
        "errors": 0,
        "blocked": 0,
    }
    outcome.stats = stats
    if provider is None:
        outcome.note = "job search provider not configured"
        return outcome
    if not provider.enabled():
        outcome.note = "job search provider disabled (set JOBSPY_ENABLED=true)"
        return outcome
    from app.services.provider_state import (
        is_circuit_open,
        record_provider_failure,
        record_provider_success,
    )

    provider_key = str(getattr(provider, "name", "jobspy") or "jobspy")
    if is_circuit_open(db, provider_key, now=now):
        outcome.note = f"{provider_key} circuit breaker is open"
        stats["circuit_open"] = True
        return outcome

    plan = build_job_search_plan(campaign, settings=settings, overrides=overrides or {})
    if not plan:
        outcome.note = "no job search terms configured"
        return outcome

    seen_company_ids: set[Any] = set()
    for item in plan:
        if cancel_check is not None and cancel_check():
            outcome.note = "cancelled"
            stats["cancelled"] = True
            break
        query = JobSearchQuery(
            search_term=item["search_term"],
            location=item["location"],
            sites=list(item["sites"]),
            results_wanted=int(item["results_wanted"]),
            hours_old=item["hours_old"],
            is_remote=bool(item["is_remote"]),
            fetch_description=settings.jobspy_fetch_description,
            cancel_check=cancel_check,
        )
        stats["queries"] += 1
        try:
            result = provider.search(query)
        except ProviderBlocked as exc:
            outcome.errors[f"{item['search_term']}:{item['location']}"] = str(exc)[:500]
            stats["errors"] += 1
            continue
        except ProviderUnavailable as exc:
            outcome.errors[f"{item['search_term']}:{item['location']}"] = str(exc)[:500]
            stats["errors"] += 1
            continue
        except Exception as exc:  # isolate one failed query from the rest
            outcome.errors[f"{item['search_term']}:{item['location']}"] = (
                f"{type(exc).__name__}: {exc}"[:500]
            )
            stats["errors"] += 1
            continue

        for key, message in (result.errors or {}).items():
            outcome.errors[f"{item['search_term']}:{item['location']}:{key}"] = str(message)[:500]
            stats["errors"] += 1
        for key, message in (result.blocked or {}).items():
            outcome.blocked.setdefault(key, str(message)[:300])
            stats["blocked"] += 1
        stats["jobs_returned"] += len(result.jobs)
        if (result.stats or {}).get("cancelled"):
            stats["cancelled"] = True

        for record in result.jobs:
            if _is_stale(
                record.posted_at,
                now=now,
                max_age_hours=item.get("max_age_hours"),
            ):
                stats["skipped_stale"] += 1
                continue
            try:
                ingested = ingest_job_record(db, record, campaign=campaign, now=now)
            except Exception as exc:
                outcome.errors.setdefault(
                    record.url or "unknown",
                    f"ingest failed: {type(exc).__name__}: {exc}"[:500],
                )
                stats["errors"] += 1
                continue
            if ingested is None:
                stats["skipped_missing_company"] += 1
                continue
            if ingested.created_job:
                stats["jobs_new"] += 1
            else:
                stats["jobs_merged"] += 1
            if ingested.duplicate_prevented:
                stats["duplicates_prevented"] += 1
            if ingested.created_source:
                stats["sources_new"] += 1
            else:
                stats["sources_updated"] += 1
            if ingested.company_created and ingested.job.company_id not in seen_company_ids:
                seen_company_ids.add(ingested.job.company_id)
                outcome.new_company_ids.append(ingested.job.company_id)
        db.flush()
        if stats.get("cancelled"):
            outcome.note = "cancelled"
            break
    if stats["queries"] > 0 and not stats.get("cancelled"):
        if outcome.errors:
            last_error = next(reversed(outcome.errors.values()))
            record_provider_failure(db, provider_key, last_error, now=now)
        else:
            record_provider_success(db, provider_key, now=now)
    return outcome


def campaign_job_ids(db: Session, campaign_id: Any) -> list[Any]:
    from sqlalchemy import select

    from app.models import CampaignCompany

    return list(
        db.scalars(
            select(JobOpening.id)
            .join(CampaignCompany, CampaignCompany.company_id == JobOpening.company_id)
            .where(CampaignCompany.campaign_id == campaign_id, JobOpening.is_active.is_(True))
        ).all()
    )
