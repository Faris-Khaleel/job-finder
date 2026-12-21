# LeadForge

Self-hosted company and professional contact discovery. It answers one question:

> Which people at a given set of companies are worth talking to, and what is the
> evidence behind each contact?

LeadForge is built for job hunting and business development research where the
operator wants a defensible, reviewable record — not a scraped email dump. Every
company field, person, employment row and contact method carries its source URL
and a confidence value. A human approves a person before anything leaves the
system.

It does **not** send messages, buy contact lists, bypass logins or CAPTCHAs, or
label an inferred address as verified.

---

## What it does

- **Company discovery** — SearXNG (self-hosted), directories, job boards and
  ATS feeds. Deduplicated by registrable domain.
- **Enrichment** — the company's own site, careers page, about/team pages and
  public professional profiles. Parsed with a native HTTP + trafilatura
  pipeline by default; Firecrawl Local, Crawl4AI and Playwright are
  interchangeable alternatives.
- **People discovery** — team/leadership pages plus public search snippets for
  professional profiles. A profile is only attached when its title or snippet
  names the company itself, so "AstraZeneca" never becomes "Astra Tech".
- **Email enrichment** — published addresses first, pattern inference second,
  DNS/MX validation third, optional SMTP mailbox probe last. Classifications are
  ordered and never silently upgraded.
- **Jobs signal & job boards** — Greenhouse, Lever, Ashby, Pinpoint and generic
  careers pages, plus opt-in robots-gated job board discovery via pinned
  `python-jobspy==1.5.0` (campaign-driven UAE searches, per-source provenance,
  cross-provider dedupe, freshness expiry).
- **Candidate matching & applications** — deterministic 0–100 job matching with
  matching/missing skills, disqualifiers, reasons and recommended CV; job-level
  contact ranking; 12-status application tracker with append-only history,
  follow-ups and duplicate-outreach prevention. Nothing is sent or auto-submitted.
- **Job platform POC (verified pipeline to the approval queue)** — mandatory
  nine-rule eligibility gate with posting evidence, weighted-v2 scoring (skills
  30 / experience 25 / seniority 15 / role relevance 15 / location 10 /
  compensation 5) with missing-data renormalisation, structured explanations,
  immutable approval queue and human-decision locks, Asia/Dubai schedules with
  pause/resume/run-now, priority company watchlist, per-provider circuit
  breakers, duplicate prevention, closed/repost lifecycle, field provenance,
  manual URL intake with JSON-LD parsing, RSS/JSON feeds, and the new Workable,
  SmartRecruiters, Teamtailor, Recruitee and BambooHR adapters. Approve only
  records a manual handoff; there is still no submission or message-sending path.
- **Autopilot & application engine (full automation, policy gated)** — answer bank
  with encrypted sensitive answers and explicit approval, CV variant approval for
  autopilot, fact-gated application packages (cover letter, intro, recruiter
  message, form-answer snapshot, content hash binding), approval-mode and
  autopilot submission through email (SMTP/Gmail/Microsoft Graph/IMAP), safe
  Playwright form runner (employer/ATS allowlist; no CAPTCHA/login bypass;
  Workday/Oracle manual handoff), append-only attempts/evidence artifacts,
  `submission_uncertain` + reconciliation, email sync + deterministic
  classification + reply drafts and recruiter outreach drafts (all
  approval-gated and audited), interviews + ICS calendar, scoped API keys,
  AES-256-GCM secret store, daily summaries and an emergency stop. Autopilot
  stays off by default and requires the full truth-table of gates before any
  outbound action.
- **Tailored CVs** — per-job, job-description-specific PDF CVs rendered from the
  candidate's base CV Markdown. Deterministic reordering/emphasis only, a strict
  fact gate (no invented skills, numbers, bullets or headings), honest
  `missing_keywords`, optional local Ollama summary that must pass the same gate,
  and PDF download through the API and dashboard.
- **Scoring** — configurable 0–100 person relevance with default weights
  department 30 / seniority 25 / employment 20 / geography 15 / hiring 10.
- **Review and export** — approved records only, JSON or CSV, through REST, the
  dashboard or an MCP server; approved-only shortlist export for job
  applications.

---

## Architecture at a glance

```
SearXNG ─┐
ATS APIs ─┼─> discovery providers ─> normalise/dedupe ─> PostgreSQL
Sites ────┘                              │
                                         ├─> evidence (per field, per source)
                                         ├─> contact verification
                                         └─> scoring ─> review ─> approved export
                                                              │
                              FastAPI REST ── Next.js dashboard ┤
                              MCP server ───────────────────────┘
```

- **Modular monolith.** One Python package, clear provider interfaces, no
  service mesh.
- **Database-backed queue.** `FOR UPDATE SKIP LOCKED` on PostgreSQL; Redis is
  not required.
- **Idempotent stages.** Each task has an idempotency key; retries and resumes
  do not duplicate rows.
- **Paid providers are off by default.** A key alone is not enough: the
  matching `*_ENABLED` flag must also be true. A fresh checkout cannot spend
  money.

See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) for the full design and
[docs/DATABASE_SCHEMA.md](docs/DATABASE_SCHEMA.md) for every table.

---

## Quick start

### Docker Compose (recommended)

```bash
cp .env.example .env          # set ADMIN_API_KEY, POSTGRES_PASSWORD, SEARXNG_SECRET
docker compose up -d postgres searxng
docker compose run --rm api alembic upgrade head
docker compose run --rm api leadforge seed
docker compose up -d api worker web
```

- Dashboard: <http://localhost:3000>
- API docs: <http://localhost:8000/docs>
- SearXNG: <http://localhost:8888>

Paid providers stay disabled. To use Firecrawl Local for scraping, run it
separately and set `FIRECRAWL_LOCAL_ENABLED=true` with
`FIRECRAWL_LOCAL_URL=http://host.docker.internal:3002`.

### Local development

```bash
cd backend
python3.12 -m venv .venv
uv pip install --python .venv/bin/python -e ".[dev]"

export DATABASE_URL="postgresql+psycopg://leadforge:leadforge@localhost:5433/leadforge"
.venv/bin/alembic upgrade head
.venv/bin/leadforge seed
.venv/bin/leadforge serve --reload      # terminal 1
.venv/bin/leadforge worker              # terminal 2

cd ../frontend
npm install
npm run dev                             # terminal 3
```

SearXNG must be reachable at `SEARXNG_URL` (default
`http://localhost:8888`) with the JSON format enabled. The bundled
`searxng/settings.yml` does that; its `secret_key` comes from the
`SEARXNG_SECRET` environment variable (generate one with
`openssl rand -hex 32` and put it in `.env`).

### One-command stack (after a reboot)

After the one-time setup above, start the whole local stack in the background:

```bash
./scripts/dev-up.sh        # Postgres, SearXNG, Firecrawl Local, API, dashboard
./scripts/dev-status.sh    # which ports are up + API health
./scripts/dev-down.sh      # stop API/web/firecrawl (add --all to stop containers)
```

`dev-up.sh` reads `.env` if present and is safe to re-run (anything already
listening is left alone). It starts the `ld-postgres` / `ld-searxng` containers,
Firecrawl Local on `:3002` when the `firecrawl-local` binary is installed
(optional; it serves only the `/v2/*` API, so `/` returning 404 is normal), the
API on `:8000` with `backend/.venv/bin/uvicorn`, and the dashboard on `:3000`
with `npm run start` (installing/building on first run). Logs are in
`.artifacts/logs/`.

---

## Working with it

Everything is in the dashboard at <http://localhost:3000>:

| Page | What you do there |
| --- | --- |
| `/` Overview | Counts, review load, provider status, recent runs |
| `/approvals` | Human approval queue: filters, eligibility gate evidence, score components, recommended CV, approve / reject / needs-info with locked decisions |
| `/schedules` | Asia/Dubai schedules (next/last run), pause/resume, run-now, run history, priority company watchlist |
| `/providers` | Health, failure streaks, circuit breakers, blocked boards, supported ATS, manual-intake-only ATS (Workday/Oracle), spend |
| `/analytics` | POC summary: active/qualified/needs-review jobs, duplicates prevented, skip reasons, approval decisions, time-to-qualify |
| `/jobs` | Add a public job URL (manual intake), filter/sort jobs; job detail shows qualification explanation, lifecycle, provenance and repost badge |
| `/applications` | Application tracker and history; detail page has package builder/editor, hash-bound approval, submit/reconcile/manual-handoff controls, attempts/evidence and approval-gated outreach drafts |
| `/answer-bank` | Approved reusable answers; sensitive values encrypted and masked; version/approval tracked |
| `/emails` | Connected email accounts, parsed threads, deterministic classifications (human override locked), reply drafts with fact-gate approval before send |
| `/interviews` | Confirmed and suggested interviews in Asia/Dubai, confirm/complete controls and ICS export |
| `/companies` | Add or discover companies; open one for jobs, evidence and refresh runs |
| `/people` | Filter contacts; open a person to read evidence, Approve/Reject, Suppress, or save notes |
| `/campaigns` | Create CV-tuned campaigns; open one to Run discovery and Export approved |
| `/runs` | Watch stage progress, failed tasks, cancel a run; execution logs and append-only audit events |
| `/job-hunt` | Your private Firecrawl job-hunt report: fits, people, activity, drafts |
| `/settings` | Profile eligibility facts and preferences, CV variant autopilot approval, re-score active jobs, automation policy and global emergency stop, secrets and scoped API keys, scoring weights, retention, suppression list |

The sidebar theme control switches between dark and light mode. The choice is
stored in the browser; with no saved choice, the dashboard follows the system
color-scheme preference.

Typical loop:

1. Add or discover a company (`/companies`).
2. Start the pipeline: refresh the company or use `Run discovery` on a campaign.
3. Review people on `/people`. Every contact shows its source and classification.
   Pattern-inferred addresses stay `inferred` and are never exportable; only
   approved people with an exportable contact are exported.
4. Download approved contacts from the campaign page (`Export approved`) or
   `GET /api/export/approved` (send `X-API-Key` when `ADMIN_API_KEY` is set).
5. Nothing is ever sent automatically. Role inboxes and suppressed contacts are
   excluded.

### Private job-hunt report

The Job hunt page renders a JSON report that is **not committed** because it
contains your CV and third-party details. Load one with either:

```bash
cp backend/app/data/firecrawl_job_hunt.example.json backend/app/data/firecrawl_job_hunt.json
# edit that file (git-ignored, excluded from the backend Docker image)
# or point the API at another private file:
# JOB_HUNT_DATA_PATH=/path/to/job_hunt.json   (env or .env)
```

Without the file, `GET /api/job-hunt` returns `404` and the page shows an
error panel. The drafts are never sent by the system.

---

## CLI

```bash
leadforge serve [--reload]
leadforge worker [--once]
leadforge seed
leadforge run --campaign <uuid> [--start-stage discover_people]
leadforge run --company <uuid>
leadforge purge [--dry-run] [--days N]
leadforge status
leadforge import-cv --profile <uuid> --path cv.md [--name "..."]
leadforge tailor-cvs [--campaign <uuid>] [--profile <uuid>] [--min-score 50] [--limit N] [--force]
leadforge backfill-job-metadata          # fill derived hashes for pre-POC job rows
```

The worker also runs maintenance on each tick (`WORKER_MAINTENANCE_SECONDS`,
default 60 s): stale-task reclaim, the campaign scheduler for active
campaigns with a non-manual `discovery_frequency`, default Asia/Dubai platform
schedules (`Job discovery` every 3h, `Priority company poll` hourly, `Expired
cleanup` daily at 02:00), due platform runs, and the retention purge.

## API

Base URL `/api`. All routes except `/api/health` require `X-API-Key` when
`ADMIN_API_KEY` is configured, and are rate-limited per caller
(`API_RATE_LIMIT_PER_MINUTE`, default 600; `429` with `Retry-After`).
`GET /metrics` exposes Prometheus text counts (no personal data).

Highlights:

```
GET  /api/overview
GET  /api/companies?query=tabby&uae_only=true
GET  /api/companies/{id}
POST /api/companies/{id}/refresh
GET  /api/people?company_id=...&department=quality_assurance&min_score=60
POST /api/people/{id}/review      {"decision": "approve" | "reject"}
POST /api/people/{id}/suppress
POST /api/jobs/{id}/score
POST /api/jobs/intake             {"url": "https://...", "company_name": "..."}
POST /api/candidate-profiles/{id}/rescore
GET  /api/approvals?state=awaiting_approval&eligibility=eligible&sort=score
PATCH /api/applications/{id}      {"decision": "approved", "decision_reason": "..."}
POST /api/applications/{id}/package        generate/edit/approve package
POST /api/applications/{id}/submit         policy-gated submission / manual handoff
POST /api/applications/{id}/manual-handoff/confirm
POST /api/applications/{id}/reconcile
GET/POST /api/answer-bank                  approved form answers (sensitive encrypted)
GET  /api/schedules               POST /api/schedules/{id}/run-now
GET  /api/automation-policy       POST /api/automation/emergency-stop
GET  /api/providers/health        GET /api/analytics/poc-summary
GET  /api/emails                  POST /api/email/accounts/connect
GET/POST /api/interviews          GET /api/interviews/{id}.ics
GET  /api/secrets                 GET/POST /api/api-keys
POST /api/jobs/{id}/tailored-cv   {"profile_id": "...", "force": false}
GET  /api/job-cvs/{id}/pdf
POST /api/runs                    {"campaign_id": "..."} 
POST /api/runs/{id}/cancel
GET  /api/export/approved?format=csv
```

The full contract, including the approved-only export shape and autopilot/email endpoints, is in
[docs/API.md](docs/API.md).

## MCP server

```bash
python -m app.mcp_server
```

Ten tools: `list_companies`, `get_company`, `list_people`, `get_person`,
`start_discovery`, `get_run`, `export_approved`, `provider_status`, `suppress`,
`classification_legend`. MCP clients can read and trigger discovery; approval
still happens through the API or dashboard.

---

## Repo layout

```
backend/
  app/
    api/            FastAPI routes and schemas
    pipeline/       stage handlers, runner, provider bundle
    providers/      search, scraping, discovery, people, email, jobs, LLM
    services/       normalize, titles, scoring, dedupe, site
    models.py       SQLAlchemy models
    mcp_server.py   MCP tools
    cli.py          operator commands
  alembic/          migrations
  scripts/poc.py    ten-company proof of concept
  tests/            unit and API tests
frontend/           Next.js dashboard
docs/               research, architecture, schema, API, security, POC
scripts/            dev-up.sh, dev-status.sh, dev-down.sh local stack helpers
searxng/            self-hosted search configuration
docker-compose.yml
```

## Tests

```bash
cd backend
.venv/bin/ruff check app tests scripts
.venv/bin/python -m pytest -q              # 314 unit/API tests, in-memory SQLite

cd ../frontend
npx tsc --noEmit && npm run build

# Full browser flow (needs the frontend built and Playwright Chromium installed):
cd ../backend
.venv/bin/python scripts/e2e_review.py
```

CI (`.github/workflows/ci.yml`) runs the backend lint/tests/`pip-audit`, the
frontend typecheck/build/`npm audit`, and the Playwright review → approve →
export flow.

## Documentation

| Document | Contents |
| --- | --- |
| [docs/RESEARCH.md](docs/RESEARCH.md) | Provider research, what was verified by test |
| [docs/PROVIDER_COMPARISON.md](docs/PROVIDER_COMPARISON.md) | Feature and cost comparison |
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | Components, data flow, failure handling |
| [docs/DATABASE_SCHEMA.md](docs/DATABASE_SCHEMA.md) | Every table and column |
| [docs/API.md](docs/API.md) | REST and MCP contracts |
| [docs/SECURITY.md](docs/SECURITY.md) | Threat model, scraping policy, secrets |
| [docs/IMPLEMENTATION_PLAN.md](docs/IMPLEMENTATION_PLAN.md) | Phases and exit criteria |
| [docs/POC_RESULTS.md](docs/POC_RESULTS.md) | Measured ten-company results |
| [TASKS.md](TASKS.md) | What is done, what is next |

## Ethics and legality

- Public sources only. No login-walled pages, no CAPTCHA solving, no
  authentication bypass.
- `robots.txt` is honoured when `RESPECT_ROBOTS_TXT=true`, and rate limits are
  per-provider instance; robots.txt is enforced for all scrapers.
- Scraped text is treated as untrusted input: it is parsed, never executed, and
  never used to build SQL.
- Suppression is permanent for the record and checked at export.
- Contact data is personal data under GDPR/UAE PDPL. Deployments need a lawful
  basis, a retention window (`RETENTION_DAYS`) and a working deletion path.

## License

No license file yet. Treat the code as private until one is chosen.
