# AGENTS.md

Guidance for AI agents and humans working on LeadForge.

## What this project is

Self-hosted company and professional contact discovery. The product is an
**evidence trail plus a review workflow**, not an email list. If a change makes
the data look better than the evidence supports, it is a bug.

## Non-negotiable invariants

1. **Never present inferred data as verified.**
   - MX alone is `domain_validated`, never "verified", never "valid mailbox".
   - Pattern-inferred addresses are `inferred` and never exported.
   - Catch-all is never exported.
   - `provider_verified` requires an actual provider check (or an SMTP RCPT
     acceptance on a non-catch-all domain).
   - Classification only moves up when a check passes. Look at
     `ContactClassification` ordering and `best_classification`.
2. **Never fabricate.** Missing field → `None`, not a guess. Search returned
   nothing → zero people, not a placeholder. A failed provider is recorded as
   failed.
3. **Public sources only.** No login-walled pages, no CAPTCHA solving, no auth
   bypass, no cookie replay. `robots.txt` is respected when enabled.
4. **Paid providers stay disabled by default.** Enabling requires both a key
   and `*_ENABLED=true`. Never call a paid API in tests or in the POC.
5. **No message sending.** The system stops at approved export.
6. **People must be company-corroborated.** A profile attaches only when its
   title or snippet names the company (with the person's own name removed
   first). Don't loosen `profile_mentions_company` to raise counts.
7. **Approved-only export.** `approved_records()` requires
   `review_status=approved`, `outreach_status=approved`, not suppressed, and an
   eligible contact. Suppression is checked at read time.
8. **Untrusted URLs.** All scraping goes through `ensure_public_url()`. Don't
   add a fetch path that bypasses it.
9. **No AI attribution.** No `Co-Authored-By` trailers, no "Generated with"
   footers in commits, PRs or issues.

## Repo map

```
backend/app/
  api/          FastAPI routes (routes.py), schemas, deps
  pipeline/     stages.py (stage handlers), runner.py (queue), context.py (providers)
  providers/    base.py interfaces; search_searxng, scraping, discovery, people,
                email, jobs, llm
  services/     normalize, titles, scoring, dedupe, site, safety
  models.py     SQLAlchemy models (21 tables)
  config.py     pydantic-settings; all env vars
  mcp_server.py MCP tools
  cli.py        typer commands
  main.py       FastAPI app
backend/tests/  pytest suite
backend/scripts/poc.py   ten-company POC
frontend/       Next.js 16 App Router dashboard
docs/           research, architecture, schema, API, security, POC
```

## Environment

- Python 3.12 via `backend/.venv` (uv-managed). Run tools with
  `backend/.venv/bin/python`, install with
  `uv pip install --python .venv/bin/python -e ".[dev]"`.
- Postgres: container `ld-postgres`, host port **5433**.
  `DATABASE_URL="postgresql+psycopg://leadforge:leadforge@localhost:5433/leadforge"`.
- SearXNG: host port **8888**, JSON format enabled in `searxng/settings.yml`.
- Firecrawl Local: `127.0.0.1:3002`, started with `FIRECRAWL_CLOUD=off`.
- Frontend: Next.js 16.5.1, React 19.3.1, custom CSS in
  `frontend/app/globals.css`. `LEADFORGE_API_URL` and `ADMIN_API_KEY` are
  server-side env vars.

## Common commands

```bash
cd backend
.venv/bin/python -m pytest -q
.venv/bin/alembic upgrade head
.venv/bin/leadforge seed
.venv/bin/leadforge serve --reload
.venv/bin/leadforge worker
.venv/bin/python -m app.mcp_server

# Ten-company POC (resets data)
DATABASE_URL="postgresql+psycopg://leadforge:leadforge@localhost:5433/leadforge" \
FIRECRAWL_LOCAL_ENABLED=true .venv/bin/python -m scripts.poc --reset

cd ../frontend
npx tsc --noEmit
npm run build
```

## Gotchas that cost time before

- **MCP SDK is 2.x.** Use `from mcp.server.mcpserver import MCPServer`. There is
  no `FastMCP` in this version.
- **Firecrawl Local cannot search.** `/v2/search` returns `501 CLOUD_ONLY`.
  Don't wire discovery to it.
- **SearXNG engine routing matters.** `yahoo` surfaces LinkedIn profiles for
  `"{company} {title} linkedin"`; `bing` does not. `site:` and quoted queries
  often return nothing. Bidi marks (`\u200f`) appear in result titles; strip
  them.
- **`site:linkedin.com/in` is a trap.** Company `linkedin.com/company/...` and
  `/jobs/view/...` URLs must be rejected as people.
- **"Astra Tech" is ambiguous in the real world.** The UAE fintech shares its
  name with a Swedish medical-device company. Name equality is not identity
  equality.
- **"QA" is a substring of "Qatar".** Title matching is phrase/boundary based
  (`_contains_phrase`). Keep it that way.
- **"Business development" is not engineering.** `normalize_title` collapses it
  before department classification.
- **Postgres vs SQLite.** Models use `Uuid` and `JSON`, no Postgres arrays, so
  tests run on in-memory SQLite. `claim_task` uses `SKIP LOCKED` only on
  Postgres.
- **Port 25 is blocked from the dev machine.** SMTP probes report `unavailable`
  or are skipped; do not treat that as verified.
- **Frontend proxy.** Browser requests go to `/api/proxy/[...path]`; the API
  key is injected server-side. Don't add client-side fetches that need the key.
- **POC takes ~5 minutes** and rewrites `docs/poc_results.json`. Don't run it
  simultaneously with another POC run.

## Testing expectations

- Pure logic (normalize, titles, scoring, email patterns, safety) → unit tests
  in `backend/tests/`.
- API changes → extend `test_api.py`; override `get_db` with the SQLite session
  fixture.
- Provider parsing → construct realistic inputs (bidi marks, job URLs,
  same-name companies).
- If you fix a data-quality bug, add the exact false positive as a regression
  test.

## Documentation expectations

When behavior changes, update the matching file in `docs/` and `TASKS.md`.
POC numbers must come from `docs/poc_results.json`, never from memory.

## Style

- Python: 3.12, `from __future__ import annotations`, type hints, ruff
  line-length 100.
- Keep provider logic in `providers/`, pure logic in `services/`, orchestration
  in `pipeline/stages.py`.
- Frontend: server components for reads, `tryApi` for graceful error panels,
  no new dependencies unless necessary.
