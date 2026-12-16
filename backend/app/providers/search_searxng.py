from __future__ import annotations

import time

import httpx

from app.config import get_settings
from app.providers.base import (
    ProviderError,
    ProviderHealth,
    ProviderRateLimited,
    ProviderUnavailable,
    SearchProvider,
    SearchResult,
)


class SearXNGSearchProvider(SearchProvider):
    """Self-hosted metasearch through a local SearXNG instance.

    SearXNG is the only tested provider that performs web search entirely on
    your own machine (it aggregates upstream engines, so *results* still come
    from the public web, but no search API key or cloud account is involved).
    JSON output must be enabled in the instance settings.
    """

    name = "searxng"

    def __init__(self, base_url: str | None = None, **kwargs):
        settings = get_settings()
        super().__init__(
            timeout=kwargs.pop("timeout", settings.searxng_timeout_seconds),
            rate_limit_per_minute=kwargs.pop(
                "rate_limit_per_minute", settings.rate_limit_per_minute
            ),
            **kwargs,
        )
        self.base_url = (base_url or settings.searxng_url).rstrip("/")
        self.default_engines = [e.strip() for e in settings.searxng_engines.split(",") if e.strip()]
        self.enabled_flag = settings.searxng_enabled

    def enabled(self) -> bool:
        return self.enabled_flag

    def health_check(self) -> ProviderHealth:
        if not self.enabled_flag:
            return ProviderHealth(self.name, False, "disabled (SEARXNG_ENABLED=false)")
        start = time.monotonic()
        try:
            resp = httpx.get(f"{self.base_url}/healthz", timeout=5.0)
            ok = resp.status_code in (200, 404)  # older builds lack /healthz
            detail = "ok" if ok else f"status {resp.status_code}"
        except Exception as exc:
            ok, detail = False, str(exc)
        latency = int((time.monotonic() - start) * 1000)
        return ProviderHealth(self.name, ok, detail, latency)

    def search(
        self,
        query: str,
        *,
        limit: int = 10,
        language: str | None = "en",
        engines: list[str] | None = None,
    ) -> list[SearchResult]:
        if not query.strip():
            return []
        last_error: str | None = None
        for attempt in range(3):
            try:
                results = self._search_once(query, limit=limit, language=language, engines=engines)
            except ProviderRateLimited:
                raise
            except Exception as exc:  # transient upstream/engine failure
                last_error = str(exc)
                results = []
            if results:
                return results
            if attempt < 2:
                time.sleep(2.0 * (attempt + 1))
                if attempt == 1:
                    # Last resort: drop operators that some engines reject.
                    query = " ".join(
                        token
                        for token in query.replace('"', "").split()
                        if not token.startswith(("-", "site:", "inurl:", "intitle:"))
                    )
        self.record_usage("search", success=False, error=last_error or "empty results")
        return []

    def _search_once(
        self,
        query: str,
        *,
        limit: int = 10,
        language: str | None = "en",
        engines: list[str] | None = None,
    ) -> list[SearchResult]:
        self.limiter.acquire()
        params: dict[str, str] = {"q": query, "format": "json", "safesearch": "0"}
        if language:
            params["language"] = language
        engine_list = engines or self.default_engines
        if engine_list:
            params["engines"] = ",".join(engine_list)

        start = time.monotonic()
        try:
            with httpx.Client(
                timeout=self.timeout,
                headers={
                    "User-Agent": get_settings().http_user_agent,
                    "Accept": "application/json",
                },
                follow_redirects=True,
            ) as client:
                resp = client.get(f"{self.base_url}/search", params=params)
        except httpx.TimeoutException as exc:
            self.record_usage("search", success=False, error="timeout")
            raise ProviderError(f"searxng timeout: {exc}") from exc
        except httpx.HTTPError as exc:
            self.record_usage("search", success=False, error=str(exc))
            raise ProviderUnavailable(f"searxng unreachable: {exc}") from exc

        if resp.status_code == 429:
            self.record_usage("search", success=False, error="429")
            raise ProviderRateLimited("searxng rate limited")
        if resp.status_code != 200:
            self.record_usage("search", success=False, error=f"status {resp.status_code}")
            raise ProviderError(f"searxng status {resp.status_code}: {resp.text[:200]}")

        try:
            payload = resp.json()
        except ValueError as exc:
            self.record_usage("search", success=False, error="invalid json")
            raise ProviderError(
                "searxng returned non-JSON. Enable 'json' in search.formats of settings.yml"
            ) from exc

        results: list[SearchResult] = []
        for rank, item in enumerate(payload.get("results", [])):
            url = (item.get("url") or "").strip()
            if not url:
                continue
            results.append(
                SearchResult(
                    url=url,
                    title=(item.get("title") or "").strip(),
                    snippet=(item.get("content") or "").strip()[:1000],
                    engine=item.get("engine"),
                    rank=rank,
                )
            )
            if len(results) >= limit:
                break

        self.record_usage("search", latency_ms=int((time.monotonic() - start) * 1000), success=True)
        return results
