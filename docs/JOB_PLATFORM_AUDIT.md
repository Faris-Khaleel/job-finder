# Autonomous job platform — audit, architecture and POC proposal

Date: 21 December 2026
Status: **proposal for approval — no implementation started**
Baseline: `main` at `0d9399d` (clean working tree), API and dashboard running.

This document answers three questions: what LeadForge already does, what is
missing for the autonomous job discovery → qualification → application →
monitoring platform, and what the smallest reliable first milestone is. It is
deliberately written before any code changes. **No application submission, email
ingestion, autopilot or auto-send code will be added until this POC scope is
explicitly approved.**

---

## 1. Executive summary

LeadForge already has the right foundation: an evidence-first data model, a
deterministic job/candidate matcher, cross-provider job dedupe, fact-gated
tailored CVs, append-only application events, an operator review workflow and a
PostgreSQL task queue. That substrate is worth extending rather than replacing.

It is also visibly early for the autonomous brief:

- Of 212 jobs, **176 have a description shorter than 200 characters**; 7 have
  salary, 165 have country data and 5 have skills. Discovery currently produces
  thin records.
- Row counts include 77 Bayt/JobSpy jobs and 125 jobs from ATS/careers feeds
  with no `provider` field recorded. Only 87 source rows exist for 212 jobs, and
  only 10 sources carry an apply URL.
- Only 30 of 212 matches pass the current threshold; 163 carry a disqualifier.
  Most of the high raw scores were civil/QA-QC roles that the exclusion list
  catches after the fact. The requested six-factor qualification model and a
  first-class eligibility gate do not exist yet.
- There is **no application submission, no email connector, no answer bank, no
  cover-letter generation, no approval queue, no CV-variant approval and no
  autopilot**. Applications are record-only.
- The scheduler only knows UTC hourly/daily/weekly/monthly campaign runs. The
  requested Asia/Dubai schedules (3-hourly discovery, hourly priority companies,
  30-minute email poll, daily summary, expired cleanup) do not exist.
- The live database has 0 approved people and 0 exportable emails. Candidate
  `work_authorization` and `requires_sponsorship` are unset.

**Recommendation:** approve a narrow POC first — **verified discovery + dedupe
and job lifecycle + qualification/eligibility v2 + an approval queue** — and
defer everything that sends or submits (application engine, email, outreach,
autopilot) until that input pipeline is trustworthy. The POC does not require
any new credentials, OAuth consent or paid provider.

---

## 2. Audit of the current system

### 2.1 Runtime, code and data

| Area | Current state (verified) |
| --- | --- |
| Stack | Python 3.12, FastAPI, sync SQLAlchemy 2, PostgreSQL 16, Alembic, Next.js 16 / React 19, MCP server (SDK 2.x), Docker Compose |
| Services | `postgres` (host 5433), `searxng` (8888), `api` (8000), `worker`, `web` (3000); Firecrawl Local and Crawl4AI optional sidecars |
| Code size | 12 pipeline stages in `pipeline/stages.py`; ~30 services/providers modules; ~1,890-line `api/routes.py` |
| Tests | `pytest -q`: 212 passed; `ruff check app tests scripts`: clean |
| DB tables | 30 (`docs/DATABASE_SCHEMA.md`) |
| Live data | 81 companies, 138 people, 212 jobs, 87 job sources, 212 matches, 30 tailored CVs, 0 applications, 34 runs, 303 tasks, 1,934 provider-usage rows, 1 candidate profile, 1 base CV |
| Activity | 49 of 72 Bayt rows returned on 19 Dec merged into existing canonical jobs; 17 of 24 Bayt queries timed out; run took ~18 min |
| Runtime flags | `.env` contains only `SEARXNG_SECRET`; JobSpy is disabled by default (`JOBSPY_ENABLED=false`); paid providers off; Ollama absent |

### 2.2 What exists and is worth reusing

- **Evidence-first invariants.** `evidence` table, field provenance, honest
  failure recording, no guessed fields. Contact classification ordering and
  approved-only export are enforced at read time. Keep all of it.
- **Ingestion + cross-provider dedupe.** `JobOpening` (canonical role) +
  `JobSource` (per provider/board record) with a conservative dedupe key based
  on company, normalised title, compatible location, active/recent window,
  same-board external-id conflict and tracking-param-stripped URLs.
- **Deterministic qualification baseline.** `services/job_matching.py` scores
  seven weighted components and renormalises over applicable ones; hard
  disqualifiers (inactive/expired, excluded title/keyword/company, sponsorship
  conflict, inactive profile) already override score. Optional Ollama nudge is
  off by default, clamped and logged.
- **Fact-gated tailoring.** `services/cv_tailoring.py` reorders only existing CV
  bullets, checks no new facts/numbers/skills/headings, records
  `description_source` and hashes, renders PDF via Playwright. This is the
  template for cover letters, intros, recruiter messages and form answers.
- **Queue and worker.** `discovery_tasks` with `SKIP LOCKED` claiming,
  idempotency key, attempts/backoff, stale-task reclaim (15 min), cooperative
  cancellation. It is generic enough to host future task kinds.
- **Application lifecycle primitives.** Unique `(job_id)` application, validated
  transition table, append-only `application_events` (in practice — no update
  endpoints exist), follow-up dates, application contacts with unique
  `(application, person, channel)`.
- **People/recruiter discovery.** Public profile snippet discovery with
  company-corroboration and same-name disambiguation, job-contact role ranking
  (hiring manager / recruiter / employee), contact classification.
- **Security baseline.** `ensure_public_url()` SSRF guard, robots handling,
  redirect validation, API-key auth with constant-time compare, in-process rate
  limiting, React escaping, deterministic extraction by default, secrets from
  env only, retention/purge, logs without PII.
- **Provider infrastructure.** SearXNG search; scraping chain (native httpx +
  trafilatura, Firecrawl Local, Crawl4AI, Playwright); ATS feeds for Greenhouse,
  Lever, Ashby and Pinpoint; careers-page fallback; robots-gated JobSpy wrapper
  with per-site isolation, rate limits, retries, timeouts and usage accounting.

### 2.3 What is missing or insufficient for the brief

| Requirement | Current state | Gap |
| --- | --- | --- |
| Candidate & configurable preferences | `CandidateProfile` with target titles/locations/countries, work modes, employment types, industries, skills, salary floor, exclusions, `work_authorization` (free string), `requires_sponsorship` (bool) | Authorization and sponsorship are **unset** in live data. No structured work-authorization countries, notice period, languages, relocation, or ordered geography priorities. No mode/automation limits. |
| Geography priority | Location score treats target city vs UAE vs outside; remote is a flat bonus | No ordered tiers (Dubai → Abu Dhabi → other UAE → UAE-eligible remote → worldwide remote → GCC sponsorship → international sponsorship). Unclear remote eligibility is not routed to review. |
| Discovery providers | SearXNG, Firecrawl Local (scrape only — `/v2/search` returns 501), ATS feeds (Greenhouse/Lever/Ashby/Pinpoint), careers-page links, JobSpy (Bayt only in practice) | No RSS/public-feed adapter, no generic schema.org `JobPosting` extraction, no Workable/SmartRecruiters/Teamtailor/Recruitee/BambooHR/Workday/Oracle adapters, no priority-company polling, no manual URL intake. Search-based company discovery has 0 recall on the existing seed set. |
| Job boards | JobSpy robots gate blocks LinkedIn and Indeed before request; Glassdoor flaky/not UAE-native; Bayt works but 17/24 queries timed out | Naukrigulf, GulfTalent, Wellfound and remote boards are not integrated. No verified free public feed exists for most; aggressive scraping is a legal/robots risk. Plan: public search/RSS where permitted, otherwise manual URL intake. |
| Extraction quality | Title, company, URL, location; descriptions often empty (`176/212 < 200 chars`); skills on 5, salary on 7 | Need full-field extraction with per-field provenance and an explicit `description_insufficient` flag; fetch and parse `JobPosting` JSON-LD; never guess salary/skills/seniority. |
| Expired / deleted / duplicate / reposted | Freshness expiry moves stale rows inactive; source rows track `is_active`; cross-provider dedupe | No active verification of postings (HTTP 404/410/gone text), no "closed after N successful polls", no content hash, no repost link, no duplicate-prevented metric, no fingerprint-level applied-role lock. |
| Scheduler | UTC intervals per campaign (`hourly/daily/weekly/monthly`); maintenance tick ~60 s | No timezone-aware schedules in Asia/Dubai, no 3h/30m/daily-at-time jobs, no priority-company target, no pause/resume/manual run-now per schedule, no email sync or summary jobs, no dedicated kill switch. |
| Qualification scoring | 7 components: title 22, skills 28, experience 14, location 16, industry 6, salary 6, semantic 8; threshold 50 (campaign) / 60 (default) | Requested weights are skills 30, experience 25, seniority 15, role relevance 15, location 10, compensation 5. No separate eligibility gate; exclusions are applied late; no structured explanation schema; no `needs_review`; no autopilot threshold 85. |
| CV variants & documents | One base CV + generated per-job tailored CV PDFs; deterministic fact gate | No managed variants with approval-for-autopilot, no cover letters, introductions, recruiter messages, application answers or summaries; no shared fact-gate library. |
| Answer bank | None | Needs approved answers with sensitivity flags and required explicit approval; never guess sensitive answers (visa, salary, nationality, disability, criminal, clearance, DOB, etc.). |
| Application engine | Record-only lifecycle; nothing sends or submits | No packages, channel adapters, attempts, evidence capture, manual handoff, Playwright form runner, email applications, `submission_uncertain`, reconciliation, or duplicate-application lock beyond `job_id`. |
| Modes & autopilot | None | No discovery/draft/approval/autopilot modes; no gate function; default must be approval; no 10/day cap, no employer permission flag, no kill switch. |
| Lifecycle | 12 statuses (`discovered … expired`) | Missing `qualified`, draft/approval states, `submitting`, `submitted` distinct from evidence, **`submission_uncertain`**, `manual_handoff`, `assessment_requested`, `withdrawn`. |
| Immutable history | `application_events` has no update/delete endpoint | Not enforced in DB/ORM: rows can be updated, and events cascade-delete with the application. Human decisions are not marked/locked against automation. No generic audit log. |
| Email monitoring | None | No OAuth accounts, encrypted tokens, polling cursor, threads/messages, classification, application linking, reply drafts, approval-gated sending. No connector credentials exist. |
| Outreach | Discovery of contacts and `application_contacts` draft text; nothing sends | No role-specific outreach drafts, approval gate, per-company contact cap/cooldown or auto-send prevention (currently no send path at all). |
| Dashboard | Overview, Jobs (+detail, sort, tailored CV), Applications, Companies, People, Campaigns, Runs, Settings, Job hunt; light/dark theme | Missing approval queue, email responses, interview calendar, CV management, answer bank, schedules, provider health detail, execution/attempt logs, analytics, manual URL intake, mode/autopilot settings. |
| Analytics | Overview counters, provider usage/cost, run stats | No discovery/qualified/duplicates-prevented/submissions/success/response/interview rates, CV/source/category performance, time-to-apply, skip reasons, daily rollups or summaries. |
| Security for the new scope | Env-only secrets; single operator API key; no scoped permissions | No encrypted credential store, no per-key scopes, no encryption for sensitive answers, no automated-content prompt-injection boundaries for emails/forms/drafting, no immutable audit trail, no kill switch, no evidence-artifact protection policy. |
| Ops | Compose stack, worker maintenance, retention purge, JSON logs, Prometheus metrics | No backup/restore runbook for evidence + keys, no dead-letter UI, no per-provider circuit breaker, no submission reconciliation runbook. |

---

## 3. Provider evaluation

### 3.1 What the evidence says

| Provider / source | Status | Evidence | Verdict |
| --- | --- | --- | --- |
| SearXNG | Live | Self-hosted at `127.0.0.1:8888`; used for search | **Keep** as the search layer for discovery snippets and company/careers URL discovery. Engine routing is configuration. |
| Firecrawl Local | Live/optional | Scrape/map/crawl work locally; `/v2/search` returns `501 CLOUD_ONLY` with cloud off | **Keep** as an optional scraper only. Never wire it to discovery search. |
| Native scraper (httpx + trafilatura) | Default | Used for company sites/careers pages | **Keep** as default; deterministic and cheap. |
| Crawl4AI | Optional, off | Wrapper exists; search relies on third-party SERP keys | Defer; not needed. |
| Playwright | Installed, used for CV PDFs | `PLAYWRIGHT_ENABLED=false` by default for scraping | Use for PDFs; later only for allowlisted ATS form fallback, never for CAPTCHA/login bypass. |
| JobSpy 1.5.0 | Opt-in wrapper | Bayt: 72 rows in 19 Dec run, 17/24 queries timed out, 49 merges. LinkedIn/Indeed blocked by robots pre-request. Glassdoor unreliable in UAE. | **Keep for Bayt only** with slow cadence; keep robots gate. Do not present blocked boards as working coverage. |
| LinkedIn | Blocked by robots/terms | Blocked before request; no login/scraping allowed | Automated discovery **excluded**. Manual URL intake only; permitted public/partner APIs only if the operator supplies authorized access. |
| Indeed | Blocked by robots | Blocked before request | Automated board scraping excluded; manual URL intake only (or verified official API if access exists). |
| Bayt | Working | 77 jobs in DB; main board source | Keep as primary board via JobSpy; add incremental queries and retry/backoff; partial coverage accepted and shown honestly. |
| Glassdoor | Unreliable | Timeouts and location errors in UAE PoC | Lower priority; keep opt-in, no reliance. |
| Naukrigulf, GulfTalent, Wellfound | Not integrated | No verified free public feed known; scraping may conflict with robots/terms | Evaluate RSS/public pages where permitted in Phase 2; otherwise manual URL intake. Never bypass protections. |
| Remote boards (e.g. RemoteOK, We Work Remotely, Remotive) | Not integrated | Many publish RSS/JSON feeds | Add a generic **RSS/JSON feed adapter** (configured URLs) and `JobPosting` schema.org extraction for remote boards. |
| Company careers pages | Existing fallback | Link extraction with title hints; often no descriptions | Upgrade to `JobPosting` JSON-LD extraction and per-job detail fetch with provenance. |
| Firecrawl Cloud / paid APIs | Disabled | Requires key + flag; costs money | Off by default. Optional later if operator wants broader coverage. |

### 3.2 ATS adapters

| ATS | Requested | Now | Proposed approach |
| --- | --- | --- | --- |
| Greenhouse | Yes | Feed exists (`boards-api.greenhouse.io`) | Extend to full description content (`content=true`), apply URL, location, updated/posted dates, field provenance. |
| Lever | Yes | Feed exists (`api.lever.co/v0/postings`) | Add description/categories/lists, apply URL, workplace type, createdAt. |
| Ashby | Yes | Feed exists (`posting-api/job-board`) | Add description HTML, compensation when included, employment type, remote flag. |
| Workable | Yes | Missing | Public account widget/job-board feed; verify endpoints at implementation; map apply URL and structured fields. |
| SmartRecruiters | Yes | Missing | Public postings API per company; paginate; map postings. |
| Teamtailor | Yes | Missing (one Hirebase source row exists) | Public careers page JSON-LD/HTML (and optional API token); extract `JobPosting`. |
| Recruitee | Yes | Missing | Public offers API per company; map offers with description and apply URL. |
| BambooHR | Yes | Missing | Public careers listing/detail JSON (or HTML JSON-LD) per company; verify. |
| Workday | Yes | Missing | Tenant-specific public CXS endpoints; often protected/fragile. POC: URL detection + manual URL intake + schema.org extraction. Automated crawl only when a tenant is explicitly configured and permitted. |
| Oracle Recruiting | Yes | Missing | Pod/tenant-specific public requisition API; same staged approach as Workday. |

Adapter contract stays `JobRecord` → normalise → `JobOpening` + `JobSource`.
Every field carries source URL and extractor; missing stays `None`.

### 3.3 Email connectors (Phase 3, design now)

| Connector | Recommendation | Notes |
| --- | --- | --- |
| Gmail API (OAuth 2.0) | Preferred for Gmail/Workspace | Minimal scopes, incremental sync with `historyId`; send only after explicit approval; refresh token encrypted. |
| Microsoft Graph (OAuth 2.0) | Preferred for Outlook/Microsoft 365 | Minimal scopes, delta sync; send gated the same way. |
| IMAP + SMTP with app password | Fallback only | Credentials encrypted in the secret store; default read-only; must never log credentials. |
| No connector | Current state | **Blocked until the operator authorizes an account.** Email phases can be developed against fixtures, but not live-tested without consent. |

No paid provider is needed for the POC. The POC requires no OAuth, no paid key
and no SMTP access.

---

## 4. Target architecture

### 4.1 Principles

1. **Extend the modular monolith.** Same FastAPI app, PostgreSQL database, task
   queue, worker, Next.js dashboard and MCP server. No Redis, no message broker,
   no new service mesh, no vector store.
2. **Evidence before action.** Every job field, qualification, generated
   document, attempt and email classification is traceable to a source. Missing
   data stays missing and becomes `needs_review`, not a guess.
3. **Deterministic first.** Scoring, eligibility extraction, form-field
   mapping and email-classification rules run without an LLM. An LLM (local
   Ollama by default, off) may only classify/draft with structured output, no
   tools, and must pass a fact gate. Nothing an LLM outputs executes directly.
4. **One policy gate for outbound actions.** Submission, email sending and
   recruiter outreach all call `application_policy.can_submit/can_send`.
   Default mode is `approval`; autopilot is off until explicitly enabled;
   emergency stop is checked immediately before every outbound request.
5. **Human decisions are sticky.** Approvals, edits, rejections, classifications
   and links made by the operator are stored with `decided_by = human:<id>` and
   never overwritten by automation. Approvals bind to a content hash; changed
   content needs new approval.
6. **Immutable history.** `application_events`, `audit_events`,
   `application_attempts`, `evidence_artifacts`, `job_lifecycle_events` and
   `email_classifications` history rows are append-only (ORM guard + DB
   trigger/permissions); applications are archived, never cascade-deleted.
7. **Least privilege.** New integrations use minimal OAuth scopes, encrypted
   secrets, scoped API keys and read-only defaults (e.g. email sync does not
   mark messages read unless configured).

### 4.2 Components and data flow

```
 Asia/Dubai schedules ──► scheduler tick (worker maintenance + dedicated loop)
        │  unique (schedule, scheduled_for)
        ▼
 discovery_runs / generic task queue (existing discovery_tasks)
        │
        ├──► Discovery stage ──► providers:
        │       ATS feeds (10), careers pages/JSON-LD, RSS/JSON feeds,
        │       JobSpy(Bayt), SearXNG, manual URL intake
        │         │
        │         ▼
        │    normalise → dedupe → JobOpening + JobSource
        │    field provenance, description fetch, duplicate counter
        │         │
        │         ▼
        │    lifecycle monitor: verify open/closed/gone/repost
        │         │
        │         ▼
        ├──► Qualification v2 ──► eligibility gate (eligible/needs_review/ineligible)
        │       + weighted score 30/25/15/15/10/5 + structured explanation
        │       → JobMatch (versioned) → skip reasons / qualified
        │         │
        │         ▼
        │    Approval queue (JobApplication workflow, mode=approval by default)
        │       Operator approves / rejects / requests more info
        │       [POC ENDS HERE — approval marks "approved for manual handoff"]
        │
        ├──► [Phase 2] Package builder: approved CV variant + fact-gated cover
        │       letter/intro/answers + extracted form questions → package hash
        │         │
        │         ▼
        │    Application engine (mode-gated): choose channel
        │       email | structured ATS adapter | Playwright form | manual handoff
        │         │ single attempt, idempotency key
        │         ▼
        │    Attempt + evidence artifacts → submitted / failed / submission_uncertain
        │       reconcile uncertain before any retry
        │
        ├──► [Phase 3] Email sync (30m) → threads/messages → classify → link
        │       → draft reply (fact-gated) → operator approval → send
        │       → interview suggestions / calendar / status suggestions
        │
        ├──► [Phase 3] Recruiter outreach drafts (capped per company, approval)
        │
        └──► [Phase 4] Analytics rollups, daily summary, autopilot (gated)
```

### 4.3 Scheduling and queue model

Reuse `discovery_tasks` as the single queue. Add a `schedules` table and a
`task_registry` dispatching `task_type` to handlers. Keep the existing campaign
scheduler working for compatibility; move the new platform jobs to `schedules`.

- All timestamps stored in UTC; recurrence evaluated in `Asia/Dubai`
  (`zoneinfo.ZoneInfo`, no new dependency). Store cadence as
  `{"kind":"interval","minutes":180}` or `{"kind":"daily","time":"08:00"}`.
- `discovery_runs` gets `schedule_id` (nullable) and `scheduled_for`; unique
  `(schedule_id, scheduled_for)` prevents double-firing on crash/restart.
- Default schedules (all editable/pausable, created disabled except discovery
  when the POC is enabled):

| Schedule | Cadence (Asia/Dubai) | Notes |
| --- | --- | --- |
| Job discovery | every 3 hours, anchored 00:00 | ATS, careers, JobSpy(Bayt), feeds; incremental terms |
| Priority company poll | hourly | Only `company_watchlist` high priority companies; cheap feeds first |
| Email sync | every 30 minutes | No-op until an email account is connected |
| Daily summary | 08:00 daily | Stored summary + dashboard; optional self-email later |
| Expired cleanup | 02:00 daily (+ maintenance tick) | Close/expire stale jobs/sources, flag reposts |
| Reconcile uncertain submissions | every 15 minutes | Phase 2; checks evidence/confirmations, never re-submits blindly |

- Pause/resume per schedule (`enabled`, `paused_at`), run-now endpoint, no
  overlapping run for the same schedule by default, cooperative cancellation.
- Worker: existing claim/retry/backoff, idempotency keys, stale-task reclaim.
  Add jitter, error classification and per-provider circuit breaker
  (`provider_state`). Optionally run a second worker process for automation
  tasks so discovery is not starved; still one queue.
- **Emergency stop:** `automation_policy.emergency_stop` plus per-schedule
  pause. Checked at task claim, before every outbound request and before every
  email send; discovery can optionally continue while outbound is halted.

### 4.4 Proposed module layout

```
backend/app/
  services/
    qualification.py        # eligibility gate + weighted scoring v2 + explanation
    application_policy.py   # modes, autopilot gates, caps, kill switch
    application_packages.py # package assembly, hash, versioning, fact gate
    answer_bank.py          # approved answers, sensitivity & explicit approval
    submission.py           # attempt state machine, evidence, reconciliation
    schedules.py            # Asia/Dubai schedule calc, due runs
    job_lifecycle.py        # verify closed/gone/repost, fingerprint locks
    job_intake.py           # manual URL intake + JSON-LD JobPosting parser
    email_sync.py           # connector polling, threading, dedupe
    email_classify.py       # rules then optional LLM, categories, evidence
    email_replies.py        # drafts, approval, send, sent-message records
    interviews.py           # interview rows, ICS export, reminders data
    analytics.py            # realtime metrics + daily rollups
    secrets.py              # AES-256-GCM secret store, key versions
    audit.py                # append-only audit events + redaction
  channels/                 # application submission adapters (Phase 2)
    base.py email.py ats_forms.py playwright_form.py manual.py
  providers/email/          # gmail.py graph.py imap_smtp.py (Phase 3)
  providers/jobs_feeds.py   # RSS/JSON feed + JSON-LD JobPosting extraction
  providers/ats_extra.py    # Workable, SmartRecruiters, Teamtailor, Recruitee,
                            # BambooHR, Workday/Oracle URL detection
```

---

## 5. Qualification and eligibility v2

### 5.1 Mandatory eligibility gate (runs before scoring, overrides score)

Each rule produces `pass | fail | needs_review` with a quoted evidence snippet
from the posting (or explicit "not stated") and the profile fact used. Rules:

1. **Posting open and fresh** — active, not expired, last verified within the
   freshness window; otherwise `fail`.
2. **Work authorization** — explicit citizenship/residency restriction
   ("UAE nationals only", "Saudi nationals", "US citizens only", "must be
   authorized to work in X") vs profile work-authorization facts. A nationality
   or citizenship restriction needs a recorded citizenship/nationality for that
   country; work authorization such as a residence visa does not satisfy it,
   and unknown nationality returns `needs_review`. Explicit work-authorization
   requirements compare against `work_authorization_countries`: `fail` when the
   restriction is explicit and not met, `needs_review` when ambiguous
   ("authorized to work in the US" with unclear remote location).
3. **Sponsorship** — "no sponsorship" / "cannot sponsor" combined with profile
   `requires_sponsorship = true` → `fail`. Explicit offers ("visa sponsorship
   is available", "benefits include an employment visa", "visa is provided")
   → `pass` when the profile requires sponsorship; a requirement to already
   hold an employment visa is not an offer and stays `needs_review`. If
   profile value is null → `needs_review`.
4. **Security clearance / licenses / certifications** — explicitly mandatory
   and absent from profile → `fail` if the profile explicitly records absence,
   else `needs_review`.
5. **Mandatory language** — explicitly required language absent from profile →
   `needs_review` (profile must list languages; never infer).
6. **Location/work mode** — explicitly onsite in a non-target location with no
   relocation allowed → `fail`; remote unclear or "remote (US)" without US
   authorization → `needs_review`; worldwide/UAE-eligible remote passes
   location gate.
7. **Work authorization unclear / not stated** — no rule broken but profile
   authorization facts are unset → `needs_review`. Autopilot requires
   `eligible`, never `needs_review`.
8. **Already applied / duplicate lock** — an active application exists
   (including `submission_uncertain`, interview, offer) or the role is a repost
   of an applied role within the configured window → `fail` for autopilot and
   flagged in the queue for human decision.
9. **Policy / suspicious signals** — illegal discriminatory requirement,
   obvious scam pattern, or employer automation permission missing → not
   scored as a refusal; flagged `needs_review` and skip reason recorded.

Eligibility reasons are stored separately from the numeric score in
`JobMatch.eligibility_status` and `eligibility_reasons`. A high score with
`needs_review` is never auto-submitted.

### 5.2 Scoring model (requested weights)

| Component | Weight | Deterministic signal | Missing-data behaviour |
| --- | ---: | --- | --- |
| Skills | 30 | Canonical skill extraction from description/title; required skills weighted over preferred; matched and missing lists | If skills cannot be extracted (thin description), component is marked low-confidence; no skills invented. Job flagged `description_insufficient`. |
| Experience | 25 | Profile `years_experience` vs explicit years range in posting; relevant-role experience from profile/CV evidence | No years stated → component not applicable, weights renormalise, explanation says so |
| Seniority | 15 | Parsed posting seniority (intern…executive) vs target/current level; over/under qualification penalty | Unknown → not applicable, renormalised |
| Role relevance | 15 | Target titles + role-family classification (QA, integration, backend, Python, full-stack, AI application) | Classified from title first, description second; "other" family scores low |
| Location | 10 | Ordered tiers: Dubai 1.0 → Abu Dhabi 0.95 → other UAE 0.85 → UAE-eligible remote 0.85 → worldwide remote 0.70 → GCC sponsorship 0.55 → international sponsorship 0.45 → unknown 0.30; work-mode mismatch penalty | Unknown → low score + explanation; never a pass for eligibility |
| Compensation | 5 | Annualised disclosed salary vs profile floor/currency | Not disclosed → not applicable (never a fake zero); explanation says "not disclosed" |

- Total = weighted sum over applicable components normalised to 0–100. Round
  to one decimal. Store component scores, weights, contributions, matched /
  missing skills and detail strings.
- Existing user exclusions (titles/keywords/companies) remain hard
  disqualifiers and appear as `hard_blockers`; the phase order makes "civil
  QA/QC" noise fail cleanly without inflating scores.
- Optional LLM nudge remains off by default, clamped, logged and **cannot
  change eligibility**; if ever enabled, the deterministic score stays visible.
- Version string bumps to `weighted-v2`; existing 212 jobs are re-scored after
  migration, old matches stay queryable until replaced. A `skip_reason` is
  always present for anything not entering the queue.

### 5.3 Structured explanation contract

```json
{
  "version": "weighted-v2",
  "score": 87.4,
  "threshold": 85.0,
  "eligibility": {
    "status": "eligible",
    "rules": [
      {"rule": "work_authorization", "status": "pass", "profile_fact": "UAE resident, no sponsorship required", "evidence": "..."},
      {"rule": "sponsorship", "status": "pass", "evidence": "Visa sponsorship provided"}
    ]
  },
  "components": {
    "skills": {"weight": 30, "score": 0.93, "contribution": 27.9, "matched": ["Playwright", "Python"], "missing": ["Kafka"], "detail": "..."},
    "experience": {"weight": 25, "score": 0.90, "contribution": 22.5, "detail": "4 yrs vs 3-5 yrs required"},
    "seniority": {"weight": 15, "score": 1.0, "contribution": 15.0, "detail": "mid-senior matches"},
    "role_relevance": {"weight": 15, "score": 0.87, "contribution": 13.1, "detail": "QA automation role family"},
    "location": {"weight": 10, "score": 0.95, "contribution": 9.5, "detail": "Abu Dhabi, UAE"},
    "compensation": {"weight": 5, "score": null, "applicable": false, "detail": "not disclosed"}
  },
  "hard_blockers": [],
  "skip_reason": null,
  "recommended_cv_id": "…",
  "description_quality": {"chars": 3120, "insufficient": false}
}
```

Every detail string is derived from posting text and profile/CV facts. No
requirement is invented to justify a score.

### 5.4 Mode and autopilot gates

Modes: `discovery` (discover/qualify only), `draft` (prepare packages, no
submission), `approval` (human approves each package), `autopilot` (policy
gated). New profiles default to **`approval`** for the platform workflow; the
POC ships with no submission path at all, so the practical POC mode is
`discovery`/`draft` up to the approval queue.

Autopilot requires **all** gates true at the moment of submission (implemented
in one function with a unit-tested truth table):

1. Global `automation_policy.autopilot_enabled = true` and
   `emergency_stop = false`; profile mode is `autopilot`.
2. Score ≥ 85 (and ≥ profile override if higher) on the current scoring
   version; `eligibility.status == eligible`; no unresolved `needs_review`.
3. Job is open, fresh, not expired, not a repost of an applied role; package
   generated from an approved CV variant approved for autopilot; fact check
   passed.
4. All mandatory form questions answered from approved answer-bank entries;
   sensitive answers explicitly approved; no unanswered required field.
5. No prior/active application for this job or its fingerprint (company +
   normalized title + city) within the configured window; no unresolved
   `submission_uncertain`.
6. Employer permission recorded (`companies.automation_allowed = true`,
   explicit human opt-in, channel supported) and a supported channel adapter
   exists.
7. No suspicious behavior: rolling 24h submissions ≤ 10 per profile, company
   daily cap, per-domain pacing, no CAPTCHA/login/TOS-blocker signal, provider
   circuit closed.
8. Audit event with the full gate snapshot is written before and after the
   attempt.

---

## 6. Application engine (Phase 2 design — not in POC)

### 6.1 Lifecycle

Extend `ApplicationStatus` and the validated transition table:

```
discovered → qualified → awaiting_approval → approved
          → (manual_handoff | submitting → submitted | submission_uncertain)
          → acknowledged / assessment_requested / interview_scheduled
          → offer_received / rejected / withdrawn / closed
   plus: needs_info, draft_ready, not_relevant, expired, follow_up_required
```

- `manual_handoff` means the operator must complete the application outside the
  engine (login, CAPTCHA, unsupported ATS, or user preference). It returns to
  `submitted` only with human attestation/evidence.
- `submitted` requires an evidence row (confirmation page/API response,
  screenshot, message ID). No evidence → not submitted.
- **`submission_uncertain`** is a first-class state whenever an outbound request
  may have reached the employer but a definitive confirmation was not received
  (timeout, connection reset, 5xx after click, lost browser, worker crash
  mid-submit, ambiguous response). From `submission_uncertain` a new attempt is
  forbidden until reconciliation finishes.
- Automated status changes never overwrite a status set by a human after the
  triggering event. Human overrides win and are audited.

### 6.2 Package generation

- Select an **approved CV variant** per role family (existing fact-gated
  tailoring produces the job-specific PDF).
- Generate a cover letter, short introduction, recruiter message and answers
  from a shared `fact_gate`: every claim must map to a profile/CV fact; new
  numbers, employers, dates, skills, certifications or contact details cause
  rejection. No LLM needed; optional local model must pass the same gate.
- Extract form questions deterministically (known field labels, ATS schemas);
  optional LLM classification of unknown labels with strict JSON schema, never
  auto-executed. Mandatory unanswered or sensitive-unapproved questions block
  submission and route to the operator.
- Package snapshot: `cv_version/hash`, document texts, answers with answer-bank
  versions, generator info, `content_hash`. Approval binds to this hash;
  editing creates a new version and resets to `awaiting_approval`.

### 6.3 Channels

| Channel | Behaviour | Evidence |
| --- | --- | --- |
| Manual handoff | Default for everything unsupported or login/CAPTCHA-gated (Workday/Oracle initially). Package + apply URL + checklist; operator marks submitted and attaches confirmation | Human attestation + optional screenshot/email |
| Email application | Only when the posting explicitly gives an application address; send via connected account after approval; never guess addresses from patterns | Sent message ID + stored outbound message; `acknowledged` only on employer reply |
| Structured ATS adapters | Greenhouse, Lever, Ashby, Workable, SmartRecruiters, Recruitee, BambooHR, Teamtailor where a stable application endpoint exists; adapter declares supported/required fields; unknown mandatory field or login → manual handoff | API/page confirmation + response hash |
| Playwright form runner | Last resort for supported forms; domain allowlist of employer/ATS hosts, no navigation to other domains, no CAPTCHA solving, no login bypass, no account creation; stop on unknown required field | Screenshot + final URL + confirmation text hash |
| Workday / Oracle Recruiting | Detection + manual handoff initially; automated submission only later with explicit employer permission and stable tenant configuration | Manual attestation |

- Official/public APIs and the employer's own form endpoints only; robots
  respected for crawling. No anti-bot evasion.
- No ATS account credentials stored in the POC; if login is required, hand off
  to the operator. Later optional encrypted credentials require explicit scopes.

### 6.4 Attempts, uncertainty and recovery

1. Before sending: re-evaluate policy gates; create `application_attempts` row
   with a unique `(application_id, package_hash, channel)` idempotency key and
   `request_fingerprint`; commit; set application `submitting`.
2. Perform exactly one submission attempt. Never automatically retry anything
   that may have transmitted.
3. Record outcome:
   - **Definitive success** → `succeeded`, application `submitted`, attach
     confirmation evidence.
   - **Definitive pre-send failure** (validation error, missing required
     answer, CAPTCHA before submit, login wall, explicit rejection) →
     `blocked`/`failed`, no submission occurred; return to `approved`/
     `needs_info`; retry allowed after remediation.
   - **Ambiguous** (timeout, reset, 5xx, lost page after submit, crash) →
     `uncertain`, application `submission_uncertain`; alert dashboard.
4. **Reconciliation** (scheduled every 15 min + manual): search connected email
   for confirmation from the employer/ATS, check known application-status
   endpoints where authorized, or require human confirmation. Resolve to
   `submitted` (confirmation found) or back to `approved` only with positive
   evidence nothing was received; otherwise leave `submission_uncertain`.
5. **Crash recovery:** startup/reclaim converts stale `submitting` attempts to
   `submission_uncertain`; never re-enqueue a submit task automatically.
6. Duplicate prevention: unique `job_id`; fingerprint lock
   (profile + company + normalised title + city) blocks a second active
   application including reposts until explicitly overridden by a human with a
   recorded reason.

---

## 7. Email, outreach and interviews (Phase 3 design)

### 7.1 Email monitoring

- Accounts stored in `email_accounts` with OAuth tokens in the encrypted secret
  store; scopes minimal; Gmail and Microsoft Graph preferred, IMAP fallback.
- Sync every 30 minutes in Asia/Dubai via schedule; incremental cursors;
  initial window configurable (default 90 days); provider message ID unique;
  threading via provider thread ID/references; sanitized text stored, raw HTML
  not rendered; attachments metadata only by default; never mark read by
  default.
- **Classification first pass (deterministic rules, no LLM):** sender domain
  and known ATS sender patterns, reply/thread headers, subject/body phrases
  with word boundaries, job title/company match, linked application context.
  Categories: `application_confirmation`, `recruiter_reply`,
  `interview_invitation`, `assessment_request`, `rejection`, `offer`,
  `information_request`, `other`.
- Optional LLM classification (off by default): strict JSON schema, evidence
  spans required, content treated as untrusted data, no tools. Low confidence →
  `other` + needs review.
- Application linking by sender domain/ATS domain + job title/company/reference
  + thread continuity. Ambiguous suggestions require human confirmation.
- Human-confirmed classification/link is locked; automation never overwrites.
- Status suggestions: confirmations support `submitted` evidence; rejections
  can suggest `rejected`; interview invitations create suggested interview
  rows; assessment requests create reminders. **Never auto-accept offers,
  assessments or employment terms/interview slots; those always need explicit
  human action.**
- Reply drafts are fact-gated and always require approval before sending —
  in every mode, including autopilot. Sending records the outbound message and
  is disabled by default until an account is connected and sending is enabled.

### 7.2 Recruiter / hiring-manager outreach

- Reuse `job_contacts` / `job_contact` ranking; prefer hiring manager then
  internal recruiter; skip agency recruiters unless explicitly chosen.
- Role-specific draft per contact, grounded in the job and verified profile
  facts; no bulk messaging; one active outreach per contact; cap contacts per
  company (default 1–2 per 30-day window) with cooldown; suppression and
  approved-email rules still apply at send time.
- Drafts always require approval; never auto-sent. Uses the same email-sending
  path and logs in `application_contacts` + `email_messages`.

### 7.3 Interview calendar

- `interviews` table holds confirmed interviews and suggestions from email.
- Dashboard shows upcoming interviews and a month calendar in Asia/Dubai;
  ICS export; optional reminders through the daily summary. No external
  calendar write scopes in the initial design (keeps OAuth minimal).

---

## 8. Data model changes

All changes additive via Alembic. PostgreSQL remains the target; SQLite tests
keep working (UUIDs, JSON, no Postgres arrays). POC tables are marked **[POC]**;
others are Phase 2–4.

### 8.1 Changes to existing tables

| Table | Change | Phase |
| --- | --- | --- |
| `candidate_profiles` | Add `application_mode` (default `approval`), `work_authorization_countries` JSON, `work_authorization_status`, `requires_sponsorship` stays, `notice_period_days`, `languages` JSON, `relocation_allowed` bool, `autopilot_min_score` (default 85, min 85 enforced), `max_applications_per_day` (default 10), `seniority_target`, `role_families` JSON | POC (facts/mode) |
| `candidate_cvs` | Add `variant_key`, `role_family`, `content_hash`, `approved_for_autopilot` bool default false, `approved_by`, `approved_at` | Phase 2 |
| `companies` | Add `automation_allowed` bool default false, `automation_allowed_by`, `automation_allowed_at`, `automation_block_reason` | Phase 2 |
| `job_openings` | Add `status` (`open`/`closed`/`expired`/`unverified`), `fingerprint`, `content_hash`, `description_hash`, `description_fetched_at`, `last_verified_at`, `closed_at`, `close_reason`, `repost_of_id` self-FK | POC |
| `job_sources` | Add `status`, `last_successful_poll_at`, `missing_polls` int, `http_status` | POC |
| `job_matches` | Add `eligibility_status`, `eligibility_reasons` JSON, `explanation` JSON, `threshold`, `passed_threshold` (existing in breakdown; lift to column for querying), `skip_reason`, `qualified_at`; bump `scoring_version` | POC |
| `job_applications` | Add `mode_at_submission`, `approved_package_id`, `blocked_reason`, `manual_handoff_reason`, `approved_by/approved_at`, `submitted_at`, `submission_fingerprint`, `next_action_at`, `decision_locked`; extend statuses; stop cascade delete of events/attempts | POC (statuses/events) / Phase 2 (submission fields) |
| `application_events` | Add `actor_type` (`human`/`automation`/`system`/`provider`), `actor_id`; enforce append-only (no update/delete; no cascade) | POC |
| `discovery_runs` | Add `schedule_id` nullable FK, `scheduled_for` nullable, `run_kind`; unique `(schedule_id, scheduled_for)` | POC |
| `application_contacts` | Add `content_hash`, `approved_by/approved_at`, `sent_message_id` for approval-gated outreach | Phase 3 |

### 8.2 New tables

| Table | Purpose / key columns | Phase |
| --- | --- | --- |
| `schedules` | `name`, `kind`, `timezone` (default `Asia/Dubai`), `recurrence` JSON, `enabled`, `paused_at`, `next_run_at`, `last_run_at`, `config` JSON, `created_by`, `updated_by`; index `(enabled, next_run_at)` | POC |
| `company_watchlist` | `company_id` FK unique, `priority` (`high`/`normal`), `enabled`, `check_interval_minutes`, `last_checked_at` | POC |
| `job_field_evidence` | Append-only per field: `job_id`, `field`, `value_summary`, `source_id`, `source_url`, `extractor`, `confidence`, `observed_at` | POC |
| `job_lifecycle_events` | Append-only: `job_id`, `source_id`, `event` (`seen`, `verified`, `closed`, `reopened`, `reposted`, `expired`, `manual_intake`), `detail` JSON, `actor`, `observed_at` | POC |
| `automation_policy` | Singleton row: `autopilot_enabled` false, `emergency_stop` false, `max_applications_per_day` 10, `min_autopilot_score` 85, `require_employer_permission` true, `email_send_enabled` false, `scheduler_timezone` `Asia/Dubai`, `updated_by/updated_at` | POC |
| `provider_state` | `provider` unique, `status`, `last_success_at`, `last_error_at`, `last_error`, `consecutive_failures`, `circuit_open_until`, `updated_at` | POC |
| `audit_events` | Append-only: `actor_type`, `actor_id`, `action`, `entity_type`, `entity_id`, `payload` redacted, `created_at` | POC (minimal) |
| `daily_metrics` | Rollups: `metric_date`, `profile_id`, `dimension_type`, `dimension_value`, `metric`, `value`; unique key | Phase 2/4 |
| `daily_summaries` | `summary_date` unique, `payload` JSON, `markdown` text, `created_at` | Phase 2/3 |
| `application_packages` | `application_id`, `profile_id`, `cv_id`, `job_cv_id`, `cv_file_hash`, `cover_letter_md`, `introduction`, `recruiter_message`, `answers` JSON snapshot, `content_hash`, `fact_check` JSON, `generator`, `status`, `approved_by/at` | Phase 2 |
| `answer_bank` | `profile_id`, `key`, `category`, `question`, `answer_text`, `encrypted_answer` (sensitive), `structured_value` JSON, `is_sensitive`, `requires_explicit_approval`, `version`, `approved_by/at`, `active` | Phase 2 |
| `application_questions` | `application_id`, `source`, `field_key`, `question_text`, `field_type`, `required`, `options` JSON, `is_sensitive`, `matched_answer_version`, `match_method/confidence`, `status` (`matched`/`needs_answer`/`approved`/`skipped`) | Phase 2 |
| `application_attempts` | `application_id`, `package_id`, `attempt_no`, `channel`, `adapter`, `idempotency_key` unique, `state` (`started`/`succeeded`/`failed`/`uncertain`/`blocked`), `request_fingerprint`, `started_at`, `finished_at`, `worker_id`, `error_code`, `error_message`, `confirmation_ref`; partial unique active attempt per application | Phase 2 |
| `evidence_artifacts` | `attempt_id`, `application_id`, `kind` (`screenshot`, `html_snapshot`, `confirmation_text`, `email_receipt`, `manual_attestation`), `path`, `sha256`, `mime`, `bytes`, `redacted`; append-only | Phase 2 |
| `secrets` | `name` unique, `kind`, `ciphertext`, `nonce`, `key_version`, `aad`, `scopes` JSON, `created_by`, `rotated_at`, `last_used_at`; never returned by API | Phase 2/3 (when first credential exists) |
| `api_keys` | `name`, `key_prefix`, `key_hash` unique, `scopes` JSON, `revoked_at`, `expires_at`, `last_used_at`; bootstrap env `ADMIN_API_KEY` keeps full scope | Phase 2 |
| `email_accounts` | `provider`, `email_address`, `secret_id`, `scopes` JSON, `enabled`, `sync_cursor` JSON, `last_sync_at`, `last_error` | Phase 3 |
| `email_threads` | `account_id`, `provider_thread_id`, `subject`, `participants` JSON, `application_id`, `classification`, `classification_status`, `link_status`, `needs_reply`, `last_message_at` | Phase 3 |
| `email_messages` | `thread_id`, `provider_message_id` unique, `direction`, addresses, `subject`, `snippet`, `body_text`, `received_at`, `attachments` metadata, `raw_ref`, `content_hash`, `untrusted_flags` JSON | Phase 3 |
| `email_classifications` | `message_id`, `category`, `confidence`, `evidence` JSON, `method` (`rules`/`llm`), `status` (`suggested`/`confirmed`/`overridden`), `human_category`, `decided_by/at` | Phase 3 |
| `email_reply_drafts` | `thread_id`, `in_reply_to_message_id`, `body_md`, `content_hash`, `fact_check` JSON, `status` (`draft`/`approved`/`sending`/`sent`/`failed`/`discarded`), `approved_by/at`, `sent_message_id` | Phase 3 |
| `interviews` | `application_id`, `thread_id`, `round_name`, `kind`, `starts_at`, `ends_at`, `timezone`, `location`, `meeting_url`, `interviewers` JSON, `status`, `source`, `confirmed_by_human`, `notes` | Phase 3 |

Existing `evidence` stays for company/person/contact evidence; job-specific
field provenance gets the typed table to support lifecycle queries and UI.

---

## 9. API additions

All new endpoints sit under `/api`, protected like existing routes; write
actions accept actor info and are audited. Phase 2 endpoints additionally
enforce API-key scopes (`jobs:write`, `applications:approve`,
`applications:submit`, `email:send`, `settings:write`, `secrets:manage`).

### POC endpoints

- `POST /api/jobs/intake` — manual job URL; validates public URL, detects ATS,
  parses `JobPosting`/JSON-LD, ingests via the same dedupe path, creates a run
  for traceability; returns job or run status.
- `POST /api/candidate-profiles/{id}/rescore` — re-score active or selected jobs
  with the current scoring version; returns summary counts.
- `GET /api/jobs/{id}` extension — includes `status`, provenance, qualification
  explanation, eligibility rules, skip reason, recommended CV.
- `GET /api/approvals` — queue filters: score range, eligibility, source,
  location, company, date, state; server-side sort with deterministic
  tie-breakers.
- `POST /api/applications` extension — creates workflow row from a qualified
  job (mode defaults approval/discovery); `PATCH /api/applications/{id}`
  supports approve / reject / request-info / skip reasons with validated
  transitions.
- `GET/POST /api/schedules`, `PATCH /api/schedules/{id}` (pause/resume/edit),
  `POST /api/schedules/{id}/run-now`, `GET /api/schedules/{id}/runs`.
- `GET/PATCH /api/automation-policy` — mode, autopilot flag, caps, kill switch
  toggle; `POST /api/automation/emergency-stop` and `/resume`.
- `GET /api/providers/health` — status, last success/failure, consecutive
  failures, circuit state, blocked-board info, recent spend.
- `GET /api/analytics/poc-summary` — discovery, qualified, duplicates
  prevented, approval decisions, skip reasons, time-to-qualify.
- Profiles/CVS endpoints extended for new profile facts.

### Phase 2 endpoints (application engine)

- `POST /api/applications/{id}/package` (generate/refresh),
  `PATCH /api/applications/{id}/package` (edit → new version),
  `POST /api/applications/{id}/approve` (binds hash), `/reject`,
  `/request-info`, `/manual-handoff/confirm` (attestation + evidence),
  `/reconcile`, `/withdraw`.
- `POST /api/applications/{id}/submit` — policy-gated; only approved package;
  returns attempt id/state or manual handoff instructions.
- `GET /api/attempts/{id}`, `POST /api/attempts/{id}/evidence`.
- CRUD `/api/answer-bank`, `POST /api/answer-bank/{id}/approve`.
- `POST /api/candidate-cvs/{id}/approve`, `GET /api/candidate-cvs/{id}/preview`.
- `POST /api/jobs/{id}/outreach-drafts`; `POST /api/outreach/{id}/approve`.
- `GET/POST/DELETE /api/secrets` (metadata only; write-only values).
- `GET/POST/DELETE /api/api-keys` (scopes).

### Phase 3 endpoints (email, interviews)

- `GET /api/email/accounts`, `POST /api/email/accounts/connect` (returns OAuth
  authorization URL), `GET /api/email/oauth/callback`,
  `POST /api/email/accounts/{id}/sync`, `DELETE /api/email/accounts/{id}`
  (revoke + delete tokens).
- `GET /api/emails` (filters: classification, needs_reply, linked, account),
  `GET /api/emails/{id}`, `POST /api/emails/{id}/link`,
  `POST /api/emails/{id}/classify` (human override),
  `POST /api/emails/{id}/draft-reply`.
- `POST /api/email-drafts/{id}/approve`, `/send`, `/discard`.
- `GET/POST /api/interviews`, `PATCH /api/interviews/{id}`,
  `GET /api/interviews/{id}.ics`, `GET /api/interviews/calendar?month=`.
- `GET /api/analytics/...` (funnel, providers, sources, cv-variants,
  categories, skips, costs), `GET /api/daily-summaries`.

MCP server: expose read-only querying and approval actions where safe; all
mutating or outbound tools require explicit scopes and the existing
`approved=true`-style confirmation; no secret values, no autonomous send or
submit tools.

---

## 10. Dashboard additions

Follow existing conventions: server components for reads, `tryApi` for error
panels, same-origin proxy for writes, system-preference theme with
`leadforge-theme`, no client-side secrets.

| Page / section | Content | Phase |
| --- | --- | --- |
| Approvals (`/approvals`) | Queue with filters, eligibility badge, score breakdown, matched/missing skills, evidence quotes, recommended CV, approve/reject/skip with reason | POC |
| Jobs | "Add job URL" intake; explanation panel; lifecycle status; provider/source provenance; repost badge | POC |
| Schedules (`/schedules`) | Next/last run in Asia/Dubai, pause/resume, run-now, run history, per-schedule error | POC |
| Providers (`/providers` or section) | Health, circuit state, blocked boards, spend | POC (enhanced) |
| Runs / execution logs | Task results, attempts, evidence links, dead letters, audit events | POC basic / Phase 2 full |
| Settings | Profile facts/eligibility, mode, autopilot gates/caps, kill switch, API keys, email accounts | POC profile/policy / later rest |
| CVs (`/cvs`) | Variant list, preview, approve for autopilot, tailored history | Phase 2 |
| Answer bank (`/answer-bank`) | Categories, sensitive flags, approval state, versions | Phase 2 |
| Email (`/emails`) | Threads, category badges, linked application, reply drafts and approvals | Phase 3 |
| Interviews (`/interviews`) | Upcoming list + month calendar (Asia/Dubai), ICS download | Phase 3 |
| Analytics (`/analytics`) | Funnel, rates, CV/source/category performance, time-to-apply, costs, skip reasons | Phase 2 lightweight / Phase 4 full |

---

## 11. Security design additions

The existing controls in `docs/SECURITY.md` stay in force (SSRF guard, robots,
approved-only export, contact classification, no raw HTML rendering, env
secrets, API key auth, rate limiting, retention). New scope requires:

| Threat | Control |
| --- | --- |
| Stored email OAuth tokens / IMAP passwords / future ATS credentials | `secrets` table encrypted with AES-256-GCM (`cryptography`), unique nonce, AAD bound to secret name, master key from env/file (`0600`) outside DB, `key_version` for rotation. Write-only API; never returned by API, logs, MCP or dashboard. Decrypt only in the service performing the call. |
| Sensitive answer-bank entries (visa, salary, nationality, disability, criminal, DOB, etc.) | Flagged `is_sensitive`, stored encrypted or access-restricted, require explicit per-answer approval, never auto-filled, never included in logs/exports. Never infer nationality or authorization from name/CV. |
| Scoped permissions | `api_keys` with hashed keys and explicit scopes; bootstrap env key retains full scope; MCP tools check scopes; outbound actions require dedicated scopes; secrets only via service role. |
| Secrets in logs | Redaction filter for tokens, auth headers, cookies, passwords, secret values, email bodies (truncate/summarize), sensitive answers; structured logs get actor/run/task/attempt IDs, never secret payloads. Evidence artifacts strip headers/cookies and are saved outside the web root with `0600`. |
| Prompt injection via job descriptions, emails, form HTML, file names | Treat all external text as untrusted data: deterministic extraction/rules first; LLM calls get fenced content, explicit data-not-instructions framing, structured output schema, no tools/network, output validation and fact gate; never follow URLs/instructions found in content; UI escapes everything; HTML sanitized and remote images not loaded. Tests include injection payloads. |
| Unauthorized / accidental outbound action | Single policy gate for submit/send; default approval mode; autopilot off by default; global emergency stop; per-schedule pause; employer automation permission; daily caps; idempotency; `submission_uncertain` blocks retries; all attempts and gate snapshots audited. |
| Playwright navigation abuse | Domain allowlist of employer/ATS hosts; abort non-public/non-allowlisted subrequests; no CAPTCHA solving, no login bypass, no downloads/execution of untrusted files; final URL and artifacts validated. |
| Tampering with history/decisions | Append-only enforcement on events/attempts/artifacts/classifications (ORM guards + DB triggers/privileges); no cascade deletes; human decision fields locked with `decided_by`; approvals bound to content hashes. |
| Email privacy | Minimal OAuth scopes, read-only sync default, explicit send enablement, no auto-send, sanitized storage, retention policy for messages/attachments, account revoke deletes tokens. |
| Supply chain / dependency surface | Keep dependencies minimal; new ones justified (e.g. `cryptography` already likely present via Playwright/httpx stack; confirm). No new queue/search infrastructure. |

---

## 12. Analytics definitions

| Metric | Definition | Source |
| --- | --- | --- |
| Jobs discovered | New canonical jobs + sources ingested in period | `job_openings`, `job_sources`, lifecycle events |
| Jobs qualified | Matches with `passed_threshold` and `eligibility_status = eligible` | `job_matches` |
| Needs review | Matches with `eligibility_status = needs_review` | `job_matches` |
| Duplicates prevented | Source records merged into an existing canonical job instead of creating a new one | Stored on task/run result + lifecycle summary |
| Submissions attempted / confirmed | Attempts in `succeeded` / total started; `uncertain` reported separately, never counted as success | `application_attempts`, evidence |
| Success rate | Confirmed submissions divided by approved packages (and per channel) | Events + attempts |
| Response rate | Confirmed submissions with a human recruiter reply within 30 days divided by confirmed submissions | `email_threads`/messages linked to applications |
| Interview rate | Applications reaching `interview_scheduled` (or confirmed interview row) divided by confirmed submissions | `application_events`, `interviews` |
| CV performance | Response/interview rate by CV variant id/hash | Package/CV linkage + events |
| Source / provider performance | Qualified and applied counts, response rate, cost per qualified job by provider/board | Source, provider_usage |
| Category performance | Response/interview rate by role family/category | Job classification + events |
| Time-to-apply | Median hours from `qualified` to `submitted` (also approval wait separately) | Events |
| Cost | Sum of `provider_usage.cost_usd` by provider/period; $0 baseline | `provider_usage` |
| Skip reasons | Counts by eligibility failure, exclusion, threshold, description insufficient, duplicate lock | `job_matches`, events |

Realtime SQL for dashboard cards; `daily_metrics` rollup task for trends. No
data warehouse or chart dependency needed for the POC.

---

## 13. Testing strategy

- **Unit (pure logic):** scoring v2 weights/renormalisation, missing-data
  handling, eligibility rules (UAE nationals only, no sponsorship, US-only
  remote unclear, clearance, language, unset profile → needs_review), skip
  reasons; autopilot gate truth table; lifecycle transition validation including
  `submission_uncertain`; duplicate fingerprint and repost logic; schedule
  next-run calculations across Asia/Dubai midnight; package content hash
  invalidation; answer sensitivity and explicit approval; email-classification
  rules; fact gate rejects invented skills/numbers; redaction filter.
- **Provider parsing with realistic fixtures:** each new ATS feed and job-board
  row shape, `JobPosting` JSON-LD pages, Bayt timeouts/retries, missing fields
  stay `None`; profile/company corroboration regression cases from existing
  audit.
- **Untrusted content corpus:** job descriptions/emails/forms containing
  instruction-injection payloads must not cause actions, link changes, answer
  changes or secret disclosure; LLM paths tested with fakes only.
- **API tests:** extend `test_api.py` with SQLite session fixture: manual
  intake, approvals, schedules, policy/kill switch, answer bank, draft approval,
  manual handoff evidence, scope enforcement, 403/409/422 cases.
- **Channel and runner tests:** local fixture ATS/email servers; Playwright
  against local form pages; simulated timeout after submit asserts
  `submission_uncertain` and zero automatic retry; crash/reclaim converts
  `submitting` to `submission_uncertain`; idempotency prevents double attempts;
  failed polls never falsely close/expire jobs.
- **Regression:** all 212 existing tests stay green; every fixed data-quality
  false positive gets a test.
- **Dashboard smoke:** existing Playwright light/dark verification pattern
  extended to new pages, no console errors, proxy writes only.
- **No live employer submissions in CI.** Live smoke tests (if ever) are
  explicit, opt-in, against a sandbox/own account and never gate CI.

---

## 14. Deployment and operations

- **Deployment stays Docker Compose** (`postgres`, `searxng`, `api`, `worker`,
  `web`). Add optional second worker service for automation queues and,
  later, no new datastore. Playwright Chromium already needed for CV PDFs.
- **Migrations:** additive Alembic revisions; usernames/URLs preserved; indices
  on new lookup paths (`eligibility_status`, `next_run_at`, `fingerprint`,
  `status`). Seed default schedules and `automation_policy` singleton with
  `autopilot_enabled=false` and `emergency_stop=false`; profile mode defaults
  `approval`/POC discovery.
- **Configuration:** new env vars documented in `.env.example` (scheduler
  timezone, master key for future secret store, caps defaults). Master key
  generated locally (`openssl rand -base64 32`), stored `0600` outside DB and
  backed up separately from the database when Phase 2 begins.
- **Backups:** nightly `pg_dump` + weekly restore test; evidence artifact and
  CV directories included once Phase 2 stores them; document restore order
  (DB, artifacts, key).
- **Operations runbook:** start/stop; pause/resume schedule; emergency stop;
  dead-letter inspection/retry rules (never blind retry submit); reconcile
  uncertain submissions; rotate/revoke API keys, email accounts, secrets; key
  rotation; purge evidence/emails per retention; provider circuit reset.
- **Observability:** existing JSON logs + Prometheus metrics extended with
  queue depth/oldest task, schedule lag, approvals pending, attempts by state,
  email sync lag, circuit states, duplicate merges; scrape labels never include
  PII. Dashboard execution logs show task/attempt timeline.
- **Rollback:** features ship behind settings/schedules; disabling discovery
  schedule, `autopilot_enabled` or `email_send_enabled` reverts behavior without
  schema rollback. Additive migrations are backward compatible.

---

## 15. Limitations and risks

1. **Coverage is inherently partial.** LinkedIn/Indeed are blocked by robots
   and excluded from automated scraping; Bayt times out; Workday/Oracle tenants
   are fragile and often protected. The product must display coverage honestly
   rather than implying complete market coverage.
2. **Thin job descriptions** (83% currently under 200 chars) cap qualification
   quality. Fixing extraction and backfilling detail pages is part of the POC;
   jobs without descriptions go to `needs_review`, not autopilot.
3. **Eligibility cannot be fully read from postings.** Unknown requirements
   route to `needs_review`. The profile facts (work authorization, sponsorship,
   notice, languages) must be supplied by the operator; nothing is inferred.
4. **Heuristic scoring is not a judgment.** The explanation is auditable but
   not guaranteed accurate; human approval remains the default. Optional LLM
   assistance is off and cannot change eligibility.
5. **ATS submission adapters are brittle and legally sensitive.** Forms change,
   some ATS terms restrict automation, and anti-bot measures must not be
   bypassed. Therefore submission support is staged, employer-permission gated,
   default manual handoff, and Playwright is the last resort without login or
   CAPTCHA handling.
6. **Email classification is imperfect.** Human-confirmed labels/links are
   locked; uncertain items require review; offers, assessments and contract
   terms are never auto-accepted.
7. **No US work authorization.** US-only or ambiguous US-remote roles are
   flagged `needs_review` or `ineligible`, never auto-submitted.
8. **Duplicate and repost detection is heuristic.** Fingerprint locks and
   repost links reduce double applications; ambiguity goes to a human override
   with reason, never silently.
9. **Single-operator app.** Scoped API keys improve least privilege but there is
   no multi-user RBAC/SSO; deployment is local/trusted network behind TLS.
10. **OAuth verification friction.** Gmail restricted scopes may require app
    verification for non-testing use; personal/test mode is the practical path.
11. **Existing live data is thin and partly unverified.** Re-scoring the 212
    existing jobs will produce lower, more honest scores; approval queue must
    tolerate `needs_review` and missing data.
12. **Estimated effort is indicative**, not a commitment; provider endpoints
    must be verified during implementation.

---

## 16. Recurring costs

| Item | Baseline (recommended) | Cost |
| --- | --- | --- |
| SearXNG, Postgres, FastAPI, Next.js, worker | Self-hosted Docker Compose | $0 software; existing machine/electricity |
| JobSpy / public ATS feeds / careers pages / RSS | Open source/public endpoints | $0 |
| Local LLM (Ollama) | Optional, off by default | $0 if local |
| Gmail/Microsoft OAuth | Personal account integration | $0 |
| CV PDF rendering / Playwright | Local Chromium | $0 |
| Paid job/contact providers (Firecrawl Cloud, Hunter, Prospeo, LLM APIs) | Disabled unless key + flag | $0 baseline; variable if enabled |
| Hosting (if moved off local machine) | Small VPS + object storage/backups | ~$10–40/month indicative, only if deployed remotely |

Guardrails remain: paid providers require both key and explicit enabled flag;
`provider_usage` records spend; new integrations default off; the POC has no
paid dependency.

---

## 17. Roadmap and recommended POC

### 17.1 POC — "Verified pipeline to the approval queue" (recommended now)

**Goal:** prove LeadForge can discover fresh, well-described, deduplicated UAE
jobs on a reliable Asia/Dubai schedule, score them with the requested model and
eligibility gate, explain every decision, and present a trustworthy approval
queue — **with zero outbound sending or submission capability.**

Scope:

1. **Profile eligibility facts and configurable preferences** — structured
   work-authorization countries/status, sponsorship requirement, notice,
   languages, relocation, ordered location priorities, role families, mode
   (`approval` default). Editable in Settings; no hardcoding; no inferred
   sensitive data.
2. **Discovery and extraction v2** —
   - Add ATS adapters: Workable, SmartRecruiters, Teamtailor, Recruitee,
     BambooHR; enrich Greenhouse/Lever/Ashby with descriptions, apply URLs,
     dates. Workday/Oracle: URL detection + manual intake (automated feed only
     when tenant configured).
   - Generic `JobPosting` JSON-LD parser + careers detail fetch; generic
     RSS/JSON feed adapter; manual job URL intake endpoint + UI.
   - Enable JobSpy for Bayt with slower cadence/retry; keep robots gate and
     honest blocked-board reporting. No LinkedIn/Indeed scraping.
   - Per-field provenance; flag `description_insufficient`; backfill thin
     descriptions for existing scored jobs where safe.
3. **Dedupe and lifecycle** —
   - Duplicate-prevention counter on merges; fingerprint/content hash; verify
     postings on polling (404/410/gone text, absence from fully successful ATS
     feed after N polls); close/expire; repost linking; append-only lifecycle
     events. Never apply twice foundation (unique job, fingerprint lock table
     prepared).
4. **Schedules (Asia/Dubai)** —
   - `schedules` + `company_watchlist`; discovery every 3h, priority companies
     hourly, expired cleanup daily; manual run-now; pause/resume; no overlapping
     runs; idempotent scheduled runs; `provider_state` circuit breaker.
5. **Qualification v2** —
   - Mandatory eligibility gate with `pass/fail/needs_review` and evidence;
   - weighted scoring skills 30, experience 25, seniority 15, role relevance
     15, location 10, compensation 5 with missing-data renormalisation;
   - structured explanation stored in `job_matches`; skip reasons; re-score
     existing jobs; `weighted-v2`; LLM stays off.
6. **Approval queue** —
   - Application workflow rows for qualified/needs-review jobs with statuses
     `qualified → awaiting_approval → approved/rejected/needs_info`; filters and
     deterministic sorting; approve/reject/skip with reason; immutable
     `application_events` (enforced); human-decision locks; recommended CV
     shown (existing CV/tailoring unchanged). **Approve does not submit — it
     records the human decision and prepares manual handoff.**
7. **Visibility and safety basics** —
   - Dashboard pages: Approvals, Schedules, manual URL intake on Jobs,
     explanation on job detail, provider health, execution log extension,
     policy/kill-switch settings, POC analytics summary (discovered, qualified,
     duplicates prevented, approval decisions, skip reasons, time-to-qualify).
   - Append-only `audit_events` for decisions and policy changes; global
     emergency stop (halts automation tasks); minimal `automation_policy`;
     profile mode default approval.

**Explicitly out of POC** (deferred to Phases 2–4): answer bank, cover
letters/intros/messages, CV variant approval/management, application packages,
any application submission, Playwright form submission, `application_attempts`
/ evidence artifacts, email OAuth/sync/classification/replies, recruiter
outreach sending, interview calendar, secret vault/API key scopes (no new
credentials exist in POC), full analytics rollups, autopilot.

**Why this is the simplest reliable POC:** it validates the riskiest inputs
(data quality, eligibility, dedupe, scheduling, explainability) using only
existing infrastructure and no external credentials; it produces immediate
value (a queue the operator can trust and act on manually); and it avoids
committing to submission adapters or email scopes before the qualification
inputs are proven.

**Exit criteria (suggested):**

- Scheduled discovery, priority polling and expiry cleanup run for 7 consecutive
  days on the Asia/Dubai schedule without duplicate runs; pause/resume/run-now
  work; a manual URL from each of the 10 requested ATS families is ingested or
  explicitly handed off.
- ≥ 60% of newly discovered jobs have descriptions ≥ 200 chars with field
  provenance (baseline 17% of all jobs; measure on new rows); zero fabricated
  fields; missing values stay `null`.
- All active jobs re-scored with `weighted-v2`; every score has a structured
  explanation and an eligibility status; 0 jobs lacking explanation in the
  queue; non-software QA noise excluded before queueing.
- Duplicate merges counted and visible; repost/closed detection tested against
  fixtures and observed live behavior; no job falsely expired on failed polls.
- Approval queue used end-to-end by the operator: approve/reject/skip actions
  produce immutable events; automated re-scoring never overwrites human
  decisions.
- Existing 212 tests stay green plus new unit/integration/API tests; dashboard
  smoke test passes light/dark; no new outbound send/submit route exists.

**Indicative effort:** ~8–12 focused engineering days (single developer +
agent), including tests and migration. Provider endpoint verification is the
main uncertainty.

### 17.2 Phase 2 — Application preparation and approval-mode submission

Answer bank (encrypted sensitive answers, explicit approval), CV variants with
approval, package builder (fact-gated cover letter/intro/answers), form-question
extraction, approval bound to content hash, manual handoff with evidence,
email-application channel, structured ATS adapters, Playwright fallback with
safe guards, `application_attempts` + evidence artifacts + `submission_uncertain`
+ reconciliation worker, API key scopes + secret store + audit log hardening,
analytics for approvals/submissions/time-to-apply. Modes `draft`/`approval`.
Autopilot still disabled. ~10–15 days.

### 17.3 Phase 3 — Email monitoring, outreach and interviews

Email account OAuth (Gmail/Microsoft) or IMAP fallback with encrypted tokens,
30-minute sync, classification rules + optional LLM, thread linking, fact-gated
reply drafts with approval-gated sending, recruiter/hiring-manager outreach
drafts with caps/cooldowns, interviews table + calendar + ICS, daily summary
(and optional self-email), status suggestions with human locks. ~8–12 days.

### 17.4 Phase 4 — Autopilot and analytics hardening

Enable autopilot behind the full gate checklist, employer permission allowlist,
rolling daily caps (10), reconciliation hardening, suspicious-behavior
detection, full analytics rollups (CV/source/category performance, response and
interview rates, costs, skip reasons), dead-letter UI, backup/restore runbooks,
retention for emails/artifacts, optional local LLM assist. ~5–8 days plus
operational observation.

---

## 18. Decisions requested

1. **Approve the POC scope in §17.1** (or request changes) before any
   implementation begins.
2. **Provide candidate eligibility facts** for the profile (work authorization
   in the UAE / countries, sponsorship requirement, notice period, languages,
   relocation, salary floor/currency) — these must be user-supplied and are
   currently unset.
3. **Confirm priority companies** for hourly polling, or approve starting with
   an empty watchlist and adding companies from the dashboard.
4. **Confirm LinkedIn and Indeed stay excluded from automated scraping**, with
   manual URL intake (and any authorized API access you supply) as the only
   path for those sources.
5. **For later phases only:** which email provider (Gmail/Workspace or
   Microsoft 365) should be connected first, so the OAuth connector can be
   designed accordingly. No credentials are requested now.
