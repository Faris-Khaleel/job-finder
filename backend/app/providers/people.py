"""Professional contact discovery.

Two complementary sources, both public and both evidenced:

1. The company's own team/leadership pages (highest confidence).
2. Public search-result snippets for professional profiles. We never fetch
   login-walled pages or bypass any access control; we only use what a search
   engine already indexed and displays publicly.
"""

from __future__ import annotations

import re
from typing import Any

from bs4 import BeautifulSoup, Tag

from app.providers.base import (
    DiscoveredPerson,
    PeopleDiscoveryProvider,
    ProviderHealth,
    ScrapedPage,
    SearchProvider,
)
from app.services.normalize import (
    find_uae_city,
    is_outside_uae_location,
    normalize_company_name,
    normalize_email,
    normalize_name,
    normalize_url,
    parse_profile_location,
)
from app.services.titles import classify_title, matches_target_title

_NAME_RE = re.compile(r"^[A-Z][A-Za-z'’\-]+(?:\s+[A-Z][A-Za-z'’.\-]+){1,3}$")
_TITLE_WORDS = re.compile(
    r"\b(chief|officer|cto|ceo|coo|ciso|founder|co-founder|president|vice president|vp|"
    r"head|director|manager|lead|engineer|developer|architect|recruiter|partner|specialist|"
    r"analyst|consultant|scientist|designer|administrator|supervisor|qa|sdet)\b",
    re.I,
)
_NAV_WORDS = {
    "about us",
    "our team",
    "contact us",
    "read more",
    "learn more",
    "careers",
    "leadership team",
    "meet the team",
    "view profile",
    "privacy policy",
    "terms of service",
    "all rights reserved",
}

_TEAM_QUERY_TITLES = [
    "CTO",
    "VP Engineering",
    "Head of Engineering",
    "Engineering Manager",
    "Head of QA",
    "QA Manager",
    "Test Manager",
    "Head of Integration",
    "Integration Manager",
    "Talent Acquisition",
    "Technical Recruiter",
]


def _clean(value: str) -> str:
    text = (value or "").replace("\xa0", " ")
    # LinkedIn titles arrive wrapped in Unicode bidi marks (U+200E/F, U+202A-E)
    # which break naive " - " splitting.
    text = re.sub(r"[\u200e\u200f\u202a-\u202e\u2066-\u2069]", "", text)
    return _strip_tail_ellipsis(" ".join(text.split()))


# Search results and profile cards come truncated ("... @ Careem ..."). Keep the
# ellipsis out of stored titles and names, including when the truncation sits
# before a trailing "- Location" segment that is split off later.
_TAIL_ELLIPSIS = re.compile(r"\s*(?:\.{2,}|\u2026)\s*$")


def _strip_tail_ellipsis(value: str) -> str:
    text = _TAIL_ELLIPSIS.sub("", value)
    # A truncated role can end in a dangling connector or an unclosed
    # parenthetical: "Head of QA at ...", "Engineering Manager at Astra Tech (Botim ...".
    text = re.sub(r"\s+(?:at|@|for|with|in)\s*$", "", text, flags=re.I)
    if text.count("(") > text.count(")"):
        text = text[: text.rfind("(")].rstrip(" ,-@")
    return text.strip()


def is_person_name(value: str) -> bool:
    name = _clean(value)
    if not name or len(name) > 60:
        return False
    if name.lower() in _NAV_WORDS:
        return False
    if _TITLE_WORDS.search(name):
        return False
    if any(ch.isdigit() for ch in name):
        return False
    return bool(_NAME_RE.match(name))


def company_affinity_tokens(company_name: str) -> list[str]:
    """Significant whole tokens used to prove a profile belongs to a company.

    All tokens must match, so "Astra Tech" accepts "Engineering Manager at
    Astra Tech" and rejects "QA Manager at AstraZeneca" or "Astra Polymers".
    This is deliberately precision-first: a missing contact is cheaper than a
    wrong one.
    """
    normalized = normalize_company_name(company_name)
    return [token for token in normalized.split() if len(token) >= 3]


_UAE_COUNTRIES = {"united arab emirates", "uae", "ae", ""}


def company_is_uae(company: Any) -> bool:
    """True unless the company is explicitly known to be based elsewhere."""
    country = (getattr(company, "hq_country", None) or "").strip().lower()
    return country in _UAE_COUNTRIES


def profile_mentions_company(person: DiscoveredPerson, company_name: str) -> bool:
    """True when the profile title/snippet names the company itself.

    The person's own name is removed first, otherwise a person literally named
    "Tamara" or "Tabby" would look like they work at the company of the same
    name.
    """
    tokens = company_affinity_tokens(company_name)
    if not tokens:
        return False
    haystack = normalize_name(f"{person.title or ''} {person.snippet or ''}")
    person_key = normalize_name(person.full_name)
    if person_key:
        haystack = haystack.replace(person_key, " ")
    words = set(haystack.split())
    return all(token in words for token in tokens)


def parse_people_from_html(page: ScrapedPage) -> list[DiscoveredPerson]:
    """Extract name/title/profile candidates from a team or leadership page."""
    soup = BeautifulSoup(page.html[:1_500_000], "lxml")
    for tag in soup(["script", "style", "noscript", "svg"]):
        tag.decompose()

    candidates: dict[str, DiscoveredPerson] = {}

    def add(
        name: str, title: str | None, linkedin: str | None, email: str | None, snippet: str = ""
    ):
        name = _clean(name)
        if not is_person_name(name):
            return
        if title:
            title = _clean(title)[:200]
            if not _TITLE_WORDS.search(title):
                title = None
        if not title and not linkedin:
            return
        key = name.lower()
        existing = candidates.get(key)
        confidence = 0.6 if title else 0.4
        if linkedin:
            confidence += 0.1
        if email:
            confidence += 0.1
        if existing is None or confidence > existing.confidence:
            candidates[key] = DiscoveredPerson(
                full_name=name,
                title=title,
                profile_url=linkedin,
                source_url=page.url,
                snippet=snippet or (title or ""),
                confidence=min(confidence, 0.85),
                linkedin_url=linkedin,
                email=email,
                location=find_uae_city(snippet),
            )

    # 1) Structured team cards.
    card_rx = re.compile(
        r"team|member|person|staff|leader|profile|card|founder|executive|management|people",
        re.I,
    )
    seen_cards: set[int] = set()
    for element in soup.find_all(["div", "li", "article", "section", "figure"]):
        marker = " ".join(
            filter(
                None,
                [
                    " ".join(element.get("class", [])),
                    element.get("id", ""),
                    element.get("data-testid", ""),
                ],
            )
        )
        if not marker or not card_rx.search(marker):
            continue
        if id(element) in seen_cards:
            continue
        seen_cards.add(id(element))
        heading = element.find(["h1", "h2", "h3", "h4", "h5", "strong"])
        if not heading:
            continue
        name = _clean(heading.get_text(" "))
        if not is_person_name(name):
            # Sometimes the <strong> or <a> holds the name, heading holds "Our team".
            anchor = element.find("a", href=re.compile(r"linkedin\.com/in/", re.I))
            if anchor:
                name = _clean(anchor.get_text(" "))
            if not is_person_name(name):
                continue
        # Title: first plausible sibling/paragraph after the heading.
        title = None
        node = heading
        for _ in range(3):
            node = node.find_next_sibling() if node else None
            if node is None:
                break
            text = _clean(node.get_text(" "))
            if text and _TITLE_WORDS.search(text) and len(text) < 200:
                title = text
                break
        if not title:
            for p in element.find_all(["p", "span", "div"]):
                text = _clean(p.get_text(" "))
                if text and _TITLE_WORDS.search(text) and len(text) < 160:
                    title = text
                    break
        linkedin = None
        anchor = element.find("a", href=re.compile(r"linkedin\.com/in/", re.I))
        if anchor:
            linkedin = normalize_url(anchor["href"])
        email = None
        mail = element.find("a", href=re.compile(r"^mailto:", re.I))
        if mail:
            email = normalize_email(mail["href"].replace("mailto:", "").split("?")[0])
        add(name, title, linkedin, email, _clean(element.get_text(" "))[:300])

    # 2) LinkedIn anchors with a person's name as anchor text.
    for anchor in soup.find_all("a", href=re.compile(r"linkedin\.com/in/", re.I)):
        name = _clean(anchor.get_text(" "))
        if not is_person_name(name):
            parent = anchor.find_parent(["div", "li", "article", "section"])
            if parent:
                heading = parent.find(["h1", "h2", "h3", "h4"])
                if heading:
                    name = _clean(heading.get_text(" "))
        if not is_person_name(name):
            continue
        title = None
        parent = anchor.find_parent(["div", "li", "article", "section"])
        if parent:
            text = _clean(parent.get_text(" "))
            parts = [p for p in re.split(r"\s{2,}|\||•", text) if p.strip()]
            for part in parts:
                if part != name and _TITLE_WORDS.search(part) and len(part) < 160:
                    title = part
                    break
        add(name, title, normalize_url(anchor["href"]), None, "")

    # 3) Heading + adjacent paragraph fallback (common on small team pages).
    for heading in soup.find_all(["h2", "h3", "h4"]):
        name = _clean(heading.get_text(" "))
        if not is_person_name(name):
            continue
        sibling = heading.find_next_sibling()
        title = _clean(sibling.get_text(" ")) if sibling and isinstance(sibling, Tag) else ""
        if title and _TITLE_WORDS.search(title) and len(title) < 160:
            add(name, title, None, None, title)

    return list(candidates.values())


class CompanySitePeopleDiscovery(PeopleDiscoveryProvider):
    """Parse previously fetched company pages (team, about, leadership)."""

    name = "company_site_people"

    def health_check(self) -> ProviderHealth:
        return ProviderHealth(self.name, True, "deterministic")

    def discover(
        self, company: Any, target_titles: list[str] | None = None
    ) -> list[DiscoveredPerson]:
        pages: list[ScrapedPage] = getattr(company, "_pages", []) or []
        people: dict[str, DiscoveredPerson] = {}
        for page in pages:
            if not page.ok:
                continue
            page_type = getattr(page, "page_type", "")
            if page_type not in {"team", "about", "home", "leadership", "careers"}:
                continue
            for person in parse_people_from_html(page):
                keep = people.get(person.full_name.lower())
                if keep is None or person.confidence > keep.confidence:
                    people[person.full_name.lower()] = person
        results = list(people.values())
        if target_titles:
            # Keep everyone, but rank target-title matches first (the pipeline trims).
            results.sort(
                key=lambda p: (
                    not matches_target_title(p.title or "", target_titles),
                    -p.confidence,
                )
            )
        return results


class SearchProfilePeopleDiscovery(PeopleDiscoveryProvider):
    """Discover publicly indexed professional profiles via search snippets."""

    name = "search_profile_people"

    def __init__(self, search: SearchProvider, **kwargs):
        self.engines = kwargs.pop("engines", None)
        super().__init__(**kwargs)
        self.search = search

    def health_check(self) -> ProviderHealth:
        return self.search.health_check()

    def build_queries(self, company_name: str, target_titles: list[str] | None) -> list[str]:
        """Plain-language queries.

        ``site:`` and strict phrase operators proved unreliable across the
        upstream engines SearXNG aggregates, so discovery uses natural queries
        and filters by host afterwards.
        """
        titles = (target_titles or _TEAM_QUERY_TITLES)[:7]
        queries = [f"{company_name} {title} linkedin" for title in titles]
        queries.append(f"{company_name} engineering leadership linkedin")
        queries.append(f"{company_name} quality assurance manager linkedin")
        queries.append(f"{company_name} talent acquisition recruiter linkedin")
        return queries

    def discover(
        self, company: Any, target_titles: list[str] | None = None
    ) -> list[DiscoveredPerson]:
        name = getattr(company, "name", company)
        found: dict[str, DiscoveredPerson] = {}
        for query in self.build_queries(name, target_titles):
            try:
                results = self.search.search(query, limit=8, engines=self.engines)
            except Exception as exc:
                self.record_usage("discover", success=False, error=str(exc))
                continue
            for result in results:
                if "/jobs/" in result.url or "/company/" in result.url:
                    continue
                if "linkedin.com" in result.url and "/in/" not in result.url:
                    continue
                person = parse_profile_result(result.title, result.snippet, result.url)
                if not person:
                    continue
                if not profile_mentions_company(person, name):
                    continue
                # A profile that explicitly places the person outside the UAE is
                # usually a same-name company elsewhere (e.g. Astra Tech in
                # Sweden, not the UAE fintech). Only labelled locations count.
                if company_is_uae(company) and is_outside_uae_location(result.snippet):
                    continue
                key = person.full_name.lower()
                if key not in found or person.confidence > found[key].confidence:
                    found[key] = person
            self.record_usage("discover", success=True)
        return list(found.values())


_PERSON_TITLE_SPLIT = re.compile(r"\s+[-–|]\s+")


def parse_profile_result(title: str, snippet: str, url: str) -> DiscoveredPerson | None:
    title = _clean(title)
    if not title:
        return None
    if "linkedin.com/in/" in url:
        parts = [_clean(p) for p in _PERSON_TITLE_SPLIT.split(title) if _clean(p)]
        parts = [re.sub(r"^\(\d+\)\s*", "", p) for p in parts]
        if not parts:
            return None
        name = parts[0]
        if not is_person_name(name):
            # Some results are "Title - Name - Company"
            name = next((p for p in parts if is_person_name(p)), "")
            if not name:
                return None
        role = next((p for p in parts[1:] if _TITLE_WORDS.search(p)), None)
        if role is None:
            return None
        role = re.sub(r"\s*\|\s*LinkedIn.*$", "", role, flags=re.I)
        role = re.sub(r"\s+-\s+.*$", "", role).strip()
        if not role or len(role) > 160:
            return None
        parsed_location = parse_profile_location(snippet)
        uae_city = find_uae_city(snippet)
        confidence = 0.42
        if uae_city:
            confidence += 0.05
        return DiscoveredPerson(
            full_name=name,
            title=role,
            profile_url=normalize_url(url),
            linkedin_url=normalize_url(url),
            source_url=url,
            snippet=snippet[:500],
            confidence=confidence,
            location=uae_city,
            location_country=parsed_location.country if parsed_location else None,
            location_is_uae=parsed_location.is_uae if parsed_location else None,
        )

    # Non-LinkedIn public bios: "Jane Doe - CTO at Acme" in title.
    parts = [_clean(p) for p in _PERSON_TITLE_SPLIT.split(title) if _clean(p)]
    if len(parts) >= 2 and is_person_name(parts[0]) and _TITLE_WORDS.search(parts[1]):
        parsed_location = parse_profile_location(snippet)
        return DiscoveredPerson(
            full_name=parts[0],
            title=parts[1][:160],
            profile_url=normalize_url(url),
            source_url=url,
            snippet=snippet[:500],
            confidence=0.38,
            location=find_uae_city(snippet),
            location_country=parsed_location.country if parsed_location else None,
            location_is_uae=parsed_location.is_uae if parsed_location else None,
        )
    return None


def people_relevance_hint(person: DiscoveredPerson) -> tuple[str, str]:
    match = classify_title(person.title or "")
    return match.department.value, match.seniority.value
