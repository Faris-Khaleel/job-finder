# Implementation plan

Status as of 15 December 2026. "Done" means the code exists, is exercised by the
POC or a test, and is documented. Anything weaker is listed as partial.

## Phase 0 — Research and provider selection

**Goal:** choose a stack that can search and scrape without a paid API, and
know exactly what each provider does.

Deliverables:

- Source/docs review of Firecrawl Local, Firecrawl Cloud, UltraSearch, SearXNG,
  Crawl4AI, OpenLeads, OpenEnrich, KeeLead, Playwright.
- Live test of SearXNG search, including engine routing for people queries.
- Live test of Firecrawl Local `/v2/search` with the cloud disabled.

**Exit criteria:** a written, reproducible answer to "can this run without a
paid API?" and "is there a self-hosted UltraSearch?".

**Status: done.** Results in `docs/RESEARCH.md` and
`docs/PROVIDER_COMPARISON.md`. Key outcome: SearXNG is the search layer;
Firecrawl Local cannot search; UltraSearch has no self-hosted equivalent.

## Phase 1 — Ten-company proof of concept

**Goal:** measure the real yield, runtime, memory and cost on the ten named UAE
companies before building the full platform.

Deliverables:

- Seed: Tabby, Tamara, NymCard, Wio, Careem, Talabat, Property Finder, Bayut,
  Astra Tech, Justlife.
- Discovery, site enrichment, jobs, people, email enrichment, verification,
  scoring.
- Metrics: people per company, contacts with email, classification coverage,
  employment corroboration, jobs, runtime, peak RSS, paid cost.

**Exit criteria:** all ten runs complete or fail with a recorded reason; no
fabricated data; numbers written down including the failures.

**Status: done.** Results in `docs/POC_RESULTS.md`, raw output in
`docs/poc_results.json`. Three companies yielded no people; discovery seed
recall was zero. Both are reported, not hidden.

## Phase 2 — Platform backend

**Goal:** turn the POC scripts into a durable application.

Deliverables:

- Normalized schema (21 tables), Alembic migration.
- Provider interfaces with interchangeable implementations.
- DB-backed task queue with `SKIP LOCKED`, idempotency keys, retries, stale
  reclaim, cancellation.
- Seven idempotent pipeline stages covering the fourteen conceptual steps.
- REST API with review, suppression and approved-only export.
- CLI (`serve`, `worker`, `run`, `seed`, `status`).
- MCP server with ten tools.
- Unit/API tests.

**Exit criteria:** a company or campaign run can be started from CLI, API or
MCP; retries do not duplicate rows; export contains only approved, eligible,
non-suppressed people.

**Status: done.** 114 tests pass. See `docs/ARCHITECTURE.md` and
`docs/DATABASE_SCHEMA.md`.

## Phase 3 — Dashboard

**Goal:** an operator can run and review the system without curl.

Deliverables:

- Overview, Companies (+detail), People (+detail), Campaigns (+detail), Runs
  (+detail), Settings.
- Review/approve/reject, suppress, re-enrich, run campaign, cancel run.
- Evidence and score breakdown visible per record.
- Secure same-origin API proxy; API key never sent to the browser.
- Build and typecheck clean.

**Exit criteria:** every mutation available in the UI goes through the API; no
key in client bundles; `npm run build` succeeds.

**Status: done.** Build and typecheck pass, and every page was exercised in a
browser against the seeded POC API: no console errors, no table overflow, and
the person page explains its score from the stored breakdown.

## Phase 4 — Hardening

**Goal:** close the gaps that make a demo different from a system you can leave
running.

Work items:

- [x] SSRF guard on every scrape path, with tests.
- [x] Company-affiliation check for people discovery; false-positive regression
      tests (AstraZeneca vs Astra Tech, person named Tamara vs company Tamara).
- [x] Title taxonomy fix: "business development" is not engineering; "QA" does
      not match "Qatar".
- [x] Email classification ordering and export gate tests.
- [x] Idempotency and queue claim tests.
- [x] Description cleaning: reject markdown badges, image-only meta values and
      nav/footer copy instead of storing them.
- [x] Scheduled retention/purge job driven by `RETENTION_DAYS` and
      `freshness_expires_at` (worker tick + `leadforge purge`).
- [x] Campaign scheduler driven by `discovery_frequency`/`next_run_at`.
- [x] Inbound rate limiting (auth/RBAC remains single-operator `ADMIN_API_KEY`).
- [x] Browser end-to-end test (Playwright) for the review → approve → export flow.
- [x] Dependency audit in CI (`pip-audit`, `npm audit`), ruff, pytest, frontend build.
- [x] Structured logging with run/task/stage correlation IDs.
- [x] Metrics endpoint (Prometheus text) for counts, task states, provider spend.
- [x] Location-label aware same-name company rejection and Arabic city parsing.
- [x] Facilities/maintenance engineering titles no longer match engineering roles.
- [x] Campaign selection relevance floor; unselected people set `not_eligible`.
- [x] Description/HQ extraction improvements (JSON-LD, meta candidates, about paragraphs).
- [ ] Positive legal-name/domain company identity resolution beyond location labels.
- [ ] Shared rate-limit store if the API is scaled horizontally.
- [ ] Backoff/jitter tuning under real engine rate limits.

**Exit criteria:** no known high-severity issue in the threat model; retention
and cancellation are automatic; CI runs tests and audits.

**Status: partial.** The security-critical items are done; the operational
items are not.

## Phase 5 — Deployment

**Goal:** one command brings up a working stack.

Deliverables:

- Docker Compose: PostgreSQL, SearXNG, API, worker, web.
- Dockerfiles for backend and frontend (standalone Next.js output).
- `.env.example`, `.gitignore`, migrations on API start.
- Runbook: backup, upgrade, rotate keys.

**Exit criteria:** a clean machine can `cp .env.example .env`, start the stack,
seed, and open the dashboard.

**Status: code complete, not yet tested end-to-end from a clean machine.**
Firecrawl Local and Crawl4AI remain optional sidecars, not part of the default
compose.

## Phase 6 — Beyond the POC

Ranked by expected value:

1. **More discovery sources.** Job boards and directories as first-class
   `CompanyDiscoveryProvider`s; the current search-based discovery has zero
   seed recall, which is its main weakness.
2. **Company identity resolution.** Domain/geography/legal-name checks so
   same-name companies are not merged and foreign same-name companies are not
   attached. This is the highest-precision improvement available.
3. **People discovery beyond LinkedIn snippets.** Conference speaker pages,
   GitHub orgs, engineering blogs, press releases. All public, all evidenced.
4. **Multi-replica operations.** Rate limiting is process-local and campaign
   claiming uses row locks, but shared rate-limit counters, a central metrics
   stack and multi-operator auth/RBAC are still future work.
5. **Better email verification.** A paid verifier or a VPS with port 25 would
   move contacts from `domain_validated` to `provider_verified`; the interface
   is already there.
6. **Multi-user review workflow.** Assignments, comments, audit of who approved
   what. Requires auth first.
7. **Export adapters.** CSV/JSON exist; a CRM or outreach tool would consume the
   same approved-record contract.

## Non-goals

- Sending email or LinkedIn messages.
- Buying or selling contact lists.
- Scraping logged-in pages or bypassing CAPTCHAs.
- Inferring sensitive personal attributes.
- Being a real-time people index; this is evidence-based research, not a data
  broker.
