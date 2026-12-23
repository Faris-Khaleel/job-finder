# API and MCP

Base URL: `http://localhost:8000`. All application routes are under `/api`.
Interactive docs: `/docs`, OpenAPI JSON: `/openapi.json`.

## Authentication

If `ADMIN_API_KEY` is set, every `/api/*` route except `GET /api/health` (and `/metrics`) requires:

```
X-API-Key: <key>
```

or `Authorization: Bearer <key>`. With an empty `ADMIN_API_KEY` the API is open
(local development only). The dashboard never exposes the key to the browser:
server components call the API directly and browser writes go through the
same-origin proxy `/api/proxy/[...path]`.

### Rate limiting

Every `/api/*` request except `GET /api/health` passes through an in-process
sliding-window limiter keyed by the API key hash (else the client address).
The default is **120 requests per minute** per caller
(`API_RATE_LIMIT_PER_MINUTE`; set `0` to disable). Exceeding it returns:

```
HTTP/1.1 429 Too Many Requests
Retry-After: 37

{"detail": "rate limit exceeded"}
```

The limiter is per API process. If the API is ever scaled horizontally, move
the counters to Postgres or Redis. `/metrics` is not rate-limited but requires the API key when one is set.

## Errors

| Status | Meaning |
| --- | --- |
| 401 | Missing or wrong API key |
| 404 | Entity not found |
| 422 | Validation error (Pydantic body, query bounds) |
| 429 | Inbound rate limit exceeded; see `Retry-After` |
| 500 | Unhandled server error; check the run/task record |

Validation errors use FastAPI's standard shape:

```json
{"detail": [{"loc": ["body", "name"], "msg": "String should have at least 1 character", "type": "string_too_short"}]}
```

## Health and overview

### `GET /api/health` (public)

```json
{
  "status": "ok",
  "database": true,
  "providers": [
    {"name": "searxng", "capabilities": ["search"], "enabled": true, "paid": false, "healthy": true, "detail": "8 results", "latency_ms": 210, "requests_24h": 42, "cost_24h_usd": 0.0}
  ]
}
```

`status` is `degraded` when the database probe fails.

### `GET /metrics` (API key when configured; Prometheus text format)

Operational counters and gauges; no personal data. Scraped by Prometheus or
read with `curl http://localhost:8000/metrics`:

```
leadforge_companies_total 10
leadforge_people_total 40
leadforge_people_approved_total 0
leadforge_tasks_total{status="pending"} 0
leadforge_tasks_total{status="running"} 0
leadforge_tasks_total{status="failed"} 0
leadforge_runs_active_total 0
leadforge_provider_requests_total{provider="searxng"} 106
leadforge_provider_cost_usd_total{provider="searxng"} 0.0
leadforge_http_requests_total{method="GET"} 42
leadforge_http_responses_total{status="200"} 42
```

HTTP counters reset on process start; the database gauges are read at scrape
time.

### `GET /api/job-hunt`

Returns the CV-tuned Firecrawl Alexandria job-hunt report shown on the dashboard's
**Job hunt** page: profile used, 10 strong job fits, best-paying rows, salary
benchmark, top-3 companies with two executives each (ownership confidence,
verified/unverified email status), executive activity research and ready-to-send
email drafts. The report is operator data and is not committed: the API reads
`JOB_HUNT_DATA_PATH` when set, otherwise the git-ignored
`backend/app/data/firecrawl_job_hunt.json`, and returns `404` when no report is
present. `backend/app/data/firecrawl_job_hunt.example.json` shows the schema.

### `GET /api/overview`

Counts used by the dashboard: `companies`, `companies_uae`, `people`,
`people_needs_review`, `people_approved`, `contacts`, `contacts_verified`,
`jobs` (active), `jobs_total`, `jobs_scored`, `jobs_high_match`,
`jobs_by_provider`, `candidate_profiles`, `applications`, `applications_active`,
`followups_due`, `shortlisted_jobs`, `active_runs`, `campaigns`,
`email_classifications`, `recent_runs`, `top_companies`, `providers`,
`generated_at`.

`contacts_verified` counts **provider- or SMTP-verified mailboxes only**.
Domain-validated addresses are listed in `email_classifications` and are not
verified; the dashboard labels them separately on purpose.

## Companies

### `GET /api/companies`

Query: `query` (name/domain substring), `status`, `industry`, `city`,
`review_status`, `uae_only` (bool), `page` (≥1), `page_size` (1–200, default 25).

```json
{
  "items": [
    {
      "id": "0f2f...",
      "name": "Tabby",
      "domain": "tabby.ai",
      "industry": "Fintech",
      "hq_city": "Dubai",
      "hq_country": "United Arab Emirates",
      "confidence": 0.9,
      "review_status": "approved",
      "people_count": 10,
      "open_jobs": 41
    }
  ],
  "total": 1,
  "page": 1,
  "page_size": 25
}
```

`people_count` and `open_jobs` are computed per row.

### `GET /api/companies/{id}`

`CompanyDetail`: the company fields plus `locations`, `sources`, `people_count`,
`open_jobs`, and `top_people` (up to eight by relevance).

### `POST /api/companies`

```json
{"name": "Tabby", "domain": "tabby.ai", "website_url": "https://tabby.ai", "industry": "Fintech", "hq_city": "Dubai"}
```

Returns 201 with `CompanyOut`. Deduplicated by domain; a duplicate domain returns
`409` with the existing company domain named.

### `PATCH /api/companies/{id}`

Editable: `review_status`, `status`, `notes`, `industry`, `hq_city`,
`hq_country`.

### `POST /api/companies/{id}/refresh` → 202 `RunOut`

Queues a company-scoped run (`enrich_company` + `discover_jobs`; people follow
from enrichment).

### `GET /api/companies/{id}/jobs` → `JobOut[]`

`title`, `department`, `location`, `url`, `source`, `posted_at`, `is_active`.

### `GET /api/companies/{id}/evidence` → `EvidenceOut[]`

`entity_type`, `field`, `value`, `source_url`, `source_type`, `snippet`,
`confidence`, `extracted_at`.

## People

### `GET /api/people`

Query: `company_id`, `department`, `seniority`, `review_status`,
`outreach_status`, `min_score`, `query` (name/title), `page`, `page_size`.

```json
{
  "items": [
    {
      "id": "9a1c...",
      "full_name": "Sara Amjad",
      "current_title": "Senior QA Engineer",
      "company_name": "Tamara",
      "department": "quality_assurance",
      "seniority": "senior_ic",
      "relevance_score": 78.5,
      "confidence": 0.8,
      "hiring_influence": "inferred",
      "review_status": "needs_review",
      "outreach_status": "needs_review",
      "suppressed": false,
      "best_contact_classification": "domain_validated",
      "email": "sara@example.com"
    }
  ],
  "total": 1,
  "page": 1,
  "page_size": 25
}
```

Ordered by `relevance_score` then `confidence`.

### `GET /api/people/{id}`

`PersonDetail` adds `contact_methods` (with `checks[]`), `employment`,
`profiles`, `score_breakdown` and `evidence`.

### `PATCH /api/people/{id}`

`review_status`, `outreach_status`, `notes` (persisted on the person). Prefer the review endpoint so
outreach eligibility is recomputed.

### `POST /api/people/{id}/review`

```json
{"decision": "approve", "reason": "met at GITEX"}
```

- `approve` sets `review_status=approved` and recomputes `outreach_status` from
  the best contact classification.
- `reject` sets `review_status=rejected`, `outreach_status=not_eligible`.

Approving a person with only `inferred`/`unverified`/`catch_all` contacts does
**not** make them exportable.

### `POST /api/people/{id}/suppress`

Optional body `{"reason": "asked us not to contact"}`. Sets `suppressed=true`
and `outreach_status=suppressed`, and writes a suppression entry. The person's
existing data is retained; export excludes them permanently.

## Campaigns

### `GET /api/campaigns` → `CampaignOut[]`

### `POST /api/campaigns`

```json
{
  "name": "UAE fintech QA + engineering",
  "target_country": "United Arab Emirates",
  "target_cities": ["Dubai", "Abu Dhabi"],
  "industries": ["fintech"],
  "keywords": ["QA", "quality assurance"],
  "target_titles": ["Head of QA", "QA Manager", "Engineering Manager"],
  "contacts_per_company": 5,
  "max_companies": 25,
  "min_confidence": 0.55,
  "discovery_frequency": "manual",
  "scoring_config": {"weights": {"department": 30, "seniority": 25, "employment": 20, "geography": 15, "hiring": 10}},
  "job_boards": ["bayt"],
  "job_search_terms": ["QA Automation Engineer", "SDET"],
  "jobs_per_query": 15,
  "job_age_hours": 72,
  "min_job_score": 60,
  "job_enrichment_enabled": true,
  "contact_discovery_enabled": true
}
```

`discovery_frequency` is one of `manual`, `hourly`, `daily`, `weekly`,
`monthly`; anything else is a `422`. `CampaignOut` includes `last_run_at` and
`next_run_at`, plus the job discovery fields above; `PATCH` accepts
`discovery_frequency`, `status` and all job discovery fields. When
`job_search_terms` is empty the target titles are used; locations come from
`target_cities` (a UAE city is formatted as `City, UAE` for JobSpy).

### `POST /api/campaigns/{id}/discover-jobs` → 202 `RunOut`

Queues only the `discover_job_listings` stage for the campaign. It searches the
configured boards through the robots-gated JobSpy provider and enqueues
`score_jobs` (then `score_job_contacts`) and `enrich_company` for newly created
companies when enabled. `POST /api/campaigns/{id}/run` still runs the full
campaign chain and also enqueues job-board discovery when search terms/titles
are configured.

### `GET /api/campaigns/{id}` / `PATCH /api/campaigns/{id}`

Update targeting, limits, weights, `discovery_frequency` or `status`
(`active`, `paused`, `archived`).

### `POST /api/campaigns/{id}/run` → 202 `RunOut`

Queues discovery and enrichment for the campaign. The root task enqueues both
newly discovered candidates and companies already attached to the campaign
(`campaign_companies`), so a campaign run does not depend on search discovery
finding them again.

### `GET /api/campaigns/{id}/contacts` → `CampaignContactOut[]`

```json
[
  {
    "person": {"id": "...", "full_name": "Sara Amjad", "relevance_score": 78.5, "...": "..."},
    "company_name": "Tamara",
    "relevance_score": 78.5,
    "rank": 1,
    "status": "candidate"
  }
]
```

## Jobs, candidate profiles and applications

All routes below are protected when `ADMIN_API_KEY` is set.

### `GET /api/jobs`

Query params: `q`/`query`, `company`, `city`, `provider`, `board`,
`workplace_type`, `min_score` (0–100), `active` (`true`/`false`/`all`, default
`true`), `profile_id`, `sort` (`role`/`location`/`board`/`skills`/`salary`/
`posted`/`score`, default `score`), `order` (`asc`/`desc`; defaults: `asc` for
text columns and `skills`, `desc` for `salary`, `posted` and `score`), `limit`
(1–200), `offset`. Returns `{items, total, limit, offset}`. Sorting is applied
before pagination and null/empty values sort last; `skills` orders by the first
listed skill and `salary` by maximum (or minimum) salary. With `profile_id` the
score filter uses that profile's `JobMatch.score`; otherwise it uses
`JobOpening.relevance_score`.

### `GET /api/jobs/{id}` → `JobDetailOut`

Job fields plus `sources` (one row per provider record with `url`, `apply_url`,
`provider`, `board`, `external_id`, `raw` stripped), `matches` (scores,
matching/missing skills, disqualifiers, reasons, breakdown, recommended CV),
`tailored_cvs` (newest first per profile), `contacts` (role-ranked) and
`applications`.

### `GET /api/jobs/{id}/matches?profile_id=` → `JobMatchOut[]`

### `POST /api/jobs/{id}/score`

Optional body `{"profile_id": "<uuid>"}`; scores for that profile or all active
candidate profiles and upserts `JobMatch` rows. No network or paid provider is
used; optional local LLM adjustment stays off unless configured.

### `POST /api/jobs/{id}/tailored-cv` → `JobCVOut`

Optional body `{"profile_id": "<uuid>", "force": false}`; defaults to the job's
best-scoring candidate profile. Generates (or regenerates when the base CV or
job description changed) a job-description-specific tailored CV from that
profile's base CV Markdown. The deterministic transform only reorders
work/project bullets, highlights base-CV skills relevant to the posting and
appends a fact-derived role focus line; job terms not supported by the base CV
are recorded in `missing_keywords` and never inserted. A strict fact gate (no
new numbers, verbatim work/project bullets, skills subset, unchanged headings)
must pass before a PDF is written. An optional local Ollama summary
(`OLLAMA_ENABLED`) is used only if it passes the same gate; otherwise the
deterministic result is kept and the rejection reason is recorded in
`fact_check.llm_rejected`. `description_source` is `job_description`,
`short_description` (<150 chars) or `title_only`. `download_url` is present
only when `status` is `generated`.

### `GET /api/job-cvs/{id}/pdf`

Downloads the generated tailored CV PDF (`application/pdf`, attachment
filename). Returns 404 when the row is not `generated`, the file is missing or
the id is unknown.

### `GET /api/jobs/{id}/contacts?role=` → `JobContactOut[]`

Only approved, exportable, non-suppressed emails are returned in `emails`.
Inferred or unapproved values never appear; `has_exportable_email` and
`approved_for_outreach` explain why a contact has no address.

### `POST /api/jobs/{id}/contacts/score`

Re-ranks the company's people for the job (role fit, department, seniority,
contactability) and stores the top `JOB_CONTACTS_PER_JOB` as `JobContact` rows.

### Candidate profiles and CVs

- `GET /api/candidate-profiles` / `POST /api/candidate-profiles` (201, duplicate
  name → 409)
- `GET /api/candidate-profiles/{id}` /
  `PATCH /api/candidate-profiles/{id}`
- `POST /api/candidate-profiles/{id}/cvs` (201; `is_default=true` clears other
  defaults; duplicate name → 409)
- `PATCH /api/candidate-cvs/{id}`

Profiles carry target titles/locations/countries, work modes, skills,
experience, salary, exclusions, minimum score and CVs. Matching weights are
documented in `docs/ARCHITECTURE.md`.

### Applications

- `GET /api/applications?status=&job_id=&profile_id=&limit=&offset=` →
  `ApplicationOut[]`
- `GET /api/applications/followups?limit=` → due follow-ups (including
  `follow_up_required` without a date)
- `GET /api/applications/export?profile_id=&statuses=` → approved-only
  shortlist JSON (`approved_only: true`); contacts are included only when
  approved for outreach and still carry a published/provider-verified/
  domain-validated email; suppression is re-checked at read time
- `POST /api/applications` (201) — body `job_id`, optional `profile_id`, `cv_id`,
  `status` (default `discovered`), `notes`, `follow_up_at`, `applied_at`,
  `interview_at`. Duplicate job application → 409; invalid status → 422.
- `GET /api/applications/{id}` → `ApplicationDetailOut` with append-only
  `events` and `contacts`
- `PATCH /api/applications/{id}` — validated `status` transition, `notes`,
  `follow_up_at`, `interview_at`, `cv_id`, `note`. Invalid transition → 409.
- `POST /api/applications/{id}/contacts` (201) — `person_id`, `channel`
  (default `email`), optional `contact_method_id`, `status` (`planned`,
  `contacted`, `responded`, `bounced`, `skipped`), `job_contact_id`, `notes`,
  `draft_text`, `follow_up_at`. Duplicate person+channel on an application → 409;
  inferred/suppressed/unapproved people cannot be marked `contacted` → 403.
- `GET /api/applications/contacts/{contact_id}` /
  `PATCH /api/applications/contacts/{contact_id}` — validated contact status
  transitions; `contacted` requires an approved exportable email.

Statuses: `discovered`, `shortlisted`, `not_relevant`, `ready_to_apply`,
`applied`, `contacted_recruiter`, `follow_up_required`,
`interview_scheduled`, `rejected`, `offer_received`, `closed`, `expired`.
Every change appends an `ApplicationEvent`; repeating the same status is
idempotent. Nothing sends messages or submits applications.

### `POST /api/maintenance` → `MaintenanceOut`

Runs the idempotent maintenance tick: deactivates stale jobs/sources, expires
pre-application rows for inactive jobs, moves due applied/contacted/interview
applications to `follow_up_required`, and stores the summary in
`app_settings["maintenance:last_run"]`.

## Runs

### `GET /api/runs?limit=100` → `RunOut[]`

### `GET /api/runs/{id}` → `RunDetail`

Includes `tasks[]` with `stage`, `status`, `attempts`, `max_attempts`, `error`,
`result`, `available_at`, `finished_at`, and run-level `stats` with
`tasks_total`, `tasks_completed`, `tasks_failed`, `by_stage`.

### `POST /api/runs` → 202 `RunOut`

```json
{"campaign_id": null, "company_id": "uuid", "start_stage": null}
```

`start_stage` resumes from a specific stage for a company-scoped run.

### `POST /api/runs/{id}/cancel`

Cooperative cancel: sets `cancel_requested`; workers skip remaining tasks.

## Settings and providers

### `GET /api/settings`

```json
{
  "app_name": "LeadForge",
  "environment": "development",
  "weights": {"department": 30.0, "seniority": 25.0, "employment": 20.0, "geography": 15.0, "hiring": 10.0},
  "weighted_defaults": {"department": 30.0, "...": "..."},
  "default_contacts_per_company": 8,
  "min_publish_confidence": 0.6,
  "min_relevance_score": 35.0,
  "retention_days": 365,
  "provider_flags": {"searxng": true, "firecrawl_local": false, "firecrawl_cloud": false, "hunter": false, "prospeo": false, "smtp_probe": false},
  "smtp_probe_enabled": false,
  "email_pattern_inference_enabled": true,
  "respect_robots_txt": true
}
```

### `PUT /api/settings`

```json
{
  "scoring_weights": {"department": 40, "seniority": 20, "employment": 20, "geography": 10, "hiring": 10},
  "default_contacts_per_company": 6,
  "min_publish_confidence": 0.65,
  "min_relevance_score": 40,
  "retention_days": 365
}
```

Weights are normalised to sum to 100. Stored in `app_settings`, so no redeploy.
`min_relevance_score` is the campaign selection floor: people below it are not
selected into a campaign and never become outreach-eligible. A campaign's
`scoring_config.min_relevance_score` overrides the global value.

### `GET /api/providers` → `ProviderStatus[]`

Each entry: `name`, `capabilities`, `enabled`, `paid`, `healthy`, `detail`,
`latency_ms`, `requests_24h`, `cost_24h_usd`. Health checks run on request.

## Suppression

### `GET /api/suppressions` → `SuppressionOut[]`

### `POST /api/suppressions`

```json
{"type": "email", "value": "person@example.com", "reason": "opt-out request"}
```

Types: `email`, `domain`, `person`, `company`. Idempotent per
`(type, normalized_value)`; returns the existing row when already present.

### `DELETE /api/suppressions/{id}` → 204

## Approved-only export

### `GET /api/export/approved?format=json|csv&campaign_id=<uuid>`

Only people who are:

1. `review_status = approved`,
2. `outreach_status = approved`,
3. not suppressed, and
4. have at least one contact classified `publicly_published`,
   `provider_verified` or `domain_validated` (catch-all and inferred are
   excluded).

JSON:

```json
{
  "exported_at": "2026-12-15T17:05:53Z",
  "approved_only": true,
  "count": 1,
  "records": [
    {
      "company": "Tamara",
      "domain": "tamara.co",
      "company_industry": "Fintech",
      "person": "Sara Amjad",
      "title": "Senior QA Engineer",
      "department": "quality_assurance",
      "seniority": "senior_ic",
      "linkedin_url": "https://www.linkedin.com/in/...",
      "location": "Riyadh, Saudi Arabia",
      "relevance_score": 78.5,
      "confidence": 0.8,
      "contacts": [
        {"email": "sara@tamara.co", "classification": "domain_validated", "is_public": true, "verified_at": null}
      ],
      "evidence": [
        {"field": "title", "value": "Senior QA Engineer", "source_url": "https://...", "confidence": 0.8}
      ],
      "approved_at": null
    }
  ]
}
```

CSV columns: `company, domain, industry, person, title, department, seniority,
linkedin_url, location, relevance_score, confidence, email,
email_classification, email_is_public, verified_at, evidence_urls`. One row per
contact method.

`Content-Disposition: attachment; filename="approved-leads.json"` (or `.csv`).

## Job platform POC endpoints

All routes below are protected like the rest of `/api` and writes include
`actor_id` where accepted; human decisions and policy changes append to
`audit_events`. There is no submission, send or import-from-secret route.

### `POST /api/jobs/intake`

Manual public job URL intake (`{"url": "...", "company_name": "..."}`).
Validates the public URL on every hop, respects robots.txt, detects ATS
platforms (including Workday/Oracle as detection-only), parses schema.org
`JobPosting` JSON-LD first and generic HTML second, ingests through the shared
canonical dedupe path, writes provenance/lifecycle events and creates a
`manual_intake` discovery run. Returns `201` for a new job, `200` for an
existing job, `422` for unsafe/gone/unattributable URLs. Failures that created a
run include `X-Run-Id`; the response carries `job_id`, `run_id`, `title`,
`company_name`, `created_job`, `duplicate_prevented`, `detected_ats`,
`detected_board`, `extractor`, `description_insufficient` and `run_status`.

### `GET /api/jobs/{id}`

Extended `JobDetailOut`: `status`, `fingerprint`, `content_hash`,
`description_hash`, `description_fetched_at`, `description_insufficient`,
`last_verified_at`, `closed_at`, `close_reason`, `repost_of_id`, plus:

- `qualification`: top profile match score, threshold, `passed_threshold`,
  `scoring_version`, `eligibility_status`, `eligibility_reasons` (each with
  `rule`, `status`, `profile_fact`, `evidence`), structured `explanation`,
  `skip_reason`, `hard_blockers`, recommended CV, timestamps.
- `provenance`: append-only per-field rows (`field`, `value_summary`,
  `source_url`, `extractor`, `confidence`, `observed_at`).
- `lifecycle`: append-only events (`seen`, `verified`, `closed`, `reopened`,
  `reposted`, `expired`, `manual_intake`).
- `repost_of`: prior closed/expired posting with the same fingerprint, if any.
- `sources[]`: source `status`, `http_status`, `missing_polls`,
  `last_successful_poll_at`.
- `matches[]`: `eligibility_status`, `eligibility_reasons`, `explanation`,
  `skip_reason`, `hard_blockers`, `qualified_at`.

`JobOut` list rows expose the lifecycle fields and `JobMatchOut` exposes the
v2 explanation/eligibility fields. `POST /api/jobs/{id}/score` still does not
create approval-queue rows.

### `POST /api/candidate-profiles/{id}/rescore`

Re-scores active (or selected `job_ids`, bounded by `limit`) jobs with the
current `weighted-v2` model and queues qualifying matches for approval. Returns
`scored`, `passed`, `disqualified`, `avg_score`, `queued_approvals` and
`scoring_version`. Writes a `candidate_profile.rescored` audit event.
`PATCH /api/candidate-profiles/{id}` accepts the POC profile facts
(`application_mode` default `approval`, `work_authorization_countries`,
`work_authorization_status`, `requires_sponsorship`, `notice_period_days`,
`languages`, `relocation_allowed`, `role_families`, `seniority_target`,
`target_countries`, `target_locations`, `work_modes`, `min_match_score`,
`autopilot_min_score` ≥ 85, `max_applications_per_day`).

### `GET /api/approvals`

Filtered, deterministically sorted approval queue. Query parameters: `q`,
`state` (comma-separated approval states), `eligibility` (comma-separated
`eligible|needs_review|ineligible`), `min_score`, `max_score`, `source`,
`location`, `company`, `profile_id`, `date_from`, `date_to` (ISO date/datetime),
`sort` (`score|qualified_at|created_at|updated_at|company|title`; default
`score`), `order`, `limit`, `offset`. Response: `items`, `total`, `counts` per
approval state, `limit`, `offset`, `sort`, `order`. Invalid filters return 422.
Each row includes the application/approval fields (`approval_status`,
`decision_reason`, `blocked_reason`, `manual_handoff_reason`, `approved_by`,
`decision_locked`, …), `profile_name`, `latest_event`, `job_status`,
`source`, `eligibility_reasons`, `recommended_cv` and the full `match`
explanation.

### Applications approval workflow

`POST /api/applications` accepts optional `approval_status` (default
`qualified`), `actor_id` and `mode`. `PATCH /api/applications/{id}` accepts
`decision` (`approved|rejected|needs_info`) or `approval_status`, plus
`decision_reason`, `actor_id` and the legacy fields. Rules:

- Queue transitions: `qualified → awaiting_approval|rejected|needs_info`;
  `awaiting_approval → approved|rejected|needs_info|qualified`;
  `needs_info → awaiting_approval|approved|rejected`.
- `approved` and `rejected` are locked terminal approval states; further
  decisions return `409`. Automated re-scoring never overwrites locked rows.
- Approving requires an open active job, a stored qualification match that
  passed threshold, `eligibility_status != ineligible`, and no hard
  disqualifiers. A blocked approval returns `409` and persists
  `blocked_reason` without changing state.
- Approval sets `manual_handoff_reason`, `submission_fingerprint`, legacy
  `status = ready_to_apply`, locks the decision, appends application events and
  writes `application.approval.<decision>` to `audit_events`. It never submits
  or contacts an employer.
- Invalid transitions return `422`; locked decisions return `409`.
  `GET /api/applications/{id}` includes the full event history.

### Schedules and watchlist

- `GET /api/schedules` ensures the three default Asia/Dubai schedules exist and
  returns them with `next_run_at`, `last_run_at`, `active_run`, recurrence and
  config. `POST /api/schedules` creates a schedule (`name`, `kind`
  `discovery|watchlist|expiry`, `recurrence`, fixed `timezone=Asia/Dubai`,
  optional `config`); duplicate name or invalid recurrence/timezone returns 422.
- `PATCH /api/schedules/{id}` edits `recurrence`, `config`, `timezone`
  (Asia/Dubai only) and pauses/resumes via `enabled`.
- `POST /api/schedules/{id}/run-now` creates a manual run (`202 RunOut`) and
  returns `409` if the schedule already has a pending/running run or `422` if
  automation is stopped by the emergency stop.
- `GET /api/schedules/{id}/runs?limit=50` lists runs for the schedule.
- Recurrences are `{"kind": "interval", "minutes": 5..1440, "anchor": "HH:MM"}`
  or `{"kind": "daily", "time": "HH:MM"}`. Scheduled runs are unique on
  `(schedule_id, scheduled_for)`; an active run blocks overlap; missed slots are
  skipped without catch-up storms.
- `GET/POST /api/watchlist`, `PATCH/DELETE /api/watchlist/{id}` manage priority
  companies (`priority` `urgent|high|normal|low`, `check_interval_minutes`
  5–1440, `enabled`); duplicate company returns `409`.

### Automation policy, kill switch, health, analytics and logs

- `GET/PATCH /api/automation-policy`: `autopilot_enabled`, `emergency_stop`,
  `max_applications_per_day` 1–50, `min_autopilot_score` ≥ 85,
  `require_employer_permission`, `email_send_enabled`, `scheduler_timezone`
  (Asia/Dubai only). Invalid values return 422; changes are audited.
- `POST /api/automation/emergency-stop` and `/resume` toggle the global stop
  (`{"reason": "...", "actor_id": "..."}`), audit the change, and halt
  automated pipeline stages plus schedule run creation while active.
- `GET /api/providers/health`: provider statuses merged with `provider_state`
  (consecutive failures, last error, circuit open/cooldown), configured and
  supported JobSpy sites, robots-gated flag, last blocked boards from recent
  scheduled discovery, supported ATS adapters, manual-intake-only ATS
  (`workday`, `oracle`), labels and 24h spend.
- `GET /api/analytics/poc-summary`: jobs/description coverage, qualification
  counts (qualified = passed threshold AND eligible), score versions, skip
  reasons, needs-review rules, approval states/decisions, discovery runs and
  duplicates prevented, timing samples and provider states/spend.
- `GET /api/audit-events?entity_type=&entity_id=&action=&limit=`: append-only
  audit trail (payloads redacted for secrets/tokens).
- `GET /api/execution-logs?run_id=&stage=&status=&limit=`: discovery tasks
  joined with run metadata (`run_kind`, `triggered_by`, `schedule_id`, result,
  attempts, error).
- `GET /api/runs` accepts `status`, `run_kind` and `schedule_id` filters; run
  payloads include `schedule_id`, `scheduled_for` and `run_kind`.

## Autopilot, application engine, email, outreach and interviews

New endpoints below are protected like the rest of `/api`. Writes that can
cause outbound effects require scopes (`applications:approve`,
`applications:submit`, `email:send`, `settings:write`, `secrets:manage`,
`api_keys:manage`); the bootstrap `ADMIN_API_KEY` has full access and local
development mode (empty key) is unrestricted. Every gate snapshot, decision,
attempt and send is audited.

### Answer bank and CV variants

- `GET /api/application-profile?profile_id=` — grouped catalog of common
  application details/questions (personal, contact, eligibility, compensation,
  education, experience, declarations, preferences). Sensitive fields are
  masked; `pending_catalog_questions` lists unanswered questions referenced by
  queued applications and `open_package_questions` lists package questions
  still needing an answer.
- `PATCH /api/application-profile` — `{profile_id, answers: {key: value},
  actor_id}` upserts and approves catalog answers. Sensitive fields are
  encrypted through the answer bank; empty values are ignored and unchanged
  values do not increment versions.
- `GET /api/answer-bank?profile_id=&include_inactive=` — metadata and
  non-sensitive values; sensitive values are always masked (`answer_text: null`).
- `POST /api/answer-bank` — create/update by `(profile_id, key)` with
  `answer_text` or `structured_value`, `is_sensitive`, `approve`. Sensitive
  values are encrypted AES-256-GCM; changing a value increments `version` and
  resets approval (re-saving the same sensitive value keeps approval).
- `PATCH /api/answer-bank/{id}`, `POST /api/answer-bank/{id}/approve`,
  `DELETE /api/answer-bank/{id}` (soft deactivate). Unknown/inferred answers
  are never created automatically.
- `POST /api/candidate-cvs/{id}/approve` — `{approved, role_family,
  variant_key, actor_id}` sets/revokes `approved_for_autopilot`, content hash
  and audit. `GET /api/candidate-cvs/{id}/preview` returns the stored Markdown.

### Packages and submission

- `GET /api/applications/{id}/package?package_id=` — latest or specified
  package (version, fact check, content hash/freshness, CV approval status,
  editable text, answers with sensitive values masked, questions).
- `POST /api/applications/{id}/package` — generate a deterministic, fact-gated
  package (`cover_letter_md`, `introduction`, `recruiter_message`,
  `answers` snapshot, mandatory questions from standard fields + posting
  wording). Missing/unapproved answers stay `needs_answer`/`needs_approval`.
- `PATCH /api/applications/{id}/package` — edit texts → new version with new
  hash; previous draft/approved versions become `superseded` and
  `approved_package_id` is cleared until re-approved.
- `POST /api/applications/{id}/approve` (or
  `/package/{package_id}/approve`) — binds approval to the exact content hash,
  requires fact check pass, rejects stale/rejected applications, locks the
  application approval and writes `prepared for manual handoff`.
- `POST /api/applications/{id}/package/reject`,
  `POST /api/applications/{id}/reject`, `POST /api/applications/{id}/request-info`.
- `GET /api/applications/{id}/submission` — submission status/channel/ref,
  latest package, attempts and append-only evidence artifacts.
- `POST /api/applications/{id}/submit` — `{channel?: "manual"|"email"|
  "web_form", mode?: "approval"|"autopilot", actor_id?}`. Gate evaluation is
  audited before any attempt. Approval mode requires an approved application
  and hash-bound approved package; autopilot requires the full truth table
  (policy flag, emergency stop off, profile autopilot, score ≥ max(85,
  profile/policy floor), `weighted-v2`, eligible, open/fresh job, not applied
  repost/fingerprint, CV approved for autopilot, fact check passed, all
  required/sensitive answers approved and current, no active/uncertain
  submission, employer automation permission, channel supported, caps and
  domain pacing, provider circuit closed). Email also requires
  `email_send_enabled`; web form requires `submission_playwright_enabled`.
  Returns `state` (`succeeded|blocked|failed|uncertain|manual_handoff|
  already_submitted`), failed gates/blockers, attempt, confirmation ref and
  errors. A blocked preflight creates no attempt.
- `POST /api/applications/{id}/manual-handoff/confirm` — operator attestation
  (`confirmation_ref`, `note`, `evidence_content`) marks submitted with
  append-only `manual_attestation` evidence.
- `POST /api/applications/{id}/reconcile` — `{decision:
  "submitted"|"retry"|"keep", confirmation_ref?, note?}` resolves
  `submission_uncertain`. `retry` only with operator confirmation nothing was
  received; ambiguous attempts are never retried automatically.
- `POST /api/applications/{id}/withdraw` — closes the legacy application and
  records an event/audit.
- Channels: `email` only uses an application address explicitly stated in the
  posting (never guessed) and sends from a connected SMTP/Gmail/Microsoft
  account with the CV attached; `web_form` uses the safe Playwright runner
  (only public URLs, employer domain or supported ATS hosts: greenhouse.io,
  lever.co, ashbyhq.com, workable.com, smartrecruiters.com, teamtailor.com,
  recruitee.com, bamboohr.com, pinpointhq.com; Workday/Oracle, LinkedIn,
  Indeed, Glassdoor and Bayt are manual-handoff only; CAPTCHA/login walls and
  unknown required fields stop before submit; screenshots + confirmation text
  are stored as evidence). Ambiguous post-click outcomes become
  `submission_uncertain`.
- `POST /api/applications/{id}/outreach-drafts` — up to 2 approved
  hiring-manager/internal-recruiter contacts with exportable emails and a
  30-day company cap create planned drafts (agency recruiters skipped).
- `GET /api/applications/{id}/outreach`,
  `POST /api/outreach/{contact_id}/approve`,
  `POST /api/outreach/{contact_id}/send` — every outreach draft requires
  explicit human approval before sending; policy `email_send_enabled`,
  suppression and exportable-email checks are enforced at send time.

### Email monitoring, replies and interviews

- `GET /api/email/accounts`; `POST /api/email/accounts/connect` — for
  `imap|smtp` accepts `config` (host, ports, username, password, etc.) stored
  encrypted and creates the account; for `gmail|microsoft` returns an OAuth
  authorization URL (requires configured client credentials).
  `GET /api/email/oauth/callback?code=&state=` exchanges the code and stores
  tokens encrypted (state is encrypted/signed). `POST /api/email/accounts/{id}/sync`
  fetches and classifies messages; `DELETE /api/email/accounts/{id}` removes
  the account and its secret.
- `GET /api/emails?classification=&needs_reply=&link_status=&account_id=`
  returns threads with messages, classifications and reply drafts;
  `GET /api/emails/{thread_id}` returns one thread.
- `POST /api/emails/{thread_id}/classify` — human override, locked against
  later automated suggestions. `POST /api/emails/{thread_id}/link` — confirm an
  application link. `POST /api/emails/{thread_id}/draft-reply` — deterministic
  fact-gated reply draft (offers are refused; unsupported numbers/skills/contact
  details fail the gate). `POST /api/email-drafts/{id}/approve` (required
  before send), `/send` (requires policy `email_send_enabled` and enabled
  account), `/discard`.
- `GET /api/interviews?month=YYYY-MM&status=&application_id=`,
  `POST /api/interviews`, `PATCH /api/interviews/{id}`,
  `GET /api/interviews/{id}.ics` (RFC 5545 ICS). Email interview invitations
  create `suggested` unconfirmed rows; human confirm sets `scheduled`.
- `GET /api/daily-summaries?limit=`, `POST /api/daily-summaries/generate?summary_date=`.

### Secrets, scoped API keys, company permission and analytics

- `GET/POST /api/secrets`, `DELETE /api/secrets/{id}` — metadata only; values
  are write-only and encrypted AES-256-GCM (key from `SECRET_KEY` or local
  `.artifacts/secrets.key`, mode 0600). Requires `secrets:manage`.
- `GET/POST /api/api-keys`, `DELETE /api/api-keys/{id}` (revoke) — plaintext
  returned once; store SHA-256 hash, prefix, scopes, optional expiry. Requires
  `api_keys:manage`.
- `POST /api/companies/{id}/automation-permission` and `PATCH /api/companies/{id}`
  (`automation_allowed`, `automation_block_reason`) — explicit human opt-in for
  automated submission/outreach; audited; missing permission blocks gated
  channels.
- `GET /api/analytics/poc-summary` now also returns `automation` counts
  (package states, attempt states, submission states, interviews, outreach,
  email threads/messages, daily summaries).

## MCP server

Run `python -m app.mcp_server`. 24 tools: 10 original company/people/run tools
plus 14 job/candidate/application tools. Consequential tools return
`{"error": "... requires explicit approval ...", "approval_required": true}`
unless called with `approved=true`.

| Tool | Arguments | Returns |
| --- | --- | --- |
| `list_companies` | `query`, `uae_only=true`, `limit=25` | count + companies |
| `get_company` | `identifier` (UUID or domain) | company, locations, sources, people |
| `list_people` | `query`, `company`, `department`, `min_score`, `approved_only`, `limit` | count + people |
| `get_person` | `person_id` | person, contacts, employment, evidence |
| `start_discovery` | `company_id`, `campaign_id`, `wait=true` | run id, status, stats |
| `get_run` | `run_id` | run + tasks + counters |
| `export_approved` | `campaign_id` (optional) | approved records |
| `provider_status` | — | provider health and cost |
| `suppress` | `value`, `entry_type="email"`, `reason` | suppression row |
| `classification_legend` | — | what each classification means |
| `search_jobs` | `query`, `company`, `city`, `provider`, `board`, `min_score`, `active_only`, `limit`, `offset` | stored jobs with provenance/scores |
| `list_jobs` | `provider`, `board`, `company`, `city`, `min_score`, `include_inactive`, `profile_id`, `limit`, `offset` | stored jobs |
| `get_job` | `job_id` | job + sources + matches + contacts + applications |
| `get_job_matches` | `job_id`, `profile_id` optional | scores, reasons, missing skills, CV advice |
| `get_job_contacts` | `job_id`, `role` optional | ranked contacts; approved exportable emails only |
| `start_job_discovery` | `campaign_id` or `search_terms`, `locations`, `sites`, `results_per_query`, `wait=false`, **`approved=true`** | run id/status/stats |
| `get_discovery_status` | `run_id` optional, `limit` | run + tasks or recent runs/campaigns/maintenance |
| `enrich_job_company` | `job_id`, `wait=false`, **`approved=true`** | company enrichment run |
| `find_job_hiring_managers` | `job_id` | hiring managers, internal and agency recruiters |
| `get_application_history` | `application_id` or `job_id` | application + events + contacts |
| `list_pending_followups` | `limit` | due follow-ups |
| `update_application_status` | `application_id`, `status`, `note`, `follow_up_at`, `interview_at`, **`approved=true`** | validated transition + history |
| `export_shortlisted_jobs` | `profile_id` optional, `statuses` optional, **`approved=true`** | approved-only shortlist JSON |
| `get_provider_health` | — | provider health, enabled flags, 24h usage and JobSpy operation stats |

MCP tools share the same database session factory as the API. `start_discovery`
and `start_job_discovery`/`enrich_job_company` with `wait=true` execute inline
and can take minutes; with a worker running, prefer `wait=false` and poll
`get_discovery_status`. `export_shortlisted_jobs` enforces the same
approved+exportable+not-suppressed contact rules as the REST export.
