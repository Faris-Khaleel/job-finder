from __future__ import annotations

import re
from urllib.parse import urlparse

from app.services.normalize import normalize_domain

PAGE_PATTERNS: dict[str, re.Pattern[str]] = {
    "about": re.compile(r"/(about|about-us|company|who-we-are|our-story)(/|$)", re.I),
    "team": re.compile(
        r"/(team|our-team|leadership|leaders|people|management|founders|board)(/|$)", re.I
    ),
    "careers": re.compile(
        r"/(careers?|jobs|join-us|work-with-us|opportunities|vacancies)(/|$)", re.I
    ),
    "contact": re.compile(r"/(contact|contact-us|get-in-touch|support)(/|$)", re.I),
    "blog": re.compile(r"/(blog|engineering|tech-blog|news|insights|resources)(/|$)", re.I),
    "press": re.compile(r"/(press|newsroom|media|announcements)(/|$)", re.I),
    "customers": re.compile(r"/(customers|case-studies|clients)(/|$)", re.I),
}

LINK_TEXT_WEIGHTS: dict[str, tuple[str, float]] = {
    "about": ("about", 0.9),
    "team": ("team", 0.95),
    "careers": ("career", 0.95),
    "contact": ("contact", 0.85),
    "blog": ("blog", 0.5),
    "press": ("press", 0.5),
}

# Aggregator/listicle paths that should never be fetched as company pages.
SKIP_PATH = re.compile(
    r"\.(pdf|png|jpe?g|gif|svg|webp|ico|css|js|xml|json|zip|mp4|webm)$|"
    r"/(login|signin|signup|privacy|terms|cookies?|legal|unsubscribe)(/|$)",
    re.I,
)


def same_site(url: str, domain: str | None) -> bool:
    if not domain:
        return False
    host = (urlparse(url).hostname or "").lower()
    return normalize_domain(host) == domain


def classify_link(url: str, text: str = "") -> tuple[str | None, float]:
    path = urlparse(url).path or "/"
    if SKIP_PATH.search(path):
        return None, 0.0
    label = (text or "").lower()
    best: tuple[str | None, float] = (None, 0.0)
    for page_type, pattern in PAGE_PATTERNS.items():
        if pattern.search(path):
            return page_type, 0.8
    for page_type, (keyword, weight) in LINK_TEXT_WEIGHTS.items():
        if keyword in label and weight > best[1]:
            best = (page_type, weight)
    return best


def pick_pages(
    base_url: str, links: list[str], domain: str | None, max_pages: int = 8
) -> list[tuple[str, str]]:
    """Choose a small, high-value set of internal pages to fetch.

    Order of preference: team, about, careers, contact, blog, press, customers,
    then the home page. We deliberately never crawl the whole site.
    """
    if not domain:
        domain = normalize_domain(base_url)
    ranked: dict[str, tuple[float, str]] = {}
    for link in links:
        if not same_site(link, domain):
            continue
        page_type, weight = classify_link(link)
        if not page_type:
            continue
        path = urlparse(link).path.rstrip("/") or "/"
        key = f"{page_type}:{path}"
        if key not in ranked or weight > ranked[key][0]:
            ranked[key] = (weight, link)

    priority = {
        "team": 6,
        "about": 5,
        "careers": 4,
        "contact": 3,
        "blog": 2,
        "press": 1,
        "customers": 1,
    }
    ordered = sorted(
        ranked.items(),
        key=lambda kv: (-priority.get(kv[0].split(":")[0], 0), -kv[1][0], kv[1][1]),
    )
    chosen: list[tuple[str, str]] = []
    seen_types: dict[str, int] = {}
    for key, (_, url) in ordered:
        page_type = key.split(":")[0]
        # Allow at most two team pages (e.g. /team and /leadership), one each otherwise.
        limit = 2 if page_type == "team" else 1
        if seen_types.get(page_type, 0) >= limit:
            continue
        seen_types[page_type] = seen_types.get(page_type, 0) + 1
        chosen.append((page_type, url))
        if len(chosen) >= max_pages:
            break
    return chosen
