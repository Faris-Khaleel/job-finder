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
`jobs`, `active_runs`, `campaigns`, `email_classifications`, `recent_runs`,
`top_companies`, `providers`, `generated_at`.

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
  "scoring_config": {"weights": {"department": 30, "seniority": 25, "employment": 20, "geography": 15, "hiring": 10}}
}
```

`discovery_frequency` is one of `manual`, `hourly`, `daily`, `weekly`,
`monthly`; anything else is a `422`. `CampaignOut` includes `last_run_at` and
`next_run_at`, and `PATCH` accepts `discovery_frequency` and `status`.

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

Run `python -m app.mcp_server`. Ten tools:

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

MCP tools share the same database session factory as the API. `start_discovery`
with `wait=true` executes inline and can take minutes; with a worker running,
prefer `wait=false` and poll `get_run`.
