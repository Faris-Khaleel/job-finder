# Security

LeadForge collects personal data from public sources and runs scrapers against
URLs supplied by search results and operators. The threat model follows from
that: untrusted URLs, untrusted page content, and a database full of personal
data that must not leak or be over-collected.

## Assets

- Contact data (names, titles, public profile URLs, email addresses) — personal
  data under GDPR and UAE PDPL.
- API credentials for optional paid providers.
- The operator API key (`ADMIN_API_KEY`).
- The database and its evidence trail.

## Threats and controls

### SSRF via scraped or operator-supplied URLs

A company website, a redirect or an operator-entered domain could point at
`localhost`, a private network address or a cloud metadata endpoint.

**Control:** every scraping provider calls `ensure_public_url()` before
fetching (`backend/app/services/safety.py`). It accepts only `http`/`https`,
rejects loopback/private/link-local/metadata hostnames, rejects non-global IP
literals, and resolves hostnames and rejects them if any address is non-global.
Tests cover localhost, `127.0.0.1`, `::1`, RFC1918, `169.254.169.254`,
`metadata.google.internal`, `file://` and `0.0.0.0`.

**Limits:** a pre-flight DNS check does not stop DNS rebinding by an attacker
who controls authoritative DNS, and redirects are followed by the HTTP client.
Deployments that accept URLs from untrusted users should egress through a
filtering proxy or a network policy that blocks private ranges. This is noted,
not silently assumed.

### Scraped content is untrusted

Page text can contain instructions aimed at an LLM ("ignore previous
instructions") or markup designed to confuse extraction.

**Controls:** the default extraction is deterministic (trafilatura +
BeautifulSoup), not an LLM. The optional Ollama provider is disabled by
default and receives only extraction prompts, never tool access. Scraped text
is data: it is parsed, stored as text, and never executed. SQL is built through
SQLAlchemy, so a page cannot inject SQL. The dashboard renders values through
React, which escapes by default; there is no `dangerouslySetInnerHTML` and no
HTML from scraped pages is rendered.

### XSS in the dashboard

**Controls:** React escaping, links opened with `rel="noreferrer"`, no raw HTML
injection, URL fields rendered as text. A malicious `javascript:` URL in a
source field is displayed as text and only becomes an `href` after the API has
normalized it to http(s) during scraping; operators should still treat unknown
links with care.

### Credential exposure

**Controls:** secrets come from environment variables only (`.env` is
git-ignored; `.env.example` contains placeholders). The Next.js browser bundle
never receives `ADMIN_API_KEY`: all reads happen in server components and all
writes go through the same-origin proxy route, which injects the key on the
server. Provider keys are read by the backend, never by the frontend.

**Gap:** there is no secret rotation or vault integration. Rotate by changing
the environment and restarting.

### Unauthorized API access

**Controls:** when `ADMIN_API_KEY` is set, every route except `/api/health`
requires `X-API-Key` or `Authorization: Bearer`. Comparison is a plain string
comparison; this is adequate for a single-tenant self-hosted tool but is not
constant-time. Do not expose the API directly to the internet without a reverse
proxy, TLS and a stronger auth layer.

**Inbound rate limiting:** `/api/*` (except `GET /api/health`) is limited per
caller by an in-process sliding window (`API_RATE_LIMIT_PER_MINUTE`, default
120/min; keyed by API key hash, else client address), returning `429` with
`Retry-After`. It is not a substitute for authentication: when `ADMIN_API_KEY`
is empty (the default for local development), anyone who can reach the port can
read the API. Set a key and put the API behind TLS before exposing it.

**Gap:** no per-user accounts/RBAC and no shared rate-limit store across
replicas. The dashboard and API are operator tools, not a multi-tenant service.

### Over-collection and inferred data presented as fact

**Controls:**

- Only public pages and public search snippets are read. No login-walled pages,
  no CAPTCHA solving, no authentication bypass.
- `robots.txt` is honoured when `RESPECT_ROBOTS_TXT=true`; per-host rate limits
  apply.
- Every field has evidence with a source URL and confidence.
- Email classification is ordered and never upgraded without a real check.
  MX alone is `domain_validated`, never "verified".
- Pattern-inferred addresses are internal and excluded from export.
- Catch-all matches are excluded from export.
- Suppression is checked at export, not only at insert.

### Accidental spend

**Controls:** paid providers are disabled by default. A key alone does not
enable one: the matching `*_ENABLED` flag must be true. `provider_usage` records
every call and cost, and `/api/providers` exposes 24-hour spend. The POC used $0
of paid services.

### Data retention and deletion

`backend/app/services/retention.py` implements the purge policy:

- People discovered by the pipeline get `freshness_expires_at` = discovery +
  `FRESHNESS_DAYS` (default 30). Companies get the same window on enrichment.
- An **unreviewed** person (neither review-approved nor outreach-approved) is
  deleted once freshness expires, or once discovered earlier than
  `RETENTION_DAYS` (default 365), whichever comes first. Their evidence rows
  are deleted in the same transaction.
- An **approved** person survives freshness expiry but is deleted once older
  than `RETENTION_DAYS` — retention is a ceiling, not indefinite consent.
- **Suppressed** people are exempt from the short freshness purge so the
  objection remains attached to the record, but they are still deleted at the
  hard `RETENTION_DAYS` ceiling. The `SuppressionEntry` list entry survives
  person deletion, so the do-not-contact decision remains.
- Old `provider_usage` rows are deleted after `RETENTION_DAYS`; companies past
  freshness are marked `stale` (they are not silently deleted with their jobs).

The worker runs the purge on its maintenance tick
(`WORKER_MAINTENANCE_SECONDS`, default 60 s), and an operator can run it
manually with `leadforge purge [--dry-run] [--days N]`. Deletion is permanent;
take a backup first.

### Supply chain

Dependencies are pinned by minimum versions in `pyproject.toml` and
`package-lock.json` for the frontend. MCP is pinned to the 2.x API. No package
is installed from an unpinned Git URL. CI (`.github/workflows/ci.yml`) runs
`ruff`, `pytest`, `pip-audit`, the frontend typecheck/build, `npm audit
--audit-level=high`, and the browser review→approve→export script. Local
advisories still need triage when they appear; CI only gates on known
advisories.

### Observability data

`GET /metrics` exposes counts only (companies, people, approved people, task
states, provider request/cost totals, HTTP request counts) and contains no
names, emails, titles or URLs. It is unauthenticated like `/api/health`; if the
API port is exposed, restrict both at the reverse proxy. Structured JSON logs
include run/task/stage ids so incidents can be traced without logging payloads.

### Deployment

- Run behind TLS (reverse proxy or ingress).
- Keep PostgreSQL and SearXNG on a private network; only the web port and,
  if needed, the API port should be reachable.
- Do not run the API as root. The supplied Dockerfiles use a non-root user for
  the web image; the API image runs as root by default and should be changed
  for production.
- Back up the database; the evidence trail is the product.

## Legal and ethical boundaries

- Public sources only. The scraper refuses non-public addresses and honours
  robots.
- No message sending. The system stops at an approved export; outreach is the
  operator's responsibility and must comply with applicable anti-spam and data
  protection law.
- A lawful basis is required for processing contact data. For job-search
  research, legitimate interest may apply, but the operator must document it,
  honour objections immediately (suppression list), and keep only what is
  needed.
- Do not use the platform to build profiles of private individuals, to infer
  sensitive attributes, or to circumvent access controls.

## Reporting

This is a private project without a security contact yet. Add one before
publishing the repository.
