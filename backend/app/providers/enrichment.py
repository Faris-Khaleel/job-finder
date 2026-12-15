"""Company enrichment from pages the pipeline already fetched.

Deterministic extraction only. Anything ambiguous is left empty rather than
guessed; the evidence table records where each value came from.
"""

from __future__ import annotations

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
        description = meta_content(
            home.html, ["og:description", "description", "twitter:description"]
        )
        if not description and by_type.get("about"):
            description = _first_paragraph(by_type["about"][0].text)
        description = clean_description(description)
        if description:
            add("description", description, home, 0.7)

        # --- name from og:site_name ---------------------------------------
        site_name = meta_content(home.html, ["og:site_name"])
        if site_name and 1 < len(site_name) < 80:
            add("name", site_name, home, 0.6)

        # --- industry ------------------------------------------------------
        industries = detect_industries(all_text)
        if industries:
            add("industry", industries[0], home, 0.55)

        # --- locations -----------------------------------------------------
        city = find_uae_city(all_text)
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
    for chunk in re.split(r"\n{2,}|(?<=[.!?])\s{2,}", text or ""):
        clean = " ".join(chunk.split())
        if 80 <= len(clean) <= 800:
            return clean
    return None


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
