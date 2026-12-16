# UAE JobSpy PoC — observed results

Run date: 17 December 2026 (UTC report timestamp `2026-12-16T22:02:15Z`).
Raw per-query/per-site output: [`docs/jobspy_poc_results.json`](jobspy_poc_results.json).
Harness: `backend/scripts/jobspy_uae_poc.py` (isolated in-memory database; the
operator database is not touched). `JOBSPY_ENABLED=true`,
`RESPECT_ROBOTS_TXT=true`, 10 results requested per query, boards configured
`bayt,linkedin,indeed,glassdoor`.

## Observed totals

- Queries: **4**
- Jobs returned: **25**; canonical jobs created: **25**; merged: **0**; sources: **25**
- Ingestion errors: **0**; rows skipped for missing company: **0**
- Outbound requests: **18** across **195.54 s** (includes retries/backoff)
- Blocked before any request: **LinkedIn (4/4 queries)**, **Indeed (4/4 queries)**
  — robots.txt disallows the endpoints JobSpy uses.
- Glassdoor: 12 requests, **0 rows**, 3 query failures (curl timeout) and 1
  `location 'Dubai, UAE' not found` error.
- Bayt: 6 requests, **25 rows**, 0 failures, 4/4 queries succeeded.

| Search term | Location sent | Query sent to boards | Bayt rows | Glassdoor rows | Other boards | Normalized new jobs |
| --- | --- | --- | ---: | ---: | --- | ---: |
| QA Automation Engineer | Dubai | `Dubai, UAE` | 10 | 0 (timeout) | blocked (LinkedIn/Indeed) | 10 |
| SDET | UAE | `UAE` | 1 | 0 | blocked (LinkedIn/Indeed) | 1 |
| Software Engineer | Abu Dhabi | `Abu Dhabi, UAE` | 7 | 0 (timeout) | blocked (LinkedIn/Indeed) | 7 |
| Python Developer | Dubai | `Dubai, UAE` | 7 | 0 (`location not found`) | blocked (LinkedIn/Indeed) | 7 |

All 25 ingested rows carried a UAE location (Dubai or Abu Dhabi, United Arab
Emirates) after the location guard described below.

## What the PoC found (and fixed)

1. **Bayt location parsing.** In an earlier run, passing `Dubai` /
   `Abu Dhabi` verbatim made JobSpy's Bayt scraper 404 its city URL and silently
   widen to all countries (it returned Afghanistan/Kuwait rows with the warning
   `location 'Dubai' not found, searching all countries`). The search plan now
   formats city locations as `City, UAE` for JobSpy and a defensive local
   location filter drops clearly foreign rows; the run above produced only UAE
   rows.
2. **Placeholder company names.** Rows whose company field is present but
   normalizes to nothing (e.g. `—`) previously raised `ValueError` during
   company creation. `ingest_job_record` now returns `None` (skipped, never
   guessed), so the rerun recorded 0 ingestion errors.
3. **Network variability is real.** The live public pages timed out and retried
   during this run; Glassdoor returned no rows. Bayt alone produced all 25
   usable rows. Another earlier run had Glassdoor return 15 rows, which confirms
   board availability is not stable enough to treat any count as guaranteed.
4. **Search relevance is broad.** The Bayt "QA Automation Engineer" query
   returned some quality/electrical engineering roles alongside QA roles. This
   is why job discovery is only step one; deterministic candidate matching,
   disqualifiers and manual review rank what matters.

## Reproduce

```bash
cd backend
JOBSPY_ENABLED=true .venv/bin/python -m scripts.jobspy_uae_poc
```

The script prints totals and overwrites `docs/jobspy_poc_results.json`. It
records blocked boards and errors verbatim and performs no login, CAPTCHA
solving or authenticated scraping.
