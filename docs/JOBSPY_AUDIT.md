# JobSpy audit, LeadForge gap analysis and implementation plan

Audit date: 17 December 2026. Scope: local clone `JobSpy/` (upstream
[`speedyapply/JobSpy`](https://github.com/speedyapply/JobSpy), not committed
here) alongside LeadForge at commit `77ca0bb`.

## Implementation status (17 December 2026)

All five phases are implemented and committed: JobSpy provider (robots-gated,
per-site isolation, Bayt-safe kwargs, local age/location filters), additive
schema/migration `b7c8d9e0f1a2`, normalization/dedupe, deterministic candidate
matching, job-contact ranking, application lifecycle/export, pipeline stages,
REST API, 14 new MCP tools with approval gates, worker maintenance, and the
Jobs/Applications dashboard. See `docs/JOBSPY_GUIDE.md` for configuration,
deployment, testing and limitations.

The limited live UAE PoC ran the four requested searches and wrote honest
per-query/per-site results to `docs/jobspy_poc_results.json` (summary:
`docs/JOBSPY_UAE_POC.md`). Observed: Bayt returned 25 UAE rows across 4/4
queries; LinkedIn and Indeed were robots-blocked with zero requests; Glassdoor
returned 0 rows with timeouts and a location error. The PoC also surfaced and
fixed two real bugs: Bayt's single-token location 404 → all-countries fallback
(now formatted as `City, UAE` plus a defensive location guard) and placeholder
company names raising during company creation (now skipped as missing).

Practical deviations from the plan below: consequential MCP tools are
`start_job_discovery`, `enrich_job_company`, `update_application_status` and
`export_shortlisted_jobs`; applications are unique per job (one application row
per canonical job); and the PoC file is named `docs/jobspy_poc_results.json`.

## 1. What JobSpy actually is

`python-jobspy` 1.5.0, MIT licensed (Copyright (c) 2023 Cullen Watson).
Dependencies pulled in: `requests`, `beautifulsoup4`, `pandas`, `pydantic`,
`curl_cffi`, `markdownify`.

| Question | Finding (from source + local probes) |
| --- | --- |
| Entry point | `jobspy.scrape_jobs(site_name, search_term, location, results_wanted, hours_old, country_indeed, proxies, fetch_description, ...)` returning a `pandas.DataFrame`. |
| Concurrency | One `ThreadPoolExecutor` over the requested sites. |
| Failure handling | Minimal. Per-site errors are attached to `DataFrame.attrs["errors"]` only for sites that return; a scraper raising propagates out of `executor.map` and can sink the whole call. No retry/backoff layer, no timeout wrapper, no cancellation. |
| Storage | None. No database, dedupe across runs, evidence, contacts, scoring or application tracking. |
| Rate limits | Per-scraper `delay` ranges between paginated requests; no shared limiter across calls. |
| Robots / ToS | JobSpy does not consult `robots.txt`. It uses browser impersonation (`curl_cffi`), optional proxies, and internal/undocumented board endpoints. |

### Site coverage and UAE relevance

| Site | JobSpy support | UAE relevant? | `robots.txt` check on the endpoints JobSpy calls | Verdict for LeadForge |
| --- | --- | --- | --- | --- |
| **Bayt** | Yes (country/city path handling) | Yes, UAE-focused board | Listing `/en/uae/jobs/<term>-jobs-in-<city>/?page=N` and detail pages allowed; `filters[...]` / `options[...]` query params are disallowed, so LeadForge must not pass `hours_old`, `job_type`, `is_remote`, `easy_apply` to Bayt and filter locally. | **Enabled by default for UAE discovery** when `JOBSPY_ENABLED=true`. |
| **LinkedIn** | Yes | Yes | `/jobs-guest/jobs/api/seeMoreJobPostings/search` and `/jobs/view/*` are disallowed for all agents. | Blocked by LeadForge's robots gate (default). |
| **Indeed** | Yes (`country_indeed="United Arab Emirates"`, `ae.indeed.com`) | Yes | JobSpy calls `https://apis.indeed.com/graphql`; `https://apis.indeed.com/robots.txt` is `Disallow: /`. Job detail pages are not fetched via search HTML. | Blocked by robots gate (default). |
| **Glassdoor** | Yes, but `Country` has no UAE; `domains` has no UAE domain | No native UAE site | `/graph` disallowed. | Unsupported for UAE; blocked by robots gate anyway. |
| **ZipRecruiter** | Yes | No (US/Canada) | `/jobs-search` / API disallowed for generic agents in probe. | Out of UAE scope; robots gate blocks. |
| **Naukri** | Yes | No (`naukri.com`, India only; Naukrigulf is separate and unsupported) | `/jobapi/v3/search`, `/jobapi/v4/job/*` allowed. | Technically allowed by robots but out of UAE scope; not in default UAE site list. |
| **Google Jobs** | Yes | n/a | `google.com/search?udm=8` disallowed for generic agents. | Blocked by robots gate; not in defaults. |
| **BDJobs / HelloWork / Seek** | Yes | No (Bangladesh / Japan-France / AU-NZ) | Not evaluated for UAE. | Not in default UAE site list. |

### Boards JobSpy does **not** support (evaluated separately)

| Source | Probe result | Decision |
| --- | --- | --- |
| GulfTalent | `robots.txt` present; direct jobs/search requests returned HTTP 403 Cloudflare challenge (`Just a moment...`). | Not integrated; no CAPTCHA bypass. Tracked as unsupported/blocked. |
| Naukrigulf | Connection/probe failed or Cloudflare-challenged (code 000). | Not integrated. |
| Dubizzle Jobs | `robots.txt` reachable; Jobs is a UAE property-classifieds vertical, not in JobSpy. | Not integrated; could be a separate provider only after a robots/ToS review. |
| Dubai Careers | Direct request failed (HTTP 000 / challenge page). | Not integrated. |
| Direct career pages | Already covered by LeadForge's existing `ATSJobDiscovery` (Greenhouse, Lever, Ashby, Pinpoint) and careers-page parser. | Keep existing provider. |

**Conclusion:** JobSpy is a useful *source adapter* for Bayt in the UAE under a
robots-respecting policy, and a convenient way to keep LinkedIn/Indeed/etc.
available behind an explicit, audited gate where their terms permit it. It is
not a discovery platform. LeadForge keeps its own provider boundary, retries,
timeouts, cancellation, rate limits, robots policy, normalization, dedupe,
evidence, contacts, scoring and application tracking. We depend on the pinned
PyPI package (`python-jobspy==1.5.0`) instead of copying its source; if a
patch is ever needed it will be documented as a pinned fork/patch.

## 2. LeadForge gap analysis

| Requirement | Current state at `77ca0bb` | Gap |
| --- | --- | --- |
| Job board search | Company-scoped ATS/careers only | No campaign-driven board search, no JobSpy adapter, no per-site provider isolation/health. |
| Job schema | `JobOpening`: title, department, location, url, source, posted_at, is_active, last_seen_at, raw | Missing provider, external id, board, description, city/country, workplace, employment type, seniority, salary/currency/interval, skills, experience, expires_at, relevance score/breakdown. No per-provider `JobSource` records. |
| Cross-provider dedupe | Only `(company_id, url)` unique | Same role on two boards creates two jobs; no title/location/company identity matcher; no source preservation. |
| Company resolution | `find_or_create_company` dedupes by domain then strict name for pending placeholders | Domain-bearing record never adopts an existing `pending-*.invalid` placeholder for the same exact name, creating avoidable duplicates. |
| Candidate profiles / CVs | None. Job hunt data is a read-only JSON report page. | No configurable profile, multiple CVs, skills/titles/locations/salary/exclusions/work authorization. |
| Job relevance scoring | Only person relevance scoring exists | No deterministic job↔candidate scoring, matching/missing skills, disqualifiers, reasons, recommended CV, optional semantic/LLM gate. |
| Job↔contact matching | Company people have contact relevance scores | No per-job contact role distinction (hiring manager vs internal recruiter vs agency) or stored job contacts. |
| Application tracking | None | No lifecycle statuses, events, notes, follow-up dates, CV version, application contacts or duplicate-application/outreach prevention. |
| Dashboard | Overview, Companies, People, Campaigns, Runs, Settings, Job hunt | No Jobs list/detail, no Applications pipeline, no job relevance on company page, Overview lacks job/application/follow-up metrics. |
| API / MCP | 10 MCP tools, company/person/run endpoints | None of the 14 requested job/candidate/application MCP tools exist; no job search/detail/match/contact/application/profile/export endpoints. |
| Automation | Scheduler creates runs for due campaigns; retention purge | No job-board discovery root stage, no job freshness expiry, no follow-up due tracking/digest, scheduled job discovery not wired. |
| Tests | 115 passing | No JobSpy, job normalization/dedupe, candidate scoring, contact-job scoring, application lifecycle or new API/MCP coverage. |

## 3. Design decisions

1. **Provider boundary.** Add `JobSearchProvider` / `JobSearchQuery` /
   `JobSearchResult` contracts beside the existing `JobDiscoveryProvider`.
   `JobSpyJobProvider` wraps the pinned package with:
   - one `scrape_jobs(site_name=[site], ...)` call per site, so one failing or
     blocked site cannot sink the others;
   - per-site `RateLimiter`, settings-driven timeout, retries with exponential
     backoff, cancellation checks and a worker-thread timeout;
   - a robots gate (`providers/scraping.py` shared `RobotsCache`) checking the
     exact endpoint pattern each site will call; disallowed sites are recorded
     as blocked and never requested;
   - per-site `ProviderUsage` rows (`operation="search_<site>"`) for
     requests/failures/latency/cost; and health reporting;
   - Bayt special case: do not pass filter/sort query parameters (disallowed by
     Bayt robots), filter by age locally afterwards.
2. **Schema — extend, don't rewrite.** Extend `JobOpening` with nullable/defaulted
   columns and add tables:
   `job_sources`, `job_matches`, `job_contacts`, `candidate_profiles`,
   `candidate_cvs`, `job_applications`, `application_events`,
   `application_contacts`. Add campaign columns `job_boards`,
   `jobs_per_query`, `job_age_hours`. All new columns are nullable or have
   defaults; migration is additive and reversible.
3. **Normalization & dedupe.** Keep canonical `JobOpening` plus one
   `JobSource` per provider record. Match order: exact URL/source record →
   provider+external id → same company + normalized exact title + compatible
   location while active/recent. Never strip seniority from titles; never merge
   different titles or different known cities; inactive old roles are not
   merged with fresh postings.
4. **Company resolution.** Derive a domain only from non-aggregator company
   URLs; reuse `find_or_create_company`, extending it to promote an exact-name
   `pending-*.invalid` placeholder when a domain is first learned (never
   merging two distinct real domains). Attach discovered companies to the
   campaign.
5. **Candidate scoring.** Deterministic hybrid score 0–100 across title/role
   alignment, skills overlap, experience/seniority, location/workplace/work
   authorization, industry/salary preferences, lexical semantic similarity
   (rapidfuzz, no network) and hard disqualifiers. Output includes matching
   skills, missing skills, per-component scores, reasons and recommended CV.
   Optional local LLM adjustment (`OLLAMA_ENABLED=true`) is off by default,
   runs only after deterministic scoring and only above a score floor.
6. **Application lifecycle.** Statuses: `discovered`, `shortlisted`,
   `not_relevant`, `ready_to_apply`, `applied`, `contacted_recruiter`,
   `follow_up_required`, `interview_scheduled`, `rejected`, `offer_received`,
   `closed`, `expired`. Validated transitions, append-only events, unique
   application per job/profile (and a dedupe key for profile-less records),
   unique application-contact pair with duplicate-outreach refusal, follow-up
   dates and due queries. Nothing is ever sent or submitted automatically.
7. **MCP approvals.** New consequential tools (`start_job_discovery`,
   `enrich_job_company`, `find_job_hiring_managers` with discovery,
   `update_application_status`) require `approved=true` and return a clear
   refusal otherwise. Read-only tools do not mutate. Existing tools keep
   working.

## 4. Phased implementation

- **Phase 1 — JobSpy audit + adapter:** this document, pinned
  `python-jobspy==1.5.0`, config flags, robots helper, `JobSpyJobProvider`,
  provider registration/health, tests.
- **Phase 2 — Schema & services:** columns/tables + Alembic migration,
  normalization/dedupe/company resolution, candidate profile/CV scoring,
  job-contact scoring, application lifecycle/freshness/export helpers, tests.
- **Phase 3 — Pipeline, API, MCP, automation:** `discover_job_listings` and
  `score_jobs` stages, campaign fields, `/api/jobs*`, `/api/candidate-profiles*`,
  `/api/applications*`, overview extensions, 14 MCP tools with approval gates,
  scheduler/worker freshness + follow-up support, tests.
- **Phase 4 — Dashboard:** Jobs list/detail, Applications pipeline, Overview
  metrics, campaign board fields, company jobs enrichment; typecheck/build.
- **Phase 5 — Real PoC + docs:** limited live UAE JobSpy run
  (QA Automation Engineer Dubai; SDET UAE; Software Engineer Abu Dhabi;
  Python Developer Dubai), honest per-provider results saved to
  `docs/jobspy_poc_results.json`, update API/schema/architecture/provider
  comparison/configuration/deployment/testing/limitations/licensing docs and
  `TASKS.md`.

Exit criteria per phase: tests + ruff (backend), `tsc --noEmit` + `npm run
build` where frontend changes, regression review on existing invariants
(inferred emails never exported, suppression at read time, no sending,
no robots/CAPTCHA bypass), docs updated, commit.
