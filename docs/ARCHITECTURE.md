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
                        │  29 tables          │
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
| `JobSearchProvider` | — | `JobSpyJobProvider` (robots-gated, per-site isolated; pinned `python-jobspy==1.5.0`) |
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
5. **Discover job board listings.** Campaign search terms/locations/boards go
   through `JobSpyJobProvider` (robots pre-check, per-site isolation, rate
   limits, retries/timeout/cancel, age/location filters). Each provider row is
   preserved as a `JobSource`; canonical roles are deduped across providers
   without merging distinct titles or cities.
6. **Score jobs and rank job contacts.** Deterministic candidate matching
   (`JobMatch`) explains skills, experience, location, salary, lexical
   similarity, disqualifiers and recommended CV. Per-job contacts (`JobContact`)
   distinguish hiring managers, internal/agency recruiters and employees.
   Newly discovered companies can enqueue company enrichment. When
   `CV_TAILORING_ENABLED=true`, scoring also enqueues `tailor_cvs` for passing
   jobs.
7. **Discover people.** Team/leadership pages and public profile snippets.
   Results must name the company in the title or snippet, with the person's own
   name removed first so "Tamara" the person is not "Tamara" the company.
8. **Enrich contacts.** Published emails on the company site, then pattern
   inference. Role inboxes (`info@`, `careers@`) are company channels, not
   people.
9. **Verify contacts.** Syntax → disposable/role check → DNS → MX → optional
   SMTP RCPT probe → catch-all detection. Classification only moves up when a
   check actually passes.
10. **Score and select.** 0–100 relevance per person; the top N per company are
    attached to the campaign as candidates.
11. **Review.** A human approves or rejects. Approval is the only path to
    `outreach_status = approved`.
12. **Export and track.** JSON or CSV, approved records only, suppression
    checked at read time. Applications move through validated lifecycle
    statuses with append-only events, follow-up dates and duplicate-outreach
    refusal; nothing is sent or submitted automatically.

## Pipeline stages

The requirement described fourteen conceptual steps. The implementation
collapses them into **twelve idempotent task types**, because several steps
share one scrape and one database transaction and splitting them would add
queue round-trips without adding recoverability. The mapping is explicit:

| Task stage | Conceptual steps covered |
| --- | --- |
| `discover_companies` | query formulation, search, candidate extraction, domain normalisation, dedupe, campaign attachment |
| `enrich_company` | site fetch, page selection, metadata extraction, location extraction, evidence write, careers/ATS detection |
| `discover_jobs` | ATS detection, feed fetch, job parsing, department mapping, hiring-signal aggregation |
| `discover_people` | team-page parsing, search-profile queries, affiliation check, profile dedupe, employment rows |
| `enrich_contacts` | published-email extraction, pattern inference, role-inbox separation, contact dedupe |
| `verify_contacts` | syntax, disposable domain, DNS, MX, SMTP probe, catch-all, classification merge |
| `score_contacts` | context assembly, weighted scoring, ranking, campaign selection with a relevance floor |
| `discover_job_listings` | campaign search plan, robots-gated JobSpy search, source normalization/dedupe, campaign attachment, scoring/enrichment follow-ups |
| `score_jobs` | deterministic job matching per active candidate profile, relevance refresh, job-contact follow-up, optional tailored-CV follow-up |
| `score_job_contacts` | per-job contact role classification and relevance ranking for campaign jobs |
| `tailor_cvs` | deterministic fact-gated per-job CV Markdown → PDF for passing jobs when `CV_TAILORING_ENABLED=true` |
| `expire_jobs` | freshness expiry for jobs/sources and pre-application expiry for inactive jobs |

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

### Job ↔ candidate matching

`score_job_for_profile` scores each active job 0–100 with weighted components:
title/role (22), skills (28), experience/seniority (14), location/workplace
(16), industry (6), salary (6) and deterministic lexical similarity (8). Only
applicable components are normalised, so an empty profile never receives a fake
neutral score. Hard disqualifiers (inactive/expired posting, excluded
title/keyword/company, sponsorship conflict, inactive profile) force failure.
Each result stores matching/missing skills, reasons, per-component breakdown and
a recommended CV chosen by role/keyword/skill overlap. Optional local LLM
adjustment runs only after deterministic scoring, only above
`CANDIDATE_LLM_SCORE_FLOOR`, only when `CANDIDATE_LLM_ENABLED` and
`OLLAMA_ENABLED` are true, and is clamped to ±`CANDIDATE_LLM_MAX_ADJUSTMENT`.

### Tailored job CVs

`JobCV` stores one tailored CV per `(job, profile)`. The only source of facts is
the profile's base CV Markdown (`CandidateCV.content_md`, imported with
`leadforge import-cv`). `tailor_markdown` deterministically reorders existing
Work Experience/Projects bullets toward matched job terms, bolds matched terms,
and appends a fact-derived "Directly relevant to <job title> at <company>"
line to the Professional Summary. Job-description terms not supported by the
base CV are listed in `missing_keywords` and never inserted. Optional Ollama
rewrite of the summary is used only if it passes the same gate; otherwise the
deterministic result is kept and `fact_check.llm_rejected` records why.

The fact gate (`fact_check`) must pass before a PDF is written: no new numbers,
every Work Experience/Projects bullet verbatim from the base CV, every skill
in the tailored CV present in the base skill universe, and unchanged headings.
Terms quoted only in the deterministic focus sentence (for example `SDET` in
the job title) are not treated as candidate claims. `description_source`
honestly records whether the tailoring used `job_description`,
`short_description` (<150 characters) or `title_only`; `fact_check` stores base
and description hashes so stale rows regenerate when either changes. PDFs are
rendered with Playwright Chromium under `CV_OUTPUT_DIR` (default
`backend/app/data/cvs/`, gitignored). `POST /api/jobs/{id}/tailored-cv` works on
demand for any job; `stage_tailor_cvs` runs automatically only when
`CV_TAILORING_ENABLED=true`.

### Job contacts and applications

`JobContact` ranks people already tied to the job's company by role
(hiring manager, internal recruiter, agency recruiter, employee, other),
department, seniority and contactability. The API/MCP/dashboard only expose
approved, exportable, non-suppressed contact emails; inferred addresses never
appear. `JobApplication` has one row per job with validated status transitions,
append-only `ApplicationEvent` rows, CV/notes/follow-up fields and unique
`(application_id, person_id, channel)` outreach rows. Due follow-ups move to
`follow_up_required` during maintenance; duplicates are refused; nothing is
sent or submitted.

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
- **Maintenance tick.** The worker also calls `run_maintenance`: deactivates
  stale/expired jobs and sources (freshness window), expires pre-application
  rows for inactive jobs, moves due applied/contacted/interview applications to
  `follow_up_required`, and stores a summary in
  `app_settings["maintenance:last_run"]`. It is idempotent and safe to retry.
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

Pages: Overview, Approvals, Jobs (+detail with manual URL intake,
qualification explanation, provenance, lifecycle and repost badge),
Applications (+detail, approval decision panel), Schedules (+watchlist),
Providers, Analytics, Companies (+detail), People (+detail), Campaigns
(+detail), Runs (+detail with execution logs and audit events), Settings
(profile eligibility facts, re-score, automation policy/kill switch), Job hunt.

## Job platform POC (qualification v2, approval queue, schedules)

The POC turns the job side of LeadForge into a verified pipeline ending at a
human approval queue. **No outbound submission, email, message or autopilot
execution path exists.** The only side effect of approval is a locked human
decision plus manual-handoff metadata.

### Discovery and extraction

- ATS adapters: Greenhouse, Lever, Ashby, Pinpoint plus Workable,
  SmartRecruiters, Teamtailor, Recruitee and BambooHR. Greenhouse/Lever/Ashby
  records carry descriptions, apply URLs and posted dates where the source
  publishes them; missing fields stay `None`.
- Workday and Oracle are URL-detection-only; they are handled through manual
  URL intake (`POST /api/jobs/intake`), which also supports any public job page
  or job-board URL.
- Generic schema.org `JobPosting` JSON-LD parser and RSS/Atom/JSON feed adapter
  (`app/providers/jobs_feeds.py`). Manual intake and feeds share the canonical
  `ingest_job_record` path and its dedupe rules; every fetch hop passes the
  public-URL guard and respects `robots.txt` when enabled.
- Identification: `job_openings.fingerprint` = company + normalised title +
  city; `content_hash` covers structured fields and description; reposts link
  to a prior closed/expired posting with the same fingerprint within 180 days.
  Missing-field placeholders are never guessed.
- Lifecycle: append-only `job_lifecycle_events` (`seen`, `verified`, `closed`,
  `reopened`, `reposted`, `expired`, `manual_intake`). Absence from a fully
  successful feed/ATS poll increments `job_sources.missing_polls`; the source
  becomes `missing` and the canonical job closes only after the threshold and
  only when no other active source remains. Incomplete/failed polls never age
  or close jobs. A 404/410 marks the source `gone` and closes the job if nothing
  else is active. Routine unchanged polls update timestamps without flooding
  events.
- Per-field provenance is append-only in `job_field_evidence`; every
  non-empty canonical field from a source is recorded with source URL,
  extractor, confidence and timestamp. Descriptions under 200 chars are flagged
  `description_insufficient`; backfill only fills/extends a description and
  records field evidence.

### Scheduling and reliability

- Default Asia/Dubai schedules: `Job discovery` every 3 hours (anchored
  00:00), `Priority company poll` hourly (company watchlist), `Expired cleanup`
  daily at 02:00. Recurrences support anchored/rolling intervals (5–1440 min)
  and daily `HH:MM`.
- Slots are stored in UTC and runs carry `(schedule_id, scheduled_for)` with a
  unique constraint; `schedule_due_runs` never fires a schedule that already
  has a pending/running run, skips missed slots without a catch-up storm and is
  idempotent on re-run. Pause/resume/edit and manual `run-now` are supported.
- `provider_state` stores per-provider success/failure streaks; three
  consecutive failures open a 15-minute circuit breaker queued by discovery.
  Blocked boards (robots/errors) are reported in scheduled-discovery task stats
  and surfaced on `/providers`.
- `automation_policy` holds the default-approval mode, caps, autopilot flag
  (off), timezone and global `emergency_stop`. While stopped, automated stages
  and schedule run creation are refused. Every policy/stop/resume change is
  audited.

### Qualification v2

`app/services/qualification.py` is deterministic:

1. A mandatory nine-rule eligibility gate produces `pass`/`fail`/`needs_review`
   per rule with the profile fact and a quoted posting evidence snippet:
   `posting_open_and_fresh`, `work_authorization`, `sponsorship`,
   `clearance_licenses`, `mandatory_language`, `location_work_mode`,
   `authorization_recorded`, `not_already_applied`, `policy_signals`. Any
   `fail` makes the match `ineligible`; otherwise any `needs_review` makes it
   `needs_review`; else `eligible`. The LLM can never change these rules.
2. Weighted scoring: skills 30, experience 25, seniority 15, role relevance
   15, location 10, compensation 5. Missing-data components are not
   applicable and remaining weights renormalise to 100. Thin descriptions
   (< 200 chars) apply an 8% skills discount and low-confidence note.
3. A structured `explanation` is persisted on `job_matches` with version,
   score, threshold, eligibility rules, components/contributions, hard
   blockers, skip reason, description quality, recommended CV and legacy
   score. `SCORING_VERSION = weighted-v2`; the legacy breakdown keys remain for
   compatibility. `POST /api/candidate-profiles/{id}/rescore` re-scores active
   jobs and queues qualifying matches. Missing profile facts stay missing and
   surface as `needs_review`; they are never inferred from name or CV.

### Approval queue and locks

- Approval workflow state lives in `job_applications.approval_status`
  (`qualified → awaiting_approval → approved|rejected|needs_info`), separate
  from the 12 legacy `ApplicationStatus` values. One `job_applications` row per
  canonical job (`job_id` unique).
- Queue rows are created/advanced only by the explicit scoring-with-queue path
  (stage scoring, re-score API, `persist_job_match(queue_approval=True)`), never
  by plain `/api/jobs/{id}/score` or `persist_job_match` defaults.
- `approved`/`rejected` set `decision_locked`; further decisions and automated
  re-scoring cannot overwrite them. Approval requires an active open job, a
  stored match that passed threshold, non-ineligible eligibility and no hard
  blockers; blocked attempts persist `blocked_reason` without changing state.
  Approval sets `manual_handoff_reason`, `submission_fingerprint`, legacy
  `ready_to_apply`, appends `application_events` (created, queued, legacy
  status change, decision) and `audit_events`. Reject/skip and needs-info use
  the same append-only history. Rejecting also moves the legacy tracker to
  `not_relevant` where allowed.
- History tables `application_events`, `audit_events`, `job_field_evidence`
  and `job_lifecycle_events` are append-only at the ORM layer (update/delete
  raise); audit payloads are redacted for secret-like keys and bearer tokens.

### Analytics

`poc_summary` computes read-only SQL metrics for the dashboard: active/total
jobs and description coverage, qualification counts (qualified = passed
threshold AND eligible; needs-review counted separately), skip-reason counts
and categories, approval states and decisions, discovery-run counters
(including duplicates prevented from task/run stats), time-to-qualify/decision
samples, provider states and 24h/all-time spend. Definitions match
`docs/JOB_PLATFORM_AUDIT.md` §12.

## Autopilot and application engine (Phases 2-4)

The full pipeline now extends from the approval queue to controlled automated
submission and email/outreach, with safety gates as the default posture.

### Answer bank and packages

- `answer_bank` stores approved reusable form answers. Sensitive keys (work
  authorization, sponsorship, salary expectation, nationality, DOB, gender,
  disability, veteran, criminal record, driving licence) are AES-256-GCM
  encrypted (`<nonce>:<ciphertext>` with profile/key AAD) and never returned in
  plaintext. Changing a value increments the version and resets approval;
  re-saving an unchanged sensitive value keeps its ciphertext and approval.
- `application_packages` is a versioned, hash-bound snapshot per application:
  selected CV (`candidate_cvs`, optionally with an existing generated `job_cvs`
  PDF), deterministic cover letter/introduction/recruiter message generated
  only from profile/CV/job facts, answers snapshot (sensitive values excluded;
  answer-bank id + version recorded), structured `fact_check` (numbers,
  skills subset, no new contact details), `content_hash`, status
  `draft/approved/rejected/superseded`, approval actor/time.
- `application_questions` records deterministic question extraction: standard
  identity/authorization/notice fields plus posting-detected questions
  (salary, location, LinkedIn/GitHub/portfolio, years, relocation, languages,
  cover-letter prompt, sensitive fields). Matching uses canonical field keys
  then keyword overlap; unknown required questions stay `needs_answer` and
  block submission.
- Editing creates a new package version, supersedes prior versions and clears
  `approved_package_id`; approval recomputes/validates the hash and binds the
  exact version. Package API never returns decrypted sensitive answers.

### Submission engine and channels

- `app/services/submission.py` implements one gate evaluator and attempt
  machine. Approval mode requires an approved application + approved package
  bound to the current hash; autopilot mode requires the full truth table from
  `evaluate_autopilot_gates` plus email/playwright policy flags. Gate snapshot
  is audited before and after any attempt.
- `application_attempts` stores one row per transmission attempt with
  idempotency key, request fingerprint, state
  `started/succeeded/failed/blocked/uncertain`, error/confirmation fields.
  `started` is committed before the outbound call. Pre-send failures
  (`blocked`/`failed`) may retry after remediation; `started`/`uncertain`/
  `succeeded` block duplicate transmission. `evidence_artifacts` is
  append-only (screenshot/confirmation text/email receipt/manual attestation/
  reconciliation) stored under `EVIDENCE_DIR`.
- Channels (`app/channels/`):
  - `manual` — returns instructions only; operator confirms with
    `manual-handoff/confirm` which writes append-only attestation evidence.
  - `email` — only an explicit application address stated in the posting
    (never pattern-guessed); requires connected SMTP/Gmail/Microsoft/IMAP
    account, policy `email_send_enabled`, and an existing CV attachment.
  - `web_form` — Playwright last-resort runner with public-URL checks, host
    allowlist (employer domain/supported ATS only; Workday/Oracle/LinkedIn/
    Indeed/Glassdoor/Bayt refused), no login/CAPTCHA bypass, unknown required
    field stops before submit, screenshots + confirmation text captured,
    ambiguous post-click outcomes classified `submission_uncertain`.
- Reconciliation (`stage_reconcile_submissions` every 15 min + manual API):
  stale `started` attempts become `uncertain`; inbound confirmation emails can
  resolve uncertain applications to `submitted`; operators can resolve to
  submitted with confirmation evidence or retry only with positive evidence
  nothing was received. No automatic blind retry exists.
- `stage_autopilot_submissions` runs every 30 min and is a no-op unless
  `automation_policy.autopilot_enabled` is true and a profile is in
  `autopilot` mode; caps are rolling 24h per profile and 3 per company per day
  with domain pacing.

### Email, outreach and interviews

- `providers/email_connectors.py` supports Gmail API (OAuth refresh/send),
  Microsoft Graph (OAuth refresh/send) and IMAP/SMTP fallback. Sync stores
  sanitized text (no raw HTML rendering), computes content hashes, flags
  prompt-injection-like text as untrusted metadata, threads by provider thread
  id, links to applications deterministically only when unambiguous, and
  classifies with word-boundary rules into confirmation/recruiter reply/
  interview invitation/assessment request/rejection/offer/information
  request/other.
- Human classification overrides are locked (`overridden`); later automation
  suggestions never overwrite them. Confirmation emails add submitted evidence
  and can resolve uncertain submissions; rejection/offer/interview/assessment
  outcomes never auto-accept or auto-reject—interview invitations create
  unconfirmed suggested rows, and reply drafts require explicit approval.
- Reply drafts (`email_reply_drafts`) and outreach drafts
  (`application_contacts` with `approved_by`/content hash) are fact-gated and
  approval-gated; `email_send_enabled` plus suppression/exportable-email
  checks are enforced at send. Outreach is capped at two contacts per company
  per 30 days and skips agency recruiters by default.
- `interviews` supports manual/suggested rows, Asia/Dubai display and ICS
  export. `daily_summaries` stores generated daily metrics/markdown.

### Credentials, scopes and operations

- `secrets` stores AES-256-GCM encrypted credentials (master key from
  `SECRET_KEY` or local `.artifacts/secrets.key` generated mode 0600);
  API/list payloads are metadata only. `api_keys` stores SHA-256 hashes,
  prefixes and scopes; bootstrap env `ADMIN_API_KEY` has `*`; local dev mode
  (empty env key) is unrestricted; scoped endpoints enforce
  `applications:submit`, `applications:approve`, `email:send`,
  `settings:write`, `secrets:manage`, `api_keys:manage`, `jobs:write`.
- Default schedules now also include autopilot (30m), reconcile (15m),
  email sync (30m) and daily summary (08:00 Asia/Dubai). All remain
  pausable/editable and halt under the global emergency stop.

## MCP

`app/mcp_server.py` exposes 24 tools over the MCP SDK 2.x
(`mcp.server.mcpserver.MCPServer`; the older `FastMCP` name no longer exists):
10 company/people/run tools plus 14 job/candidate/application tools. Tools are
thin wrappers over the same service/query layer as the REST API. Consequential
tools (`start_job_discovery`, `enrich_job_company`, `update_application_status`,
`export_shortlisted_jobs`) refuse unless called with `approved=true`; none of
the tools send messages or submit applications.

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
