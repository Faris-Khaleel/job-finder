# Tasks

Status: 21 December 2026. Checked items are implemented **and** exercised by a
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
- [x] Robots.txt cache and per-provider-instance pacing (not a strict cross-worker per-host limiter).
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
- [x] Twelve idempotent stages covering the fourteen conceptual steps.
- [x] REST API: overview, companies, people, jobs, candidate profiles,
      applications, campaigns, runs, settings, providers, suppressions,
      maintenance, approved-only export (JSON/CSV) and approved-only job
      shortlist export.
- [x] CLI: `serve`, `worker`, `run`, `seed`, `status`.
- [x] MCP server with 24 tools (SDK 2.x): 10 company/people/run tools and 14 job/matching/application tools with `approved=true` gates on consequential actions.
- [x] Dashboard pages: Overview, Jobs, Job detail, Applications, Application
      detail, Companies, Company detail, People, Person detail, Campaigns,
      Campaign detail, Runs, Run detail, Settings, Job hunt.
- [x] Same-origin API proxy; no API key in the browser.
- [x] Visual QA against the seeded POC API: every page screenshotted, console
      clean, tables no longer overflow at 1000 px, compact icon rail below
      1180 px, fonts self-hosted via `next/font`.
- [x] Retention/purge service (`app/services/retention.py`) with worker tick and
      `leadforge purge [--dry-run] [--days N]`; people get `freshness_expires_at`.
- [x] Campaign scheduler (`app/services/scheduler.py`) on worker maintenance
      tick for hourly/daily/weekly/monthly campaigns.
- [x] In-process inbound API rate limiting (429 + Retry-After) and
      `GET /metrics` Prometheus text; structured JSON logs with run/task/stage.
- [x] Browser end-to-end script `backend/scripts/e2e_review.py` (Playwright):
      review → approve → export CSV.
- [x] CI workflow (`.github/workflows/ci.yml`): ruff, format check, pytest,
      pip-audit, frontend typecheck/build, npm audit, Playwright e2e.
- [x] Structured JSON logging with run/task/stage ids wired for
      `leadforge serve`, `worker`, `run` and `purge`.
- [x] Firecrawl Alexandria job hunt added to the dashboard: **Job hunt** page and
      `GET /api/job-hunt` serving the CV-tuned report (10 strong fits, salary
      benchmark, top-3 hiring executives with ownership confidence, activity
      research, six email drafts).
- [x] Tests: normalize, titles, scoring, email, people/affiliation, dedupe,
      queue idempotency, export gate, API smoke, SSRF, description cleaning,
      score-breakdown decoding, location parsing, title cleanup, retention,
      scheduler, rate limiting, metrics/logging, campaign attached-company
      enqueueing, curated-campaign discovery, job-hunt report, JobSpy provider,
      job ingestion/dedupe, candidate matching, job contacts, application
      lifecycle/export, job discovery stages, automation maintenance, job API,
      MCP job/application tools and approval gates. **188 passing.**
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
- [x] Same-name company rejection with explicit non-UAE profile locations
      (`Plats:`/`الموقع:`/`Location:` labels, Arabic city names); free-text
      bios that mention foreign offices are not treated as locations.
- [x] Arabic UAE cities extracted into `location_city`/`location_country`.
- [x] Truncated titles lose dangling "at"/"@" and unclosed parentheses.
- [x] Facilities/plant/maintenance engineering classified `other`, and
      `matches_target_title` rejects titles outside target departments.
- [x] Company descriptions: try every meta tag, then JSON-LD
      `Organization.description`, then about/home paragraphs; validate prose and
      reject markdown badges, image links, app-store CTAs and nav/footer copy.
- [x] Company HQ extraction: JSON-LD address, then explicit
      "headquartered/based in" evidence, then most frequent UAE city.
- [x] Campaign selection has a configurable relevance floor
      (`MIN_RELEVANCE_SCORE`, default 35; per-campaign override in
      `scoring_config`) and unselected people are set `not_eligible`.
- [x] Campaign runs enqueue companies already attached to the campaign and
      skip search discovery when any are attached, so a curated campaign does
      not pull in job-board/listicle domains.
- [x] Campaign `_get_campaign` converts payload string ids to UUIDs safely
      (previously failed on SQLite and relied on driver leniency on Postgres).

### Job discovery, matching and applications (17 Dec 2026)

- [x] Audited local `JobSpy/` and pinned `python-jobspy==1.5.0` (MIT) as an
      opt-in source adapter; no copied source or fork patch. Audit and gap
      analysis in `docs/JOBSPY_AUDIT.md`.
- [x] Robots-gated `JobSpyJobProvider` with per-site isolation, bounded
      concurrency, per-site rate limits, timeout, retries/backoff, cancellation,
      local age/location filtering, Bayt-safe kwargs, `City, UAE` query
      formatting, per-site `provider_usage` and health without network.
- [x] Additive reversible migration `b7c8d9e0f1a2` (verified upgrade →
      downgrade → upgrade on PostgreSQL): extended `job_openings`/`campaigns`
      and added `job_sources`, `candidate_profiles`, `candidate_cvs`,
      `job_matches`, `job_contacts`, `job_applications`, `application_events`,
      `application_contacts` (29 tables total).
- [x] Normalization and conservative cross-provider dedupe preserving per-source
      provenance; company `pending-*.invalid` placeholders promoted when a
      domain is learned; missing/placeholder company names are skipped, never
      guessed.
- [x] Deterministic candidate/job scoring 0–100 with title, skills, experience,
      location/workplace, industry, salary, lexical similarity, hard
      disqualifiers, reasons/breakdown, recommended CV and optional bounded
      local-LLM adjustment (off by default).
- [x] Per-job contact role classification (hiring manager, internal/agency
      recruiter, employee, other) and relevance ranking; approved-only email
      exposure in API, MCP, dashboard and shortlist export.
- [x] Application lifecycle for all 12 statuses with validated transitions,
      append-only events, notes, dates, CV version, duplicate-application guard,
      duplicate-outreach refusal, inferred/suppressed outreach refusal,
      approved-only shortlist export and idempotent maintenance due-follow-up
      marking.
- [x] Pipeline stages `discover_job_listings`, `score_jobs`,
      `score_job_contacts`, `expire_jobs`; campaign runs enqueue job-board
      discovery when configured; worker maintenance expires stale jobs/sources,
      expires inactive-job applications, marks due follow-ups and stores a
      summary in `app_settings`.
- [x] REST API and MCP tools for jobs, matching, job contacts, candidate
      profiles/CVs, applications, follow-ups, maintenance and provider health;
      consequential MCP tools require `approved=true`.
- [x] Dashboard: Jobs list/detail (filters, source rows, match breakdown,
      contacts), Applications pipeline/detail (status counts, follow-ups,
      history, validated status update), Overview job/application/follow-up
      metrics, campaign job-board fields/actions, company job score/links;
      `npx tsc --noEmit` and `npm run build` clean.
- [x] Real limited UAE JobSpy PoC for the four requested searches; honest
      per-query/per-site results in `docs/jobspy_poc_results.json` with summary
      in `docs/JOBSPY_UAE_POC.md` (Bayt 25 rows; LinkedIn/Indeed robots-blocked;
      Glassdoor timeouts/location errors recorded). JobSpy guide/configuration/
      deployment/testing/limitations/licensing in `docs/JOBSPY_GUIDE.md`.
- [x] `.env.example` documents JobSpy, freshness, discovery cap and candidate
      matching settings.

### Tailored per-job CVs (18 Dec 2026)

- [x] Additive reversible migration `c8d9e0f1a2b3` (upgrade → downgrade →
      upgrade on a scratch PostgreSQL database): `candidate_cvs.content_md` /
      `source_path` plus `job_cvs` (30 tables total).
- [x] `import-cv` imports a candidate's base CV Markdown; `content_md` is the
      only source of facts for tailoring.
- [x] Deterministic tailoring reorders existing Work Experience/Projects
      bullets toward matched job terms, emphasizes matched base-CV skills and
      appends a fact-derived role focus line; job terms unsupported by the base
      CV stay in `missing_keywords` and are never inserted.
- [x] Strict fact gate before PDF output: no new numbers, verbatim
      Work Experience/Projects bullets, tailored skills subset of the base skill
      universe (a bare "Azure" is rejected when the base only has "Azure
      DevOps"), unchanged headings; terms quoted only in the deterministic job
      title focus sentence are not treated as candidate claims. Optional Ollama
      summary must pass the same gate or the deterministic result is kept with
      `llm_rejected` recorded.
- [x] `description_source` honestly records `job_description`,
      `short_description` (<150 chars) or `title_only`; base/description SHA-256
      hashes mark stale rows for regeneration. Playwright renders the PDF under
      gitignored `CV_OUTPUT_DIR`; generated 26/26 passing jobs for the current
      batch (24 `job_description`, 2 `short_description`, 0 `title_only`, all
      `fact_check.passed=true`).
- [x] `POST /api/jobs/{id}/tailored-cv` (on demand, optional `force`) and
      `GET /api/job-cvs/{id}/pdf`; `JobDetailOut.tailored_cvs` shows status,
      matched/missing keywords, fact-check outcome and download link.
- [x] Pipeline stage `tailor_cvs` enqueued from `score_jobs` only when
      `CV_TAILORING_ENABLED=true`; `leadforge tailor-cvs` batch CLI with
      campaign/profile/min-score/limit/force; `leadforge status` includes
      tailored CV count.
- [x] Dashboard job detail Tailored CV panel (generate/regenerate, fact-check
      details, PDF download); `npx tsc --noEmit` and `npm run build --webpack`
      clean.
- [x] `.env.example`, README, `docs/API.md`, `docs/ARCHITECTURE.md` and
      `docs/DATABASE_SCHEMA.md` document the feature and settings
      (`CV_TAILORING_ENABLED`, `CV_TAILORING_MIN_SCORE`,
      `CV_TAILORING_MAX_PER_RUN`, `CV_OUTPUT_DIR`).
- [x] `tests/test_tailored_cv.py` (17 passing) covers base-CV import, deterministic
      tailoring, compound-skill/focus-sentence fact-gate regressions, LLM
      rejection, PDF render/download, stale regeneration, batch limiting and
      API endpoints; ruff check/format pass.

### Jobs list column sorting (19 Dec 2026)

- [x] `GET /api/jobs` accepts `sort` (`role`, `location`, `board`, `skills`,
      `salary`, `posted`, `score`; default `score`) and `order` (`asc`/`desc`,
      defaulting per column) and applies sorting before pagination with missing
      values last and deterministic tie-breakers; unknown values return 422.
- [x] Dashboard Jobs table headers are sort links that toggle direction while
      preserving filters, reset to page 1, and expose `aria-sort`; the filter
      form and pagination keep the active sort. `skills` sorts by first listed
      skill (PostgreSQL + SQLite compatible) and `salary` by maximum (fallback
      minimum).
- [x] `docs/API.md`, `docs/ARCHITECTURE.md` updated; `tests/test_job_sorting.py`
      (3 passing) covers every column, directions, pagination/filter interplay
      and validation; full suite 212 passed; ruff and frontend build clean.

### Dashboard light mode and visual cleanup (19 Dec 2026)

- [x] Dashboard theme tokens split into dark and light sets (including email
      evidence classes) with a sidebar toggle; the preference is stored in
      `localStorage` and defaults to the system color-scheme without a
      first-paint flash.
- [x] Removed decorative styling that obscured the evidence-first UI: page and
      card gradients, glowing brand/status dots, sidebar backdrop blur, violet
      badges, `ⓘ` hints, and per-page uppercase eyebrows; removed em dashes
      from UI copy, stacked the brand label, and added a two-row mobile header
      so the toggle stays in view beside the scrollable nav.
- [x] Playwright checks across overview, jobs, companies, people, applications,
      campaigns, runs, settings, job hunt and detail pages: no console errors,
      all audited visible text meets 4.5:1 contrast in both themes, toggle
      persists across reloads, and mobile/compact-rail layouts keep the toggle
      visible; `npx tsc --noEmit` and `npm run build` clean.

### Job platform POC: verified pipeline to the approval queue (21 Dec 2026)

- [x] Additive migration `d9e0f1a2b3c4` applied to local PostgreSQL: profile
      eligibility facts/mode, job/source lifecycle fields, qualification v2
      fields on matches, approval workflow fields on applications, and new
      `schedules`, `company_watchlist`, `job_field_evidence`,
      `job_lifecycle_events`, `automation_policy`, `provider_state`,
      `audit_events` tables (37 metadata tables); append-only ORM guards for
      history tables.
- [x] Qualification v2 (`weighted-v2`): mandatory nine-rule eligibility gate
      with pass/fail/needs_review status plus profile fact + posting evidence,
      weighted scoring (skills 30, experience 25, seniority 15, role relevance
      15, location 10, compensation 5) with missing-data renormalisation,
      structured explanation, skip reasons, recommended CV, thin-description
      flag/discount. LLM stays off by default, is clamped, and cannot change
      eligibility. Legacy breakdown keys preserved for compatibility.
- [x] Sponsorship evidence parsing: explicit "benefits include an employment
      visa" / "visa is provided" counts as an offer (`pass`), while a
      requirement to already hold an employment visa remains `needs_review`;
      regression tests cover both.
- [x] "Nationals only" restrictions require recorded citizenship/nationality;
      a residence visa / work-authorization country no longer satisfies them
      (returns `needs_review` unless explicit nationality is recorded).
- [x] Discovery/extraction v2: Workable, SmartRecruiters, Teamtailor,
      Recruitee and BambooHR adapters; enriched Greenhouse/Lever/Ashby;
      Workday/Oracle detection as manual-intake-only; generic schema.org
      `JobPosting` JSON-LD parser; RSS/Atom/JSON feed adapter; manual public
      URL intake (`POST /api/jobs/intake`) with safe redirect/robots handling
      and intake run traceability; JobSpy circuit-breaker/blocked-board
      reporting; description backfill that never shortens text or invents fields.
- [x] Dedupe/lifecycle: fingerprint (company + title + city), content and
      description hashes, duplicate-prevented counters on merges, source
      missing/gone tracking, close only after threshold on fully-successful
      polls (never on failed/incomplete polls), 404/410 closes, repost linking
      within 180 days, append-only field provenance and lifecycle events.
- [x] Asia/Dubai schedules: defaults Job discovery every 3h, Priority company
      poll hourly, Expired cleanup daily 02:00; create/edit/pause/resume,
      manual run-now, non-overlapping active runs, unique
      `(schedule_id, scheduled_for)` slots with idempotent firing and skipped
      missed slots; priority company watchlist CRUD; worker maintenance tick
      ensures defaults and fires due runs.
- [x] Approval queue: `qualified → awaiting_approval → approved/rejected/
      needs_info` separate from the 12 legacy application statuses; queue row
      per canonical job; filters and deterministic sort; recommended CV shown;
      approve/reject/skip/needs-info with reason; immutable application events;
      approved/rejected locked against further decisions and automated
      re-scoring; approval blocks on inactive/ineligible/below-threshold/hard-
      blocker jobs; approve only prepares manual handoff and never submits.
- [x] Visibility/safety: Approvals, Schedules (+watchlist), Providers,
      Analytics pages; manual URL intake and lifecycle/provenance/explanation
      on Jobs; Settings profile eligibility facts + re-score + automation
      policy/kill switch; execution logs + audit events on Runs; provider
      health with circuit state/blocked boards/spend; POC analytics summary
      (qualified requires eligible + passed threshold); audit events on
      decisions/policy/schedule/profile changes; emergency stop halts
      automated stages and schedule runs.
- [x] Tests: six new POC test modules (`test_poc_qualification.py`,
      `test_poc_schedules.py`, `test_poc_lifecycle_intake.py`,
      `test_poc_approval_automation.py`, `test_poc_ats.py`, `test_poc_api.py`,
      `test_poc_stages.py`)
      covering gate rules, weights/renormalisation, LLM immutability,
      schedules/idempotency/no-overlap/pause/run-now, lifecycle/closed/repost/
      provenance, JSON-LD/feeds/intake safety, ATS adapters, approval
      workflow/locks/audit, autopilot gate truth table, circuit breaker, and
      all new API endpoints. Full suite: **288 passed**, `ruff check app tests`
      clean; `npx tsc --noEmit` and `npm run build` clean.
- [x] Live verification (21 Dec 2026): `alembic upgrade head` applied; 212
      pre-POC jobs got derived fingerprints/content hashes via
      `leadforge backfill-job-metadata`; default schedules created; all 212
      active jobs re-scored `weighted-v2` -> 26 passed threshold and entered
      `awaiting_approval`, 203 `needs_review`, 9 `ineligible`, 0 `qualified`
      because live profile work-authorization/sponsorship/language/relocation
      facts are still unset (operator must supply them in Settings; nothing
      inferred). Dashboard smoke: `/approvals`, `/schedules`, `/providers`,
      `/analytics`, `/settings`, `/jobs`, job detail, `/runs` return 200 on the
      live API; same-origin proxy writes succeed and cross-origin writes get
      403. Playwright smoke across all main pages in dark and light themes:
      zero console/page errors, theme default follows system and toggle
      persists across reload.
- [x] Docs updated: README, `docs/API.md`, `docs/ARCHITECTURE.md`,
      `docs/DATABASE_SCHEMA.md`, `docs/SECURITY.md`.

### Autopilot / full automation platform (21 Dec 2026)

- [x] Additive migration `f4181f9577b7` applied to local PostgreSQL and
      verified with `alembic check` (no drift): 15 new tables
      (`answer_bank`, `application_packages`, `application_questions`,
      `application_attempts`, `evidence_artifacts`, `secrets`, `api_keys`,
      `email_accounts`, `email_threads`, `email_messages`,
      `email_classifications`, `email_reply_drafts`, `interviews`,
      `daily_summaries`, `daily_metrics`) plus automation/submission columns on
      companies, CVs, applications and outreach contacts (52 metadata tables).
- [x] Application profile UI (`/answer-bank`, "My details & common questions"):
      grouped catalog of common fields with one-click save/approve, encrypted
      sensitive values, pending-question deep links and advanced answer bank.
      Backed by `GET/PATCH /api/application-profile` and tested in
      `tests/test_application_profile.py`.
- [x] Answer bank: encrypted sensitive answers (AES-256-GCM, masked in API),
      explicit approval/versioning, same-value saves preserve approval,
      deterministic question matching, deactivate.
- [x] Application packages: deterministic cover letter/introduction/recruiter
      message from profile/CV/job facts, fact gate (numbers, skills subset, no
      new contact details), question extraction (standard + posting-detected),
      answer snapshot without plaintext sensitive values, content-hash binding,
      edit → new superseding version, approve/reject, recommended CV variant
      approval/revocation for autopilot.
- [x] Submission engine: full approval-mode and autopilot truth-table gates,
      official channel selection (manual handoff, explicit-address email,
      allowlisted Playwright form runner), gate snapshots audited before/after,
      durable attempts committed before outbound call, append-only evidence
      artifacts (screenshots, confirmation text, email receipts, manual
      attestations, reconciliation), pre-send failure retry, ambiguity →
      `submission_uncertain` with no blind retry, operator reconciliation and
      stale-started recovery, confirmation-email reconciliation, manual handoff
      confirmation, withdraw.
- [x] Playwright runner guardrails: public URL validation, employer/ATS host
      allowlist, Workday/Oracle/LinkedIn/Indeed/Glassdoor/Bayt refused, CAPTCHA
      and login walls → manual handoff with zero fills, unknown required field
      stop before submit, no confirmation → uncertain, screenshot/confirmation
      evidence.
- [x] Email platform: Gmail OAuth/API, Microsoft Graph OAuth/API and IMAP/SMTP
      connectors; encrypted account secrets; deterministic rule classifier with
      human overrides locked; thread linking; confirmation emails resolve
      submitted/uncertain with evidence; interview invitations create
      unconfirmed suggestions; reply drafts fact-gated and approval-gated
      before send with policy/suppression/account checks; outreach drafts
      capped at 2 contacts/company/30 days, approval-gated before send;
      interviews ICS + Asia/Dubai; daily summaries.
- [x] Credentials/API security: encrypted `secrets` store with local 0600 key
      file fallback, write-only metadata API; scoped SHA-256 API keys with
      bootstrap env full scope; scope dependencies on approve/submit/email/
      settings/secrets/api-keys routes; company automation permission opt-in
      and audit; new schedules autopilot (30m), reconcile (15m), email sync
      (30m), daily summary (08:00 Asia/Dubai); emergency stop halts them all.
- [x] Dashboard: Answer bank page; Emails page (account connect/sync, thread
      classifications, locked human override, link application, fact-gated
      reply draft approve/send/discard); Interviews page (month filter,
      confirm/complete, ICS); Application detail autopilot panel (package
      builder/editor, hash-bound approve/reject, submit with mode/channel,
      manual handoff confirm, reconcile, attempts/evidence, outreach
      approve/send); Settings CV autopilot approval/preview + secrets/scoped
      API keys; company automation permission toggle; analytics automation
      counters; sidebar navigation updated.
- [x] Tests: four new modules (`test_autopilot_packages.py`,
      `test_autopilot_submission.py`, `test_email_platform.py`,
      `test_autopilot_api.py`) covering encrypted answers, package fact gate/
      versions/approval binding, approval + autopilot gates, caps/circuit/
      pacing, email SMTP success/refusal/ambiguity, Playwright success/CAPTCHA/
      unknown field/redirect/ambiguity, manual handoff/reconciliation/stale
      attempts, email classification/sync/override lock/confirmation evidence,
      reply/outreach approval+send+suppression, interviews/ICS, secrets/OAuth
      state/callback, API keys/scopes, company permission, all new API routes.
      Full suite: **314 passed**, `ruff check app tests` clean, frontend
      `npx tsc --noEmit` and `npm run build` clean.
- [x] Live verification: migration applied and `alembic check` clean; live
      API read smoke for all new endpoints returns 200; live Next.js pages
      (including `/answer-bank`, `/emails`, `/interviews`, application detail
      autopilot panel, Settings) return 200 in dark and light themes with zero
      Playwright console/page errors; in-transaction PostgreSQL smoke exercised
      package generation/approval + email sync (rolled back, no test rows
      persisted). Raised default API rate limit from 120 to 600/min after
      Playwright SSR smoke exposed 429s from many server-side reads.
- [ ] Live outbound channels require operator-supplied credentials/facts:
      profile eligibility facts (still unset), answer-bank answers, approved CV
      variant, company automation permission, SMTP/Gmail/Microsoft account and
      `email_send_enabled=true` (autopilot flag remains off by default).
      No live application submission or email was sent during verification.

### Audit remediation (16 Dec 2026)

- [x] Inferred contacts can no longer be upgraded to `domain_validated` by an
      MX-only check; export excludes pattern-inferred provenance at read time.
      Regression tests added.
- [x] Suppression policy enforced at export read time, review/outreach
      eligibility, discovery and contact upsert; add/delete suppression
      reconciles matching people. Tests added.
- [x] `/api/companies/{id}/jobs` fixed (referenced non-existent column).
- [x] Settings `retention_days` override now drives `purge_expired`; partial
      weight updates merge with current weights and normalize to 100.
- [x] Native scraper validates every redirect hop; robots fetch validates hops
      and fails closed on errors; Playwright blocks non-public requests;
      sidecar providers enforce robots and validate final URL; blocked providers
      no longer fall back to a robots-unaware scraper.
- [x] Queue: sync drain claims only its own run; cancel marks pending tasks
      skipped and discards in-flight work; reclaim finalizes stuck runs;
      idempotency key has a unique index with race handling.
- [x] Health endpoint rolls back DB errors and caches provider checks (30 s);
      `/metrics` requires the API key when configured; auth compare is
      constant-time.
- [x] Thin/blocked homepages raise for retry instead of marking companies
      enriched; job postings absent from a successful refresh are deactivated;
      stale campaign contacts are removed; role inboxes are not attached to
      people; existing high-confidence titles are not overwritten by weaker
      candidates.
- [x] SMTP probes now reject non-public MX hosts, enforce the probe budget on
      real address probes, and default `SMTP_PROBE_ENABLED=false`; Hunter needs
      both key and `HUNTER_ENABLED=true`.
- [x] API: CSV formula injection neutralized; run creation validates
      company/campaign/stage; `PATCH /people` persists notes; approval timestamp
      stored on Person (`approved_at`) and exported; migration added.
- [x] MCP: suppression uses shared normalization/reconciliation; approved-only
      listing matches export predicate; legend wording fixed.
- [x] Job-hunt dashboard/report corrected: failed email lookup is labelled
      HTTP 429 (not "0 verified"), unusable salary benchmark demoted with raw
      values behind a warning, activity/draft dates and sourced quotes fixed.
- [x] Frontend: compose ports bind to 127.0.0.1 by default, proxy validates
      paths/origin with timeout + JSON errors, security headers added, mobile
      nav links have aria-labels, external links have contextual labels,
      contrast of `--faint` improved, report error boundaries added.
- [x] Publish hygiene: personal job-hunt report is untracked, git-ignored and
      excluded from the Docker build (`JOB_HUNT_DATA_PATH` override; example
      schema shipped); SearXNG `secret_key` moved to `SEARXNG_SECRET` env and
      history rewritten; `scripts/dev-up.sh` / `dev-status.sh` / `dev-down.sh`
      start, inspect and stop the whole local stack.
- [ ] Remaining from audit: `min_publish_confidence`, `Campaign.min_confidence`,
      `budget_usd` and `enabled_providers` are still not enforced (advisory
      only); add a Postgres CI job + migration check; pin SearXNG image; wire
      paid verifier into verification if desired.

## In progress / next

### Correctness

- [ ] **Company identity resolution beyond location labels.** Explicit
      non-UAE locations are now rejected, but a same-name company in another
      country without a labelled location still relies on name matching.
      Needs domain/legal-name evidence (registration number, LinkedIn company
      URL, address) as a positive signal.
- [ ] **Discovery recall.** Search-based company discovery still finds none of
      the ten seed companies (`seed_recall = 0.0`). Campaign runs now reuse
      attached companies, but a cold campaign still needs directory/job-board
      providers as first-class sources.
- [ ] **Tamara, Property Finder and Justlife people yield.** Investigated
      16 Dec 2026: no target-title profiles in the UAE passed the filters.
      Tamara's only match was an IC QA profile, plus a person named Tamara
      correctly rejected; Property Finder/Justlife matches were account,
      operations, marketing or quality-officer roles or were located outside
      the UAE (e.g. Gothenburg, Doha). Zero yield is the target-title +
      geography filter working, not a parsing bug. More sources (team pages,
      conferences, press) are the real fix.

### Operations

- [ ] Inbound rate limiting is in-process only; move to a shared store if the
      API runs multiple replicas.
- [ ] Auth/RBAC if more than one operator (still a single `ADMIN_API_KEY`).
- [ ] Test Docker Compose from a clean machine (only `docker compose config`
      verified locally; builds and a seeded run are untested there).
- [ ] Playwright e2e is in CI; keep browser version pinned when renovating.

### Coverage

- [ ] **Description quality.** Meta tags can still yield short marketing
      taglines (for example "Choose the way you pay..."). Prefer an about-page
      paragraph when a meta description is under about 12 words.
- [ ] **UAE geography from profile snippets:** only explicitly labelled
      locations are parsed; Arabic labels are covered, more locales may appear.

### Nice to have

- [ ] More people sources: conference speakers, GitHub orgs, engineering blogs,
      press releases.
- [ ] Paid verifier path exercised (Hunter) with a test key.
- [ ] Export adapters for a CRM/outreach tool (same approved-record contract).
- [ ] LLM-assisted extraction behind Ollama, still evidence-first.

## Deviations from the original brief

| Brief | Implementation | Why |
| --- | --- | --- |
| 14-stage pipeline | 12 idempotent task types covering the 14 steps | Several steps share one scrape/transaction; splitting adds queue round-trips without recoverability. Mapping is explicit in `docs/ARCHITECTURE.md`. |
| ~20 tables | 37 tables | Added `contact_verifications`, `campaign_companies`, `job_cvs` and the POC schedules/lifecycle/policy/audit tables for auditability. |
| Redis if needed | No Redis | PostgreSQL `SKIP LOCKED` already provides atomic claims. |
| Search providers incl. Firecrawl | SearXNG only for search | Firecrawl Local cannot search; cloud is paid and off by default. |
| UltraSearch | Not integrated | No self-hosted equivalent; cloud-only. |
| OpenLeads/OpenEnrich/KeeLead | Evaluated, not integrated | Maturity/licence/architecture mismatch; logic reimplemented. |

## Known issues

- `docs/poc_results.json` `employment_precision_proxy` is derived from the same
  company-name check used for filtering, so it is **not independent
  verification**. Treat it as "affiliation string present", not ground truth.
- Astra Tech has two contacts in the latest POC; the Swedish medical-device
  namesake ("Greater Gothenburg") was rejected by the location-label check.
  Same-name companies without an explicit location label are still a risk;
  positive legal-name/domain identity evidence is the remaining fix.
- SMTP verification cannot run from the development network (port 25 blocked).
  All POC emails are `domain_validated`, not mailbox-verified.
- `.env` is not created; copy `.env.example` before running Compose.
- Job board discovery is opt-in (`JOBSPY_ENABLED=true`) and limited by robots:
  LinkedIn/Indeed are blocked, Glassdoor is not UAE-native and timed out in the
  live PoC, and Bayt search relevance is broad. See `docs/JOBSPY_UAE_POC.md`.
