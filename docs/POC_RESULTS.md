# POC results: ten UAE companies

Run: 16 December 2026, 10:30 UTC (after the audit fixes: provenance-preserving
email verification, robots/redirect validation, and stricter homepage retry
handling). Raw output: `docs/poc_results.json`. This file describes that JSON;
if they disagree, the JSON wins.

Environment: macOS ARM64, 14 logical CPUs, Python 3.12.13, PostgreSQL 16 in
Docker, SearXNG on localhost:8888, Firecrawl Local on localhost:3002
(`FIRECRAWL_CLOUD=off`). No paid provider was enabled or called. This run used a
separate `leadforge_poc` database so it did not wipe the operator's campaign
data.

## Headline

| Metric | Value |
| --- | --- |
| Companies completed | **10 / 10** |
| Failed tasks | **1** (Bayut homepage HTTP 401 after retries) |
| People discovered | **31** |
| People with an email | 31 |
| Emails classified `inferred` | **31** |
| Emails exportable (`domain_validated` or stronger) | **0** |
| Mailbox-verified emails | **0** |
| Job openings captured | 101 |
| Wall clock | **369.5 s** (37.0 s/company) |
| Peak RSS | **181.7 MB** |
| Paid cost | **$0.00** |
| Provider usage rows | 270 |

Two numbers need reading carefully:

- **Every person has an email only because of pattern inference.** All 31
  addresses are guessed `first.last@domain` patterns and remain classified
  `inferred`. MX records exist, but an MX-only check is not a mailbox check and
  these addresses are **not exportable**. This corrects earlier POC runs that
  upgraded inferred rows to `domain_validated`; that was an invariant bug fixed
  in this audit.
- **All 31 people have a target title because the stage filters on target
  titles.** It is not an accuracy measurement; it says the filter ran.

## Per company

| Company | Domain | People | Emails | Jobs | Seconds | Failed tasks | HQ extracted | Industry extracted |
| --- | --- | ---: | ---: | ---: | ---: | ---: | --- | --- |
| Tabby | tabby.ai | 7 | 7 | 41 | 27.9 | 0 | Dubai | Fintech |
| Tamara | tamara.co | 0 | 0 | 40 | 27.2 | 0 | Dubai | Fintech |
| NymCard | nymcard.com | 1 | 1 | 4 | 26.8 | 0 | — (country GB — wrong) | Fintech |
| Wio | wio.io | 5 | 5 | 0 | 21.4 | 0 | Abu Dhabi | Banking |
| Careem | careem.com | 11 | 11 | 7 | 34.4 | 0 | Dubai | Fintech |
| Talabat | talabat.com | 4 | 4 | 8 | 38.6 | 0 | Dubai | Logistics |
| Property Finder | propertyfinder.ae | 0 | 0 | 0 | 41.2 | 0 | Dubai | Fintech |
| Bayut | bayut.com | 0 | 0 | 0 | 72.6 | 1 | — | — |
| Astra Tech | astratech.ae | 2 | 2 | 1 | 47.7 | 0 | — | Fintech |
| Justlife | justlife.com | 1 | 1 | 0 | 31.7 | 0 | — | — |

Company evidence rows per company ranged from 0 (Bayut, whose homepage fetch
failed) to 13. Every company except Bayut had at least one successfully fetched
page; Bayut's homepage returned HTTP 401 (bot protection), the task retried and
was recorded as failed instead of being marked successfully enriched.

Descriptions improved after the enrichment fix: 9 of 10 companies have a usable
prose description (e.g. Tabby, Tamara, Careem, Property Finder, Wio, Talabat,
Justlife); Bayut has none because its homepage failed. HQ extraction remains
imperfect: NymCard was assigned country GB and no city, and Astra Tech/Justlife
have no HQ city.

## What worked

- **Nine companies enriched and all ten runs completed.** One task failed
  honestly (Bayut HTTP 401) instead of being reported as successful.
- **Job discovery is the strongest signal.** 101 openings, including 41 at Tabby,
  40 at Tamara and 4 at NymCard, from ATS feeds and careers pages.
- **People discovery finds QA and engineering profiles where search snippets are
  indexed.** Careem (11), Tabby (7), Wio (5), Talabat (4), Astra Tech (2),
  NymCard (1) and Justlife (1) are starting points for a human reviewer.
- **Descriptions now read like company descriptions instead of raw markdown or
  nav/footer copy.**
- **Cost is genuinely zero.** No API keys, no paid calls, 270 provider-usage
  rows all at $0.

## What did not work

### 1. Search-based company discovery has zero recall

14 queries produced 25 candidates in 27.3 s and found **none** of the ten seed
domains (`seed_recall: 0.0`). Discovery remains unusable as the only company
source; curated/attached companies carry the run.

### 2. Three companies produced no people, and yield is volatile

Tamara and Property Finder returned zero contacts again. Bayut returned zero
because its homepage fetch failed (HTTP 401), so no search/people stage ran for
it. Counts also vary run to run (an earlier audit run produced 35 contacts, this
one 31; NymCard dropped from 3 to 1 and Talabat from 5 to 4) because upstream
search result sets change. An empty result is recorded as empty.

### 3. Company identity still relies partly on name matching

Astra Tech still has 2 contacts; the Swedish namesake with an explicit
"Greater Gothenburg" location label is rejected, but a same-name company without
a location label would still pass. Positive legal-name/domain evidence remains
the fix.

### 4. Extracted facts are still imperfect

- NymCard's HQ country came out as **GB** with no city; Astra Tech and Justlife
  have no HQ city. Bayut has no HQ/industry because its homepage failed.
- Industry classifications remain weak: Property Finder is **Fintech**, Bayut is
  **Artificial Intelligence**, Justlife was previously Insurtech, Careem is
  **Fintech**, Talabat is **Logistics** (see JSON for current values).

### 5. Employment "precision" is circular

`employment_precision_proxy` is 1.0 for every company with contacts. It uses the
same company-name check that decided to ingest the profile, so it cannot fail.
Do not quote it as accuracy.

### 6. No mailbox verification

Port 25 is blocked from this network, so SMTP RCPT probes could not run. All 31
addresses are **inferred** and internal-only; zero are verified or exportable.
A paid verifier or a host with port 25 would be needed to change that.

## Cost per contact

$0.00 of paid spend divided by 31 contacts is $0.00 per contact. That hides that
the addresses are inferred and not exportable. The useful statement is: **no
marginal API cost, ~37 seconds of local compute per company, 182 MB peak memory.**

## Comparison with earlier runs

| Run | Contacts | Emails | Notes |
| --- | ---: | ---: | --- |
| 15 Dec, before title fix | 47 | 47 | Included business-development/account roles |
| 15 Dec, after title fix | 40 | 40 `domain_validated` | MX-only wrongly upgraded inferred rows |
| 15 Dec, after location/title/description fixes | 35 | 35 `domain_validated` | Same provenance bug |
| 16 Dec, after audit fixes | **31** | **31 `inferred`, 0 exportable** | Bayut HTTP 401 task failed; stricter fetch + provenance policy |

The runs are not directly comparable: search snippets vary and later runs apply
stricter policies. The 16 Dec run is the honest one for the current code.

## Conclusions for the build

1. **Keep SearXNG + Firecrawl Local.** They are free, self-hosted and complete
   the run. Firecrawl Local cannot search, but it scrapes well.
2. **Do not ship search-based company discovery as the only path.** Seed lists,
   ATS boards and directories must carry discovery.
3. **Treat people discovery as candidate generation, not truth.** The review
   workflow is not optional; yield is volatile run to run.
4. **Report email coverage as classifications, never as a single percentage.**
   A 100% pattern-inference coverage is zero verified mailboxes and zero
   exportable contacts.
5. **Failed fetches must fail, not look enriched.** Bayut's HTTP 401 now shows
   up as one failed task instead of a silently "completed" enrichment.

## Reproduction

```bash
docker start ld-postgres
docker run -d --name ld-firecrawl -p 3002:3002 \
  -e FIRECRAWL_CLOUD=off ghcr.io/firecrawl/firecrawl:latest

cd backend
DATABASE_URL="postgresql+psycopg://leadforge:leadforge@localhost:5433/leadforge" \
FIRECRAWL_LOCAL_ENABLED=true \
.venv/bin/python -m scripts.poc --reset
```

The run resets the target database, seeds the ten companies, executes the
pipeline for each, and rewrites `docs/poc_results.json`. Use a separate database
if you do not want to wipe operator data.
