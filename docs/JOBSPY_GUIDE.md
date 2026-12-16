# JobSpy guide: configuration, UAE coverage, deployment and limitations

LeadForge treats [`python-jobspy`](https://github.com/speedyapply/JobSpy) as a
source adapter only. JobSpy supplies raw job-board rows; LeadForge owns the
provider boundary, robots gate, rate limits, timeouts/retries/cancellation,
normalization, cross-provider dedupe, persistence, candidate matching, contact
ranking, application tracking, API, MCP tools and dashboard.

## Licensing and attribution

- Dependency: `python-jobspy==1.5.0`, pinned in `backend/pyproject.toml`.
- License: MIT (Copyright (c) 2023 Cullen Watson). The license text stays with
  the installed package; LeadForge does not copy JobSpy source into this repo.
- No fork or source patch is applied. LeadForge's wrapper is
  `backend/app/providers/jobspy.py`.
- `JobSpy/` in the local workspace is a reference clone and is git-ignored.

## How the integration works

```
Campaign (titles, cities, boards, age, limits)
        │
        ▼
discover_job_listings stage  ──► JobSpyJobProvider.search(query)
        │                         per site: robots pre-check → rate limiter →
        │                         scrape_jobs(site_name=[site], ...) → retries,
        │                         timeout, cancel, local age/location filter
        ▼
ingest_job_record  ──► canonical JobOpening + JobSource per provider record
        │
        ├──► score_jobs stage         ──► JobMatch per candidate profile
        ├──► score_job_contacts stage ──► JobContact roles + relevance
        └──► enrich_company (new companies, if enabled)
```

Key behaviour:

- **Per-site isolation.** `scrape_jobs` is called once per site in LeadForge's
  bounded thread pool, so one slow/failing board cannot sink the others.
- **Robots gate.** Before any request, the shared `robots_allowed()` check
  probes the exact endpoint pattern JobSpy uses for each board. A disallowed
  board is reported in `blocked` and receives zero requests. Failures fail
  closed when `RESPECT_ROBOTS_TXT=true` (the default).
- **Bayt-specific rules.** Bayt allows listing/detail pages but disallows the
  `filters[...]` / `options[...]` query parameters JobSpy would add for
  `hours_old`, `job_type`, `is_remote` or `easy_apply`. Those kwargs are omitted
  for Bayt and age/location filtering happens locally after mapping.
- **Location formatting.** JobSpy's Bayt scraper treats a one-part location as
  a country. `build_job_search_plan` therefore sends `Dubai, UAE` rather than
  `Dubai`; otherwise Bayt's URL 404s and JobSpy silently widens to all
  countries. This was found and fixed during the live PoC.
- **Defensive location guard.** Rows whose location clearly contradicts the
  query (e.g. Kuwait/Afghanistan for a Dubai/UAE query) are dropped before
  ingestion, while unknown or remote locations are kept.
- **Partial results.** Rows may be returned together with a board error; they
  are preserved and the error is recorded. Without rows, the site error is
  recorded and retried with exponential backoff.
- **Provenance.** Each record keeps its own `JobSource` (provider, board,
  external id, URL, apply URL, raw payload). Same-provider different external
  ids do not merge; cross-provider records merge only on same company +
  normalized exact title + compatible location while active/recent.
- **Accounting.** Per-site usage is recorded in `provider_usage` with
  `operation="search_<site>"`; health checks do not call the network.

## Configuration

All settings live in `backend/app/config.py` and are exposed in
`.env.example`:

| Variable | Default | Purpose |
| --- | --- | --- |
| `JOBSPY_ENABLED` | `false` | Master opt-in for outbound board requests. |
| `JOBSPY_SITES` | `bayt,linkedin,indeed,glassdoor` | Boards to consider; robots gate decides which run. |
| `JOBSPY_RESULTS_PER_QUERY` | `15` | Requested rows per site/query. |
| `JOBSPY_TIMEOUT_SECONDS` | `45` | Per-call timeout. |
| `JOBSPY_MAX_RETRIES` | `2` | Retries on site errors. |
| `JOBSPY_BACKOFF_SECONDS` | `2` | Base exponential backoff. |
| `JOBSPY_RATE_LIMIT_PER_MINUTE` | `10` | Per-site limiter. |
| `JOBSPY_MAX_CONCURRENCY` | `3` | Bounded site workers per query. |
| `JOBSPY_FETCH_DESCRIPTION` | `false` | Ask boards for full descriptions. |
| `JOBSPY_MAX_AGE_DAYS` | `30` | Default posting age cap. |
| `JOB_FRESHNESS_DAYS` | `14` | Deactivate listings not re-seen within this window. |
| `JOB_DEDUPE_WINDOW_DAYS` | `30` | Active/recent window for cross-provider merge. |
| `JOB_DISCOVERY_MAX_QUERIES_PER_RUN` | `25` | Cap on search queries per discovery stage task. |

`JOBSPY_ENABLED` is opt-in. `RESPECT_ROBOTS_TXT=false` is not recommended and
is not used by tests or the PoC.

Candidate matching settings:

| Variable | Default | Purpose |
| --- | --- | --- |
| `CANDIDATE_MATCH_THRESHOLD` | `60` | Pass threshold (can be overridden per profile). |
| `CANDIDATE_SEMANTIC_ENABLED` | `true` | Deterministic lexical similarity component (no network). |
| `CANDIDATE_LLM_ENABLED` | `false` | Optional local LLM adjustment after deterministic scoring. |
| `CANDIDATE_LLM_SCORE_FLOOR` | `55` | Minimum deterministic score before LLM is consulted. |
| `CANDIDATE_LLM_MAX_ADJUSTMENT` | `8` | Clamp on any LLM nudge. |
| `JOB_CONTACTS_PER_JOB` | `5` | Maximum ranked contacts stored per job. |

The optional local LLM also requires `OLLAMA_ENABLED=true`; paid providers stay
off by default.

## Campaign-driven UAE configuration

Nothing about UAE titles or locations is hardcoded in the discovery stage. Put
search configuration on a campaign (API, dashboard Campaign form, or MCP
`start_job_discovery` with ad-hoc terms):

- `target_country`: `United Arab Emirates`
- `target_cities`: `Dubai`, `Abu Dhabi`, `Sharjah`, `Ajman`,
  `Ras Al Khaimah`, `UAE`, `Remote UAE-eligible`
- `target_titles` / `job_search_terms`: `QA Engineer`,
  `QA Automation Engineer`, `Software Test Engineer`, `Senior QA Engineer`,
  `SDET`, `Software Development Engineer in Test`, `Test Automation Engineer`,
  `Quality Assurance Engineer`, `Automation Engineer`, `Software Engineer`,
  `AI Engineer`, `Python Developer`, `Backend Engineer`, `Full Stack Engineer`
- `job_boards`: e.g. `["bayt"]`
- `jobs_per_query`, `job_age_hours`, `min_job_score`,
  `job_enrichment_enabled`, `contact_discovery_enabled` — `min_job_score` is
  used as the pass threshold when scoring jobs in a campaign run;
  `contact_discovery_enabled=false` skips enqueueing `discover_people` for
  companies enriched from job discovery.

Example API payload:

```json
{
  "name": "UAE QA & Engineering",
  "target_country": "United Arab Emirates",
  "target_cities": ["Dubai", "Abu Dhabi", "Sharjah", "Ajman", "Ras Al Khaimah", "UAE", "Remote UAE-eligible"],
  "target_titles": ["QA Automation Engineer", "SDET", "Software Engineer", "Python Developer"],
  "job_boards": ["bayt"],
  "jobs_per_query": 15,
  "job_age_hours": 72,
  "min_job_score": 60,
  "job_enrichment_enabled": true,
  "contact_discovery_enabled": true
}
```

Run `POST /api/campaigns/{id}/discover-jobs` for the job-board stage alone, or
`POST /api/campaigns/{id}/run` for the full campaign chain (company discovery →
job listings → job matching → job contacts → enrichment). The scheduler uses
the same run path and never stacks a second run while one is pending/running.

## UAE source coverage

| Source | Status under LeadForge | Notes |
| --- | --- | --- |
| Bayt | Allowed by robots and queried | UAE-focused; filters omitted; local age/location filter; search relevance is broad (may return adjacent roles, so scoring matters). |
| LinkedIn | Blocked by robots gate | `/jobs-guest/...` and `/jobs/view/*` disallowed; zero requests. |
| Indeed | Blocked by robots gate | `apis.indeed.com/graphql` disallowed; zero requests. |
| Glassdoor | Not UAE-native and network-flaky | No UAE domain in JobSpy; robots probe currently allowed `/graph` but live PoC saw timeouts and "location not found"; never relied on. |
| ZipRecruiter | Out of scope | US/Canada; not in default UAE list. |
| Naukri | Out of scope | India; not in default UAE list. |
| GulfTalent / Naukrigulf / Dubizzle / Dubai Careers | Not integrated | Blocked/unsupported or requires separate robots/ToS review; no CAPTCHA bypass. |
| Direct career pages | Existing ATS/careers provider | Greenhouse, Lever, Ashby, Pinpoint and generic careers parser. |

## Deployment

No new infrastructure is required: JobSpy runs in the existing API/worker
processes. After upgrading:

```bash
cd backend
.venv/bin/alembic upgrade head           # applies additive job/matching/application migration
.venv/bin/leadforge serve --reload
.venv/bin/leadforge worker               # maintenance tick expires stale jobs, marks follow-ups
```

Enable outbound board discovery explicitly with `JOBSPY_ENABLED=true` in the
API/worker environment. Docker Compose services inherit `.env`; pass the
variable to both `api` and `worker` if using Compose overrides. Dashboard
`Jobs` and `Applications` pages read the same API.

## Testing and live PoC

```bash
cd backend
.venv/bin/ruff check app tests scripts
.venv/bin/python -m pytest -q
.venv/bin/python -m scripts.jobspy_uae_poc   # real limited network PoC; needs network
```

Backend tests cover JobSpy mapping, robots blocking, Bayt kwargs, retries,
timeout, cancellation, location guard, normalization/dedupe, scoring,
disqualifiers, CV recommendation, optional LLM gating, contact roles/privacy,
application lifecycle, duplicate outreach, approved export, API, MCP approval
gates, pipeline stages and maintenance. Frontend is checked with
`npx tsc --noEmit && npm run build`.

The live PoC report is at [`docs/jobspy_poc_results.json`](jobspy_poc_results.json)
with a narrative summary in [`docs/JOBSPY_UAE_POC.md`](JOBSPY_UAE_POC.md). It
records blocked boards, failures, empty results and every sample row observed —
no counts are estimated.

## Limitations and honest caveats

- Public job-board pages are variable: the live PoC observed curl timeouts,
  retries, a Glassdoor "location not found" response and 0 Glassdoor rows, all
  recorded verbatim. Bayt succeeded for all four queries.
- Bayt's search is fuzzy and can return adjacent roles (e.g. electrical/QA
  quality titles for a QA query). LeadForge does not hide this; deterministic
  candidate matching and disqualifiers are what rank relevance.
- The default robots gate blocks LinkedIn and Indeed, so coverage is narrower
  than a browser user would see. That is intentional; no CAPTCHA, login or
  robots bypass is implemented.
- Cross-provider dedupe is deliberately conservative. It never merges different
  normalized titles or different known cities; some duplicate roles across
  boards may remain rather than risk merging distinct roles.
- Matching is deterministic and explainable by default. The optional local LLM
  is disabled by default, bounded to a small adjustment and never overrides
  hard disqualifiers.
- Nothing in LeadForge sends email, submits applications or contacts anyone.
  Application tracking records manual actions and exports approved contacts
  only, with suppression re-checked at read time.
- Salary, skills, experience and description fields are populated only when
  the source provides them; missing values stay empty.
