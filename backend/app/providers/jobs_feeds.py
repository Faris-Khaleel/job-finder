"""JSON-LD ``JobPosting`` parser and RSS/Atom/JSON feed adapter.

Job pages increasingly embed schema.org ``JobPosting`` JSON-LD. Parsing it
gives structured, attributable fields (title, employer, location, salary,
dates) without scraping prose. Feeds (RSS/Atom/JSON Feed) give a cheap,
keyless way to poll a company's own careers site.

Everything here is extraction only: missing fields stay ``None`` and every
record keeps the source URL and raw evidence for provenance.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from typing import Any
from urllib.parse import urljoin, urlparse

import httpx

from app.providers.base import JobRecord
from app.services.safety import UnsafeUrl, ensure_public_url

_SALARY_UNIT_MAP = {
    "year": "yearly",
    "yearly": "yearly",
    "annual": "yearly",
    "month": "monthly",
    "monthly": "monthly",
    "week": "weekly",
    "weekly": "weekly",
    "day": "daily",
    "daily": "daily",
    "hour": "hourly",
    "hourly": "hourly",
}
_LOCATION_TYPE_REMOTE = {"telecommute", "telecommuting", "remote"}


def strip_html(value: Any) -> str:
    if not value:
        return ""
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(str(value), "lxml")
    for tag in soup(["script", "style"]):
        tag.decompose()
    text = soup.get_text("\n")
    lines = [re.sub(r"[ \t]+", " ", line).strip() for line in text.splitlines()]
    return "\n".join(line for line in lines if line).strip()


def _parse_date(value: Any) -> datetime | None:
    if not value:
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=UTC)
    text = str(value).strip()
    if not text:
        return None
    iso = text.replace("Z", "+00:00")
    try:
        parsed = datetime.fromisoformat(iso)
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)
    except ValueError:
        pass
    try:
        parsed = parsedate_to_datetime(text)
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)
    except (TypeError, ValueError, IndexError):
        pass
    for fmt in ("%Y-%m-%d", "%d %b %Y", "%d %B %Y", "%B %d, %Y", "%b %d, %Y"):
        try:
            return datetime.strptime(text[:32], fmt).replace(tzinfo=UTC)
        except ValueError:
            continue
    return None


def _to_float(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return float(str(value).replace(",", "").strip())
    except (TypeError, ValueError):
        return None


def _text_or_dict_name(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, str):
        text = value.strip()
        return text or None
    if isinstance(value, dict):
        for key in ("name", "@value", "value"):
            if value.get(key):
                return str(value[key]).strip()
        return None
    if isinstance(value, list) and value:
        return _text_or_dict_name(value[0])
    return str(value).strip() or None


def _iter_jsonld_objects(payload: Any) -> list[dict[str, Any]]:
    objects: list[dict[str, Any]] = []
    if isinstance(payload, list):
        for item in payload:
            objects.extend(_iter_jsonld_objects(item))
    elif isinstance(payload, dict):
        objects.append(payload)
        graph = payload.get("@graph")
        if graph is not None:
            objects.extend(_iter_jsonld_objects(graph))
    return objects


def is_job_posting(obj: dict[str, Any]) -> bool:
    kind = obj.get("@type")
    if isinstance(kind, list):
        return any(str(k).lower() == "jobposting" for k in kind)
    return str(kind or "").lower() == "jobposting"


def extract_jsonld_job_postings(html: str) -> list[dict[str, Any]]:
    """Return all schema.org JobPosting objects embedded in ``html``."""
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(html or "", "lxml")
    postings: list[dict[str, Any]] = []
    for script in soup.find_all("script"):
        script_type = str(script.get("type") or "").lower()
        if "ld+json" not in script_type:
            continue
        raw = script.string or script.get_text() or ""
        raw = raw.strip()
        if not raw:
            continue
        try:
            payload = json.loads(raw)
        except (ValueError, TypeError):
            continue
        for obj in _iter_jsonld_objects(payload):
            if is_job_posting(obj):
                postings.append(obj)
    return postings


def _location_fields(obj: dict[str, Any]) -> dict[str, Any]:
    locations = obj.get("jobLocation")
    if isinstance(locations, list):
        locations = locations[0] if locations else None
    location_text: str | None = None
    city: str | None = None
    country: str | None = None
    if isinstance(locations, dict):
        address = locations.get("address")
        if isinstance(address, dict):
            city = _text_or_dict_name(address.get("addressLocality"))
            region = _text_or_dict_name(address.get("addressRegion"))
            country = _text_or_dict_name(address.get("addressCountry"))
            parts = [part for part in (city, region, country) if part]
            location_text = ", ".join(parts) or _text_or_dict_name(locations)
        else:
            location_text = _text_or_dict_name(locations) or _text_or_dict_name(address)
    elif isinstance(locations, str):
        location_text = locations.strip() or None

    workplace_type: str | None = None
    location_type = str(obj.get("jobLocationType") or "").strip().lower()
    if location_type in _LOCATION_TYPE_REMOTE:
        workplace_type = "remote"
    requirements = obj.get("applicantLocationRequirements")
    if workplace_type is None and requirements:
        req_names = []
        req_items = requirements if isinstance(requirements, list) else [requirements]
        for item in req_items:
            name = _text_or_dict_name(item)
            if name:
                req_names.append(name)
        if req_names:
            workplace_type = "remote"
            if not location_text:
                location_text = f"Remote ({', '.join(req_names)})"
    if workplace_type is None:
        desc = strip_html(obj.get("description") or "").lower()
        if re.search(r"\bfully\s+remote\b|\bremote\s+position\b|\bwork\s+from\s+home\b", desc):
            # Explicit remote wording in the posting description is evidence.
            workplace_type = "remote"
    return {
        "location": location_text,
        "location_city": city,
        "location_country": country,
        "workplace_type": workplace_type,
    }


def _salary_fields(obj: dict[str, Any]) -> dict[str, Any]:
    base = obj.get("baseSalary")
    if not isinstance(base, dict):
        return {}
    currency = base.get("currency")
    value = base.get("value")
    minimum = maximum = None
    unit = None
    if isinstance(value, dict):
        minimum = _to_float(value.get("minValue"))
        maximum = _to_float(value.get("maxValue"))
        scalar = _to_float(value.get("value"))
        if minimum is None:
            minimum = scalar
        if maximum is None:
            maximum = scalar
        unit = value.get("unitText")
    else:
        scalar = _to_float(value)
        minimum = maximum = scalar
    if minimum is None and maximum is None:
        return {}
    interval = _SALARY_UNIT_MAP.get(str(unit or "").strip().lower())
    return {
        "salary_min": minimum,
        "salary_max": maximum,
        "salary_currency": str(currency).strip().upper() if currency else None,
        "salary_interval": interval,
    }


def _employment_type(value: Any) -> str | None:
    if isinstance(value, list):
        value = value[0] if value else None
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _parse_experience(obj: dict[str, Any]) -> str | None:
    required = obj.get("experienceRequirements")
    if isinstance(required, str) and required.strip():
        return required.strip()[:80]
    if isinstance(required, dict):
        months = required.get("monthsOfExperience")
        if months is not None:
            try:
                years = float(months) / 12.0
                if years >= 1:
                    return f"{years:.1f}+ years"
            except (TypeError, ValueError):
                return None
    return None


def _record_from_jobposting(
    obj: dict[str, Any],
    *,
    base_url: str,
    company_name: str | None = None,
) -> JobRecord | None:
    title = _text_or_dict_name(obj.get("title"))
    if not title:
        return None
    organization = obj.get("hiringOrganization")
    org_name = _text_or_dict_name(organization) or company_name
    org_url = None
    if isinstance(organization, dict):
        org_url = organization.get("sameAs") or organization.get("url")
        if isinstance(org_url, list):
            org_url = org_url[0] if org_url else None
    posting_url = obj.get("url") or base_url
    if isinstance(posting_url, list):
        posting_url = posting_url[0] if posting_url else base_url
    absolute_url = urljoin(base_url, str(posting_url))
    identifier = obj.get("identifier")
    external_id = None
    if isinstance(identifier, dict):
        external_id = identifier.get("value")
    elif identifier is not None:
        external_id = identifier
    description = strip_html(obj.get("description"))
    location = _location_fields(obj)
    salary = _salary_fields(obj)
    raw = {
        "jsonld": {
            "title": title,
            "datePosted": obj.get("datePosted"),
            "validThrough": obj.get("validThrough"),
            "employmentType": obj.get("employmentType"),
            "hiringOrganization": organization,
            "identifier": identifier,
            "directApply": obj.get("directApply"),
        },
        "extractor": "jsonld:JobPosting",
    }
    return JobRecord(
        title=title[:255],
        url=absolute_url,
        location=location["location"],
        location_city=location["location_city"],
        location_country=location["location_country"],
        source=None,
        posted_at=_parse_date(obj.get("datePosted")),
        expires_at=_parse_date(obj.get("validThrough")),
        provider=None,
        board=None,
        external_id=str(external_id) if external_id is not None else None,
        company_name=org_name,
        company_url=str(org_url) if org_url else None,
        apply_url=absolute_url,
        description=description or None,
        workplace_type=location["workplace_type"],
        employment_type=_employment_type(obj.get("employmentType")),
        experience_range=_parse_experience(obj),
        skills=None,
        raw=raw,
        **salary,
    )


def parse_jsonld_job_postings(
    html: str, *, base_url: str, company_name: str | None = None
) -> list[JobRecord]:
    records: list[JobRecord] = []
    for obj in extract_jsonld_job_postings(html):
        record = _record_from_jobposting(obj, base_url=base_url, company_name=company_name)
        if record is not None:
            records.append(record)
    return records


def _feed_item_record(
    item: dict[str, Any],
    *,
    feed_url: str,
    company_name: str | None,
    provider: str,
    board: str,
) -> JobRecord | None:
    title = item.get("title") or item.get("name") or item.get("position")
    link = (
        item.get("url")
        or item.get("external_url")
        or item.get("link")
        or item.get("hostedUrl")
        or item.get("apply_url")
    )
    if isinstance(link, dict):
        link = link.get("href") or link.get("url")
    if not title or not link:
        return None
    absolute = urljoin(feed_url, str(link))
    description = (
        item.get("content_text")
        or item.get("content_html")
        or item.get("content")
        or item.get("summary")
        or item.get("description")
    )
    if isinstance(description, dict):
        description = description.get("value") or description.get("html")
    posted = (
        item.get("date_published")
        or item.get("date_modified")
        or item.get("published")
        or item.get("published_at")
        or item.get("created_at")
        or item.get("posted_at")
    )
    location = item.get("location")
    if isinstance(location, dict):
        location = location.get("name") or ", ".join(
            str(location[k]) for k in ("city", "country") if location.get(k)
        )
    item_company = item.get("company_name") or item.get("company")
    if isinstance(item_company, dict):
        item_company = item_company.get("name")
    identifier = item.get("id") or item.get("guid") or absolute
    raw: dict[str, Any] = {"feed_url": feed_url, "extractor": "feed:json"}
    if item.get("remote") is True:
        raw["remote"] = True
    return JobRecord(
        title=str(title).strip()[:255],
        url=absolute,
        location=str(location).strip() if location else None,
        source=f"{provider}:{board}",
        posted_at=_parse_date(posted),
        provider=provider,
        board=board,
        external_id=str(identifier) if identifier is not None else None,
        company_name=str(item_company).strip() if item_company else company_name,
        apply_url=absolute,
        description=strip_html(description) or None,
        workplace_type="remote" if item.get("remote") is True else None,
        raw=raw,
    )


def parse_feed(
    content: str,
    *,
    feed_url: str,
    company_name: str | None = None,
    provider: str = "feed",
    board: str | None = None,
) -> list[JobRecord]:
    """Parse a JSON Feed, JSON jobs payload, RSS 2.0 or Atom feed."""
    text = (content or "").lstrip("\ufeff \t\r\n")
    if not text:
        return []
    host = (urlparse(feed_url).hostname or "feed").lower()
    board_key = board or host
    try:
        payload = json.loads(text)
    except ValueError:
        payload = None
    if payload is not None:
        items: list[Any] = []
        if isinstance(payload, list):
            items = payload
        elif isinstance(payload, dict):
            items = payload.get("items") or payload.get("jobs") or []
            if not isinstance(items, list):
                items = []
        out: list[JobRecord] = []
        for item in items:
            if not isinstance(item, dict):
                continue
            record = _feed_item_record(
                item,
                feed_url=feed_url,
                company_name=company_name,
                provider=provider,
                board=board_key,
            )
            if record is not None:
                out.append(record)
        return out

    from bs4 import BeautifulSoup

    try:
        soup = BeautifulSoup(text, "xml")
    except Exception:
        soup = BeautifulSoup(text, "html.parser")
    if soup.find(["rss", "feed"]) is None and not soup.find_all(["item", "entry"]):
        return []
    records: list[JobRecord] = []
    for node in soup.find_all(["item", "entry"]):
        title_tag = node.find("title")
        title = title_tag.get_text(" ", strip=True) if title_tag else ""
        link = ""
        for link_tag in node.find_all("link"):
            href = link_tag.get("href")
            rel = link_tag.get("rel")
            if href:
                rel_text = " ".join(rel) if isinstance(rel, list) else str(rel or "")
                if not link or "alternate" in rel_text or rel_text in {"", "alternate"}:
                    link = href
            elif link_tag.get_text(strip=True):
                link = link_tag.get_text(strip=True)
            if link:
                break
        if not link:
            guid_tag = node.find("guid")
            if guid_tag and guid_tag.get_text(strip=True).startswith("http"):
                link = guid_tag.get_text(strip=True)
        if not title or not link:
            continue
        absolute = urljoin(feed_url, link)
        description_tag = (
            node.find("content:encoded")
            or node.find("description")
            or node.find("summary")
            or node.find("content")
        )
        description = (
            strip_html(description_tag.get_text())
            if description_tag is not None
            else ""
        )
        date_tag = (
            node.find("pubDate")
            or node.find("published")
            or node.find("updated")
            or node.find("date")
        )
        posted_at = _parse_date(date_tag.get_text(strip=True)) if date_tag else None
        guid_tag = node.find("guid") or node.find("id")
        identifier = (
            guid_tag.get_text(strip=True)
            if guid_tag is not None and guid_tag.get_text(strip=True)
            else absolute
        )
        item_company = company_name
        for tag_name in ("company", "employer", "job:company"):
            tag = node.find(tag_name)
            if tag and tag.get_text(strip=True):
                item_company = tag.get_text(strip=True)
                break
        location = None
        for tag_name in ("location", "job:location"):
            tag = node.find(tag_name)
            if tag and tag.get_text(strip=True):
                location = tag.get_text(strip=True)
                break
        raw = {
            "feed_url": feed_url,
            "extractor": "feed:rss" if node.name == "item" else "feed:atom",
        }
        records.append(
            JobRecord(
                title=title[:255],
                url=absolute,
                location=location,
                source=f"{provider}:{board_key}",
                posted_at=posted_at,
                provider=provider,
                board=board_key,
                external_id=str(identifier)[:255],
                company_name=item_company,
                apply_url=absolute,
                description=description or None,
                raw=raw,
            )
        )
    return records


@dataclass
class FeedFetchResult:
    feed_url: str
    records: list[JobRecord] = field(default_factory=list)
    complete: bool = False
    status_code: int | None = None
    error: str | None = None


def _default_fetch(
    url: str, timeout: float
) -> tuple[int | None, str, str, str]:
    """GET a feed safely, validating each redirect hop. Returns status/text/type/final."""
    current = url
    headers = {
        "User-Agent": "LeadForge/0.1 (self-hosted job discovery; public feeds)",
        "Accept": (
            "application/rss+xml, application/atom+xml, application/json, "
            "application/xml, text/xml, */*;q=0.5"
        ),
    }
    try:
        with httpx.Client(timeout=timeout, headers=headers, follow_redirects=False) as client:
            for _ in range(6):
                ensure_public_url(current)
                resp = client.get(current)
                if resp.status_code in (301, 302, 303, 307, 308) and resp.headers.get(
                    "location"
                ):
                    current = urljoin(current, resp.headers["location"])
                    continue
                content_type = resp.headers.get("content-type", "")
                return resp.status_code, resp.text, content_type, str(resp.url)
    except UnsafeUrl as exc:
        return None, "", "", str(exc)
    except httpx.HTTPError as exc:
        return None, "", "", str(exc)
    return None, "", "", f"too many redirects for {url}"


def fetch_feed(
    feed_url: str,
    *,
    company_name: str | None = None,
    provider: str = "feed",
    board: str | None = None,
    timeout: float = 20.0,
    fetcher: Callable[[str], tuple[int | None, str, str, str]] | None = None,
    respect_robots: bool = True,
) -> FeedFetchResult:
    result = FeedFetchResult(feed_url=feed_url)
    try:
        ensure_public_url(feed_url)
    except UnsafeUrl as exc:
        result.error = f"unsafe feed url: {exc}"
        return result
    if respect_robots:
        from app.providers.scraping import robots_allowed

        try:
            if not robots_allowed(feed_url):
                result.error = "robots.txt disallows feed fetch"
                return result
        except Exception:
            # A robots check failure must not be treated as permission.
            result.error = "robots.txt check failed"
            return result
    status, text, _content_type, final = (fetcher or (lambda u: _default_fetch(u, timeout)))(
        feed_url
    )
    result.status_code = status
    if status is None:
        result.error = final or "feed fetch failed"
        return result
    if status != 200:
        result.error = f"HTTP {status}"
        return result
    try:
        records = parse_feed(
            text,
            feed_url=final or feed_url,
            company_name=company_name,
            provider=provider,
            board=board,
        )
    except Exception as exc:
        result.error = f"feed parse failed: {type(exc).__name__}: {exc}"
        return result
    # A JSON payload without items/jobs or malformed XML is not a successful
    # empty feed; only structurally valid feeds count as complete.
    stripped = (text or "").lstrip("\ufeff \t\r\n")
    if not records:
        if stripped.startswith(("{", "[")):
            try:
                payload = json.loads(stripped)
            except ValueError:
                result.error = "invalid JSON feed"
                return result
            has_items = isinstance(payload, list) or (
                isinstance(payload, dict)
                and ("items" in payload or "jobs" in payload)
            )
            if not has_items:
                result.error = "JSON payload has no feed items/jobs"
                return result
        elif not any(token in stripped.lower() for token in ("<rss", "<feed", "<rdf")):
            result.error = "unrecognised feed format"
            return result
    result.records = records
    result.complete = True
    return result


__all__ = [
    "FeedFetchResult",
    "extract_jsonld_job_postings",
    "fetch_feed",
    "is_job_posting",
    "parse_feed",
    "parse_jsonld_job_postings",
    "strip_html",
]
