"""Job board search through the pinned ``python-jobspy`` package.

JobSpy is treated as a source adapter, not as infrastructure. LeadForge owns
the provider boundary, robots gate, rate limits, timeouts, retries,
cancellation, usage/health accounting, normalization and persistence.

One ``scrape_jobs`` call is made per site. JobSpy itself fans out over the
sites passed to it in a single executor and lets a raising scraper abort the
whole call; calling it one site at a time isolates partial failures.
"""

from __future__ import annotations

import importlib.metadata
import importlib.util
import math
import re
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import UTC, date, datetime, timedelta
from typing import Any

from app.config import Settings, get_settings
from app.providers.base import (
    JobRecord,
    JobSearchProvider,
    JobSearchQuery,
    JobSearchResult,
    ProviderError,
    ProviderHealth,
    ProviderUnavailable,
    RateLimiter,
)
from app.providers.scraping import robots_allowed
from app.services.normalize import find_uae_city, mentions_uae

SUPPORTED_SITES = (
    "linkedin",
    "indeed",
    "zip_recruiter",
    "glassdoor",
    "google",
    "bayt",
    "naukri",
    "bdjobs",
    "hellowork",
    "seek",
)

SITE_ALIASES = {
    "ziprecruiter": "zip_recruiter",
    "zip-recruiter": "zip_recruiter",
    "linked-in": "linkedin",
    "google_jobs": "google",
}

# Endpoints each scraper actually hits, used for the robots.txt pre-check.
# These are deliberately specific so a permissive robots.txt on the marketing
# site cannot mask a disallowed search/API endpoint.
ROBOTS_PROBES: dict[str, str] = {
    "bayt": "https://www.bayt.com/en/uae/jobs/qa-engineer-jobs-in-dubai/?page=1",
    "linkedin": "https://www.linkedin.com/jobs-guest/jobs/api/seeMoreJobPostings/search",
    "indeed": "https://apis.indeed.com/graphql",
    "glassdoor": "https://www.glassdoor.com/graph",
    "zip_recruiter": "https://www.ziprecruiter.com/api/v1/jobs/search",
    "google": "https://www.google.com/search?q=jobs",
    "naukri": "https://www.naukri.com/jobapi/v3/search",
    "bdjobs": "https://api.bdjobs.com/Jobs/api/JobSearch/GetJobSearch",
    "hellowork": "https://www.hellowork.com/fr-fr/emploi/recherche.html",
    "seek": "https://au.seek.com/api/jobsearch/v5/search",
}

_EMPLOYMENT_TYPES = {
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
    "other": None,
}


class _Cancelled(Exception):
    """Internal signal: caller asked the provider to stop."""


def _normalize_site(raw: str) -> str:
    site = raw.strip().lower()
    return SITE_ALIASES.get(site, site)


def _is_cancelled(check: Callable[[], bool] | None) -> bool:
    if check is None:
        return False
    try:
        return bool(check())
    except Exception:
        return False


def _is_missing(value: Any) -> bool:
    if value is None:
        return True
    if isinstance(value, float) and math.isnan(value):
        return True
    # pandas NA/NaT expose a boolean ``isna``-like check via __class__ name;
    # avoid importing pandas in this adapter.
    cls = type(value).__name__
    if cls in {"NAType", "NaTType"}:
        return True
    try:
        # numpy.floating nan / numpy.datetime64('NaT')
        if bool(value != value):
            return True
    except Exception:
        pass
    return False


def _clean(value: Any) -> Any:
    if _is_missing(value):
        return None
    if isinstance(value, str):
        text = value.replace("\u200f", "").replace("\u200e", "").strip()
        return text or None
    if hasattr(value, "item") and not isinstance(value, (str, bytes)):
        try:
            return _clean(value.item())
        except Exception:
            pass
    return value


def _clean_str(value: Any) -> str | None:
    cleaned = _clean(value)
    if cleaned is None:
        return None
    if isinstance(cleaned, (list, tuple)):
        parts = [_clean_str(item) for item in cleaned]
        text = ", ".join(part for part in parts if part)
        return text or None
    return str(cleaned).strip() or None


def _parse_datetime(value: Any) -> datetime | None:
    value = _clean(value)
    if value is None:
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=UTC)
    if isinstance(value, date):
        return datetime(value.year, value.month, value.day, tzinfo=UTC)
    text = str(value).strip()
    if not text or text.lower() in {"nan", "nat", "none", "null"}:
        return None
    from dateutil import parser as date_parser

    try:
        parsed = date_parser.parse(text)
    except Exception:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def _parse_float(value: Any) -> float | None:
    value = _clean(value)
    if value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _parse_skills(value: Any) -> list[str] | None:
    value = _clean(value)
    if value is None:
        return None
    if isinstance(value, str):
        parts = re.split(r"[,;\n|]+", value)
    elif isinstance(value, (list, tuple, set)):
        parts = [str(_clean(item) or "") for item in value]
    else:
        return None
    skills: list[str] = []
    seen: set[str] = set()
    for part in parts:
        skill = " ".join(str(part).split()).strip(" -*•")
        if not skill:
            continue
        key = skill.lower()
        if key in seen:
            continue
        seen.add(key)
        skills.append(skill[:80])
    return skills or None


def _json_safe(value: Any, depth: int = 0) -> Any:
    """Convert a JobSpy row into JSON-serializable values for ``raw``."""
    if depth > 6:
        return _clean_str(value)
    value = _clean(value)
    if value is None or isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, dict):
        return {str(k): _json_safe(v, depth + 1) for k, v in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_json_safe(v, depth + 1) for v in value]
    enum_value = getattr(value, "value", None)
    if enum_value is not None and not callable(enum_value):
        return _json_safe(enum_value, depth + 1)
    return _clean_str(value)


def _split_location(location: str | None) -> tuple[str | None, str | None]:
    if not location:
        return None, None
    parts = [part.strip() for part in location.split(",") if part.strip()]
    if len(parts) >= 2:
        return parts[0] or None, parts[-1] or None
    return None, None


def _frame_records(frame: Any) -> tuple[list[dict[str, Any]], dict[str, Any], dict[str, Any]]:
    attrs = getattr(frame, "attrs", None) or {}
    errors = dict(attrs.get("errors") or {}) if isinstance(attrs, dict) else {}
    warnings = dict(attrs.get("warnings") or {}) if isinstance(attrs, dict) else {}
    if hasattr(frame, "to_dict"):
        rows = frame.to_dict("records")
    elif isinstance(frame, list):
        rows = [row for row in frame if isinstance(row, dict)]
    else:
        rows = []
    return rows, errors, warnings


def map_jobspy_row(row: dict[str, Any], site: str) -> JobRecord | None:
    """Map one JobSpy row to LeadForge's source record.

    Missing or unparseable values stay ``None``. Nothing is inferred from the
    title or company name at this layer.
    """
    title = _clean_str(row.get("title"))
    url = _clean_str(row.get("job_url")) or _clean_str(row.get("job_url_direct"))
    if not title or not url:
        return None

    company_url = _clean_str(row.get("company_url_direct")) or _clean_str(row.get("company_url"))
    apply_url = _clean_str(row.get("job_url_direct"))
    location = _clean_str(row.get("location"))
    location_city, location_country = _split_location(location)

    workplace = _clean_str(row.get("work_from_home_type"))
    remote_flag = _clean(row.get("is_remote"))
    if not workplace and remote_flag is True:
        workplace = "remote"

    employment_raw = _clean_str(row.get("job_type"))
    employment_type = None
    if employment_raw:
        normalized_employment = employment_raw.lower().replace(" ", "_")
        employment_type = _EMPLOYMENT_TYPES.get(
            normalized_employment, _EMPLOYMENT_TYPES.get(normalized_employment.replace("_", ""))
        ) or employment_raw

    external_id = _clean_str(row.get("id"))
    posted_at = _parse_datetime(row.get("date_posted"))
    salary_min = _parse_float(row.get("min_amount"))
    salary_max = _parse_float(row.get("max_amount"))
    if salary_min is not None and salary_max is not None and salary_min > salary_max:
        salary_min, salary_max = salary_max, salary_min

    return JobRecord(
        title=title[:255],
        url=url[:1024],
        location=(location or "")[:255] or None,
        department=_clean_str(row.get("job_function")),
        source=f"jobspy:{site}",
        posted_at=posted_at,
        raw={"jobspy": {str(k): _json_safe(v) for k, v in row.items()}},
        provider="jobspy",
        board=site,
        external_id=external_id,
        company_name=_clean_str(row.get("company")),
        company_url=company_url,
        company_domain=None,
        apply_url=apply_url[:1024] if apply_url else None,
        description=_clean_str(row.get("description")),
        location_city=location_city,
        location_country=location_country,
        workplace_type=workplace,
        employment_type=employment_type,
        seniority=_clean_str(row.get("job_level")),
        salary_min=salary_min,
        salary_max=salary_max,
        salary_currency=_clean_str(row.get("currency")),
        salary_interval=_clean_str(row.get("interval")),
        skills=_parse_skills(row.get("skills")),
        experience_range=_clean_str(row.get("experience_range")),
        expires_at=None,
    )


def job_matches_location(job_location: str | None, query_location: str | None) -> bool:
    """Best-effort local guard for boards that ignore the location parameter.

    Unknown or remote locations are kept; a clearly foreign location for a
    city/country query is dropped. This prevents a board that silently widened
    to "all countries" from polluting a UAE campaign.
    """
    if not query_location or not query_location.strip() or not job_location:
        return True
    job_text = job_location.lower()
    query_text = query_location.strip()
    if "remote" in job_text:
        return True
    if mentions_uae(query_text):
        target_city = find_uae_city(query_text)
        if target_city:
            return target_city.lower() in job_text
        return mentions_uae(job_location) or bool(find_uae_city(job_location))
    parts = [part.strip() for part in query_text.split(",") if part.strip()]
    city = (parts[0] if parts else query_text).lower()
    if not city:
        return True
    return city in job_text or job_text in city


class JobSpyJobProvider(JobSearchProvider):
    """Robots-gated, rate-limited, per-site isolated wrapper around JobSpy."""

    name = "jobspy"
    paid = False

    def __init__(
        self,
        *,
        settings: Settings | None = None,
        scrape_fn: Callable[..., Any] | None = None,
        robots_check: Callable[[str], bool] | None = None,
        sleep_fn: Callable[[float], None] | None = None,
        timeout: float | None = None,
        rate_limit_per_minute: int | None = None,
        usage_recorder: Callable[..., None] | None = None,
        run_id: Any = None,
    ):
        self.settings = settings or get_settings()
        resolved_timeout = timeout if timeout is not None else self.settings.jobspy_timeout_seconds
        resolved_rate = (
            rate_limit_per_minute
            if rate_limit_per_minute is not None
            else self.settings.jobspy_rate_limit_per_minute
        )
        super().__init__(
            timeout=resolved_timeout,
            rate_limit_per_minute=resolved_rate,
            usage_recorder=usage_recorder,
            run_id=run_id,
        )
        self._scrape_fn = scrape_fn
        self._robots_check = robots_check or robots_allowed
        self._sleep_fn = sleep_fn
        self._site_limiters: dict[str, RateLimiter] = {}
        self._site_lock = threading.Lock()

    # -- configuration / health -------------------------------------------
    def enabled(self) -> bool:
        return bool(self.settings.jobspy_enabled)

    def configured_sites(self) -> list[str]:
        raw = self.settings.jobspy_sites.split(",")
        sites: list[str] = []
        for item in raw:
            if not item.strip():
                continue
            site = _normalize_site(item)
            if site and site not in sites:
                sites.append(site)
        return sites

    def health_check(self) -> ProviderHealth:
        if not self.enabled():
            return ProviderHealth(
                self.name, False, "disabled (set JOBSPY_ENABLED=true to enable job boards)"
            )
        if importlib.util.find_spec("jobspy") is None:
            return ProviderHealth(
                self.name,
                False,
                "python-jobspy is not installed (pip install python-jobspy==1.5.0)",
            )
        try:
            version = importlib.metadata.version("python-jobspy")
        except Exception:
            version = "unknown"
        sites = self.configured_sites()
        if not sites:
            return ProviderHealth(self.name, False, "no sites configured (JOBSPY_SITES is empty)")
        unsupported = [site for site in sites if site not in SUPPORTED_SITES]
        robots = "robots gate on" if self.settings.respect_robots_txt else "robots gate OFF"
        detail = f"python-jobspy {version}; sites={','.join(sites)}; {robots}"
        if unsupported:
            detail += f"; unsupported={','.join(unsupported)}"
        return ProviderHealth(self.name, True, detail)

    # -- helpers -----------------------------------------------------------
    def _limiter(self, site: str) -> RateLimiter:
        with self._site_lock:
            limiter = self._site_limiters.get(site)
            if limiter is None:
                limiter = RateLimiter(self.settings.jobspy_rate_limit_per_minute)
                self._site_limiters[site] = limiter
            return limiter

    def _sleep(self, seconds: float, cancel_check: Callable[[], bool] | None) -> None:
        if seconds <= 0:
            return
        if self._sleep_fn is not None:
            self._sleep_fn(seconds)
            if _is_cancelled(cancel_check):
                raise _Cancelled()
            return
        deadline = time.monotonic() + seconds
        while True:
            if _is_cancelled(cancel_check):
                raise _Cancelled()
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return
            time.sleep(min(0.2, remaining))

    def _resolve_scrape_fn(self) -> Callable[..., Any]:
        if self._scrape_fn is not None:
            return self._scrape_fn
        try:
            from jobspy import scrape_jobs
        except Exception as exc:
            raise ProviderUnavailable(f"python-jobspy unavailable: {exc}") from exc
        return scrape_jobs

    def _robots_allowed_for(self, site: str) -> bool:
        if not self.settings.respect_robots_txt:
            return True
        probe = ROBOTS_PROBES.get(site)
        if not probe:
            return False
        try:
            return bool(self._robots_check(probe))
        except Exception:
            return False

    def _scrape_kwargs(self, site: str, query: JobSearchQuery) -> dict[str, Any]:
        kwargs: dict[str, Any] = {
            "site_name": site,
            "search_term": query.search_term,
            "location": query.location,
            "results_wanted": max(0, int(query.results_wanted)),
            "offset": max(0, int(query.offset)),
            "fetch_description": bool(query.fetch_description),
            "verbose": 0,
        }
        if site == "bayt":
            # Bayt's robots.txt disallows the filter/sort query parameters that
            # JobSpy would add for hours_old, job_type, is_remote or easy_apply.
            # Omit them all and filter by age locally after mapping.
            kwargs.update(
                {
                    "is_remote": None,
                    "hours_old": None,
                    "job_type": None,
                    "easy_apply": None,
                }
            )
        else:
            kwargs["is_remote"] = bool(query.is_remote)
            kwargs["hours_old"] = query.hours_old
            if site == "indeed":
                kwargs["country_indeed"] = query.country_indeed
        return kwargs

    def _call_with_timeout(
        self,
        fn: Callable[..., Any],
        kwargs: dict[str, Any],
        *,
        site: str,
        cancel_check: Callable[[], bool] | None,
    ) -> Any:
        """Run one JobSpy call with a hard wall-clock timeout and cancellation."""
        executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix=f"jobspy-{site}")
        future = executor.submit(fn, **kwargs)
        deadline = time.monotonic() + max(0.01, self.timeout)
        try:
            while True:
                if _is_cancelled(cancel_check):
                    future.cancel()
                    raise _Cancelled()
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    future.cancel()
                    raise ProviderError(f"jobspy {site} timed out after {self.timeout:g}s")
                try:
                    return future.result(timeout=min(0.2, remaining))
                except TimeoutError:
                    continue
        finally:
            executor.shutdown(wait=False, cancel_futures=True)

    # -- per-site search ---------------------------------------------------
    def _search_site(
        self,
        site: str,
        query: JobSearchQuery,
        scrape_fn: Callable[..., Any],
        *,
        now: datetime,
    ) -> dict[str, Any]:
        started = time.monotonic()
        attempts = 0
        max_retries = max(0, int(self.settings.jobspy_max_retries))
        last_error: str | None = None
        warnings: list[str] = []
        raw_rows = 0
        stopped_cancelled = False
        jobs: list[JobRecord] = []

        while attempts <= max_retries:
            if _is_cancelled(query.cancel_check):
                stopped_cancelled = True
                break
            attempts += 1
            try:
                self._limiter(site).acquire()
                if _is_cancelled(query.cancel_check):
                    raise _Cancelled()
                kwargs = self._scrape_kwargs(site, query)
                frame = self._call_with_timeout(
                    scrape_fn, kwargs, site=site, cancel_check=query.cancel_check
                )
                rows, attrs_errors, attrs_warnings = _frame_records(frame)
                raw_rows = len(rows)
                mapped: list[JobRecord] = []
                for row in rows:
                    record = map_jobspy_row(row, site)
                    if record is not None:
                        mapped.append(record)
                site_warning = attrs_warnings.get(site)
                if site_warning:
                    if isinstance(site_warning, (list, tuple)):
                        warnings.extend(str(item) for item in site_warning)
                    else:
                        warnings.append(str(site_warning))
                site_error = attrs_errors.get(site)
                if site_error:
                    # JobSpy can return partial rows together with an error.
                    last_error = str(site_error)[:500]
                    if mapped:
                        jobs = self._filter_location(
                            self._filter_old(mapped, query.hours_old, now), query.location
                        )
                        self._record_site_usage(
                            site,
                            attempts=attempts,
                            started=started,
                            success=False,
                            error=last_error,
                        )
                        return self._site_outcome(
                            site,
                            jobs=jobs,
                            attempts=attempts,
                            raw_rows=raw_rows,
                            started=started,
                            error=last_error,
                            warnings=warnings,
                        )
                    if attempts <= max_retries:
                        self._sleep(
                            self._backoff_seconds(attempts - 1), query.cancel_check
                        )
                        continue
                    break
                jobs = self._filter_location(
                    self._filter_old(mapped, query.hours_old, now), query.location
                )
                self._record_site_usage(
                    site, attempts=attempts, started=started, success=True, error=None
                )
                return self._site_outcome(
                    site,
                    jobs=jobs,
                    attempts=attempts,
                    raw_rows=raw_rows,
                    started=started,
                    error=None,
                    warnings=warnings,
                )
            except _Cancelled:
                stopped_cancelled = True
                break
            except ProviderUnavailable as exc:
                last_error = str(exc)[:500]
                break
            except Exception as exc:
                last_error = f"{type(exc).__name__}: {exc}"[:500]
                if attempts > max_retries:
                    break
                try:
                    self._sleep(self._backoff_seconds(attempts - 1), query.cancel_check)
                except _Cancelled:
                    stopped_cancelled = True
                    break

        error = "cancelled" if stopped_cancelled and not last_error else last_error
        if stopped_cancelled and not last_error:
            error = "cancelled"
        self._record_site_usage(
            site,
            attempts=attempts,
            started=started,
            success=False,
            error=error or "no results",
        )
        outcome = self._site_outcome(
            site,
            jobs=jobs,
            attempts=attempts,
            raw_rows=raw_rows,
            started=started,
            error=error,
            warnings=warnings,
        )
        outcome["cancelled"] = stopped_cancelled
        return outcome

    def _backoff_seconds(self, retry_index: int) -> float:
        return max(0.0, float(self.settings.jobspy_backoff_seconds)) * (2**retry_index)

    def _filter_old(
        self, jobs: list[JobRecord], hours_old: int | None, now: datetime
    ) -> list[JobRecord]:
        if not hours_old:
            return jobs
        cutoff = now - timedelta(hours=hours_old)
        kept: list[JobRecord] = []
        for job in jobs:
            posted = job.posted_at
            if posted is not None:
                if posted.tzinfo is None:
                    posted = posted.replace(tzinfo=UTC)
                if posted < cutoff:
                    continue
            kept.append(job)
        return kept

    def _filter_location(
        self, jobs: list[JobRecord], query_location: str | None
    ) -> list[JobRecord]:
        if not query_location:
            return jobs
        return [job for job in jobs if job_matches_location(job.location, query_location)]

    def _record_site_usage(
        self,
        site: str,
        *,
        attempts: int,
        started: float,
        success: bool,
        error: str | None,
    ) -> None:
        latency = int((time.monotonic() - started) * 1000)
        self.record_usage(
            f"search_{site}",
            latency_ms=latency,
            success=success,
            cost=0.0,
            error=error,
            requests=max(1, attempts),
        )

    def _site_outcome(
        self,
        site: str,
        *,
        jobs: list[JobRecord],
        attempts: int,
        raw_rows: int,
        started: float,
        error: str | None,
        warnings: list[str],
    ) -> dict[str, Any]:
        return {
            "site": site,
            "jobs": jobs,
            "attempts": attempts,
            "requests": attempts,
            "raw_rows": raw_rows,
            "latency_ms": int((time.monotonic() - started) * 1000),
            "success": error is None,
            "error": error,
            "warnings": warnings,
            "cancelled": False,
        }

    # -- public API --------------------------------------------------------
    def search(self, query: JobSearchQuery) -> JobSearchResult:
        if not self.enabled():
            raise ProviderUnavailable(
                "JobSpy provider disabled (set JOBSPY_ENABLED=true to enable job boards)"
            )
        result = JobSearchResult()
        if not query.search_term or not query.search_term.strip():
            result.errors["query"] = "search_term is required"
            return result
        requested = query.sites or self.configured_sites()
        sites: list[str] = []
        for raw in requested:
            site = _normalize_site(str(raw))
            if not site:
                continue
            if site not in sites:
                sites.append(site)

        if not sites:
            result.errors["sites"] = "no JobSpy sites configured"
            return result

        runnable: list[str] = []
        for site in sites:
            if site not in SUPPORTED_SITES:
                result.errors[site] = "unsupported JobSpy site"
                continue
            if not self._robots_allowed_for(site):
                result.blocked[site] = (
                    "robots.txt disallows the endpoint JobSpy uses for this board"
                )
                continue
            runnable.append(site)

        by_site: dict[str, dict[str, Any]] = {}
        total_requests = 0
        total_jobs = 0
        total_raw = 0
        cancelled_any = False

        if runnable:
            try:
                scrape_fn = self._resolve_scrape_fn()
            except ProviderUnavailable as exc:
                result.errors["jobspy"] = str(exc)
                return result

            now = datetime.now(UTC)
            max_workers = max(1, int(self.settings.jobspy_max_concurrency))
            workers = min(max_workers, len(runnable))
            with ThreadPoolExecutor(
                max_workers=workers, thread_name_prefix="jobspy-site"
            ) as pool:
                future_map = {
                    pool.submit(self._search_site, site, query, scrape_fn, now=now): site
                    for site in runnable
                }
                for future in as_completed(future_map):
                    site = future_map[future]
                    try:
                        outcome = future.result()
                    except Exception as exc:  # defensive: workers should isolate
                        outcome = {
                            "site": site,
                            "jobs": [],
                            "attempts": 0,
                            "requests": 0,
                            "raw_rows": 0,
                            "latency_ms": 0,
                            "success": False,
                            "error": f"{type(exc).__name__}: {exc}"[:500],
                            "warnings": [],
                            "cancelled": False,
                        }
                        if outcome["latency_ms"] == 0:
                            self._record_site_usage(
                                site,
                                attempts=1,
                                started=time.monotonic(),
                                success=False,
                                error=outcome["error"],
                            )
                    jobs = outcome.pop("jobs")
                    cancelled = outcome.pop("cancelled", False)
                    if cancelled:
                        cancelled_any = True
                    outcome["returned"] = len(jobs)
                    by_site[site] = {
                        k: v for k, v in outcome.items() if k not in {"jobs", "returned"}
                    }
                    by_site[site]["jobs"] = len(jobs)
                    if outcome.get("error"):
                        result.errors[site] = str(outcome["error"])
                    if outcome.get("warnings"):
                        result.stats.setdefault("warnings", {})[site] = outcome["warnings"]
                    result.jobs.extend(jobs)
                    total_requests += int(outcome.get("attempts") or 0)
                    total_jobs += len(jobs)
                    total_raw += int(outcome.get("raw_rows") or 0)

        result.stats.update(
            {
                "sites_requested": sites,
                "sites_run": runnable,
                "sites_blocked": sorted(result.blocked),
                "sites_failed": sorted(result.errors),
                "requests": total_requests,
                "jobs": total_jobs,
                "raw_rows": total_raw,
                "by_site": by_site,
                "cancelled": cancelled_any,
            }
        )
        return result
