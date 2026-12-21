"""Job normalisation, cross-provider dedupe, ingestion and freshness.

A canonical ``JobOpening`` is the role a person applies to; ``JobSource`` rows
preserve each provider's own record, URL and raw payload. Distinct roles are
never merged just because they share a company: the title must normalise to
the same value, locations must be compatible, the canonical role must still be
active and recent, and the same board must not have already supplied a
different external id for that role.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import Campaign, CampaignCompany, Company, JobOpening, JobSource
from app.providers.base import JobRecord
from app.services.dedupe import find_or_create_company
from app.services.job_lifecycle import (
    detect_and_link_repost,
    mark_job_verified,
    record_lifecycle_event,
    record_record_evidence,
    refresh_job_hashes,
)
from app.services.normalize import (
    find_uae_city,
    is_non_company_host,
    mentions_uae,
    normalize_company_name,
    normalize_domain,
    normalize_url,
)
from app.services.titles import classify_title, normalize_title

_EMPLOYMENT_ALIASES = {
    "fulltime": "full-time",
    "full_time": "full-time",
    "full-time": "full-time",
    "parttime": "part-time",
    "part_time": "part-time",
    "part-time": "part-time",
    "contract": "contract",
    "contractor": "contract",
    "internship": "internship",
    "intern": "internship",
    "temporary": "temporary",
    "temp": "temporary",
}


def _aware(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def _clean_str(value: Any, limit: int | None = None) -> str | None:
    if value is None:
        return None
    text = re.sub(r"\s+", " ", str(value)).strip()
    if limit and len(text) > limit:
        text = text[:limit].rstrip()
    return text or None


def _clean_list(values: Any) -> list[str] | None:
    if not values:
        return None
    if isinstance(values, str):
        values = re.split(r"[,;\n]+", values)
    out: list[str] = []
    seen: set[str] = set()
    for value in values:
        text = _clean_str(value)
        if not text:
            continue
        key = text.lower()
        if key in seen:
            continue
        seen.add(key)
        out.append(text[:120])
    return out or None


def canonicalize_job_url(url: str | None) -> str | None:
    """Normalise a posting URL while preserving identity query params.

    Unlike generic page URLs, job URLs often carry their identity in the query
    string (Indeed ``?jk=...``, Glassdoor ``?jl=...``); only tracking params
    are removed by ``normalize_url(..., keep_query=True)``.
    """
    text = _clean_str(url)
    if not text:
        return None
    normalized = normalize_url(text, keep_query=True)
    return (normalized or text)[:1024]


def derive_company_domain(company_domain: str | None, company_url: str | None) -> str | None:
    for candidate in (company_domain, company_url):
        if not candidate:
            continue
        domain = normalize_domain(candidate)
        if domain and not is_non_company_host(domain):
            return domain
    return None


def normalize_workplace(value: str | None) -> str | None:
    text = _clean_str(value)
    if not text:
        return None
    low = text.lower()
    if "remote" in low or "work from home" in low or "wfh" in low:
        return "remote"
    if "hybrid" in low:
        return "hybrid"
    if any(token in low for token in ("on-site", "onsite", "on site", "in office", "office")):
        return "onsite"
    return text[:40]


def normalize_employment_type(value: str | None) -> str | None:
    text = _clean_str(value)
    if not text:
        return None
    low = text.lower().replace(" ", "_")
    return _EMPLOYMENT_ALIASES.get(low, _EMPLOYMENT_ALIASES.get(low.replace("_", ""), text[:60]))


def _location_fields(record: JobRecord) -> tuple[str | None, str | None]:
    location = _clean_str(record.location, 255)
    city = _clean_str(record.location_city, 120) or find_uae_city(location)
    country = _clean_str(record.location_country, 80)
    if city or mentions_uae(location) or mentions_uae(country):
        return city, "United Arab Emirates"
    if not country and location:
        parts = [p.strip() for p in location.split(",") if p.strip()]
        if len(parts) >= 2 and len(parts[-1]) <= 60:
            country = parts[-1]
    return city, country


def job_fields_from_record(record: JobRecord) -> dict[str, Any]:
    """Deterministically normalise a source record into canonical job fields."""
    title = _clean_str(record.title, 255)
    url = canonicalize_job_url(record.url)
    if not title or not url:
        raise ValueError("job record requires title and url")
    provider = _clean_str(record.provider, 80)
    if not provider and record.source:
        provider = record.source.split(":", 1)[0]
    provider = (provider or "unknown").lower()
    city, country = _location_fields(record)
    match = classify_title(title)
    department = (
        _clean_str(record.department, 80)
        if match.department.value == "other"
        else match.department.value
    )
    salary_min = record.salary_min
    salary_max = record.salary_max
    if salary_min is not None and salary_max is not None and salary_min > salary_max:
        salary_min, salary_max = salary_max, salary_min
    return {
        "title": title,
        "department": department,
        "location": _clean_str(record.location, 255),
        "location_city": city,
        "location_country": country,
        "url": url,
        "source": _clean_str(record.source, 120) or f"{provider}:{record.board or 'direct'}",
        "provider": provider,
        "board": _clean_str(record.board, 80),
        "external_id": _clean_str(record.external_id, 255),
        "description": _clean_str(record.description),
        "workplace_type": normalize_workplace(record.workplace_type),
        "employment_type": normalize_employment_type(record.employment_type),
        "seniority": _clean_str(record.seniority, 60),
        "salary_min": salary_min,
        "salary_max": salary_max,
        "salary_currency": _clean_str(record.salary_currency, 10),
        "salary_interval": _clean_str(record.salary_interval, 40),
        "skills": _clean_list(record.skills),
        "experience_range": _clean_str(record.experience_range, 80),
        "posted_at": _aware(record.posted_at),
        "expires_at": _aware(record.expires_at),
    }


def _canonical_country(value: str | None) -> str | None:
    if not value:
        return None
    low = value.strip().lower()
    if low in {"uae", "u.a.e", "united arab emirates", "ae"}:
        return "united arab emirates"
    return low


def locations_compatible(job: JobOpening, fields: dict[str, Any]) -> bool:
    new_city = (fields.get("location_city") or "").strip().lower()
    old_city = (job.location_city or find_uae_city(job.location) or "").strip().lower()
    if new_city and old_city and new_city != old_city:
        return False
    new_country = _canonical_country(fields.get("location_country"))
    old_country = _canonical_country(
        job.location_country or ("United Arab Emirates" if find_uae_city(job.location) else None)
    )
    return not (new_country and old_country and new_country != old_country)


def _is_recent_active(
    job: JobOpening,
    fields: dict[str, Any],
    *,
    now: datetime,
    window_days: int,
) -> bool:
    if not job.is_active:
        return False
    expires = _aware(job.expires_at)
    if expires and expires < now:
        return False
    last_seen = _aware(job.last_seen_at) or _aware(job.created_at)
    if last_seen and last_seen < now - timedelta(days=window_days):
        return False
    old_posted = _aware(job.posted_at)
    new_posted = _aware(fields.get("posted_at"))
    if not (old_posted and new_posted):
        return True
    return abs(old_posted - new_posted) <= timedelta(days=window_days)


def _same_provider_conflict(
    db: Session,
    job_id: Any,
    provider: str,
    board: str | None,
    external_id: str | None,
) -> bool:
    if not provider or not external_id:
        return False
    stmt = select(JobSource).where(JobSource.job_id == job_id, JobSource.provider == provider)
    stmt = stmt.where(JobSource.board == board) if board else stmt.where(JobSource.board.is_(None))
    rows = db.scalars(stmt).all()
    return any(source.external_id and source.external_id != external_id for source in rows)


def _find_existing_canonical(
    db: Session,
    company: Company,
    fields: dict[str, Any],
    *,
    now: datetime,
    window_days: int,
) -> JobOpening | None:
    urls = {fields["url"]}
    by_url = db.scalars(
        select(JobOpening).where(JobOpening.company_id == company.id, JobOpening.url.in_(urls))
    ).first()
    if by_url:
        return by_url
    title_key = normalize_title(fields["title"])
    if not title_key:
        return None
    candidates = db.scalars(
        select(JobOpening).where(
            JobOpening.company_id == company.id, JobOpening.is_active.is_(True)
        )
    ).all()
    for job in candidates:
        if normalize_title(job.title) != title_key:
            continue
        if not locations_compatible(job, fields):
            continue
        if not _is_recent_active(job, fields, now=now, window_days=window_days):
            continue
        if _same_provider_conflict(
            db, job.id, fields["provider"], fields.get("board"), fields.get("external_id")
        ):
            continue
        return job
    return None


def _merge_missing_fields(job: JobOpening, fields: dict[str, Any], record: JobRecord) -> None:
    fillable = (
        "department",
        "location",
        "location_city",
        "location_country",
        "description",
        "workplace_type",
        "employment_type",
        "seniority",
        "salary_min",
        "salary_max",
        "salary_currency",
        "salary_interval",
        "skills",
        "experience_range",
        "expires_at",
    )
    for key in fillable:
        if getattr(job, key) in (None, "", []):
            value = fields.get(key)
            if value not in (None, "", []):
                setattr(job, key, value)
    if job.posted_at is None and record.posted_at:
        job.posted_at = _aware(record.posted_at)
    if job.board is None and fields.get("board"):
        job.board = fields["board"]
    if job.external_id is None and fields.get("external_id"):
        job.external_id = fields["external_id"]


def _source_lookup(
    db: Session,
    provider: str,
    board: str | None,
    external_id: str | None,
    url: str,
) -> JobSource | None:
    if external_id:
        stmt = select(JobSource).where(
            JobSource.provider == provider, JobSource.external_id == external_id
        )
        if board:
            stmt = stmt.where(JobSource.board == board)
        source = db.scalar(stmt)
        if source:
            return source
    return db.scalar(select(JobSource).where(JobSource.provider == provider, JobSource.url == url))


def _record_source_fields(
    source: JobSource,
    *,
    fields: dict[str, Any],
    record: JobRecord,
    now: datetime,
) -> None:
    source.board = fields.get("board") or source.board
    source.external_id = fields.get("external_id") or source.external_id
    source.url = fields["url"]
    source.apply_url = _clean_str(record.apply_url, 1024) or source.apply_url
    source.title = fields["title"]
    source.company_name = _clean_str(record.company_name, 255) or source.company_name
    source.location = fields.get("location") or source.location
    source.posted_at = fields.get("posted_at") or source.posted_at
    source.expires_at = fields.get("expires_at") or source.expires_at
    source.is_active = True
    source.last_seen_at = now
    source.raw = record.raw if record.raw is not None else source.raw


def _attach_to_campaign(db: Session, campaign: Campaign | None, company: Company) -> None:
    if campaign is None:
        return
    existing = db.scalar(
        select(CampaignCompany).where(
            CampaignCompany.campaign_id == campaign.id,
            CampaignCompany.company_id == company.id,
        )
    )
    if existing is None:
        db.add(
            CampaignCompany(
                campaign_id=campaign.id,
                company_id=company.id,
                status="discovered",
            )
        )


def _with_company_domain(record: JobRecord, domain: str) -> JobRecord:
    """Copy a JobRecord with a company domain filled from a known company row."""
    data = dict(record.__dict__)
    data["company_domain"] = domain
    return JobRecord(**data)


@dataclass
class JobIngestResult:
    job: JobOpening
    source: JobSource
    created_job: bool
    created_source: bool
    merged: bool
    company_created: bool
    duplicate_prevented: bool = False


def ingest_job_record(
    db: Session,
    record: JobRecord,
    *,
    campaign: Campaign | None = None,
    company: Company | None = None,
    now: datetime | None = None,
    dedupe_window_days: int | None = None,
    actor: str = "system",
    extractor: str | None = None,
) -> JobIngestResult | None:
    """Persist a source record, deduping into a canonical job when justified.

    Returns ``None`` when the record lacks a title, URL or company name. Those
    are skipped rather than guessed. Repeated runs are idempotent: the same
    provider/external id updates its source and refreshes the canonical job.
    """
    now = now or datetime.now(UTC)
    settings = get_settings()
    window = (
        dedupe_window_days if dedupe_window_days is not None else settings.job_dedupe_window_days
    )
    title = _clean_str(record.title, 255)
    url = canonicalize_job_url(record.url)
    company_name = _clean_str(record.company_name, 255)
    if not title or not url:
        return None
    if company is not None:
        company_name = company_name or _clean_str(company.name, 255)
        if not record.company_domain and company.domain and ".invalid" not in company.domain:
            record = _with_company_domain(record, company.domain)
    fields = job_fields_from_record(record)
    provider = fields["provider"]
    external_id = fields.get("external_id")

    existing_source = _source_lookup(db, provider, fields.get("board"), external_id, url)
    if existing_source is not None:
        job = db.get(JobOpening, existing_source.job_id)
        if job is not None:
            company = db.get(Company, job.company_id)
            if company is not None:
                _attach_to_campaign(db, campaign, company)
                fields["fingerprint_company"] = company.name
            _record_source_fields(existing_source, fields=fields, record=record, now=now)
            existing_source.status = "active"
            existing_source.missing_polls = 0
            existing_source.last_successful_poll_at = now
            existing_source.http_status = 200
            _merge_missing_fields(job, fields, record)
            changes = refresh_job_hashes(job, now=now)
            reopened = mark_job_verified(
                db,
                job,
                existing_source,
                now=now,
                actor=actor,
                content_changed=bool(changes.get("content_changed")),
            )
            record_record_evidence(
                db,
                job,
                existing_source,
                fields=fields,
                apply_url=_clean_str(record.apply_url, 1024),
                extractor=extractor or f"{provider}:{fields.get('board') or 'feed'}",
                observed_at=now,
                confidence=0.7,
            )
            if reopened:
                detect_and_link_repost(db, job, now=now)
            db.flush()
            return JobIngestResult(
                job=job,
                source=existing_source,
                created_job=False,
                created_source=False,
                merged=False,
                company_created=False,
            )

    if not company_name and company is None:
        return None
    domain = derive_company_domain(record.company_domain, record.company_url)
    company_created = False
    if company is None:
        if not normalize_company_name(company_name) and not domain:
            # Placeholder strings like "—" or "N/A" are not a company identity.
            return None
        company, company_created = find_or_create_company(
            db,
            name=company_name,
            domain=domain,
            website_url=record.company_url if domain else None,
            source_url=url,
            source_type=f"job:{provider}",
            confidence=0.5,
        )
    _attach_to_campaign(db, campaign, company)

    job = _find_existing_canonical(db, company, fields, now=now, window_days=window)
    created_job = False
    merged = False
    if job is None:
        job = JobOpening(
            company_id=company.id,
            title=fields["title"],
            department=fields.get("department"),
            location=fields.get("location"),
            location_city=fields.get("location_city"),
            location_country=fields.get("location_country"),
            url=fields["url"],
            source=fields["source"],
            provider=provider,
            board=fields.get("board"),
            external_id=external_id,
            description=fields.get("description"),
            workplace_type=fields.get("workplace_type"),
            employment_type=fields.get("employment_type"),
            seniority=fields.get("seniority"),
            salary_min=fields.get("salary_min"),
            salary_max=fields.get("salary_max"),
            salary_currency=fields.get("salary_currency"),
            salary_interval=fields.get("salary_interval"),
            skills=fields.get("skills"),
            experience_range=fields.get("experience_range"),
            posted_at=fields.get("posted_at"),
            expires_at=fields.get("expires_at"),
            is_active=True,
            last_seen_at=now,
            raw=record.raw,
        )
        db.add(job)
        db.flush()
        created_job = True
    else:
        merged = True
        _merge_missing_fields(job, fields, record)
        job.last_seen_at = now
        job.is_active = True

    source = JobSource(
        job_id=job.id,
        provider=provider,
        created_at=now,
        updated_at=now,
        first_seen_at=now,
        last_seen_at=now,
        is_active=True,
        status="active",
        last_successful_poll_at=now,
        http_status=200,
    )
    _record_source_fields(source, fields=fields, record=record, now=now)
    db.add(source)
    db.flush()
    refresh_job_hashes(job, now=now)
    if created_job:
        record_lifecycle_event(
            db,
            job,
            "seen",
            source=source,
            detail={
                "title": job.title,
                "fingerprint": job.fingerprint,
                "content_hash": job.content_hash,
                "provider": provider,
                "board": fields.get("board"),
            },
            actor=actor,
            observed_at=now,
        )
        detect_and_link_repost(db, job, now=now)
    else:
        # Cross-provider canonical merge: the incoming record was prevented
        # from creating a duplicate canonical job.
        record_lifecycle_event(
            db,
            job,
            "verified",
            source=source,
            detail={
                "fingerprint": job.fingerprint,
                "merged_duplicate": True,
                "content_hash": job.content_hash,
            },
            actor=actor,
            observed_at=now,
        )
    record_record_evidence(
        db,
        job,
        source,
        fields=fields,
        apply_url=_clean_str(record.apply_url, 1024),
        extractor=extractor or f"{provider}:{fields.get('board') or 'feed'}",
        observed_at=now,
        confidence=0.7,
    )
    db.flush()
    return JobIngestResult(
        job=job,
        source=source,
        created_job=created_job,
        created_source=True,
        merged=merged,
        company_created=company_created,
        duplicate_prevented=merged,
    )


def expire_stale_jobs(
    db: Session,
    *,
    now: datetime | None = None,
    freshness_days: int | None = None,
) -> dict[str, int]:
    """Deactivate expired/stale jobs and their sources.

    Freshness is based on when LeadForge last saw the posting. Explicit expiry
    dates win; otherwise ``freshness_days`` (default ``JOB_FRESHNESS_DAYS``)
    applies. Idempotent: already-inactive rows are untouched.
    """
    now = now or datetime.now(UTC)
    settings = get_settings()
    freshness = freshness_days if freshness_days is not None else settings.job_freshness_days
    cutoff = now - timedelta(days=max(0, freshness))
    expired_jobs = 0
    expired_sources = 0
    touched_job_ids: set[Any] = set()

    active_sources = db.scalars(select(JobSource).where(JobSource.is_active.is_(True))).all()
    for source in active_sources:
        source_expiry = _aware(source.expires_at)
        source_last = _aware(source.last_seen_at)
        if (source_expiry and source_expiry < now) or (
            source_last is not None and source_last < cutoff
        ):
            source.is_active = False
            source.status = "expired"
            expired_sources += 1
            touched_job_ids.add(source.job_id)

    active_jobs = db.scalars(select(JobOpening).where(JobOpening.is_active.is_(True))).all()
    for job in active_jobs:
        expiry = _aware(job.expires_at)
        last_seen = _aware(job.last_seen_at) or _aware(job.created_at)
        stale = bool(expiry and expiry < now) or bool(last_seen and last_seen < cutoff)
        if job.id in touched_job_ids and job.sources:
            stale = stale or all(not source.is_active for source in job.sources)
        if not stale:
            continue
        job.is_active = False
        job.status = "expired"
        job.closed_at = now
        if expiry and expiry < now:
            job.close_reason = f"posting expired on {expiry.date().isoformat()}"
        else:
            job.close_reason = f"not seen for more than {max(0, freshness)} days"
        record_lifecycle_event(
            db,
            job,
            "expired",
            detail={"reason": job.close_reason, "freshness_days": freshness},
            actor="system",
            observed_at=now,
        )
        if job.expires_at is None and expiry is None and last_seen and last_seen < cutoff:
            # Leave expires_at unknown; deactivation is a freshness decision.
            pass
        expired_jobs += 1
        for source in job.sources:
            if source.is_active:
                source.is_active = False
                source.status = "expired"
                expired_sources += 1

    if expired_jobs or expired_sources:
        db.flush()
    return {"expired_jobs": expired_jobs, "expired_sources": expired_sources}
