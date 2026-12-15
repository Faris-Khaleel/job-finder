"""Company enrichment from pages the pipeline already fetched.

Deterministic extraction only. Anything ambiguous is left empty rather than
guessed; the evidence table records where each value came from.
"""

from __future__ import annotations

import json
import re
from typing import Any
from urllib.parse import urlparse

from app.providers.base import (
    CompanyEnrichmentProvider,
    ProviderHealth,
    ScrapedPage,
)
from app.services.normalize import (
    clean_description,
    extract_emails,
    find_uae_city,
    is_role_email,
    mentions_uae,
    normalize_domain,
    normalize_url,
)

INDUSTRY_KEYWORDS: list[tuple[str, list[str]]] = [
    (
        "Fintech",
        [
            "fintech",
            "payments",
            "payment",
            "lending",
            "bnpl",
            "buy now pay later",
            "banking as a service",
            "neobank",
            "wallet",
            "remittance",
        ],
    ),
    ("Insurtech", ["insurtech", "insurance technology", "insurance"]),
    ("Banking", ["bank", "banking", "digital bank"]),
    (
        "Artificial Intelligence",
        ["artificial intelligence", "machine learning", " ai ", "generative ai", "llm"],
    ),
    ("SaaS", ["saas", "software as a service", "cloud platform"]),
    (
        "E-commerce",
        ["e-commerce", "ecommerce", "marketplace", "online shopping", "retail platform"],
    ),
    ("Proptech", ["proptech", "property technology", "real estate platform", "property portal"]),
    ("Enterprise Software", ["enterprise software", "enterprise platform", "b2b software"]),
    ("Telecommunications", ["telecom", "telecommunications", "mobile network", "connectivity"]),
    (
        "Aviation Technology",
        ["aviation", "airline technology", "flight operations", "travel technology"],
    ),
    (
        "Healthtech",
        ["healthtech", "health tech", "digital health", "telemedicine", "healthcare platform"],
    ),
    (
        "Logistics",
        ["logistics", "delivery", "last mile", "supply chain", "fulfilment", "fulfillment"],
    ),
    ("Food Delivery", ["food delivery", "restaurant delivery", "online food"]),
    ("Mobility", ["mobility", "ride hailing", "ride-hailing", "transportation platform"]),
]

TECH_PATTERNS: list[tuple[str, str]] = [
    ("React", r"react(?:\.|/|\"|')"),
    ("Next.js", r"__NEXT_DATA__|_next/static"),
    ("Vue", r"vue(?:\.js)?(?:\.|\"|')"),
    ("Angular", r"ng-version|angular(?:\.min)?\.js"),
    ("HubSpot", r"hubspot"),
    ("Salesforce", r"salesforce"),
    ("Cloudflare", r"cloudflare"),
    ("AWS", r"amazonaws\.com|aws-"),
    ("Google Cloud", r"googleapis\.com|gcp"),
    ("Azure", r"azureedge\.net|azure\.com"),
    ("Shopify", r"shopify"),
    ("WordPress", r"wp-content|wordpress"),
    ("Webflow", r"webflow"),
    ("Segment", r"segment\.(?:io|com)"),
    ("Stripe", r"stripe\.(?:com|js)"),
    ("Intercom", r"intercom"),
    ("Sentry", r"sentry\.io"),
    ("Datadog", r"datadoghq"),
]

_EMPLOYEE_RE = re.compile(
    r"(\d{2,6})\s*(?:\+|\s)?\s*(?:employees|people|team members|staff|professionals)", re.I
)
_EMPLOYEE_RANGE_RE = re.compile(r"(\d{2,5})\s*[-–]\s*(\d{2,5})\s*employees", re.I)
_FUNDING_RE = re.compile(r"(seed|pre-seed|series\s+[a-e]|pre-series\s+[a-e]|debt|growth|ipo)", re.I)


def detect_industries(text: str, limit: int = 3) -> list[str]:
    low = f" {text.lower()} "
    scores: list[tuple[int, str]] = []
    for industry, keywords in INDUSTRY_KEYWORDS:
        hits = sum(low.count(k) for k in keywords)
        if hits:
            scores.append((hits, industry))
    scores.sort(reverse=True)
    return [name for _, name in scores[:limit]]


def detect_tech_stack(html: str) -> list[str]:
    found = []
    sample = html[:400_000]
    for tech, pattern in TECH_PATTERNS:
        if re.search(pattern, sample, re.I):
            found.append(tech)
    return found


def parse_employee_count(text: str) -> tuple[int | None, str | None]:
    match = _EMPLOYEE_RANGE_RE.search(text)
    if match:
        low, high = int(match.group(1)), int(match.group(2))
        return (low + high) // 2, f"{low}-{high}"
    match = _EMPLOYEE_RE.search(text)
    if match:
        value = int(match.group(1))
        if 1 <= value <= 500_000:
            return value, f"{value}+"
    return None, None


def meta_content(html: str, names: list[str]) -> str | None:
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(html[:600_000], "lxml")
    for name in names:
        tag = soup.find("meta", attrs={"property": name}) or soup.find("meta", attrs={"name": name})
        if tag and tag.get("content"):
            return " ".join(tag["content"].split())
    return None


def meta_contents(html: str, names: list[str]) -> list[str]:
    """All values for the given meta names, in priority order (duplicates kept)."""
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(html[:600_000], "lxml")
    values: list[str] = []
    for name in names:
        tags = soup.find_all("meta", attrs={"property": name}) + soup.find_all(
            "meta", attrs={"name": name}
        )
        for tag in tags:
            content = tag.get("content")
            if content:
                cleaned = " ".join(content.split())
                if cleaned:
                    values.append(cleaned)
    return values


def _iter_jsonld_objects(data: Any):
    if isinstance(data, dict):
        yield data
        for key in ("@graph", "mainEntity", "mainEntityOfPage"):
            if key in data:
                yield from _iter_jsonld_objects(data[key])
    elif isinstance(data, list):
        for item in data:
            yield from _iter_jsonld_objects(item)


def jsonld_objects(html: str) -> list[dict[str, Any]]:
    """Parse schema.org JSON-LD blocks. Malformed blocks are ignored."""
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(html[:600_000], "lxml")
    objects: list[dict[str, Any]] = []
    for script in soup.find_all(
        "script", attrs={"type": re.compile(r"application/ld\+json", re.I)}
    ):
        raw = script.string or script.get_text() or ""
        try:
            data = json.loads(raw)
        except (ValueError, TypeError):
            continue
        objects.extend(_iter_jsonld_objects(data))
    return objects


def jsonld_descriptions(html: str) -> list[str]:
    """Organization/Website descriptions from JSON-LD, most specific first."""
    ranked: list[tuple[int, str]] = []
    for obj in jsonld_objects(html):
        description = obj.get("description")
        if not isinstance(description, str) or len(description) < 20:
            continue
        types = obj.get("@type")
        if isinstance(types, str):
            types = [types]
        types = {str(t).lower() for t in (types or [])}
        priority = 0 if types & {"organization", "corporation", "localbusiness"} else 1
        ranked.append((priority, " ".join(description.split())))
    ranked.sort(key=lambda item: item[0])
    return [text for _, text in ranked]


def jsonld_address(html: str) -> tuple[str | None, str | None]:
    """(city, country) from an organization's schema.org address, if present."""
    for obj in jsonld_objects(html):
        types = obj.get("@type")
        if isinstance(types, str):
            types = [types]
        if types and not {str(t).lower() for t in types} & {
            "organization",
            "corporation",
            "localbusiness",
        }:
            continue
        address = obj.get("address")
        if isinstance(address, dict):
            locality = address.get("addressLocality")
            country = address.get("addressCountry")
            if isinstance(country, dict):
                country = country.get("name")
            city = find_uae_city(str(locality)) if locality else None
            return city, _normalize_country(country)
    return None, None


_COUNTRY_ALIASES = {
    "ae": "United Arab Emirates",
    "are": "United Arab Emirates",
    "uae": "United Arab Emirates",
    "u.a.e.": "United Arab Emirates",
    "u.a.e": "United Arab Emirates",
    "united arab emirates": "United Arab Emirates",
}


def _normalize_country(value: Any) -> str | None:
    if not value:
        return None
    text = " ".join(str(value).split())
    return _COUNTRY_ALIASES.get(text.lower(), text)


# Phrases that introduce a headquarters, checked before falling back to the
# most frequently mentioned UAE city. Scanning the whole page for the first
# city name picks offices, footers and "also in" lists by accident.
_HQ_PATTERNS = [
    (
        r"(?:headquartered|head[- ]?quartered|head office|registered office|"
        r"main office|our headquarters|hq)\s+(?:is\s+)?(?:in|at|:)?\s*([^.;\n]{0,80})"
    ),
    r"(?:based|located)\s+(?:in|at)\s+([^.;\n]{0,80})",
]


def find_headquarters_city(text: str) -> str | None:
    """Best-effort HQ city: explicit "headquartered in X" first, then frequency.

    When an explicit headquarters phrase names a non-UAE place (e.g. "based in
    London, with offices in Dubai") the answer is None; the later Dubai office
    is not the HQ.
    """
    if not text:
        return None
    explicit_seen = False
    for pattern in _HQ_PATTERNS:
        for match in re.finditer(pattern, text, re.I):
            explicit_seen = True
            segment = re.split(r",|\s+(?:and|with|but)\s+", match.group(1), maxsplit=1)[0]
            city = find_uae_city(segment)
            if city:
                return city
    if explicit_seen:
        return None
    counts: dict[str, int] = {}
    low = text.lower()
    from app.services.normalize import UAE_CITIES

    for key, canonical in UAE_CITIES.items():
        if not key.isascii():
            continue
        count = len(re.findall(rf"\b{re.escape(key)}\b", low))
        if count:
            counts[canonical] = counts.get(canonical, 0) + count
    if counts:
        return max(counts.items(), key=lambda kv: kv[1])[0]
    return None


class WebsiteCompanyEnrichment(CompanyEnrichmentProvider):
    """Extract structured company facts from its own pages."""

    name = "website_enrichment"

    def health_check(self) -> ProviderHealth:
        return ProviderHealth(self.name, True, "deterministic")

    def enrich(self, company: Any, pages: list[ScrapedPage]) -> dict[str, Any]:
        result: dict[str, Any] = {
            "fields": {},
            "evidence": [],
            "public_emails": [],
            "confidence": 0.0,
        }
        if not pages:
            return result

        by_type: dict[str, list[ScrapedPage]] = {}
        for page in pages:
            if page.ok:
                by_type.setdefault(getattr(page, "page_type", "other"), []).append(page)

        all_text = " ".join(page.text for page in pages if page.ok)[:120_000]
        home = (by_type.get("home") or pages)[0]
        fields = result["fields"]
        evidence = result["evidence"]

        def add(field: str, value, page: ScrapedPage, confidence: float):
            if value in (None, "", []):
                return
            fields[field] = value
            evidence.append(
                {
                    "field": field,
                    "value": str(value)[:2000],
                    "source_url": page.url,
                    "snippet": _snippet(page.text, str(value)),
                    "confidence": confidence,
                }
            )

        # --- description ---------------------------------------------------
        # Try every source in order and keep the first that reads as prose.
        # A single junk og:description must not hide a good JSON-LD or about
        # page description.
        description = None
        description_source = home
        description_confidence = 0.7
        for candidate in meta_contents(
            home.html, ["og:description", "description", "twitter:description"]
        ):
            description = clean_description(candidate)
            if description:
                break
        if not description:
            for candidate in jsonld_descriptions(home.html):
                description = clean_description(candidate)
                if description:
                    description_confidence = 0.65
                    break
        if not description:
            for page in [*by_type.get("about", []), *by_type.get("home", [])]:
                for candidate in _prose_chunks(page.text):
                    description = clean_description(candidate)
                    if description:
                        description_source = page
                        description_confidence = 0.55 if page is not home else 0.5
                        break
                if description:
                    break
        if description:
            add("description", description, description_source, description_confidence)

        # --- name from og:site_name ---------------------------------------
        site_name = meta_content(home.html, ["og:site_name"])
        if site_name and 1 < len(site_name) < 80:
            add("name", site_name, home, 0.6)

        # --- industry ------------------------------------------------------
        industries = detect_industries(all_text)
        if industries:
            add("industry", industries[0], home, 0.55)

        # --- locations -----------------------------------------------------
        city, country = jsonld_address(home.html)
        city = city or find_headquarters_city(all_text)
        if not country:
            country = "United Arab Emirates" if city or mentions_uae(all_text) else None
        if city:
            add("hq_city", city, home, 0.5)
        if country:
            add("hq_country", country, home, 0.5)

        uae_cities = set()
        for text, _page in [(p.text, p) for p in pages if p.ok]:
            c = find_uae_city(text)
            if c:
                uae_cities.add(c)
        if uae_cities:
            result["locations"] = [
                {"city": c, "country": "United Arab Emirates", "source_url": home.url}
                for c in sorted(uae_cities)
            ]

        # --- employee count -------------------------------------------------
        for page in [home] + [p for pages_ in by_type.values() for p in pages_]:
            count, rng = parse_employee_count(page.text)
            if count:
                add("employee_count", count, page, 0.45)
                add("employee_count_range", rng, page, 0.45)
                break

        # --- links ----------------------------------------------------------
        linkedin = _find_link(home.links, r"linkedin\.com/(company|school)/[^/?#]+")
        if linkedin:
            add("linkedin_url", linkedin, home, 0.8)
        careers = _find_first_link(home.links, r"careers?|jobs|join-us|work-with-us|opportunities")
        if careers:
            add("careers_url", careers, home, 0.7)
        github = _find_link(home.links, r"github\.com/[A-Za-z0-9_.-]+/?$")
        if github:
            add("github_url", github, home, 0.7)

        # --- remote hiring ---------------------------------------------------
        low = all_text.lower()
        if re.search(
            r"remote (first|friendly|work|roles|positions)|work from anywhere|fully remote", low
        ):
            add("remote_hiring", True, home, 0.45)
        elif re.search(r"on-?site only|no remote", low):
            add("remote_hiring", False, home, 0.35)

        # --- funding ---------------------------------------------------------
        funding = re.search(
            r"(raised|secured|closed)\s+(?:a\s+)?(?:usd|\$)\s?([\d.,]+)\s?([mb]illion|million|billion)?",
            all_text,
            re.I,
        )
        if funding:
            add("funding_note", funding.group(0)[:200], home, 0.4)
        stage_match = _FUNDING_RE.search(all_text)
        if stage_match:
            add("funding_stage", stage_match.group(1).title(), home, 0.3)

        # --- tech stack -------------------------------------------------------
        stack = detect_tech_stack(home.html)
        if stack:
            add("tech_stack", stack, home, 0.5)

        # --- public emails ----------------------------------------------------
        emails: dict[str, str] = {}
        for page in pages:
            if not page.ok:
                continue
            for email in [*extract_emails(page.html), *extract_emails(page.text)]:
                emails.setdefault(email, page.url)
        result["public_emails"] = [
            {"email": e, "source_url": u, "is_role": is_role_email(e)} for e, u in emails.items()
        ]
        if emails:
            add("public_email_count", len(emails), home, 0.8)

        # Confidence grows with corroborated fields from the company's own site.
        field_count = len(fields)
        result["confidence"] = min(0.85, 0.35 + 0.05 * field_count)
        return result


def _snippet(text: str, needle: str, width: int = 240) -> str:
    if not text or not needle:
        return ""
    idx = text.lower().find(needle.lower()[:60])
    if idx < 0:
        return text[:width]
    return text[max(0, idx - 40) : idx + width]


def _first_paragraph(text: str) -> str | None:
    for chunk in _prose_chunks(text):
        clean = " ".join(chunk.split())
        if 80 <= len(clean) <= 800:
            return clean
    return None


def _prose_chunks(text: str) -> list[str]:
    """Split extracted page text into paragraph-sized chunks, bounded."""
    chunks: list[str] = []
    for raw in re.split(r"\n+|(?<=[.!?])\s{2,}", text or ""):
        clean = " ".join(raw.split())
        if 40 <= len(clean) <= 1200:
            chunks.append(clean)
    return chunks[:60]


def _find_link(links: list[str], pattern: str) -> str | None:
    rx = re.compile(pattern, re.I)
    for link in links:
        if rx.search(link):
            return normalize_url(link, keep_query=False)
    return None


def _find_first_link(links: list[str], pattern: str) -> str | None:
    rx = re.compile(pattern, re.I)
    for link in links:
        parsed = urlparse(link)
        if rx.search(parsed.path or ""):
            return normalize_url(link)
    return _find_link(links, pattern)


def domain_from_email(email: str) -> str:
    return normalize_domain(email.split("@", 1)[1]) or ""
