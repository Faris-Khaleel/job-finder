"""Job fingerprinting, field provenance, and append-only lifecycle events.

The canonical ``JobOpening`` row is the role a candidate applies to. This
module gives it:

* a deterministic fingerprint (company + normalised title + city) used for
  duplicate prevention, repost linking and "already applied" locks;
* content / description hashes and the ``description_insufficient`` flag;
* append-only per-field provenance in ``job_field_evidence``;
* append-only lifecycle events (``seen``, ``verified``, ``closed``,
  ``reopened``, ``reposted``, ``expired``, ``manual_intake``).

Nothing here fabricates a value or rewrites history: missing data stays
missing, and events/evidence rows are insert-only (ORM guards in
``app.models``).
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import JobFieldEvidence, JobLifecycleEvent, JobOpening, JobSource
from app.services.normalize import (
    find_uae_city,
    normalize_company_name,
    normalize_url,
)
from app.services.titles import normalize_title

DESCRIPTION_INSUFFICIENT_CHARS = 200
MISSING_POLLS_THRESHOLD = 2
REPOST_WINDOW_DAYS = 180
GONE_HTTP_STATUSES = {404, 410}
CLOSED_STATUSES = {"closed", "expired"}

PROVENANCE_FIELDS: tuple[str, ...] = (
    "title",
    "location",
    "location_city",
    "location_country",
    "workplace_type",
    "employment_type",
    "seniority",
    "salary_min",
    "salary_max",
    "salary_currency",
    "salary_interval",
    "skills",
    "experience_range",
    "posted_at",
    "expires_at",
    "description",
    "apply_url",
)


def _aware(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _norm_text(value: str | None) -> str:
    return re.sub(r"\s+", " ", (value or "").strip().lower())


def _norm_city(value: str | None) -> str:
    text = _normalize_place(value)
    return text


def _normalize_place(value: str | None) -> str:
    text = re.sub(r"[^a-z0-9]+", " ", (value or "").lower()).strip()
    return re.sub(r"\s+", " ", text)


def normalize_city(value: str | None) -> str:
    text = (value or "").strip()
    if not text:
        return ""
    if "remote" in text.lower():
        return "remote"
    uae = find_uae_city(text)
    if uae:
        return _normalize_place(uae)
    return _normalize_place(text)


def fingerprint_parts(
    *,
    company_name: str | None,
    title: str | None,
    city: str | None = None,
    location: str | None = None,
    country: str | None = None,
) -> tuple[str, str, str]:
    company_key = normalize_company_name(company_name or "") or _normalize_place(company_name)
    title_key = normalize_title(title or "")
    place = city or find_uae_city(location) or location or ""
    if not city and not find_uae_city(location) and (country or "").strip():
        place = location or country or ""
    return company_key, title_key, _normalize_place(place)


def job_fingerprint(job: JobOpening, *, company_name: str | None = None) -> str:
    """Stable company + normalised title + city fingerprint (sha256 hex)."""
    if company_name is None:
        company = getattr(job, "company", None)
        if company is not None:
            try:
                company_name = company.name
            except Exception:
                company_name = None
    company_key, title_key, place_key = fingerprint_parts(
        company_name=company_name,
        title=job.title,
        city=job.location_city,
        location=job.location,
        country=job.location_country,
    )
    return sha256_text(f"{company_key}|{title_key}|{place_key}")


def description_hash(description: str | None) -> str | None:
    text = _norm_text(description)
    if not text:
        return None
    return sha256_text(text)


def is_description_insufficient(description: str | None) -> bool:
    return len((description or "").strip()) < DESCRIPTION_INSUFFICIENT_CHARS


def content_hash_for_fields(fields: dict[str, Any]) -> str:
    relevant = {
        "title": _norm_text(fields.get("title")),
        "location": _norm_text(fields.get("location")),
        "location_city": _norm_text(fields.get("location_city")),
        "location_country": _norm_text(fields.get("location_country")),
        "workplace_type": fields.get("workplace_type"),
        "employment_type": fields.get("employment_type"),
        "seniority": _norm_text(fields.get("seniority")),
        "salary_min": fields.get("salary_min"),
        "salary_max": fields.get("salary_max"),
        "salary_currency": fields.get("salary_currency"),
        "salary_interval": fields.get("salary_interval"),
        "skills": sorted(str(s) for s in (fields.get("skills") or [])),
        "experience_range": _norm_text(fields.get("experience_range")),
        "description_hash": description_hash(fields.get("description")),
        "expires_at": _iso(fields.get("expires_at")),
    }
    return sha256_text(json.dumps(relevant, sort_keys=True, separators=(",", ":")))


def _iso(value: Any) -> Any:
    if isinstance(value, datetime):
        aware = _aware(value)
        return aware.isoformat() if aware else value.isoformat()
    return value


def refresh_job_hashes(job: JobOpening, *, now: datetime | None = None) -> dict[str, Any]:
    """Recompute fingerprint/content/description state without inventing data."""
    now = now or datetime.now(UTC)
    old_content = job.content_hash
    old_description = job.description_hash
    job.fingerprint = job_fingerprint(job)
    fields = {
        "title": job.title,
        "location": job.location,
        "location_city": job.location_city,
        "location_country": job.location_country,
        "workplace_type": job.workplace_type,
        "employment_type": job.employment_type,
        "seniority": job.seniority,
        "salary_min": job.salary_min,
        "salary_max": job.salary_max,
        "salary_currency": job.salary_currency,
        "salary_interval": job.salary_interval,
        "skills": job.skills,
        "experience_range": job.experience_range,
        "description": job.description,
        "expires_at": job.expires_at,
    }
    job.content_hash = content_hash_for_fields(fields)
    job.description_hash = description_hash(job.description)
    job.description_insufficient = is_description_insufficient(job.description)
    if job.description and (
        job.description_hash != old_description or job.description_fetched_at is None
    ):
        job.description_fetched_at = now
    return {
        "content_changed": bool(old_content and job.content_hash != old_content),
        "description_changed": bool(old_description and job.description_hash != old_description),
    }


def backfill_missing_job_hashes(db: Session, *, now: datetime | None = None) -> dict[str, int]:
    """Compute fingerprint/content/description hashes for pre-POC job rows.

    Only derived state is backfilled; missing facts stay missing and no
    lifecycle events are invented for historical rows.
    """
    now = now or datetime.now(UTC)
    rows = list(db.scalars(select(JobOpening).where(JobOpening.fingerprint.is_(None))).all())
    for job in rows:
        refresh_job_hashes(job, now=now)
    db.flush()
    return {"checked": len(rows), "updated": len(rows)}


def _summarize_value(value: Any) -> str:
    if isinstance(value, datetime):
        aware = _aware(value)
        summary = aware.isoformat() if aware else value.isoformat()
    elif isinstance(value, (list, dict)):
        summary = json.dumps(value, sort_keys=True, default=str)
    elif value is None:
        summary = ""
    else:
        summary = str(value)
    return summary[:2000]


def record_field_evidence(
    db: Session,
    job: JobOpening,
    field: str,
    value: Any,
    *,
    source: JobSource | None = None,
    source_id: Any | None = None,
    source_url: str | None = None,
    extractor: str = "ingest",
    confidence: float = 0.5,
    observed_at: datetime | None = None,
) -> JobFieldEvidence | None:
    """Append field provenance. Empty values are never recorded as facts."""
    if value is None or value == "" or value == []:
        return None
    observed_at = observed_at or datetime.now(UTC)
    summary = _summarize_value(value)
    if not summary:
        return None
    resolved_source_id = source_id if source_id is not None else (source.id if source else None)
    resolved_url = source_url or (source.url if source else None) or job.url
    latest = db.scalar(
        select(JobFieldEvidence)
        .where(
            JobFieldEvidence.job_id == job.id,
            JobFieldEvidence.field == field,
            JobFieldEvidence.extractor == extractor,
        )
        .order_by(JobFieldEvidence.observed_at.desc())
        .limit(1)
    )
    if (
        latest is not None
        and latest.value_summary == summary
        and latest.source_id == resolved_source_id
        and latest.source_url == resolved_url
    ):
        return None
    row = JobFieldEvidence(
        job_id=job.id,
        field=field,
        value_summary=summary,
        source_id=resolved_source_id,
        source_url=resolved_url,
        extractor=extractor,
        confidence=float(confidence),
        observed_at=observed_at,
    )
    db.add(row)
    return row


def record_record_evidence(
    db: Session,
    job: JobOpening,
    source: JobSource,
    *,
    fields: dict[str, Any],
    apply_url: str | None = None,
    extractor: str = "ingest",
    observed_at: datetime | None = None,
    confidence: float = 0.7,
) -> int:
    """Record provenance for every non-empty canonical field from a source."""
    observed_at = observed_at or datetime.now(UTC)
    payload = dict(fields)
    if apply_url:
        payload["apply_url"] = apply_url
    count = 0
    for field in PROVENANCE_FIELDS:
        value = payload.get(field)
        row = record_field_evidence(
            db,
            job,
            field,
            value,
            source=source,
            extractor=extractor,
            confidence=confidence,
            observed_at=observed_at,
        )
        if row is not None:
            count += 1
    return count


def record_lifecycle_event(
    db: Session,
    job: JobOpening,
    event: str,
    *,
    source: JobSource | None = None,
    detail: dict[str, Any] | None = None,
    actor: str = "system",
    observed_at: datetime | None = None,
) -> JobLifecycleEvent:
    observed_at = observed_at or datetime.now(UTC)
    row = JobLifecycleEvent(
        job_id=job.id,
        source_id=source.id if source is not None else None,
        event=event,
        detail=detail or {},
        actor=actor,
        observed_at=observed_at,
    )
    db.add(row)
    return row


def record_new_job_event(
    db: Session,
    job: JobOpening,
    *,
    source: JobSource | None = None,
    actor: str = "system",
    event: str = "seen",
    now: datetime | None = None,
    detail: dict[str, Any] | None = None,
) -> None:
    now = now or datetime.now(UTC)
    payload = dict(detail or {})
    payload.setdefault("title", job.title)
    payload.setdefault("fingerprint", job.fingerprint)
    record_lifecycle_event(
        db, job, event, source=source, detail=payload, actor=actor, observed_at=now
    )


def mark_job_verified(
    db: Session,
    job: JobOpening,
    source: JobSource | None = None,
    *,
    now: datetime | None = None,
    actor: str = "system",
    content_changed: bool = False,
) -> bool:
    """Mark an open posting verified after a successful poll/fetch.

    Appends a lifecycle event only when something meaningful happened: the
    first verification, a reopen, or a content change. Routine unchanged polls
    update timestamps without flooding the append-only trail.
    Returns True when a previously closed/expired job was reopened.
    """
    now = now or datetime.now(UTC)
    was_closed = job.status in CLOSED_STATUSES or not job.is_active
    first_verification = job.last_verified_at is None
    job.is_active = True
    job.status = "open"
    job.last_seen_at = now
    job.last_verified_at = now
    if was_closed:
        job.closed_at = None
        job.close_reason = None
    if source is not None:
        source.is_active = True
        source.status = "active"
        source.missing_polls = 0
        source.last_seen_at = now
        source.last_successful_poll_at = now
        source.http_status = 200
    if was_closed or first_verification or content_changed:
        detail = {"http_status": 200, "fingerprint": job.fingerprint}
        if content_changed:
            detail["content_changed"] = True
        record_lifecycle_event(
            db,
            job,
            "reopened" if was_closed else "verified",
            source=source,
            detail=detail,
            actor=actor,
            observed_at=now,
        )
    return was_closed


def close_job(
    db: Session,
    job: JobOpening,
    reason: str,
    *,
    status: str = "closed",
    source: JobSource | None = None,
    now: datetime | None = None,
    actor: str = "system",
    detail: dict[str, Any] | None = None,
    deactivate_sources: bool = False,
) -> bool:
    """Close/expire a canonical job once, with an append-only lifecycle event."""
    if job.status in CLOSED_STATUSES and not job.is_active and job.closed_at is not None:
        return False
    now = now or datetime.now(UTC)
    job.is_active = False
    job.status = status
    job.closed_at = now
    job.close_reason = reason
    for row in job.sources:
        if deactivate_sources and row.is_active:
            row.is_active = False
            if row.status == "active":
                row.status = status
    payload = {"reason": reason, "status": status}
    if detail:
        payload.update(detail)
    record_lifecycle_event(
        db,
        job,
        "expired" if status == "expired" else "closed",
        source=source,
        detail=payload,
        actor=actor,
        observed_at=now,
    )
    return True


def mark_source_gone(
    db: Session,
    source: JobSource,
    *,
    http_status: int = 404,
    now: datetime | None = None,
    actor: str = "system",
) -> bool:
    """Record a 404/410/gone source; close the canonical job if nothing is left."""
    now = now or datetime.now(UTC)
    source.status = "gone"
    source.is_active = False
    source.http_status = http_status
    source.missing_polls += 1
    job = db.get(JobOpening, source.job_id)
    if job is None:
        return False
    other_active = any(row.is_active and row.id != source.id for row in job.sources)
    if other_active:
        return False
    return close_job(
        db,
        job,
        f"posting returned HTTP {http_status} (gone)",
        status="closed",
        source=source,
        now=now,
        actor=actor,
        detail={"http_status": http_status},
    )


def note_source_missing(
    db: Session,
    source: JobSource,
    *,
    now: datetime | None = None,
    threshold: int = MISSING_POLLS_THRESHOLD,
    actor: str = "system",
) -> bool:
    """Handle absence from a fully-successful feed poll.

    A single missing poll is never enough to close a job. The source must be
    absent ``threshold`` consecutive fully-successful polls before it becomes
    ``missing``; the canonical job closes only when no active source remains.
    """
    now = now or datetime.now(UTC)
    if not source.is_active:
        return False
    source.missing_polls = (source.missing_polls or 0) + 1
    if source.missing_polls < max(1, threshold):
        return False
    source.status = "missing"
    source.is_active = False
    job = db.get(JobOpening, source.job_id)
    if job is None:
        return False
    other_active = any(row.is_active and row.id != source.id for row in job.sources)
    if other_active:
        return False
    return close_job(
        db,
        job,
        f"absent from source after {source.missing_polls} consecutive fully-successful polls",
        status="closed",
        source=source,
        now=now,
        actor=actor,
        detail={"missing_polls": source.missing_polls},
    )


def reconcile_feed_missing(
    db: Session,
    *,
    provider: str,
    board: str | None,
    seen_source_ids: set[Any],
    now: datetime | None = None,
    threshold: int = MISSING_POLLS_THRESHOLD,
    actor: str = "system",
) -> dict[str, int]:
    """Call after a *fully successful* feed poll to age unseen sources."""
    now = now or datetime.now(UTC)
    if board is None:
        rows = db.scalars(
            select(JobSource).where(
                JobSource.provider == provider,
                JobSource.is_active.is_(True),
            )
        ).all()
    else:
        rows = db.scalars(
            select(JobSource).where(
                JobSource.provider == provider,
                JobSource.board == board,
                JobSource.is_active.is_(True),
            )
        ).all()
    missing_marked = closed = 0
    for source in rows:
        if source.id in seen_source_ids:
            continue
        was_active = source.is_active
        did_close = note_source_missing(db, source, now=now, threshold=threshold, actor=actor)
        if was_active and not source.is_active:
            missing_marked += 1
        if did_close:
            closed += 1
    return {"sources_missing": missing_marked, "jobs_closed": closed}


@dataclass
class SourcePollUpdate:
    source: JobSource
    created_source: bool
    previous_content_hash: str | None
    description_changed: bool
    reopened: bool


def detect_and_link_repost(
    db: Session,
    job: JobOpening,
    *,
    now: datetime | None = None,
    window_days: int = REPOST_WINDOW_DAYS,
) -> JobOpening | None:
    """Link a new posting to a closed/expired posting of the same fingerprint."""
    if job.repost_of_id is not None:
        return None
    now = now or datetime.now(UTC)
    fp = job.fingerprint or job_fingerprint(job)
    if not fp:
        return None
    candidates = db.scalars(
        select(JobOpening)
        .where(
            JobOpening.company_id == job.company_id,
            JobOpening.fingerprint == fp,
            JobOpening.id != job.id,
        )
        .order_by(JobOpening.last_seen_at.desc())
    ).all()
    window_start = now - timedelta(days=window_days)
    now_aware = _aware(now)
    for previous in candidates:
        closed_at = _aware(previous.closed_at) or _aware(previous.last_seen_at)
        if closed_at is not None and now_aware and closed_at < window_start:
            continue
        if previous.status not in CLOSED_STATUSES and previous.is_active:
            continue
        job.repost_of_id = previous.id
        record_lifecycle_event(
            db,
            job,
            "reposted",
            detail={
                "repost_of_id": str(previous.id),
                "repost_of_title": previous.title,
                "repost_of_status": previous.status,
                "repost_of_closed_at": _iso(previous.closed_at),
            },
            actor="system",
            observed_at=now,
        )
        return previous
    return None


def provenance_rows(db: Session, job_id: Any) -> list[JobFieldEvidence]:
    return list(
        db.scalars(
            select(JobFieldEvidence)
            .where(JobFieldEvidence.job_id == job_id)
            .order_by(JobFieldEvidence.observed_at.desc())
        ).all()
    )


def lifecycle_rows(db: Session, job_id: Any) -> list[JobLifecycleEvent]:
    return list(
        db.scalars(
            select(JobLifecycleEvent)
            .where(JobLifecycleEvent.job_id == job_id)
            .order_by(JobLifecycleEvent.observed_at.desc())
        ).all()
    )


def normalize_source_url(url: str | None) -> str | None:
    """Canonical absolute URL for feed/ATS source comparisons."""
    if not url:
        return None
    try:
        return normalize_url(url)
    except Exception:
        return url


__all__ = [
    "CLOSED_STATUSES",
    "DESCRIPTION_INSUFFICIENT_CHARS",
    "GONE_HTTP_STATUSES",
    "MISSING_POLLS_THRESHOLD",
    "PROVENANCE_FIELDS",
    "REPOST_WINDOW_DAYS",
    "backfill_missing_job_hashes",
    "close_job",
    "content_hash_for_fields",
    "description_hash",
    "detect_and_link_repost",
    "fingerprint_parts",
    "is_description_insufficient",
    "job_fingerprint",
    "lifecycle_rows",
    "mark_job_verified",
    "mark_source_gone",
    "normalize_city",
    "note_source_missing",
    "provenance_rows",
    "reconcile_feed_missing",
    "record_field_evidence",
    "record_lifecycle_event",
    "record_new_job_event",
    "record_record_evidence",
    "refresh_job_hashes",
    "sha256_text",
]
