# Audit — 16 December 2026

A full review of the codebase, data claims and dashboard after the Firecrawl job
hunt and CV-tuned campaign work. The review used two independent read-only
sub-audits (backend/invariants, frontend/job-hunt data) plus local checks:
`ruff`, `pytest`, `tsc`, `next build`, Playwright e2e, `alembic check` and
`docker compose config`. Every finding below marked **fixed** has a regression
test or was verified end-to-end.

## Critical invariants fixed

1. **Pattern-inferred emails were being promoted to `domain_validated` and
   exported.** `stage_verify_contacts` upgraded any lower-ranked classification
   on an MX-only result, and the export gate accepted `domain_validated`; an
   MX record proves the domain, not the mailbox or the address. Fixed with
   provenance-preserving `merge_verification_classification()`: inferred rows
   stay `inferred` after MX/SMTP checks, and export/outreach eligibility
   excludes `provider == "pattern_inference"` at read time. Regression tests
   cover `domain_validated` on an inferred row exporting 0 records. The e2e
   fixture now uses a genuinely `publicly_published` contact.
2. **Suppression was only a write-time side effect.** `email` entries inserted
   a row and set a column, but export never re-read the suppression list,
   `domain`/`person`/`company` entries did nothing, discovery could recreate a
   suppressed person after retention deleted the row, and deleting an entry did
   not restore the person. Fixed with `app/services/suppression.py`: export
   read-time checks, review/outreach eligibility, discovery and contact-upsert
   checks, shared normalization for all four entry types, and add/delete
   reconciliation of matching people. Tests cover read-time blocking, 409 on
   approval, and add/delete reconciliation.
3. **SSRF/robots bypasses.** The native scraper followed redirects unchecked;
   robots.txt fetches followed redirects and failed open on errors; Firecrawl
   Local/Crawl4AI did not consult robots; Playwright followed arbitrary
   subrequests; `ProviderBundle.fetch` fell back after `ProviderBlocked`.
   Fixed: native redirects are followed manually with `ensure_public_url()` and
   robots checks at every hop; robots fetch validates hops and fails closed
   (404/410 allow, 401/403/5xx/network disallow); Playwright aborts non-public
   requests and validates its final URL; sidecar providers check robots and
   validate the final URL; blocked providers never fall back. Test covers the
   no-fallback rule. Sidecar redirect internals remain a documented network-
   policy responsibility.
4. **`GET /api/companies/{id}/jobs` always raised 500** (ordered by a
   non-existent `first_seen_at` column). Fixed with
   `last_seen_at, created_at` ordering and an endpoint regression test.
5. **Queue lifecycle bugs.** Sync drains could claim another run's task and
   increment its attempts; cancel left pending tasks forever and an in-flight
   stage could still enqueue follow-ups; reclaim could leave the run stuck;
   idempotency keys had only a non-unique index. Fixed: scoped `claim_task` for
   sync drains, cancel marks pending tasks skipped and discards in-flight work,
   reclaim finalizes affected runs, unique idempotency index with nested-
   transaction race handling (migration `a3b4c5d6e7f8`). Tests cover scoping,
   reclaim completion and cancel.
6. **Settings overrides were partly fake.** `retention_days` overrides were
   ignored by `purge_expired`; partial weight updates normalized a subset and
   could return weights summing above 100. Fixed; tests cover retention
   override and partial weight normalization.
7. **Health endpoint 500 on DB failure and expensive public checks.** DB errors
   now roll back and return `degraded`; provider health is caught and cached
   for 30 s. `/metrics` now requires the API key when configured, auth compares
   with `hmac.compare_digest`, and Compose binds published ports to
   `127.0.0.1` by default.

## Pipeline, API and security fixes

- **Thin/blocked homepages no longer look enriched.** Fetches that fail now
  raise for retry; only `page.ok` pages are recorded and extracted. The fresh
  POC exposes Bayut's HTTP 401 as 1 failed task instead of a false success.
- **Jobs are deactivated when absent from a successful refresh** (closed roles
  no longer stay active forever).
- **Stale campaign contacts are pruned** on re-scoring; **role inboxes** are no
  longer attached to people; lower-confidence candidates no longer overwrite an
  existing person's department/seniority; a person's freshness window is kept
  in sync with settings.
- **SMTP safety:** MX hosts are validated as public before connecting; the
  probe budget is enforced on real address probes; `SMTP_PROBE_ENABLED`
  defaults to `false` matching `.env.example`; Hunter requires both a key and
  `HUNTER_ENABLED=true`.
- **API correctness:** CSV formula injection is neutralized; `POST /api/runs`
  validates company/campaign/stage; `PATCH /api/people` persists `notes`;
  approval timestamps are stored on `Person.approved_at` (migration
  `9f2a4c7d1e01`) and exported instead of company verification time; metrics
  approved gauge excludes suppressed people; MCP suppression uses the shared
  normalizer and reconciles people; MCP approved-only listing matches the
  export predicate.
- **Frontend security/accessibility:** proxy validates path segments and
  same-origin mutation requests, adds a 30 s timeout and JSON error responses;
  security headers added; mobile nav links have `aria-label`; external links
  have contextual accessible names; decorative icons are hidden from screen
  readers; `--faint` contrast raised; route-level error and loading boundaries
  added; `tryApi` exposes HTTP status for 404 handling; Settings exposes
  `min_relevance_score`.

## Job-hunt dashboard and report corrections

- **Failed email lookup was presented as "0 verified emails".** The raw
  `people_company_enrich` calls hit HTTP 429 for all six executives. The report
  and dashboard now say the lookup failed (rate-limited) and that a failed
  lookup is not a verified zero; the two unverified leads are labelled
  separately. The ClearGrid DPO privacy email is no longer shown as a contact.
- **Unusable salary benchmark demoted.** The 4-observation benchmark mixes two
  identical ConnexR ranges, an expired mis-based construction listing
  (AED 7,500/yr), and an electrical QC role; no ClearGrid/QA-automation pay is
  in it. The page leads with "Not usable — do not negotiate from this", shows
  the provider's raw percentiles only inside a collapsed "unreliable" section,
  and links the ClearGrid posting. Only ConnexR published a pay range.
- **Synrapay note corrected:** role-filtered people search stopped at
  `max_credits`; a domain-only search returned 4 people including Prince
  Sehgal. Rushikesh Parte's title/confidence was lowered to Medium (65%) with
  the raw enrichment evidence (ePay.me Technical Lead since May 2024; SynraPay
  affiliation from public LinkedIn/company posts); draft wording softened.
- **Quotes and links corrected:** Gurshinder's draft now quotes the actual
  post ("not because of the title, but because of what it reflects: our
  people"); ConnexR's "why" no longer claims tools absent from the raw job
  description; Lovekush's article links use the real HarvestAPI post URLs and
  are labelled LinkedIn posts; Hassan's repost date is 22 Mar 2025; Brixio is
  disclosed as coming from the salary-sorted search; "ranked by fit" becomes
  "shortlisted & ordered by judgement"; recent own post is shown for active
  execs; stale hooks (>90 days) are flagged; generated date shown as "as of".
- **POC refreshed honestly in a separate `leadforge_poc` database:** 10/10
  companies completed, 1 failed task (Bayut HTTP 401), 31 people, **31 inferred
  emails and 0 exportable**, 101 jobs, 369.5 s, 181.7 MB, $0. `docs/POC_RESULTS.md`
  explains the correction from earlier runs that reported 35/40 contacts as
  `domain_validated`.

## Verification after the fixes

| Check | Result |
| --- | --- |
| `ruff check` + `ruff format --check` | clean |
| `pytest -q` | **114 passing** (was 100; 14 new audit regression tests) |
| `npx tsc --noEmit` + `npm run build` | clean |
| Playwright `scripts/e2e_review.py` | passes with `ADMIN_API_KEY` set; unauthenticated API returns 401; export contains only the approved published contact |
| `alembic check` (Postgres) | no model/migration drift |
| `docker compose config -q` | valid |
| POC | 31 people / 31 inferred emails / 0 exportable / 1 failed Bayut task |

## Remaining improvements (not done in this pass)

1. **Unused policy knobs:** `min_publish_confidence`, `Campaign.min_confidence`,
   `Campaign.budget_usd` and `Campaign.enabled_providers` are stored/exposed but
   not enforced. Either implement their gates (carefully: POC contacts have
   confidence 0.42–0.47, below the default 0.55) or remove them from API/UI/docs.
2. ~~**Personal job-hunt report in the repo/image.**~~ **Fixed (follow-up):**
   `backend/app/data/firecrawl_job_hunt.json` is now git-ignored and excluded
   from the Docker build; the API reads `JOB_HUNT_DATA_PATH` or that local file
   and returns `404` when absent. A non-personal example ships at
   `backend/app/data/firecrawl_job_hunt.example.json`. History was rewritten to
   drop the file and the committed SearXNG `secret_key`, which now comes from
   `SEARXNG_SECRET`. The report stays outside DB retention/suppression.
3. **CI gaps:** add a Postgres service job running `alembic upgrade head`,
   `alembic check` and FK-enforcing tests; SQLite tests currently have foreign
   keys off; CI has not run on GitHub from this machine; `pip-audit` was not
   run locally (not installed in the venv).
4. **Provider/config drift:** `SCRAPING_PROVIDER` is still not used to select
   the primary scraper (only `FIRECRAWL_LOCAL_ENABLED` is); provider rate
   limiters are per task instance, not shared per host/run; paid provider
   verifiers are not wired into `stage_verify_contacts`.
5. **Docker hardening:** pin `searxng:latest`, make migrations a one-shot init
   job (api and worker both run `alembic upgrade head` on boot), add restart
   policies and a Postgres health for worker; API image still runs as root.
   (The committed static SearXNG secret was removed; `SEARXNG_SECRET` env.)
6. **Frontend polish:** job-hunt tables use horizontal scroll at narrow widths
   (keyboard focus/caption support could be added), forms lack a few explicit
   label/status associations, and `formatDateTime` omits the year/timezone.
7. **Data quality:** company identity beyond location labels, discovery recall
   (still 0.0), volatile people yield, and weak industry/HQ extraction remain
   tracked in `TASKS.md`.
