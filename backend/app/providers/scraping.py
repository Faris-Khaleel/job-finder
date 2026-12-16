from __future__ import annotations

import contextlib
import hashlib
import threading
import time
from urllib.parse import urljoin, urlparse
from urllib.robotparser import RobotFileParser

import httpx
from bs4 import BeautifulSoup

from app.config import get_settings
from app.providers.base import (
    ProviderBlocked,
    ProviderError,
    ProviderHealth,
    ProviderUnavailable,
    ScrapedPage,
    ScrapingProvider,
)
from app.services.safety import UnsafeUrl, ensure_public_url


def _assert_fetchable(url: str) -> None:
    try:
        ensure_public_url(url)
    except UnsafeUrl as exc:
        raise ProviderBlocked(f"refusing to fetch {url}: {exc}") from exc


class _RobotsCache:
    """Small per-host robots.txt cache. Respecting robots is non-negotiable.

    Every robots.txt fetch validates redirect hops with ``ensure_public_url``.
    Network errors, 401/403/5xx responses and redirect loops fail closed
    (disallow) rather than silently allowing the scrape. 404/410 means allow all
    as per the robots convention.
    """

    def __init__(self) -> None:
        self._cache: dict[str, tuple[float, bool | RobotFileParser]] = {}
        self._lock = threading.Lock()

    def _fetch(self, origin: str, user_agent: str) -> bool | RobotFileParser:
        url = urljoin(origin, "/robots.txt")
        headers = {"User-Agent": user_agent}
        try:
            with httpx.Client(timeout=8.0, follow_redirects=False) as client:
                for _ in range(4):
                    try:
                        ensure_public_url(url)
                    except UnsafeUrl:
                        return False
                    resp = client.get(url, headers=headers)
                    if resp.status_code in (301, 302, 303, 307, 308):
                        location = resp.headers.get("location")
                        if not location:
                            return False
                        url = urljoin(url, location)
                        continue
                    if 200 <= resp.status_code < 300:
                        parser = RobotFileParser()
                        parser.parse(resp.text.splitlines())
                        return parser
                    return resp.status_code in (404, 410)
        except Exception:
            return False
        return False

    def allowed(self, url: str, user_agent: str) -> bool:
        parts = urlparse(url)
        if not parts.scheme or not parts.netloc:
            return False
        origin = f"{parts.scheme}://{parts.netloc}"
        now = time.time()
        with self._lock:
            cached = self._cache.get(origin)
        if cached is None or now - cached[0] > 3600:
            result = self._fetch(origin, user_agent)
            with self._lock:
                self._cache[origin] = (now, result)
            cached = (now, result)
        result = cached[1]
        if isinstance(result, bool):
            return result
        try:
            return result.can_fetch(user_agent, url)
        except Exception:
            return False


_robots = _RobotsCache()


def robots_allowed(url: str, user_agent: str | None = None) -> bool:
    """Check the shared per-host robots.txt cache (fails closed).

    Any code that makes outbound requests to a public board or page on behalf
    of LeadForge should call this before the request when robots enforcement
    is enabled. Passing ``None`` uses the configured LeadForge user agent.
    """
    ua = user_agent or get_settings().http_user_agent
    try:
        return _robots.allowed(url, ua)
    except Exception:
        return False


_MAX_BYTES = 4_000_000


def extract_content(html: str) -> tuple[str, str, str]:
    """Return (title, plain_text, markdown) using trafilatura with a BS4 fallback."""
    try:
        import trafilatura

        markdown = (
            trafilatura.extract(
                html,
                output_format="markdown",
                include_links=True,
                include_tables=True,
                include_comments=False,
                favor_precision=True,
            )
            or ""
        )
        text = (
            trafilatura.extract(
                html,
                output_format="txt",
                include_tables=True,
                include_comments=False,
                favor_precision=True,
            )
            or ""
        )
    except Exception:
        markdown, text = "", ""

    soup = BeautifulSoup(html, "lxml")
    title = (soup.title.string or "").strip() if soup.title and soup.title.string else ""
    if len(text) < 250:
        # trafilatura yields little on JavaScript-heavy shells; the full
        # visible text is still useful for link/name extraction.
        for tag in soup(["script", "style", "noscript", "svg"]):
            tag.decompose()
        fallback = " ".join(soup.get_text(" ").split())
        if len(fallback) > len(text):
            text = fallback
    return title, text, markdown


def page_links(html: str, base_url: str) -> list[str]:
    soup = BeautifulSoup(html, "lxml")
    seen: list[str] = []
    for a in soup.find_all("a", href=True):
        href = a["href"].strip()
        if not href or href.startswith(("#", "mailto:", "tel:", "javascript:")):
            continue
        absolute = urljoin(base_url, href)
        if absolute.startswith(("http://", "https://")) and absolute not in seen:
            seen.append(absolute)
    return seen


class NativeScrapingProvider(ScrapingProvider):
    """Fast static fetch + readability extraction.

    This is the default because it is deterministic, has no external service,
    and handles the majority of company/career pages. JavaScript-heavy pages are
    detected and can be re-fetched with the Playwright provider.
    """

    name = "native"

    def __init__(self, **kwargs):
        settings = get_settings()
        super().__init__(
            timeout=kwargs.pop("timeout", settings.http_timeout_seconds),
            rate_limit_per_minute=kwargs.pop(
                "rate_limit_per_minute", settings.rate_limit_per_minute
            ),
            **kwargs,
        )
        self.user_agent = settings.http_user_agent
        self.respect_robots = settings.respect_robots_txt
        self.user_agent = settings.http_user_agent

    def health_check(self) -> ProviderHealth:
        return ProviderHealth(self.name, True, "always available")

    def _get_safe(self, client: httpx.Client, url: str) -> httpx.Response:
        current = url
        for _ in range(6):
            _assert_fetchable(current)
            if self.respect_robots and not _robots.allowed(current, self.user_agent):
                raise ProviderBlocked(f"robots.txt disallows {current}")
            resp = client.get(current)
            if resp.status_code in (301, 302, 303, 307, 308) and resp.headers.get("location"):
                current = urljoin(current, resp.headers["location"])
                continue
            return resp
        raise ProviderError(f"too many redirects for {url}")

    def scrape(self, url: str, *, render: bool | None = None) -> ScrapedPage:
        _assert_fetchable(url)
        if self.respect_robots and not _robots.allowed(url, self.user_agent):
            raise ProviderBlocked(f"robots.txt disallows {url}")
        self.limiter.acquire()
        start = time.monotonic()
        headers = {
            "User-Agent": self.user_agent,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "en-US,en;q=0.9",
        }
        try:
            with httpx.Client(
                timeout=self.timeout, headers=headers, follow_redirects=False
            ) as client:
                resp = self._get_safe(client, url)
        except httpx.TimeoutException as exc:
            self.record_usage("scrape", success=False, error="timeout")
            raise ProviderError(f"timeout fetching {url}") from exc
        except httpx.HTTPError as exc:
            self.record_usage("scrape", success=False, error=str(exc))
            raise ProviderUnavailable(f"fetch failed: {exc}") from exc

        latency = int((time.monotonic() - start) * 1000)
        content_type = resp.headers.get("content-type", "")
        if resp.status_code in (401, 403, 429):
            self.record_usage(
                "scrape", latency_ms=latency, success=False, error=str(resp.status_code)
            )
            raise ProviderBlocked(f"HTTP {resp.status_code} for {url}")
        if "html" not in content_type and "xml" not in content_type:
            self.record_usage("scrape", latency_ms=latency, success=True)
            return ScrapedPage(
                url=url,
                final_url=str(resp.url),
                status_code=resp.status_code,
                provider=self.name,
                error=f"unsupported content-type {content_type}",
            )

        raw = resp.content[:_MAX_BYTES]
        try:
            html = raw.decode(resp.encoding or "utf-8", errors="replace")
        except (LookupError, UnicodeDecodeError):
            html = raw.decode("utf-8", errors="replace")

        title, text, markdown = extract_content(html)
        page = ScrapedPage(
            url=url,
            final_url=str(resp.url),
            status_code=resp.status_code,
            html=html,
            text=text,
            markdown=markdown,
            title=title,
            links=page_links(html, str(resp.url)),
            provider=self.name,
        )
        self.record_usage("scrape", latency_ms=latency, success=True)
        return page


class PlaywrightScrapingProvider(ScrapingProvider):
    """Headless Chromium for pages that need JavaScript.

    Playwright is optional: the provider stays disabled unless explicitly
    enabled and installed, so the base install stays light.
    """

    name = "playwright"

    def __init__(self, **kwargs):
        settings = get_settings()
        super().__init__(
            timeout=kwargs.pop("timeout", 40.0),
            rate_limit_per_minute=kwargs.pop("rate_limit_per_minute", 8),
            **kwargs,
        )
        self.timeout_ms = settings.playwright_timeout_ms
        self.user_agent = settings.http_user_agent
        self._lock = threading.Lock()
        self._browser = None
        self._playwright = None

    def health_check(self) -> ProviderHealth:
        try:
            import playwright.sync_api  # noqa: F401

            return ProviderHealth(self.name, True, "playwright importable")
        except Exception as exc:
            return ProviderHealth(self.name, False, f"playwright missing: {exc}")

    def _get_browser(self):
        from playwright.sync_api import sync_playwright

        with self._lock:
            if self._browser is None:
                self._playwright = sync_playwright().start()
                self._browser = self._playwright.chromium.launch(headless=True)
            return self._browser

    def scrape(self, url: str, *, render: bool | None = None) -> ScrapedPage:
        _assert_fetchable(url)
        if not _robots.allowed(url, self.user_agent):
            raise ProviderBlocked(f"robots.txt disallows {url}")
        self.limiter.acquire()
        start = time.monotonic()
        try:
            browser = self._get_browser()
            context = browser.new_context(user_agent=self.user_agent, locale="en-US")

            def _guard(route):
                request_url = route.request.url
                if request_url.startswith(("data:", "blob:", "about:")):
                    route.continue_()
                    return
                try:
                    ensure_public_url(request_url)
                except UnsafeUrl:
                    route.abort()
                    return
                route.continue_()

            context.route("**/*", _guard)
            page = context.new_page()
            page.goto(url, wait_until="domcontentloaded", timeout=self.timeout_ms)
            with contextlib.suppress(Exception):
                page.wait_for_load_state("networkidle", timeout=7000)
            html = page.content()
            final_url = page.url
            try:
                ensure_public_url(final_url)
            except UnsafeUrl as exc:
                raise ProviderBlocked(
                    f"playwright landed on unsafe url {final_url}: {exc}"
                ) from exc
            context.close()
        except Exception as exc:
            self.record_usage("scrape", success=False, error=str(exc))
            raise ProviderError(f"playwright failed for {url}: {exc}") from exc

        title, text, markdown = extract_content(html)
        latency = int((time.monotonic() - start) * 1000)
        self.record_usage("scrape", latency_ms=latency, success=True)
        return ScrapedPage(
            url=url,
            final_url=final_url,
            status_code=200,
            html=html,
            text=text,
            markdown=markdown,
            title=title,
            links=page_links(html, final_url),
            provider=self.name,
        )


class FirecrawlLocalScrapingProvider(ScrapingProvider):
    """Firecrawl Local (`firecrawl-local serve`, port 3002).

    Validated behaviour: scrape/map/crawl run locally with no account. Search
    and blocked-page fallback are proxied to Firecrawl Cloud, so this provider
    is *only* used for scraping, never search.
    """

    name = "firecrawl_local"

    def __init__(self, base_url: str | None = None, **kwargs):
        settings = get_settings()
        super().__init__(
            timeout=kwargs.pop("timeout", 45.0),
            rate_limit_per_minute=kwargs.pop("rate_limit_per_minute", 20),
            **kwargs,
        )
        self.base_url = (base_url or settings.firecrawl_local_url).rstrip("/")
        self.respect_robots = settings.respect_robots_txt

    def health_check(self) -> ProviderHealth:
        start = time.monotonic()
        try:
            resp = httpx.get(f"{self.base_url}/health", timeout=4.0)
            ok = resp.status_code == 200
            detail = resp.text[:100] if ok else f"status {resp.status_code}"
        except Exception as exc:
            ok, detail = False, str(exc)
        return ProviderHealth(self.name, ok, detail, int((time.monotonic() - start) * 1000))

    def scrape(self, url: str, *, render: bool | None = None) -> ScrapedPage:
        _assert_fetchable(url)
        if self.respect_robots and not _robots.allowed(url, self.user_agent):
            raise ProviderBlocked(f"robots.txt disallows {url}")
        self.limiter.acquire()
        start = time.monotonic()
        payload = {"url": url, "formats": ["markdown", "html", "links"]}
        try:
            with httpx.Client(timeout=self.timeout) as client:
                resp = client.post(f"{self.base_url}/v2/scrape", json=payload)
        except httpx.HTTPError as exc:
            self.record_usage("scrape", success=False, error=str(exc))
            raise ProviderUnavailable(f"firecrawl-local unreachable: {exc}") from exc
        if resp.status_code >= 400:
            self.record_usage("scrape", success=False, error=str(resp.status_code))
            raise ProviderError(f"firecrawl-local status {resp.status_code}: {resp.text[:300]}")
        data = resp.json().get("data", {})
        html = data.get("html") or data.get("rawHtml") or ""
        metadata = data.get("metadata") or {}
        final_url = metadata.get("url") or metadata.get("sourceURL") or url
        try:
            ensure_public_url(final_url)
        except UnsafeUrl as exc:
            raise ProviderBlocked(
                f"firecrawl-local landed on unsafe url {final_url}: {exc}"
            ) from exc
        text = ""
        if html:
            _, text, _ = extract_content(html)
        markdown = data.get("markdown") or ""
        if len(markdown) > len(text):
            text = markdown
        latency = int((time.monotonic() - start) * 1000)
        self.record_usage("scrape", latency_ms=latency, success=True)
        return ScrapedPage(
            url=url,
            final_url=final_url,
            status_code=metadata.get("statusCode") or 200,
            html=html,
            text=text,
            markdown=markdown,
            title=(metadata.get("title") or "")[:512],
            links=data.get("links") or [],
            provider=self.name,
            blocked=bool(metadata.get("blocked")),
        )


class Crawl4AIScrapingProvider(ScrapingProvider):
    """Optional adapter for a self-hosted Crawl4AI Docker server."""

    name = "crawl4ai"

    def __init__(self, base_url: str | None = None, **kwargs):
        settings = get_settings()
        super().__init__(
            timeout=kwargs.pop("timeout", 90.0),
            rate_limit_per_minute=kwargs.pop("rate_limit_per_minute", 20),
            **kwargs,
        )
        self.base_url = (base_url or settings.crawl4ai_url).rstrip("/")
        self.respect_robots = settings.respect_robots_txt
        self.user_agent = settings.http_user_agent

    def health_check(self) -> ProviderHealth:
        start = time.monotonic()
        try:
            resp = httpx.get(f"{self.base_url}/health", timeout=4.0)
            ok = resp.status_code < 500
            detail = f"status {resp.status_code}"
        except Exception as exc:
            ok, detail = False, str(exc)
        return ProviderHealth(self.name, ok, detail, int((time.monotonic() - start) * 1000))

    def scrape(self, url: str, *, render: bool | None = None) -> ScrapedPage:
        _assert_fetchable(url)
        if self.respect_robots and not _robots.allowed(url, self.user_agent):
            raise ProviderBlocked(f"robots.txt disallows {url}")
        self.limiter.acquire()
        start = time.monotonic()
        try:
            with httpx.Client(timeout=self.timeout) as client:
                resp = client.post(
                    f"{self.base_url}/crawl",
                    json={
                        "urls": [url],
                        "browser_config": {"type": "BrowserConfig", "params": {"headless": True}},
                        "crawler_config": {"type": "CrawlerRunConfig"},
                    },
                )
        except httpx.HTTPError as exc:
            self.record_usage("scrape", success=False, error=str(exc))
            raise ProviderUnavailable(f"crawl4ai unreachable: {exc}") from exc
        if resp.status_code >= 400:
            self.record_usage("scrape", success=False, error=str(resp.status_code))
            raise ProviderError(f"crawl4ai status {resp.status_code}: {resp.text[:300]}")
        payload = resp.json()
        results = payload.get("results") or []
        if not results:
            raise ProviderError("crawl4ai returned no results")
        item = results[0]
        final_url = item.get("url") or url
        try:
            ensure_public_url(final_url)
        except UnsafeUrl as exc:
            raise ProviderBlocked(f"crawl4ai landed on unsafe url {final_url}: {exc}") from exc
        markdown = item.get("markdown") or ""
        if isinstance(markdown, dict):
            markdown = markdown.get("raw_markdown") or markdown.get("fit_markdown") or ""
        html = item.get("html") or ""
        title, text, extracted_md = extract_content(html) if html else ("", markdown, markdown)
        latency = int((time.monotonic() - start) * 1000)
        self.record_usage("scrape", latency_ms=latency, success=bool(item.get("success", True)))
        return ScrapedPage(
            url=url,
            final_url=final_url,
            status_code=item.get("status_code") or 200,
            html=html,
            text=text or markdown,
            markdown=extracted_md or markdown,
            title=title,
            links=item.get("links", {}).get("internal", [])
            if isinstance(item.get("links"), dict)
            else [],
            provider=self.name,
        )


def content_fingerprint(text: str) -> str:
    return hashlib.sha256((text or "").encode("utf-8", errors="ignore")).hexdigest()[:32]
