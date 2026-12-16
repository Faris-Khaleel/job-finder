# Architecture

LeadForge is a modular monolith: one Python package, one PostgreSQL database,
one queue table, a Next.js dashboard and an MCP server that share the same
service layer. There is no message broker and no microservice mesh.

## Component map

```
                    ┌─────────────────────────────┐
   SearXNG ────────►│  discovery providers        │
   ATS APIs ───────►│  (search, jobs, people)     │
   Company sites ──►│  scraping providers         │──► evidence + entities
                    └──────────────┬──────────────┘
                                   │
                        ┌──────────▼──────────┐
                        │  normalise / dedupe │
                        └──────────┬──────────┘
                                   │
                        ┌──────────▼──────────┐
                        │  PostgreSQL         │
                        │  21 tables          │
                        └──────────┬──────────┘
                                   │
              ┌────────────────────┼────────────────────┐
              │                    │                    │
        FastAPI REST        Next.js dashboard     MCP server
        (app/api)           (frontend/)           (app/mcp_server.py)
```

Everything that talks to the outside world implements an interface in
`app/providers/base.py`:

| Interface | Default implementation | Alternates |
| --- | --- | --- |
| `SearchProvider` | `SearXNGSearchProvider` | — |
| `ScrapingProvider` | `NativeScrapingProvider` (httpx + trafilatura) | Firecrawl Local, Crawl4AI, Playwright |
| `CompanyDiscoveryProvider` | `SearchEngineCompanyDiscovery`, `SeedCompanyDiscovery` | — |
| `PeopleDiscoveryProvider` | company site pages, search-profile snippets | — |
| `ContactEnrichmentProvider` | public site emails, pattern inference | — |
| `ContactVerificationProvider` | `LocalEmailVerifier` (syntax, DNS/MX, optional SMTP) | Hunter |
| `JobDiscoveryProvider` | `ATSJobDiscovery` (Greenhouse, Lever, Ashby, Pinpoint, careers page) | — |
| `LLMProvider` | `OllamaProvider` (optional, disabled) | — |

`ProviderBundle` (`app/pipeline/context.py`) decides which implementation is
active from settings and records every call in `provider_usage` in its own
session, so a rolled-back stage never loses cost accounting.

## Data flow

1. **Seed or discover companies.** `leadforge seed` inserts the ten POC
   companies; a campaign discovery run searches for more.
2. **Fetch the company site.** Homepage plus about/team/careers pages are
   selected by `app/services/site.py`, respecting `robots.txt` and per-host
   rate limits.
3. **Enrich the company.** Domain, industry, HQ, employee range, careers URL,
   LinkedIn URL, locations and sources are extracted and written as evidence.
4. **Discover jobs.** ATS feeds first, careers page second. Each job gets a
   department; the aggregate becomes a hiring signal.
5. **Discover people.** Team/leadership pages and public profile snippets.
   Results must name the company in the title or snippet, with the person's own
   name removed first so "Tamara" the person is not "Tamara" the company.
6. **Enrich contacts.** Published emails on the company site, then pattern
   inference. Role inboxes (`info@`, `careers@`) are company channels, not
   people.
7. **Verify contacts.** Syntax → disposable/role check → DNS → MX → optional
   SMTP RCPT probe → catch-all detection. Classification only moves up when a
   check actually passes.
8. **Score and select.** 0–100 relevance per person; the top N per company are
   attached to the campaign as candidates.
9. **Review.** A human approves or rejects. Approval is the only path to
   `outreach_status = approved`.
10. **Export.** JSON or CSV, approved records only, suppression checked at read
    time.

## Pipeline stages

The requirement described fourteen conceptual steps. The implementation
collapses them into **seven idempotent task types**, because several steps share
one scrape and one database transaction and splitting them would add queue
round-trips without adding recoverability. The mapping is explicit:

| Task stage | Conceptual steps covered |
| --- | --- |
| `discover_companies` | query formulation, search, candidate extraction, domain normalisation, dedupe, campaign attachment |
| `enrich_company` | site fetch, page selection, metadata extraction, location extraction, evidence write, careers/ATS detection |
| `discover_jobs` | ATS detection, feed fetch, job parsing, department mapping, hiring-signal aggregation |
| `discover_people` | team-page parsing, search-profile queries, affiliation check, profile dedupe, employment rows |
| `enrich_contacts` | published-email extraction, pattern inference, role-inbox separation, contact dedupe |
| `verify_contacts` | syntax, disposable domain, DNS, MX, SMTP probe, catch-all, classification merge |
| `score_contacts` | context assembly, weighted scoring, ranking, campaign selection with a relevance floor |

Each stage:

- reads its inputs from the database, not from the previous function's memory;
- writes evidence rows with source URL and confidence;
- enqueues follow-up tasks with deterministic idempotency keys;
- can run alone (`leadforge run --start-stage discover_people`);
- can be retried without creating duplicates.

### Company identity and geography

- A profile is accepted only if its title or snippet names the company (full
  company tokens, minus the person's own name). A person whose first name is the
  company name (e.g. "Tamara") is rejected.
- Same-name companies elsewhere are rejected when the snippet carries an
  explicit LinkedIn location label (`Location:`, `Plats:`, `الموقع:` and other
  locales) that maps outside the UAE and the profile does not mention the UAE.
  Free-text bios that mention foreign offices ("teams located in Berlin and New
  York") are not treated as locations. This catches Astra Tech Sweden's
  "Greater Gothenburg" profile without a looser name check.
- Arabic city names (دبي، أبو ظبي، الدوحة …) and labelled locations are parsed
  into `location_city` / `location_country`; an unrecognised labelled place is
  kept as the country when the gazetteer knows it.
- Company HQ: JSON-LD `address` first, then explicit "headquartered in X" /
  "based in X" evidence, then the most frequently mentioned UAE city. Scanning
  the whole page for the first city name used to report offices or footers as HQ.
- Titles truncated by the search engine lose a trailing ellipsis, a dangling
  "at"/"@" and an unclosed parenthetical before storage.
- Facilities/plant/maintenance engineering titles are classified `other`; they
  are not software engineering and no longer match engineering target titles.
- Company descriptions come from the first source that reads as prose: meta
  tags (all candidates), then JSON-LD `Organization.description`, then the
  about/home page paragraphs. Markdown badges, image links, app-store CTAs and
  nav/footer copy are rejected. A missing description stays missing.

### Campaign selection floor

`score_contacts` drops people below the relevance floor before selecting
top-N (`MIN_RELEVANCE_SCORE`, default 35; a campaign can override it in
`scoring_config.min_relevance_score`; Settings can override globally). People
not selected are set to `outreach_status = not_eligible`; suppression is never
touched. This stops low-relevance affiliations being attached to a campaign just
because a company has few people.

### Queue semantics

`discovery_tasks` is the queue. A worker claims one row with
`SELECT ... FOR UPDATE SKIP LOCKED` on PostgreSQL (plain select on SQLite),
sets `status=running`, increments `attempts`, and commits. On failure the task
returns to `pending` with exponential backoff until `max_attempts`; then it is
`failed` and the run records the error. `reclaim_stale_tasks` returns tasks
locked for more than 15 minutes to the queue. `cancel_requested` on the run
makes workers skip remaining tasks.

Idempotency key: `{run_id}:{stage}:{company_id or 'root'}` unless a caller
supplies a narrower key. `enqueue_task` returns the existing row instead of
creating a second one, which is what makes retries safe.

## Scoring

`score_person` returns a 0–100 total and the component breakdown stored in
`evidence` for audit:

| Component | Default weight | Signal |
| --- | --- | --- |
| Department | 30 | QA/engineering/integration/HR fit |
| Seniority | 25 | C-level, VP, director, head, manager, lead, IC |
| Employment | 20 | strength of current-employment evidence |
| Geography | 15 | UAE city/country match |
| Hiring | 10 | open roles in the same department |

Weights are normalised to sum to 100, so an operator can enter any positive
numbers. A campaign can override weights in `scoring_config`; otherwise the
database override from Settings applies; otherwise the defaults do.

`hiring_influence` is `confirmed` only when the person is a people manager in a
target department **and** the company has an open role in that same department.
Everything else is `inferred`. This is displayed verbatim in the UI.

## Scheduling, retention and observability

- **Campaign scheduler.** On each worker maintenance tick
  (`WORKER_MAINTENANCE_SECONDS`, default 60 s) `schedule_due_campaigns` checks
  active campaigns with a non-manual `discovery_frequency` (`hourly`, `daily`,
  `weekly`, `monthly`). A campaign is due when `next_run_at` has passed, or on
  first sight when it has never run or its last run is older than the interval.
  A due campaign gets a run created with `triggered_by=scheduler` and its
  `next_run_at` advances by one interval. `discover_companies` runs companies
  already attached to the campaign (`campaign_companies`) and skips search
  discovery when any are attached, so a curated campaign never fills up with
  job-board/listicle domains returned by search.
- **Retention.** See `docs/SECURITY.md` for the exact purge policy. People get
  `freshness_expires_at` when discovered; companies get it on enrichment. The
  worker tick calls `purge_expired`; `leadforge purge [--dry-run]` runs it
  manually. Approved records survive freshness expiry until the hard
  `RETENTION_DAYS` ceiling; suppressed people are exempt from the short
  freshness purge but are deleted at the hard retention ceiling, while the
  `SuppressionEntry` keeps blocking rediscovery/export.
- **Rate limiting.** In-process sliding window on `/api/*` except
  `/api/health` (see `docs/API.md`).
- **Metrics.** `GET /metrics` (API-key protected when configured) renders Prometheus text from database gauges
  (counts of companies, people, approved people, task states, provider
  requests/cost) and in-process HTTP counters. No PII.
- **Structured logs.** `app/logging_config.py` emits one JSON object per line
  with `run_id`, `task_id` and `stage` contextvars bound around task execution.

## Contact classification

Ordered, strongest first:

```
publicly_published > provider_verified > domain_validated > catch_all > inferred > unverified > invalid
```

- `publicly_published`: the address appeared on a public page.
- `provider_verified`: a paid provider confirmed the mailbox.
- `domain_validated`: the domain has a working MX record. **This does not prove
  the mailbox exists or belongs to the person.**
- `catch_all`: the domain accepts any local part; never exportable.
- `inferred`: generated from a name pattern; internal only.
- `unverified` / `invalid`: exactly what they say.

The API never upgrades a classification because a person was approved. The
approval gate requires an eligible, non-catch-all contact.

## Web layer

Next.js App Router, server components, no client-side data fetching for reads.
The browser never sees the API key: server components call
`LEADFORGE_API_URL` with `X-API-Key`, and browser writes go through
`/api/proxy/[...path]`, which forwards to FastAPI with the key injected
server-side. The proxy is same-origin, which also avoids CORS in production.

Pages: Overview, Companies (+detail), People (+detail), Campaigns (+detail),
Runs (+detail), Settings.

## MCP

`app/mcp_server.py` exposes ten tools over the MCP SDK 2.x
(`mcp.server.mcpserver.MCPServer`; the older `FastMCP` name no longer exists).
Tools are thin wrappers over the same queries as the REST API. `suppress` and
`start_discovery` are the only mutating tools; neither sends messages.

## Failure handling

- **Provider failure**: scraping falls back through the configured chain; the
  stage records thin/blocked content instead of inventing fields.
- **Search failure**: people discovery returns fewer people; the run completes
  with counters, not a fabricated contact.
- **Database failure**: the task retry loop handles transient errors; evidence
  and usage rows are written in the stage transaction (usage in its own).
- **Cancellation**: cooperative, checked before each task.
- **Observability**: `discovery_tasks.result`, `provider_usage`, and run
  `stats.by_stage` give per-stage counters, latency and cost.

## Deployment

`docker-compose.yml` runs PostgreSQL, SearXNG, API, worker and web. The API runs
Alembic on start; the worker waits for the database health check. Firecrawl
Local and Crawl4AI are optional sidecars: they are not in the default compose
because they are heavyweight and not required for a working install.

## Deliberate trade-offs

- **Sync SQLAlchemy, not async.** The workload is I/O-bound through httpx and
  the queue is small; sync sessions keep the pipeline simple and debuggable.
  Workers scale horizontally with `SKIP LOCKED`.
- **No Redis.** PostgreSQL already provides atomic claim semantics; adding
  Redis would add an operational dependency without a capability we need.
- **No vector store.** Matching is deterministic and explainable; an embedding
  index would make "why is this person here" harder to answer.
- **No automatic sending.** Out of scope by design. The system stops at an
  approved, exported record.
