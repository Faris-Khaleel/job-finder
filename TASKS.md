# Tasks

Status: 15 December 2026. Checked items are implemented **and** exercised by a
test or the POC.

## Done

### Research

- [x] Source/docs review: Firecrawl Local, Firecrawl Cloud, UltraSearch,
      SearXNG, Crawl4AI, OpenLeads, OpenEnrich, KeeLead, Playwright.
- [x] Verify Firecrawl Local search is cloud-only (`501 CLOUD_ONLY`).
- [x] Verify UltraSearch has no self-hosted equivalent.
- [x] Live-test SearXNG JSON search and engine routing for people queries.
- [x] Write `docs/RESEARCH.md` and `docs/PROVIDER_COMPARISON.md`.

### Backend

- [x] Config with safe defaults; paid providers require key + flag.
- [x] 21-table schema, UUID keys, JSON columns, Alembic migration.
- [x] Domain dedupe, person dedupe by profile URL then name+company.
- [x] Provider interfaces: search, scraping, discovery, people, email, jobs,
      LLM.
- [x] SearXNG search provider with engine override.
- [x] Native scraper (httpx + trafilatura), Firecrawl Local, Crawl4AI,
      Playwright adapters.
- [x] Robots.txt cache and per-host rate limiting.
- [x] SSRF guard on every scrape path (loopback/private/metadata blocked).
- [x] Company site enrichment: domain, industry, HQ, careers, LinkedIn,
      locations, evidence.
- [x] Jobs: Greenhouse, Lever, Ashby, Pinpoint, generic careers page.
- [x] People: team pages + search snippets, bidi stripping, company
      corroboration, job/company URL rejection.
- [x] Email: published addresses, pattern inference, role-inbox separation.
- [x] Verification: syntax, disposable, DNS, MX, optional SMTP, catch-all,
      ordered classification merge.
- [x] Scoring 0–100 with 30/25/20/15/10 defaults, custom weights normalised,
      breakdown stored as evidence, hiring influence confirmed vs inferred.
- [x] DB-backed queue: `FOR UPDATE SKIP LOCKED`, idempotency keys, retries,
      stale reclaim, cooperative cancel.
- [x] Seven idempotent stages covering the fourteen conceptual steps.
- [x] REST API: overview, companies, people, campaigns, runs, settings,
      providers, suppressions, approved-only export (JSON/CSV).
- [x] CLI: `serve`, `worker`, `run`, `seed`, `status`.
- [x] MCP server with ten tools (SDK 2.x).
- [x] Dashboard pages: Overview, Companies, Company detail, People, Person
      detail, Campaigns, Campaign detail, Runs, Run detail, Settings.
- [x] Same-origin API proxy; no API key in the browser.
- [x] Visual QA against the seeded POC API: every page screenshotted, console
      clean, tables no longer overflow at 1000 px, compact icon rail below
      1180 px, fonts self-hosted via `next/font`.
- [x] Tests: normalize, titles, scoring, email, people/affiliation, dedupe,
      queue idempotency, export gate, API smoke, SSRF,
      description cleaning, score-breakdown decoding. **72 passing.**
- [x] Ten-company POC with metrics; raw JSON committed.
- [x] Dockerfiles, Compose (postgres, searxng, api, worker, web), `.env.example`,
      `.gitignore`.

### Data-quality fixes found by the POC

- [x] People query rewrite: plain language + `yahoo` engine; `site:` removed.
- [x] Bidi marks stripped from names.
- [x] LinkedIn company/job URLs rejected as people.
- [x] Person named like the company rejected (Tamara the person ≠ Tamara the
      company).
- [x] Full-company-token affiliation check; "AstraZeneca"/"Astra Polymers" no
      longer attach to Astra Tech.
- [x] "QA" no longer matches "Qatar"; "business development" no longer
      classifies as engineering.
- [x] Name-only companies dedupe against `pending-*.invalid` placeholders.
- [x] Accented names transliterate for email patterns and title matching.
- [x] Company descriptions: markdown badges, image links and nav/footer copy
      are rejected instead of stored; no whole-page-text fallback.
- [x] Truncated search titles lose their trailing ellipsis before storage.
- [x] Score breakdowns are stored as JSON (and legacy `str(dict)` rows are
      still decoded), so the dashboard can always explain a score.

## In progress / next

### Correctness

- [ ] **Company identity resolution beyond name matching.** The POC's residual
      false positives are same-name companies in another country (Astra Tech
      Sweden/UK vs UAE). Needs domain/geography/legal-name evidence, not a
      looser name check.
- [ ] **Discovery recall.** Search-based company discovery found none of the
      ten seed companies (`seed_recall = 0.0`). Replace or supplement with
      directory/job-board providers.
- [ ] **Tamara, Property Finder and Justlife people yield.** All three returned
      zero contacts in the final run. The query shape works for other companies;
      investigate whether their profiles are indexed differently, whether the
      name collides with a common first name (Tamara), or whether the snippet
      rarely names the employer.
- [ ] Separate facilities "engineering" titles from software engineering
      (e.g. "Engineering and Maintenance Manager").
- [ ] Score should influence campaign selection more strongly; low-relevance
      affiliations are currently attached when a company has few people.

### Operations

- [ ] Scheduled retention/purge job using `RETENTION_DAYS` and
      `freshness_expires_at`.
- [ ] Campaign scheduler consuming `discovery_frequency`/`next_run_at`.
- [ ] Inbound API rate limiting; auth/RBAC if more than one operator.
- [ ] Prometheus metrics endpoint and structured logs with run/task IDs.
- [ ] Browser end-to-end test: review → approve → export.
- [ ] CI: tests, ruff, `pip-audit`, `npm audit`, frontend build.
- [ ] Test Docker Compose from a clean machine (only build/typecheck verified
      so far).

### Coverage

- [ ] **Company description coverage.** Rejecting junk leaves 2 of 10 POC
      companies with a description. Extract from the about page, JSON-LD or
      OpenGraph (in that order) rather than falling back to page text.

### Nice to have

- [ ] More people sources: conference speakers, GitHub orgs, engineering blogs,
      press releases.
- [ ] Paid verifier path exercised (Hunter) with a test key.
- [ ] Export adapters for a CRM/outreach tool (same approved-record contract).
- [ ] LLM-assisted extraction behind Ollama, still evidence-first.
- [ ] Better UAE geography extraction from profile snippets.

## Deviations from the original brief

| Brief | Implementation | Why |
| --- | --- | --- |
| 14-stage pipeline | 7 idempotent task types covering the 14 steps | Several steps share one scrape/transaction; splitting adds queue round-trips without recoverability. Mapping is explicit in `docs/ARCHITECTURE.md`. |
| ~20 tables | 21 tables | Added `contact_verifications` and `campaign_companies` for auditability. |
| Redis if needed | No Redis | PostgreSQL `SKIP LOCKED` already provides atomic claims. |
| Search providers incl. Firecrawl | SearXNG only for search | Firecrawl Local cannot search; cloud is paid and off by default. |
| UltraSearch | Not integrated | No self-hosted equivalent; cloud-only. |
| OpenLeads/OpenEnrich/KeeLead | Evaluated, not integrated | Maturity/licence/architecture mismatch; logic reimplemented. |

## Known issues

- `docs/poc_results.json` `employment_precision_proxy` is derived from the same
  company-name check used for filtering, so it is **not independent
  verification**. Treat it as "affiliation string present", not ground truth.
- Astra Tech still has three contacts, at least one of which ("Greater
  Gothenburg") is likely a Swedish medical-device namesake. Reported in
  `docs/POC_RESULTS.md`; fixing it needs identity resolution, not a name rule.
- SMTP verification cannot run from the development network (port 25 blocked).
  All POC emails are `domain_validated`, not mailbox-verified.
- `.env` is not created; copy `.env.example` before running Compose.
