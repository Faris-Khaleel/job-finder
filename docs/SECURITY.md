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
who controls authoritative DNS. The native scraper follows redirects manually
and re-validates every hop; Playwright aborts non-public subrequests and checks
its final URL. Firecrawl Local / Crawl4AI sidecars may follow redirects inside
the sidecar: the final URL is validated, but a deployment that accepts hostile
URLs should add a network policy blocking private ranges for those sidecars.
A filtering egress proxy or network policy is still recommended.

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

**Controls:** when `ADMIN_API_KEY` is set, every `/api/*` route except
`/api/health` (and `/metrics`) requires `X-API-Key` or `Authorization: Bearer`;
comparison uses `hmac.compare_digest`. `/`, `/healthz`, `/docs` and
`/openapi.json` remain public, so do not expose the API directly to the internet
without a reverse proxy, TLS and a stronger auth layer. Compose binds published
ports to `127.0.0.1` by default (`BIND_ADDRESS` overrides it).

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
- `robots.txt` is honoured when `RESPECT_ROBOTS_TXT=true` for every scraper
  path; robots and redirect hops are validated (native scraper follows redirects
  manually, Playwright aborts non-public requests, sidecar providers validate the
  final URL). Pacing is per provider instance, not a strict cross-worker per-host
  budget.
- Every field has evidence with a source URL and confidence.
- Email classification is ordered and never upgraded without a real check.
  MX alone is `domain_validated`, never "verified".
- Pattern-inferred addresses stay `inferred` after MX-only verification and are
  excluded from export at read time (even if a legacy row carries a stronger
  label). Only `publicly_published`, `provider_verified` or `domain_validated`
  contacts from non-inferred provenance are exportable.
- Catch-all matches are excluded from export.
- Suppression (`email`, `domain`, `person`, `company`) is checked at export read
  time, during review/outreach eligibility and during discovery/contact upsert,
  so rediscovery or retention cannot resurrect a suppressed contact.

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
names, emails, titles or URLs. It requires the API key when `ADMIN_API_KEY` is configured; without a key it is
open like the rest of the local API, so restrict the port at the reverse proxy. Structured JSON logs
include run/task/stage ids so incidents can be traced without logging payloads.

### Job boards, applications and MCP approvals

- **Robots and rate limits for boards.** Every JobSpy site is pre-checked with
  the shared `robots_allowed` cache against the exact endpoint JobSpy calls.
  Disallowed boards are recorded as blocked and never requested. Tests inject
  the robots check; the live PoC reported LinkedIn/Indeed blocked with zero
  requests. No CAPTCHA, login or robots bypass is implemented.
- **Location/age enforcement.** Bayt disallows JobSpy's filter/sort query
  params, so those are omitted and age/location filters run locally; this keeps
  the provider inside the board's allowed URL space.
- **Job contacts stay approved-only.** Job contact payloads (API, dashboard,
  MCP `get_job_contacts`/`find_job_hiring_managers`, and shortlist export) only
  include email addresses when the person is approved for outreach, the method
  is `publicly_published`/`provider_verified`/`domain_validated`, it is not
  `pattern_inference`, and suppression checks pass at read time. Inferred
  addresses never appear.
- **Application tracking is record-only.** Nothing sends email or submits an
  application. `record_application_contact` refuses inferred/suppressed/
  unapproved addresses for `contacted`, and duplicate `(application, person,
  channel)` outreach is refused by a unique constraint plus a service guard.
- **MCP approvals.** Consequential MCP tools (`start_job_discovery`,
  `enrich_job_company`, `update_application_status`, `export_shortlisted_jobs`)
  return an approval-required refusal unless called with `approved=true`.
  Read-only tools do not mutate state.
- **LLM remains opt-in.** Deterministic matching runs first; the optional local
  LLM only nudges a bounded amount above a score floor and never overrides
  disqualifiers or runs when disabled (default).

### Deployment

- Run behind TLS (reverse proxy or ingress).
- Keep PostgreSQL and SearXNG on a private network; only the web port and,
  if needed, the API port should be reachable.
- Do not run the API as root. The supplied Dockerfiles use a non-root user for
  the web image; the API image runs as root by default and should be changed
  for production.
- Back up the database; the evidence trail is the product.

### Job hunt report data

The report served by `GET /api/job-hunt` contains operator-specific job-search
data: a CV summary, third-party names/LinkedIn URLs, unverified email leads and
drafts. It is **not committed and not copied into the Docker image**: the API
reads `JOB_HUNT_DATA_PATH` when set, otherwise the git-ignored
`backend/app/data/firecrawl_job_hunt.json` (excluded via `backend/.dockerignore`),
and returns `404` when absent. Keep the file on a private volume; it is
file-based and not covered by database retention/suppression. The endpoint is
API-key protected when a key is configured. Drafts are never sent by the system.

SearXNG's `server.secret_key` is supplied by the `SEARXNG_SECRET` environment
variable and is not committed in `searxng/settings.yml`.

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
