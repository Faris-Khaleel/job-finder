"""Manual job URL intake, JSON-LD extraction, description backfill and feeds.

Manual intake is the escape hatch for postings on ATS platforms we do not
poll automatically (for example Workday/Oracle tenants) and for job-board
URLs discovered by hand. It follows the same rules as every other ingestion
path: public URL validation, robots gate, deterministic extraction, no
invented fields, and the same canonical dedupe/ingest service.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urljoin, urlparse

import httpx
from bs4 import BeautifulSoup
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import Company, DiscoveryRun, JobOpening, JobSource
from app.providers.base import JobRecord
from app.providers.jobs import detect_ats
from app.providers.jobs_feeds import (
    fetch_feed,
    parse_jsonld_job_postings,
    strip_html,
)
from app.services.automation_policy import automation_halted
from app.services.dedupe import find_or_create_company
from app.services.job_lifecycle import (
    detect_and_link_repost,
    mark_job_verified,
    mark_source_gone,
    reconcile_feed_missing,
    record_field_evidence,
    record_lifecycle_event,
    refresh_job_hashes,
)
from app.services.jobs import canonicalize_job_url, ingest_job_record
from app.services.normalize import is_non_company_host, normalize_domain
from app.services.safety import UnsafeUrl, ensure_public_url

ATS_HOST_TOKENS = (
    "greenhouse.io",
    "lever.co",
    "ashbyhq.com",
    "workable.com",
    "smartrecruiters.com",
    "teamtailor.com",
    "recruitee.com",
    "bamboohr.com",
    "myworkdayjobs.com",
    "workday.com",
    "oraclecloud.com",
    "pinpointhq.com",
    "icims.com",
    "taleo.net",
    "successfactors.com",
    "jobvite.com",
    "breezy.hr",
    "jazzhr.com",
)

FEED_URL_HINTS = (
    "/feed",
    "/rss",
    "/atom",
    ".rss",
    ".xml",
    "jobs.json",
    "feed.json",
    "jobs.xml",
)

_WORKPLACE_RX = re.compile(
    r"\b(fully\s+remote|remote|hybrid|on-?site|in[ -]office|work\s+from\s+home|wfh)\b", re.I
)


class IntakeError(ValueError):
    def __init__(self, message: str, *, run_id: Any = None, status_code: int = 422):
        super().__init__(message)
        self.run_id = run_id
        self.status_code = status_code


def _aware(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def is_ats_host(host: str | None) -> bool:
    host = (host or "").lower()
    return any(host == token or host.endswith("." + token) for token in ATS_HOST_TOKENS)


def looks_like_feed_url(url: str | None) -> bool:
    text = (url or "").lower()
    if not text:
        return False
    path = urlparse(text).path.lower()
    return any(hint in path or hint in text for hint in FEED_URL_HINTS)


def company_domain_from_url(url: str | None) -> str | None:
    if not url:
        return None
    host = (urlparse(url).hostname or "").lower()
    if host.startswith("www."):
        host = host[4:]
    if not host or is_ats_host(host) or is_non_company_host(host):
        return None
    domain = normalize_domain(host)
    if not domain or domain.endswith(".invalid"):
        return None
    return domain


def fetch_public_html(
    url: str,
    *,
    fetcher: Any | None = None,
    timeout: float = 20.0,
    respect_robots: bool = True,
) -> tuple[int | None, str, str, str | None]:
    """Fetch a public page safely, validating every redirect hop.

    Returns ``(status_code, html, final_url, error)``. Injected fetchers are
    test doubles and bypass network-only checks; production fetches always
    pass ``ensure_public_url`` and (when enabled) the robots gate.
    """
    try:
        ensure_public_url(url)
    except UnsafeUrl as exc:
        return None, "", url, f"unsafe url: {exc}"
    if fetcher is not None:
        try:
            result = fetcher(url)
            status, text, final = result[0], result[1], result[2]
            return status, text or "", final or url, None
        except Exception as exc:
            return None, "", url, f"{type(exc).__name__}: {exc}"
    if respect_robots:
        from app.providers.scraping import robots_allowed

        try:
            if not robots_allowed(url):
                return None, "", url, "robots.txt disallows manual intake fetch"
        except Exception:
            return None, "", url, "robots.txt check failed"
    headers = {
        "User-Agent": get_settings().http_user_agent,
        "Accept": "text/html,application/xhtml+xml,application/json;q=0.8,*/*;q=0.5",
    }
    current = url
    try:
        with httpx.Client(timeout=timeout, headers=headers, follow_redirects=False) as client:
            for _ in range(6):
                try:
                    ensure_public_url(current)
                except UnsafeUrl as exc:
                    return None, "", current, f"unsafe redirect: {exc}"
                resp = client.get(current)
                if resp.status_code in (301, 302, 303, 307, 308) and resp.headers.get(
                    "location"
                ):
                    current = urljoin(current, resp.headers["location"])
                    continue
                return (
                    resp.status_code,
                    resp.text[:2_000_000],
                    str(resp.url),
                    None,
                )
    except httpx.HTTPError as exc:
        return None, "", current, f"fetch failed: {type(exc).__name__}: {exc}"
    return None, "", current, "too many redirects"


def _clean_text(value: Any, limit: int | None = None) -> str | None:
    if value is None:
        return None
    text = re.sub(r"\s+", " ", str(value)).strip()
    if limit and len(text) > limit:
        text = text[:limit].rstrip()
    return text or None


def _page_title(soup: BeautifulSoup) -> str | None:
    for selector in ("h1", 'meta[property="og:title"]', "title"):
        node = soup.select_one(selector)
        if node is None:
            continue
        text = node.get("content") if node.name == "meta" else node.get_text(" ")
        cleaned = _clean_text(text, 255)
        if cleaned:
            return cleaned
    return None


def _generic_record(
    html: str, *, url: str, company_name: str | None
) -> JobRecord | None:
    soup = BeautifulSoup(html or "", "lxml")
    title = _page_title(soup)
    if not title:
        return None
    main = soup.select_one("main") or soup.select_one("article") or soup.body or soup
    description = strip_html(str(main))[:20000] or None
    location = None
    location_tag = soup.select_one('[itemprop="jobLocation"], [data-testid*="location"]')
    if location_tag:
        location = _clean_text(location_tag.get_text(" "), 255)
    workplace_type = None
    if description:
        match = _WORKPLACE_RX.search(description[:4000])
        if match:
            low = match.group(1).lower()
            if "remote" in low or "home" in low or low == "wfh":
                workplace_type = "remote"
            elif "hybrid" in low:
                workplace_type = "hybrid"
            elif "on" in low or "office" in low:
                workplace_type = "onsite"
    meta_company = None
    site_name = soup.select_one('meta[property="og:site_name"]')
    if site_name and site_name.get("content"):
        meta_company = _clean_text(site_name.get("content"), 255)
    resolved_company = company_name or None
    if resolved_company is None and meta_company:
        resolved_company = meta_company
    record = JobRecord(
        title=title[:255],
        url=url,
        location=location,
        company_name=resolved_company,
        provider="manual",
        board="manual",
        source="manual:intake",
        apply_url=url,
        description=description,
        workplace_type=workplace_type,
        raw={
            "intake": {
                "extractor": "manual:generic-html",
                "page_title": title,
                "meta_company": meta_company,
            }
        },
    )
    return record


def extract_job_record(
    html: str,
    *,
    url: str,
    company_name: str | None = None,
) -> tuple[JobRecord | None, str]:
    """Extract a job from a page: schema.org JSON-LD first, generic HTML second."""
    jsonld = parse_jsonld_job_postings(html, base_url=url, company_name=company_name)
    if jsonld:
        record = jsonld[0]
        record.provider = "manual"
        record.board = "manual"
        record.source = "manual:intake"
        record.apply_url = record.url
        raw = dict(record.raw or {})
        raw["intake"] = {"extractor": "manual:jsonld"}
        record.raw = raw
        if company_name:
            record.company_name = company_name
        return record, "manual:jsonld"
    record = _generic_record(html, url=url, company_name=company_name)
    return record, "manual:generic-html"


def _company_from_host(db: Session, url: str) -> Company | None:
    domain = company_domain_from_url(url)
    if not domain:
        return None
    return db.scalar(select(Company).where(Company.domain == domain))


def _resolve_company(
    db: Session,
    *,
    input_name: str | None,
    record_company: str | None,
    final_url: str,
) -> Company | None:
    from_host = _company_from_host(db, final_url)
    if from_host is not None and not input_name:
        return from_host
    name = _clean_text(input_name, 255) or _clean_text(record_company, 255)
    if not name:
        return from_host
    domain = company_domain_from_url(final_url)
    company, _ = find_or_create_company(
        db,
        name=name,
        domain=domain,
        website_url=f"https://{domain}" if domain else None,
        source_url=final_url,
        source_type="manual_intake",
        confidence=0.85,
    )
    return company


def _create_intake_run(
    db: Session,
    *,
    url: str,
    status: str,
    stats: dict[str, Any],
    error: str | None = None,
    now: datetime,
) -> DiscoveryRun:
    run = DiscoveryRun(
        status=status,
        stage="manual_intake",
        started_at=now,
        finished_at=now,
        triggered_by="manual_intake",
        run_kind="manual_intake",
        stats=stats,
        error=error,
    )
    db.add(run)
    db.flush()
    return run


@dataclass
class IntakeResult:
    job: JobOpening
    source: JobSource
    run: DiscoveryRun
    created_job: bool
    duplicate_prevented: bool
    detected_ats: str | None
    detected_board: str | None
    extractor: str
    description_insufficient: bool


def intake_job_url(
    db: Session,
    url: str,
    *,
    company_name: str | None = None,
    fetcher: Any | None = None,
    actor: str = "operator",
    now: datetime | None = None,
    respect_robots: bool = True,
) -> IntakeResult:
    """Fetch, extract and ingest one manually supplied public job URL."""
    now = now or datetime.now(UTC)
    raw_url = (url or "").strip()
    try:
        ensure_public_url(raw_url)
    except UnsafeUrl as exc:
        raise IntakeError(f"unsafe or invalid URL: {exc}", status_code=422) from exc

    status, html, final_url, error = fetch_public_html(
        raw_url, fetcher=fetcher, respect_robots=respect_robots
    )
    ats_matches = detect_ats(html, [raw_url, final_url])
    detected_ats = ats_matches[0][0] if ats_matches else None
    detected_board = ats_matches[0][1] if ats_matches else None

    if error:
        run = _create_intake_run(
            db,
            url=raw_url,
            status="failed",
            stats={"url": raw_url, "error": error, "detected_ats": detected_ats},
            error=error,
            now=now,
        )
        raise IntakeError(f"could not fetch URL: {error}", run_id=run.id)
    if status in (404, 410):
        run = _create_intake_run(
            db,
            url=raw_url,
            status="failed",
            stats={"url": raw_url, "http_status": status, "detected_ats": detected_ats},
            error=f"posting returned HTTP {status}",
            now=now,
        )
        raise IntakeError(f"posting returned HTTP {status} (gone)", run_id=run.id)
    if status is None or not (200 <= int(status) < 300):
        msg = f"unexpected HTTP status {status}"
        failed_stats = {"url": raw_url, "error": msg}
        run = _create_intake_run(
            db, url=raw_url, status="failed", stats=failed_stats, error=msg, now=now
        )
        raise IntakeError(msg, run_id=run.id)

    record, extractor = extract_job_record(html, url=final_url, company_name=company_name)
    if record is None:
        msg = "no job title or posting structured data found on page"
        failed_stats = {"url": raw_url, "error": msg}
        run = _create_intake_run(
            db, url=raw_url, status="failed", stats=failed_stats, error=msg, now=now
        )
        raise IntakeError(msg, run_id=run.id)

    # Keep the user-supplied URL as identity when the final page is canonical;
    # canonicalise before ingestion so dedupe sees the same URL later.
    record.url = canonicalize_job_url(record.url or final_url) or final_url
    record.company_name = _clean_text(record.company_name, 255) or company_name
    company = _resolve_company(
        db,
        input_name=company_name,
        record_company=record.company_name,
        final_url=final_url,
    )
    if company is None:
        msg = (
            "could not determine the employer; supply company_name or use a page "
            "with JobPosting employer data"
        )
        failed_stats = {"url": raw_url, "error": msg}
        run = _create_intake_run(
            db, url=raw_url, status="failed", stats=failed_stats, error=msg, now=now
        )
        raise IntakeError(msg, run_id=run.id)

    record.company_name = company.name
    raw = dict(record.raw or {})
    intake_meta = dict(raw.get("intake") or {})
    intake_meta.update(
        {
            "input_url": raw_url,
            "final_url": final_url,
            "http_status": status,
            "detected_ats": detected_ats,
            "detected_board": detected_board,
            "extractor": extractor,
        }
    )
    raw["intake"] = intake_meta
    record.raw = raw

    ingested = ingest_job_record(
        db,
        record,
        company=company,
        now=now,
        actor=actor,
        extractor=extractor,
    )
    if ingested is None:
        msg = "job record was rejected by ingestion validation"
        failed_stats = {"url": raw_url, "error": msg}
        run = _create_intake_run(
            db, url=raw_url, status="failed", stats=failed_stats, error=msg, now=now
        )
        raise IntakeError(msg, run_id=run.id)

    job = ingested.job
    source = ingested.source
    source.provider = "manual"
    source.board = "manual"
    source.last_successful_poll_at = now
    source.http_status = int(status)
    job.last_verified_at = now
    record_lifecycle_event(
        db,
        job,
        "manual_intake",
        source=source,
        detail={
            "url": raw_url,
            "final_url": final_url,
            "extractor": extractor,
            "detected_ats": detected_ats,
            "detected_board": detected_board,
            "created_job": ingested.created_job,
            "company_created": ingested.company_created,
        },
        actor=actor,
        observed_at=now,
    )
    if ingested.created_job:
        detect_and_link_repost(db, job, now=now)
    refresh_job_hashes(job, now=now)
    stats = {
        "url": raw_url,
        "final_url": final_url,
        "http_status": int(status),
        "job_id": str(job.id),
        "company_id": str(company.id),
        "company": company.name,
        "title": job.title,
        "created_job": ingested.created_job,
        "duplicate_prevented": ingested.duplicate_prevented,
        "detected_ats": detected_ats,
        "detected_board": detected_board,
        "extractor": extractor,
        "description_insufficient": job.description_insufficient,
    }
    run = _create_intake_run(db, url=raw_url, status="completed", stats=stats, now=now)
    db.flush()
    return IntakeResult(
        job=job,
        source=source,
        run=run,
        created_job=ingested.created_job,
        duplicate_prevented=ingested.duplicate_prevented,
        detected_ats=detected_ats,
        detected_board=detected_board,
        extractor=extractor,
        description_insufficient=bool(job.description_insufficient),
    )


def backfill_job_description(
    db: Session,
    job: JobOpening,
    *,
    fetcher: Any | None = None,
    now: datetime | None = None,
    actor: str = "system",
    respect_robots: bool = True,
) -> dict[str, Any]:
    """Fetch a job detail page and fill/refresh its description.

    Never overwrites a longer existing description with a shorter one. A
    404/410 marks the source gone and can close the canonical job.
    """
    now = now or datetime.now(UTC)
    target = job.url
    source = db.scalar(
        select(JobSource)
        .where(JobSource.job_id == job.id, JobSource.is_active.is_(True))
        .order_by(JobSource.last_seen_at.desc())
    )
    if source is not None and source.apply_url:
        target = source.url or target
    status, html, final_url, error = fetch_public_html(
        target or "", fetcher=fetcher, respect_robots=respect_robots
    )
    if error:
        return {"outcome": "error", "error": error}
    if status in (404, 410):
        if source is not None:
            mark_source_gone(db, source, http_status=int(status), now=now, actor=actor)
        else:
            from app.services.job_lifecycle import close_job

            close_job(
                db,
                job,
                f"posting returned HTTP {status} (gone)",
                status="closed",
                now=now,
                actor=actor,
                detail={"http_status": status, "url": target},
            )
        return {"outcome": "gone", "http_status": status}
    if status is None or not (200 <= int(status) < 300):
        return {"outcome": "error", "error": f"HTTP {status}"}

    record, extractor = extract_job_record(html, url=final_url, company_name=None)
    new_description = None
    if record is not None and record.description:
        new_description = record.description
    if not new_description:
        soup = BeautifulSoup(html or "", "lxml")
        main = soup.select_one("main") or soup.select_one("article") or soup.body
        if main is not None:
            new_description = strip_html(str(main))[:20000] or None
    if not new_description:
        return {"outcome": "empty"}
    old_description = job.description or ""
    old_hash = job.description_hash
    if len(new_description.strip()) <= len(old_description.strip()):
        if source is not None and job.is_active:
            mark_job_verified(db, job, source, now=now, actor=actor)
        return {"outcome": "unchanged"}
    job.description = new_description
    record_field_evidence(
        db,
        job,
        "description",
        new_description,
        source=source,
        source_url=final_url,
        extractor=extractor,
        confidence=0.8,
        observed_at=now,
    )
    refresh_job_hashes(job, now=now)
    if source is not None and job.is_active:
        mark_job_verified(db, job, source, now=now, actor=actor)
    job.last_verified_at = now
    return {
        "outcome": "updated",
        "description_hash": job.description_hash,
        "description_changed": job.description_hash != old_hash,
        "extractor": extractor,
    }


def backfill_descriptions(
    db: Session,
    *,
    limit: int = 25,
    fetcher: Any | None = None,
    now: datetime | None = None,
    respect_robots: bool = True,
) -> dict[str, int]:
    """Backfill thin/missing descriptions for active jobs, bounded per run."""
    now = now or datetime.now(UTC)
    rows = list(
        db.scalars(
            select(JobOpening)
            .where(
                JobOpening.is_active.is_(True),
                (JobOpening.description_insufficient.is_(True))
                | (JobOpening.description.is_(None)),
            )
            .order_by(JobOpening.relevance_score.desc(), JobOpening.created_at.asc())
            .limit(max(0, limit))
        ).all()
    )
    stats = {"attempted": 0, "updated": 0, "unchanged": 0, "gone": 0, "empty": 0, "errors": 0}
    for job in rows:
        stats["attempted"] += 1
        outcome = backfill_job_description(
            db, job, fetcher=fetcher, now=now, respect_robots=respect_robots
        )
        key = outcome.get("outcome")
        if key == "error":
            stats["errors"] += 1
        elif key in stats:
            stats[key] += 1
        else:
            stats["empty"] += 1
    db.flush()
    return stats


def feed_board_key(feed_url: str) -> str:
    host = (urlparse(feed_url).hostname or "feed").lower()
    path = (urlparse(feed_url).path or "").strip("/")
    if path:
        slug = re.sub(r"[^a-z0-9]+", "-", path.lower()).strip("-")
        return f"{host}/{slug}"[:80]
    return host[:80]


def poll_feed(
    db: Session,
    feed_url: str,
    *,
    company_name: str | None = None,
    fetcher: Any | None = None,
    now: datetime | None = None,
    respect_robots: bool = True,
    max_items: int = 200,
) -> dict[str, Any]:
    """Poll one RSS/Atom/JSON feed through the shared ingestion path."""
    now = now or datetime.now(UTC)
    try:
        ensure_public_url(feed_url)
    except UnsafeUrl as exc:
        return {"feed_url": feed_url, "complete": False, "error": f"unsafe feed url: {exc}"}
    board = feed_board_key(feed_url)
    fetch_call = None
    if fetcher is not None:
        def fetch_call(url: str) -> tuple[int | None, str, str, str]:
            status, text, final = fetcher(url)[:3]
            return status, text or "", "", final or url
    result = fetch_feed(
        feed_url,
        company_name=company_name,
        provider="feed",
        board=board,
        fetcher=fetch_call,
        respect_robots=respect_robots and fetcher is None,
    )
    if not result.complete:
        return {
            "feed_url": feed_url,
            "board": board,
            "complete": False,
            "error": result.error,
            "http_status": result.status_code,
            "items": len(result.records),
        }
    stats: dict[str, Any] = {
        "feed_url": feed_url,
        "board": board,
        "complete": True,
        "items": len(result.records),
        "jobs_new": 0,
        "jobs_merged": 0,
        "duplicates_prevented": 0,
        "sources_new": 0,
        "sources_updated": 0,
        "skipped": 0,
    }
    seen_source_ids: set[Any] = set()
    for record in result.records[: max(0, max_items)]:
        try:
            ingested = ingest_job_record(
                db,
                record,
                now=now,
                actor="feed",
                extractor="feed:json" if (record.raw or {}).get("feed_url") else "feed:rss",
            )
        except Exception as exc:  # one malformed item must not kill the poll
            stats["skipped"] += 1
            stats.setdefault("errors", []).append(
                f"{record.url}: {type(exc).__name__}: {exc}"[:300]
            )
            continue
        if ingested is None:
            stats["skipped"] += 1
            continue
        seen_source_ids.add(ingested.source.id)
        if ingested.created_job:
            stats["jobs_new"] += 1
        else:
            stats["jobs_merged"] += 1
        if ingested.created_source:
            stats["sources_new"] += 1
        else:
            stats["sources_updated"] += 1
        if ingested.duplicate_prevented:
            stats["duplicates_prevented"] += 1
    reconciled = reconcile_feed_missing(
        db,
        provider="feed",
        board=board,
        seen_source_ids=seen_source_ids,
        now=now,
        actor="feed",
    )
    stats.update(reconciled)
    db.flush()
    return stats


def feeds_from_config(config: dict[str, Any] | None) -> list[dict[str, Any]]:
    feeds: list[dict[str, Any]] = []
    for item in (config or {}).get("feeds") or []:
        if isinstance(item, str) and item.strip():
            feeds.append({"url": item.strip()})
        elif isinstance(item, dict) and item.get("url"):
            feeds.append(dict(item))
    return feeds


def poll_configured_feeds(
    db: Session,
    feeds: list[dict[str, Any]],
    *,
    fetcher: Any | None = None,
    now: datetime | None = None,
    respect_robots: bool = True,
) -> dict[str, Any]:
    stats: dict[str, Any] = {
        "feeds": 0,
        "feeds_ok": 0,
        "feeds_failed": 0,
        "jobs_new": 0,
        "jobs_merged": 0,
        "duplicates_prevented": 0,
        "sources_missing": 0,
        "jobs_closed": 0,
    }
    errors: list[dict[str, str]] = []
    for feed in feeds:
        feed_url = str(feed.get("url") or "").strip()
        if not feed_url:
            continue
        if automation_halted(db):
            break
        stats["feeds"] += 1
        outcome = poll_feed(
            db,
            feed_url,
            company_name=feed.get("company_name"),
            fetcher=fetcher,
            now=now,
            respect_robots=respect_robots,
            max_items=int(feed.get("max_items") or 200),
        )
        if outcome.get("complete"):
            stats["feeds_ok"] += 1
            for key in (
                "jobs_new",
                "jobs_merged",
                "duplicates_prevented",
                "sources_missing",
                "jobs_closed",
            ):
                stats[key] += int(outcome.get(key, 0) or 0)
        else:
            stats["feeds_failed"] += 1
            errors.append({"url": feed_url, "error": str(outcome.get("error") or "failed")[:300]})
    if errors:
        stats["errors"] = errors
    return stats


__all__ = [
    "ATS_HOST_TOKENS",
    "IntakeError",
    "IntakeResult",
    "backfill_descriptions",
    "backfill_job_description",
    "company_domain_from_url",
    "extract_job_record",
    "feed_board_key",
    "feeds_from_config",
    "fetch_public_html",
    "intake_job_url",
    "is_ats_host",
    "looks_like_feed_url",
    "poll_configured_feeds",
    "poll_feed",
]
