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
