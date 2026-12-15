"""Company discovery adapters.

A discovery source turns campaign criteria into search queries and turns raw
search hits into company candidates. Adding a source is a matter of
implementing :class:`DiscoverySourceAdapter` and registering it.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlparse

from app.providers.base import (
    CompanyDiscoveryProvider,
    DiscoveredCompany,
    ProviderHealth,
    SearchProvider,
)
from app.services.normalize import (
    find_uae_city,
    is_non_company_host,
    mentions_uae,
    normalize_company_name,
    normalize_domain,
)

# Pages whose URL path indicates the result belongs to the company itself.
_COMPANY_PATHS = re.compile(
    r"/(about|company|careers|jobs|team|leadership|contact|products?|solutions?|platform|pricing|blog)(/|$)",
    re.I,
)

_TITLE_NOISE = re.compile(
    r"\s*[|\-–—:]\s*(home|homepage|official site|official website|careers?|jobs?|about us|"
    r"contact us|linkedin|crunchbase|glassdoor|wikipedia|best .*|top .*)$",
    re.I,
)

# Titles that are article headlines rather than company names.
_ARTICLE_WORDS = re.compile(
    r"\b(how|why|what|best|top|guide|list|review|news|announces?|raises?|launches?|"
    r"report|salary|jobs? in|hiring in|companies in)\b",
    re.I,
)

_JOB_BOARD_HOSTS = {
    "boards.greenhouse.io": "greenhouse",
    "job-boards.greenhouse.io": "greenhouse",
    "jobs.lever.co": "lever",
    "jobs.ashbyhq.com": "ashby",
    "apply.workable.com": "workable",
    "careers.smartrecruiters.com": "smartrecruiters",
}


@dataclass
class DiscoveryCriteria:
    country: str = "United Arab Emirates"
    cities: list[str] | None = None
    industries: list[str] | None = None
    keywords: list[str] | None = None
    company_types: list[str] | None = None
    max_companies: int = 50
    extra_queries: list[str] | None = None


def guess_company_name(title: str, url: str) -> str | None:
    cleaned = _TITLE_NOISE.sub("", title or "").strip()
    if " | " in cleaned:
        cleaned = cleaned.split(" | ")[0].strip()
    if " - " in cleaned:
        parts = [p.strip() for p in cleaned.split(" - ") if p.strip()]
        # Prefer the shortest segment that isn't an article headline.
        candidates = [p for p in parts if not _ARTICLE_WORDS.search(p)]
        cleaned = min(candidates, key=len) if candidates else parts[0]
    if not cleaned or len(cleaned) > 80 or _ARTICLE_WORDS.search(cleaned):
        return None
    if len(cleaned.split()) > 6:
        return None
    return cleaned


class SearchEngineCompanyDiscovery(CompanyDiscoveryProvider):
    """Discover companies from public search results (SearXNG by default).

    The source is generic: it converts criteria into several query shapes and
    keeps search results that look like a company's own site or a careers page.
    It explicitly does not call LinkedIn or any login-walled source.
    """

    name = "searxng_company_discovery"

    def __init__(self, search: SearchProvider, **kwargs):
        super().__init__(**kwargs)
        self.search = search

    def health_check(self) -> ProviderHealth:
        return self.search.health_check()

    def build_queries(self, criteria: DiscoveryCriteria) -> list[str]:
        cities = criteria.cities or ["Dubai", "Abu Dhabi"]
        industries = criteria.industries or ["technology", "fintech", "software"]
        country = criteria.country
        queries: list[str] = []
        for industry in industries[:6]:
            for city in cities[:3]:
                queries.append(f"{industry} companies in {city} {country}")
                queries.append(f"{industry} startup {city} careers")
        for city in cities[:2]:
            queries.append(f"technology companies {city} UAE official website")
        for keyword in (criteria.keywords or [])[:6]:
            queries.append(f"{keyword} company UAE careers")
        queries.extend(criteria.extra_queries or [])
        # de-duplicate preserving order
        seen: set[str] = set()
        unique = []
        for q in queries:
            if q.lower() not in seen:
                seen.add(q.lower())
                unique.append(q)
        return unique

    def discover(self, criteria: Any) -> list[DiscoveredCompany]:
        if not isinstance(criteria, DiscoveryCriteria):
            criteria = DiscoveryCriteria(**criteria)
        found: dict[str, DiscoveredCompany] = {}
        queries = self.build_queries(criteria)
        for query in queries[: max(4, min(len(queries), criteria.max_companies))]:
            try:
                results = self.search.search(query, limit=10)
            except Exception as exc:
                self.record_usage("discover", success=False, error=str(exc))
                continue
            for result in results:
                candidate = self._to_candidate(result, query)
                if not candidate:
                    continue
                key = candidate.domain or normalize_company_name(candidate.name)
                if not key:
                    continue
                current = found.get(key)
                if current is None or candidate.confidence > current.confidence:
                    found[key] = candidate
            self.record_usage("discover", success=True)
            if len(found) >= criteria.max_companies * 2:
                break
        return sorted(found.values(), key=lambda c: c.sort_key)[: criteria.max_companies]

    def _to_candidate(self, result, query: str) -> DiscoveredCompany | None:
        url = result.url
        parsed = urlparse(url)
        host = (parsed.hostname or "").lower()
        if not host:
            return None

        # Job boards: keep a candidate keyed by the board token; the company
        # name/domain is resolved later during enrichment.
        for board_host, ats in _JOB_BOARD_HOSTS.items():
            if host == board_host or host.endswith("." + board_host):
                token = parsed.path.strip("/").split("/")[0]
                if token and token not in {"", "embed"}:
                    name = token.replace("-", " ").title()
                    return DiscoveredCompany(
                        name=name,
                        domain=None,
                        url=f"https://{host}/{token}",
                        source_url=url,
                        source_type=f"job_board:{ats}",
                        snippet=result.snippet,
                        confidence=0.55,
                        city=find_uae_city(result.snippet + " " + query),
                    )
                return None

        domain = normalize_domain(url)
        if is_non_company_host(domain) or is_non_company_host(host):
            return None
        # Directories and listicles are useful leads, not companies.
        if re.search(r"/(best|top|list|directory|companies|startups)(/|$)", parsed.path, re.I):
            return None

        name = guess_company_name(result.title, url)
        if not name:
            name = (domain or "").split(".")[0].replace("-", " ").title()

        confidence = 0.35
        haystack = f"{result.title} {result.snippet} {query}"
        if _COMPANY_PATHS.search(parsed.path):
            confidence += 0.15
        if mentions_uae(haystack):
            confidence += 0.15
        if any(word in haystack.lower() for word in ("careers", "hiring", "jobs")):
            confidence += 0.05
        if result.rank <= 3:
            confidence += 0.05

        return DiscoveredCompany(
            name=name,
            domain=domain,
            url=url,
            source_url=url,
            source_type="search",
            snippet=result.snippet,
            confidence=min(confidence, 0.8),
            city=find_uae_city(haystack),
        )


class SeedCompanyDiscovery(CompanyDiscoveryProvider):
    """Configurable seed list (used for curated POC sets and manual imports).

    Seeds are *not* invented data: the operator supplies real companies, and
    every subsequent fact is still scraped and evidenced.
    """

    name = "seed_list"

    def __init__(self, seeds: list[dict[str, Any]], **kwargs):
        super().__init__(**kwargs)
        self.seeds = seeds

    def health_check(self) -> ProviderHealth:
        return ProviderHealth(self.name, True, f"{len(self.seeds)} seeds")

    def discover(self, criteria: Any) -> list[DiscoveredCompany]:
        out = []
        for seed in self.seeds:
            out.append(
                DiscoveredCompany(
                    name=seed["name"],
                    domain=normalize_domain(seed.get("domain") or seed.get("url")),
                    url=seed.get("url"),
                    source_url=seed.get("source_url") or seed.get("url") or "",
                    source_type="seed",
                    snippet=seed.get("note", "operator supplied seed"),
                    confidence=0.9,
                )
            )
        return out
