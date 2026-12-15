"""Job discovery from public, keyless ATS APIs plus careers-page fallback.

Greenhouse, Lever and Ashby all expose public posting endpoints that any
visitor can read. These give real openings, real URLs and real locations,
which is far better evidence than scraping a careers page for prose.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime
from typing import Any

import httpx

from app.providers.base import JobDiscoveryProvider, JobRecord, ProviderHealth
from app.services.titles import classify_title

ATS_TOKEN_PATTERNS = {
    "greenhouse": [
        r"boards\.greenhouse\.io/(?:embed/job_board\?for=)?([A-Za-z0-9_-]+)",
        r"job-boards\.greenhouse\.io/([A-Za-z0-9_-]+)",
        r"boards\.greenhouse\.io/embed/job_app\?for=([A-Za-z0-9_-]+)",
    ],
    "lever": [r"jobs\.lever\.co/([A-Za-z0-9_-]+)"],
    "ashby": [r"jobs\.ashbyhq\.com/([A-Za-z0-9_-]+)"],
    "pinpoint": [r"([A-Za-z0-9-]+)\.pinpointhq\.com"],
}

JOB_PATH_RE = re.compile(r"/(jobs?|careers?|positions?|openings?|vacanc(?:y|ies))/", re.I)
JOB_TITLE_HINT = re.compile(
    r"\b(engineer|developer|manager|director|head|lead|analyst|designer|architect|"
    r"specialist|recruiter|scientist|consultant|officer|intern|associate)\b",
    re.I,
)


def detect_ats(html: str, links: list[str]) -> list[tuple[str, str]]:
    """Return [(ats, token)] discovered in careers-page HTML or links."""
    haystack = " ".join([html[:600_000], *links])
    found: list[tuple[str, str]] = []
    for ats, patterns in ATS_TOKEN_PATTERNS.items():
        for pattern in patterns:
            for match in re.finditer(pattern, haystack, re.I):
                token = match.group(1)
                if token and token.lower() not in {"embed", "job_board", "job_app"}:
                    pair = (ats, token)
                    if pair not in found:
                        found.append(pair)
    return found


class ATSJobDiscovery(JobDiscoveryProvider):
    """Discover openings through Greenhouse / Lever / Ashby public APIs."""

    name = "ats_jobs"

    def health_check(self) -> ProviderHealth:
        return ProviderHealth(self.name, True, "public ATS APIs")

    def discover(self, company: Any) -> list[JobRecord]:
        return self.discover_for_company(
            domain=getattr(company, "domain", None),
            careers_url=getattr(company, "careers_url", None),
            careers_html=getattr(company, "_careers_html", "") or "",
            careers_links=getattr(company, "_careers_links", []) or [],
        )

    def discover_for_company(
        self,
        *,
        domain: str | None,
        careers_url: str | None,
        careers_html: str = "",
        careers_links: list[str] | None = None,
    ) -> list[JobRecord]:
        tokens = detect_ats(careers_html or "", careers_links or [])
        slug = (domain or "").split(".")[0] if domain else ""
        tried: set[tuple[str, str]] = set(tokens)
        # Probe the most likely board token from the company slug as a fallback.
        if slug and not tokens:
            for ats in ("greenhouse", "lever", "ashby", "pinpoint"):
                tried.add((ats, slug))

        jobs: list[JobRecord] = []
        for ats, token in tried:
            try:
                if ats == "greenhouse":
                    jobs.extend(self._greenhouse(token))
                elif ats == "lever":
                    jobs.extend(self._lever(token))
                elif ats == "ashby":
                    jobs.extend(self._ashby(token))
                elif ats == "pinpoint":
                    jobs.extend(self._pinpoint(token))
            except Exception as exc:
                self.record_usage(f"jobs_{ats}", success=False, error=str(exc))
                continue
        # de-duplicate by URL
        seen: set[str] = set()
        unique: list[JobRecord] = []
        for job in jobs:
            if job.url in seen:
                continue
            seen.add(job.url)
            unique.append(job)
        return unique

    # -- ATS adapters -----------------------------------------------------
    def _greenhouse(self, token: str) -> list[JobRecord]:
        url = f"https://boards-api.greenhouse.io/v1/boards/{token}/jobs"
        with httpx.Client(timeout=self.timeout) as client:
            resp = client.get(url)
        if resp.status_code != 200:
            return []
        payload = resp.json()
        records = []
        for item in payload.get("jobs", []):
            departments = ", ".join(
                d.get("name", "") for d in item.get("departments", []) if d.get("name")
            )
            company_name = (payload.get("meta") or {}).get("name") or token
            records.append(
                JobRecord(
                    title=(item.get("title") or "").strip(),
                    url=item.get("absolute_url") or url,
                    location=(item.get("location") or {}).get("name"),
                    department=departments or None,
                    source=f"greenhouse:{token}",
                    posted_at=_parse_dt(item.get("first_published") or item.get("updated_at")),
                    raw={"company": company_name, "id": item.get("id")},
                )
            )
        self.record_usage("jobs_greenhouse", success=True)
        return records

    def _lever(self, token: str) -> list[JobRecord]:
        url = f"https://api.lever.co/v0/postings/{token}"
        with httpx.Client(timeout=self.timeout) as client:
            resp = client.get(url, params={"mode": "json"})
        if resp.status_code != 200:
            return []
        payload = resp.json()
        if not isinstance(payload, list):
            return []
        records = []
        for item in payload:
            cats = item.get("categories") or {}
            records.append(
                JobRecord(
                    title=(item.get("text") or "").strip(),
                    url=item.get("hostedUrl") or url,
                    location=cats.get("location"),
                    department=cats.get("team") or cats.get("department"),
                    source=f"lever:{token}",
                    posted_at=_parse_epoch(item.get("createdAt")),
                    raw={"id": item.get("id")},
                )
            )
        self.record_usage("jobs_lever", success=True)
        return records

    def _pinpoint(self, token: str) -> list[JobRecord]:
        url = f"https://{token}.pinpointhq.com/postings.json"
        with httpx.Client(timeout=self.timeout) as client:
            resp = client.get(url)
        if resp.status_code != 200:
            return []
        payload = resp.json()
        records = []
        for item in payload.get("data", []):
            location = item.get("location") or {}
            if isinstance(location, dict):
                location_text = location.get("name") or location.get("city")
                city = location.get("city")
                if city and location_text and city.lower() not in str(location_text).lower():
                    location_text = f"{city}, {location_text}"
            else:
                location_text = str(location)
            if item.get("workplace_type") == "remote" and location_text:
                location_text = f"Remote ({location_text})"
            records.append(
                JobRecord(
                    title=(item.get("title") or "").strip(),
                    url=item.get("url") or url,
                    location=location_text,
                    department=item.get("department"),
                    source=f"pinpoint:{token}",
                    posted_at=_parse_dt(item.get("published_at") or item.get("created_at")),
                    raw={"id": item.get("id"), "workplace_type": item.get("workplace_type")},
                )
            )
        self.record_usage("jobs_pinpoint", success=True)
        return records

    def _ashby(self, token: str) -> list[JobRecord]:
        url = f"https://api.ashbyhq.com/posting-api/job-board/{token}"
        with httpx.Client(timeout=self.timeout) as client:
            resp = client.get(url, params={"includeCompensation": "true"})
        if resp.status_code != 200:
            return []
        payload = resp.json()
        records = []
        for item in payload.get("jobs", []):
            records.append(
                JobRecord(
                    title=(item.get("title") or "").strip(),
                    url=item.get("jobUrl") or url,
                    location=item.get("location"),
                    department=item.get("department") or item.get("team"),
                    source=f"ashby:{token}",
                    posted_at=_parse_dt(item.get("publishedAt")),
                    raw={"isRemote": item.get("isRemote")},
                )
            )
        self.record_usage("jobs_ashby", success=True)
        return records


def parse_jobs_from_careers_page(html: str, base_url: str) -> list[JobRecord]:
    """Fallback: detect job links on a careers page when no ATS is exposed."""
    from urllib.parse import urljoin

    from bs4 import BeautifulSoup

    soup = BeautifulSoup(html[:1_500_000], "lxml")
    jobs: dict[str, JobRecord] = {}
    for anchor in soup.find_all("a", href=True):
        text = " ".join(anchor.get_text(" ").split())
        href = urljoin(base_url, anchor["href"])
        if not text or len(text) < 4 or len(text) > 140:
            continue
        if not (JOB_PATH_RE.search(href) or JOB_PATH_RE.search(text)):
            continue
        if not JOB_TITLE_HINT.search(text) and not JOB_TITLE_HINT.search(href):
            continue
        title = text
        if len(title.split()) < 2:
            continue
        jobs.setdefault(
            href,
            JobRecord(
                title=title,
                url=href,
                source="careers_page",
            ),
        )
    return list(jobs.values())[:200]


def department_for_job(title: str) -> str | None:
    match = classify_title(title)
    if match.department.value == "other":
        return None
    return match.department.value


def _parse_dt(value: Any) -> datetime | None:
    if not value:
        return None
    from dateutil import parser as date_parser

    try:
        dt = date_parser.parse(str(value))
        return dt if dt.tzinfo else dt.replace(tzinfo=UTC)
    except Exception:
        return None


def _parse_epoch(value: Any) -> datetime | None:
    if not value:
        return None
    try:
        ms = int(value)
        return datetime.fromtimestamp(ms / 1000, tz=UTC)
    except Exception:
        return _parse_dt(value)
