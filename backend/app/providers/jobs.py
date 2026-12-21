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
    "workable": [
        r"apply\.workable\.com/([A-Za-z0-9_-]+)",
        r"([A-Za-z0-9_-]+)\.workable\.com",
    ],
    "smartrecruiters": [
        r"careers\.smartrecruiters\.com/([A-Za-z0-9_-]+)",
        r"jobs\.smartrecruiters\.com/([A-Za-z0-9_-]+)",
        r"api\.smartrecruiters\.com/v1/companies/([A-Za-z0-9_-]+)",
    ],
    "teamtailor": [r"([A-Za-z0-9-]+)\.teamtailor\.com"],
    "recruitee": [r"([A-Za-z0-9-]+)\.recruitee\.com"],
    "bamboohr": [r"([A-Za-z0-9-]+)\.bamboohr\.com"],
    "workday": [
        r"([A-Za-z0-9_-]+)\.(?:wd\d+)\.myworkdayjobs\.com",
        r"myworkdayjobs\.com/([A-Za-z0-9_-]+)",
    ],
    "oracle": [
        r"([A-Za-z0-9_-]+)\.oraclecloud\.com/(?:hcmUI|CandidateExperience)",
        r'oraclecloud\.com/(?:hcmUI|CandidateExperience)/[^"\s]*?siteNumber=([A-Za-z0-9_-]+)',
    ],
}
DETECT_ONLY_ATS = {"workday", "oracle"}
SUPPORTED_ATS = {
    "greenhouse",
    "lever",
    "ashby",
    "pinpoint",
    "workable",
    "smartrecruiters",
    "teamtailor",
    "recruitee",
    "bamboohr",
}
ATS_LABELS = {
    "greenhouse": "Greenhouse",
    "lever": "Lever",
    "ashby": "Ashby",
    "pinpoint": "Pinpoint",
    "workable": "Workable",
    "smartrecruiters": "SmartRecruiters",
    "teamtailor": "Teamtailor",
    "recruitee": "Recruitee",
    "bamboohr": "BambooHR",
    "workday": "Workday",
    "oracle": "Oracle Recruiting",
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
                if token and token.lower() not in {
                    "embed",
                    "job_board",
                    "job_app",
                    "apply",
                    "www",
                    "jobs",
                    "careers",
                    "en-us",
                    "en-gb",
                }:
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
            if ats in DETECT_ONLY_ATS:
                # Workday and Oracle tenants need configuration-specific
                # endpoints; detection only, manual URL intake covers them.
                continue
            if ats not in SUPPORTED_ATS:
                continue
            try:
                if ats == "greenhouse":
                    jobs.extend(self._greenhouse(token))
                elif ats == "lever":
                    jobs.extend(self._lever(token))
                elif ats == "ashby":
                    jobs.extend(self._ashby(token))
                elif ats == "pinpoint":
                    jobs.extend(self._pinpoint(token))
                elif ats == "workable":
                    jobs.extend(self._workable(token))
                elif ats == "smartrecruiters":
                    jobs.extend(self._smartrecruiters(token))
                elif ats == "teamtailor":
                    jobs.extend(self._teamtailor(token))
                elif ats == "recruitee":
                    jobs.extend(self._recruitee(token))
                elif ats == "bamboohr":
                    jobs.extend(self._bamboohr(token))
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
            resp = client.get(url, params={"content": "true"})
        if resp.status_code != 200:
            return []
        payload = resp.json()
        records = []
        company_name = (payload.get("meta") or {}).get("name") or token
        for item in payload.get("jobs", []):
            departments = ", ".join(
                d.get("name", "") for d in item.get("departments", []) if d.get("name")
            )
            posted_at = _parse_dt(item.get("first_published") or item.get("updated_at"))
            records.append(
                JobRecord(
                    title=(item.get("title") or "").strip(),
                    url=item.get("absolute_url") or url,
                    location=(item.get("location") or {}).get("name"),
                    department=departments or None,
                    source=f"greenhouse:{token}",
                    posted_at=posted_at,
                    provider="greenhouse",
                    board=token,
                    external_id=str(item.get("id")) if item.get("id") is not None else None,
                    company_name=company_name,
                    apply_url=item.get("absolute_url"),
                    description=_strip_html(item.get("content")) or None,
                    raw={
                        "company": company_name,
                        "id": item.get("id"),
                        "updated_at": item.get("updated_at"),
                        "extractor": "greenhouse:boards-api",
                    },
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
            description_parts = [
                item.get("descriptionPlain") or _strip_html(item.get("description")) or "",
            ]
            for section in item.get("lists") or []:
                heading = (section.get("text") or "").strip()
                body = _strip_html(section.get("content"))
                if body:
                    description_parts.append(f"{heading}\n{body}" if heading else body)
            additional = item.get("additionalPlain") or _strip_html(item.get("additional"))
            if additional:
                description_parts.append(additional)
            description = "\n\n".join(part.strip() for part in description_parts if part.strip())
            records.append(
                JobRecord(
                    title=(item.get("text") or "").strip(),
                    url=item.get("hostedUrl") or url,
                    location=cats.get("location"),
                    department=cats.get("team") or cats.get("department"),
                    source=f"lever:{token}",
                    posted_at=_parse_epoch(item.get("createdAt")),
                    provider="lever",
                    board=token,
                    external_id=str(item.get("id")) if item.get("id") is not None else None,
                    company_name=token,
                    apply_url=item.get("applyUrl") or item.get("hostedUrl"),
                    description=description or None,
                    workplace_type=item.get("workplaceType"),
                    raw={
                        "id": item.get("id"),
                        "extractor": "lever:v0",
                        "categories": cats,
                    },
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
                    provider="pinpoint",
                    board=token,
                    external_id=str(item.get("id")) if item.get("id") is not None else None,
                    company_name=token,
                    apply_url=item.get("url"),
                    description=_strip_html(item.get("description")) or None,
                    workplace_type=item.get("workplace_type"),
                    raw={
                        "id": item.get("id"),
                        "workplace_type": item.get("workplace_type"),
                        "extractor": "pinpoint:postings.json",
                    },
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
        company_name = (payload.get("org") or {}).get("name") or token
        records = []
        for item in payload.get("jobs", []):
            description = item.get("descriptionPlain") or _strip_html(item.get("descriptionHtml"))
            salary = _ashby_salary(item.get("compensation"))
            records.append(
                JobRecord(
                    title=(item.get("title") or "").strip(),
                    url=item.get("jobUrl") or url,
                    location=item.get("location"),
                    department=item.get("department") or item.get("team"),
                    source=f"ashby:{token}",
                    posted_at=_parse_dt(item.get("publishedAt")),
                    provider="ashby",
                    board=token,
                    external_id=str(item.get("id")) if item.get("id") is not None else None,
                    company_name=company_name,
                    apply_url=item.get("applyUrl") or item.get("jobUrl"),
                    description=description or None,
                    employment_type=item.get("employmentType"),
                    workplace_type=item.get("workplaceType")
                    or ("remote" if item.get("isRemote") else None),
                    salary_min=salary.get("min"),
                    salary_max=salary.get("max"),
                    salary_currency=salary.get("currency"),
                    salary_interval=salary.get("interval"),
                    raw={
                        "id": item.get("id"),
                        "isRemote": item.get("isRemote"),
                        "extractor": "ashby:posting-api",
                    },
                )
            )
        self.record_usage("jobs_ashby", success=True)
        return records

    def _workable(self, token: str) -> list[JobRecord]:
        url = f"https://apply.workable.com/api/v1/widget/accounts/{token}"
        with httpx.Client(timeout=self.timeout) as client:
            resp = client.get(url, params={"details": "true"})
        if resp.status_code != 200:
            return []
        payload = resp.json()
        records = []
        company_name = payload.get("name") or token
        for item in payload.get("jobs", []):
            city = (item.get("city") or "").strip()
            country = (item.get("country") or "").strip()
            location = ", ".join(part for part in (city, country) if part) or None
            records.append(
                JobRecord(
                    title=(item.get("title") or "").strip(),
                    url=item.get("url") or item.get("shortlink") or url,
                    location=location,
                    department=item.get("department"),
                    source=f"workable:{token}",
                    posted_at=_parse_dt(item.get("created_at") or item.get("published_on")),
                    provider="workable",
                    board=token,
                    external_id=str(item.get("shortcode") or item.get("id"))
                    if (item.get("shortcode") or item.get("id"))
                    else None,
                    company_name=company_name,
                    apply_url=item.get("application_url")
                    or item.get("url")
                    or item.get("shortlink"),
                    description=_strip_html(item.get("description")) or None,
                    workplace_type="remote" if item.get("telecommuting") else None,
                    employment_type=item.get("employment_type"),
                    raw={
                        "id": item.get("id"),
                        "shortcode": item.get("shortcode"),
                        "extractor": "workable:widget-api",
                    },
                )
            )
        self.record_usage("jobs_workable", success=True)
        return records

    def _smartrecruiters(self, token: str) -> list[JobRecord]:
        url = f"https://api.smartrecruiters.com/v1/companies/{token}/postings"
        with httpx.Client(timeout=self.timeout) as client:
            resp = client.get(url, params={"limit": 100})
        if resp.status_code != 200:
            return []
        payload = resp.json()
        records = []
        for item in payload.get("content", []):
            location_data = item.get("location") or {}
            city = location_data.get("city")
            country = location_data.get("country")
            location = ", ".join(part for part in (city, country) if part) or None
            remote = bool(location_data.get("remote")) or bool(item.get("remote"))
            dept = item.get("department") or {}
            emp = item.get("typeOfEmployment") or {}
            identifier = item.get("id") or item.get("uuid")
            posting_url = (
                item.get("postingUrl")
                or item.get("applyUrl")
                or (
                    f"https://jobs.smartrecruiters.com/{token}/{identifier}"
                    if identifier
                    else url
                )
            )
            records.append(
                JobRecord(
                    title=(item.get("name") or "").strip(),
                    url=posting_url,
                    location=location,
                    department=dept.get("label") if isinstance(dept, dict) else None,
                    source=f"smartrecruiters:{token}",
                    posted_at=_parse_dt(item.get("releasedDate")),
                    provider="smartrecruiters",
                    board=token,
                    external_id=str(identifier) if identifier is not None else None,
                    company_name=(item.get("company") or {}).get("name") or token,
                    apply_url=posting_url,
                    workplace_type="remote" if remote else None,
                    employment_type=emp.get("label") if isinstance(emp, dict) else None,
                    raw={
                        "id": identifier,
                        "ref": item.get("ref"),
                        "extractor": "smartrecruiters:postings-api",
                    },
                )
            )
        self.record_usage("jobs_smartrecruiters", success=True)
        return records

    def _teamtailor(self, token: str) -> list[JobRecord]:
        from urllib.parse import urljoin

        from bs4 import BeautifulSoup

        url = f"https://{token}.teamtailor.com/jobs"
        with httpx.Client(timeout=self.timeout) as client:
            resp = client.get(url)
        if resp.status_code != 200:
            return []
        soup = BeautifulSoup(resp.text[:1_500_000], "lxml")
        records: list[JobRecord] = []
        seen: set[str] = set()
        for anchor in soup.find_all("a", href=True):
            href = urljoin(url, anchor["href"])
            match = re.search(r"/jobs/(\d+)(?:[-/?#]|$)", href)
            if not match:
                continue
            title = " ".join(anchor.get_text(" ").split())
            if not title or len(title) > 180:
                heading = anchor.find(["h1", "h2", "h3"])
                title = " ".join(heading.get_text(" ").split()) if heading else ""
            if not title or href in seen:
                continue
            seen.add(href)
            records.append(
                JobRecord(
                    title=title,
                    url=href,
                    source=f"teamtailor:{token}",
                    provider="teamtailor",
                    board=token,
                    external_id=match.group(1),
                    company_name=token,
                    apply_url=href,
                    raw={"extractor": "teamtailor:jobs-html"},
                )
            )
        self.record_usage("jobs_teamtailor", success=True)
        return records[:200]

    def _recruitee(self, token: str) -> list[JobRecord]:
        url = f"https://{token}.recruitee.com/api/offers/"
        with httpx.Client(timeout=self.timeout) as client:
            resp = client.get(url)
        if resp.status_code != 200:
            return []
        payload = resp.json()
        records = []
        for item in payload.get("offers", []):
            city = (item.get("city") or "").strip()
            country = (item.get("country_code") or item.get("country") or "").strip()
            location = ", ".join(part for part in (city, country) if part) or None
            workplace = None
            if item.get("remote") is True:
                workplace = "remote"
            elif item.get("hybrid") is True:
                workplace = "hybrid"
            salary = item.get("salary") if isinstance(item.get("salary"), dict) else {}
            records.append(
                JobRecord(
                    title=(item.get("title") or "").strip(),
                    url=item.get("careers_url") or item.get("url") or url,
                    location=location,
                    department=item.get("department"),
                    source=f"recruitee:{token}",
                    posted_at=_parse_dt(item.get("published_at") or item.get("created_at")),
                    provider="recruitee",
                    board=token,
                    external_id=str(item.get("id")) if item.get("id") is not None else None,
                    company_name=token,
                    apply_url=item.get("careers_url") or item.get("url"),
                    description=_strip_html(item.get("description")) or None,
                    workplace_type=workplace,
                    employment_type=item.get("employment_type"),
                    salary_min=salary.get("min"),
                    salary_max=salary.get("max"),
                    salary_currency=salary.get("currency"),
                    salary_interval=salary.get("period"),
                    raw={"id": item.get("id"), "extractor": "recruitee:offers-api"},
                )
            )
        self.record_usage("jobs_recruitee", success=True)
        return records

    def _bamboohr(self, token: str) -> list[JobRecord]:
        url = f"https://{token}.bamboohr.com/careers/list"
        with httpx.Client(timeout=self.timeout) as client:
            resp = client.get(url)
        if resp.status_code != 200:
            return []
        payload = resp.json()
        records = []
        for item in payload.get("result", []):
            location_data = item.get("location") or {}
            if isinstance(location_data, dict):
                parts = [
                    location_data.get("city"),
                    location_data.get("state"),
                    location_data.get("country"),
                ]
                location = ", ".join(str(p) for p in parts if p) or None
            else:
                location = str(location_data) if location_data else None
            identifier = item.get("id")
            posting_url = (
                f"https://{token}.bamboohr.com/careers/{identifier}"
                if identifier is not None
                else url
            )
            records.append(
                JobRecord(
                    title=(item.get("jobOpeningName") or "").strip(),
                    url=posting_url,
                    location=location,
                    department=item.get("department"),
                    source=f"bamboohr:{token}",
                    posted_at=_parse_dt(item.get("postedDate")),
                    provider="bamboohr",
                    board=token,
                    external_id=str(identifier) if identifier is not None else None,
                    company_name=token,
                    apply_url=posting_url,
                    workplace_type="remote" if item.get("isRemote") else None,
                    employment_type=item.get("employmentStatusLabel"),
                    raw={"id": identifier, "extractor": "bamboohr:careers-list"},
                )
            )
        self.record_usage("jobs_bamboohr", success=True)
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


def _strip_html(value: Any) -> str:
    if not value:
        return ""
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(str(value), "lxml")
    text = soup.get_text("\n")
    lines = [re.sub(r"[ \t]+", " ", line).strip() for line in text.splitlines()]
    return "\n".join(line for line in lines if line).strip()


def _ashby_salary(compensation: Any) -> dict[str, Any]:
    """Read Ashby's structured compensation summary without inventing values."""
    if not isinstance(compensation, dict):
        return {}
    tiers = compensation.get("compensationTiers") or []
    for tier in tiers:
        if not isinstance(tier, dict):
            continue
        for component in tier.get("components") or []:
            if not isinstance(component, dict):
                continue
            if str(component.get("compensationType", "")).lower() != "salary":
                continue
            min_value = _to_float(component.get("minValue"))
            max_value = _to_float(component.get("maxValue"))
            if min_value is None and max_value is None:
                continue
            return {
                "min": min_value,
                "max": max_value,
                "currency": component.get("currencyCode"),
                "interval": (component.get("interval") or "").lower() or None,
            }
    return {}


def _to_float(value: Any) -> float | None:
    try:
        if value is None or isinstance(value, bool):
            return None
        return float(value)
    except (TypeError, ValueError):
        return None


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
