# POC results: ten UAE companies

Run: 15 December 2026, 21:14 UTC (final run after the identity, title and
description fixes). Raw output: `docs/poc_results.json`.
This file is a description of that JSON; if they disagree, the JSON wins.

Environment: macOS ARM64, 14 logical CPUs, Python 3.12.13, PostgreSQL 16 in
Docker, SearXNG on localhost:8888, Firecrawl Local on localhost:3002
(`FIRECRAWL_CLOUD=off`). No paid provider was enabled or called.

## Headline

| Metric | Value |
| --- | --- |
| Companies completed | **10 / 10** |
| Failed tasks | 0 |
| People discovered | **35** |
| People with an email | 35 |
| Emails classified `domain_validated` | 35 |
| Mailbox-verified emails | **0** |
| Job openings captured | 116 |
| Wall clock | **191.8 s** (19.2 s/company) |
| Peak RSS | **167.9 MB** |
| Paid cost | **$0.00** |
| Provider usage rows | 302 |

Two numbers need reading carefully:

- **Email coverage is 100% only because of pattern inference.** Every person got
  a guessed `first.last@domain` address that passed syntax, DNS and MX checks.
  That makes the domain valid. It says nothing about the mailbox. A smaller,
  honest number would be "0 mailboxes confirmed".
- **All 35 people have a target title because the stage filters on target
  titles.** It is not an accuracy measurement; it says the filter ran.

## Per company

| Company | Domain | People | Emails | Jobs | Seconds | Task failures | HQ extracted | Industry extracted |
| --- | --- | ---: | ---: | ---: | ---: | ---: | --- | --- |
| Tabby | tabby.ai | 7 | 7 | 41 | 17.4 | 0 | Dubai | Fintech |
| Tamara | tamara.co | 0 | 0 | 39 | 14.7 | 0 | Dubai | Fintech |
| NymCard | nymcard.com | 3 | 3 | 4 | 27.5 | 0 | Ajman | Fintech |
| Wio | wio.io | 5 | 5 | 0 | 15.5 | 0 | Abu Dhabi | Banking |
| Careem | careem.com | 11 | 11 | 7 | 19.3 | 0 | Dubai | Fintech |
| Talabat | talabat.com | 5 | 5 | 8 | 16.9 | 0 | Dubai | Logistics |
| Property Finder | propertyfinder.ae | 0 | 0 | 0 | 17.7 | 0 | Dubai | Fintech |
| Bayut | bayut.com | 1 | 1 | 0 | 28.3 | 0 | — (not found) | — (not found) |
| Astra Tech | astratech.ae | 2 | 2 | 17 | 17.3 | 0 | Dubai | Fintech |
| Justlife | justlife.com | 1 | 1 | 0 | 17.2 | 0 | Dubai | Insurtech |

Company evidence rows per company ranged from 3 to 13. Every company had a
careers URL after enrichment; Astra Tech's resolved to its job listing page
(`careers.astratech.ae/jobs/show_more`), giving 17 postings from the generic
careers-page parser.

## What worked

- **Every company completed.** Ten runs, six tasks each, zero failed tasks. The
  queue, retries and stage hand-offs held up.
- **Job discovery is the strongest signal.** 116 openings, including 41 at Tabby,
  39 at Tamara and 17 at Astra Tech, from ATS feeds and careers pages. These are
  facts, not inferences.
- **People discovery finds engineers and QA staff where LinkedIn snippets are
  indexed.** Careem (11), Tabby (7), Wio (5), Talabat (5), NymCard (3),
  Astra Tech (2), Bayut (1) and Justlife (1) are useful starting points for a
  human reviewer.
- **Company enrichment is cheap and reliable.** Domain, industry, careers URL
  and LinkedIn URL were found for all ten. HQ extraction is now right for most
  companies (see the remaining errors below).
- **Cost is genuinely zero.** No API keys, no paid calls, 302 provider-usage
  rows all at $0.

## What did not work

### 1. Search-based company discovery has zero recall

14 queries produced 28 candidates in 43.5 s and found **none** of the ten seed
domains (`seed_recall: 0.0`). The candidate list is mostly job boards and
directories. Discovery latency also varied widely between runs (10–44 s) with
the upstream SearXNG engines.

Search engines answer "UAE fintech companies" with listicles, not company home
pages. This provider is not a usable discovery mechanism on its own. The ten
companies in this run were seeded by name, which is why the rest of the POC
could proceed. Campaign runs now also enqueue companies already attached to
the campaign, so a warm campaign is not blocked by this; a cold campaign still
needs directory/job-board providers as first-class sources.

### 2. Two companies produced no people, and yield is volatile

Tamara and Property Finder returned zero contacts. Justlife returned zero in
the two earlier runs and one in the final run; Careem moved between 10 and 12
across runs. Search-engine result sets vary between runs, so single-run counts
should not be treated as stable.

Tamara's name is a common first name, so profile queries surface people called
Tamara rather than people who work there; those are correctly rejected.
Property Finder and Justlife profiles that did surface were mostly account,
operations, marketing or quality-officer roles, or were explicitly located
outside the UAE. An empty result is recorded as empty, not filled with guesses.

The facilities manager at Talabat ("Engineering And Maintenance Manager") and
the Gothenburg profile at Astra Tech are no longer attached: the first is now
classified `other`, the second is rejected by its explicit foreign location
label. Losing low-relevance or namesake contacts is the correct outcome.

### 3. Company identity still relies partly on name matching

Astra Tech is the UAE fintech **and** a Swedish medical-device company. The
Swedish profile ("Head of Quality Assurance Urology", location "Greater
Gothenburg") was rejected because its snippet carried an explicit non-UAE
location label. A profile that literally names "Astra Tech" but has no location
label would still pass. Name equality is not identity equality; positive
legal-name/domain evidence is tracked in `TASKS.md`.

### 4. Extracted facts are still imperfect

- NymCard's HQ came out as **Ajman** (uncertain; the page text mentions it) and
  Bayut's HQ is **missing**: none of the fetched pages yielded a UAE city.
- Industry classifications remain weak: Property Finder is **Fintech**, Bayut is
  **Artificial Intelligence**, Justlife is **Insurtech**, Careem is **Fintech**,
  Talabat is **Logistics**.
- **Descriptions: 9 of 10 companies have some text, but quality is mixed.**
  Several are short marketing taglines or page headings rather than a factual
  description (e.g. Tamara "Choose the way you pay…", Tabby "Money wasn’t
  built for us…", Talabat flowers copy, Justlife "There are so many reasons to
  love Justlife!"). Bayut has none. Junk markdown badges, image links and
  nav/footer copy are now rejected, but the remaining taglines are not useful
  company descriptions yet (tracked in `TASKS.md`).

These are extraction-quality limits from meta tags and page text, not provider
failures. They are stored with evidence and confidence so a reviewer can see
the source. The scoring model uses geography, so a wrong HQ city can depress a
real contact's score.

### 5. Employment "precision" is circular

`employment_precision_proxy` is 1.0 for every company with contacts. It is
computed with the same company-name check that decided to ingest the profile, so
it cannot fail. It is a count of "affiliation string present", not independent
verification. Do not quote it as accuracy.

Real verification would need an independent source (the company's own team page,
a press release, a conference bio) or a human confirming the profile.

### 6. No mailbox verification

Port 25 is blocked from this network, so SMTP RCPT probes could not run. All 35
addresses are `domain_validated`. Zero are `provider_verified`. A paid verifier
or a host with port 25 would change that; the interface exists and is disabled.

## Cost per contact

$0.00 of paid spend divided by 35 contacts is $0.00 per contact. That number is
true and misleading: the addresses are inferred and domain-validated, not
mailbox-verified, and the labour is a laptop running for about 3 minutes. The
useful cost statement is: **no marginal API cost, 19 seconds of local compute per
company, 168 MB peak memory.**

## Comparison with earlier runs

| Run | Contacts | Notes |
| --- | ---: | --- |
| 15 Dec, before title fix | 47 | Included business-development and account-management roles |
| 15 Dec, after title fix | 40 | Target-title filter tightened; 209.6 s |
| 15 Dec, after location/title/description fixes | 33 | Facilities and foreign-located namesake removed |
| 15 Dec, final after review fixes | 35 | Search-result variability; Justlife yielded 1 |

The runs are not directly comparable one-to-one: search snippets vary between
runs, and later runs apply stricter title-department and explicit-location
filters. The final run is the honest one for the current code.

## Conclusions for the build

1. **Keep SearXNG + Firecrawl Local.** They are free, self-hosted and complete
   the run. Firecrawl Local cannot search, but it scrapes well.
2. **Do not ship search-based company discovery as the only path.** Seed lists,
   ATS boards and directories must carry discovery.
3. **Treat people discovery as candidate generation, not truth.** The review
   workflow is not optional; yield is volatile run to run.
4. **Keep improving company identity.** Location labels catch the clearest
   namesakes; positive corporate identity evidence is the next step.
5. **Report email coverage as classifications, never as a single percentage.**
   "100% coverage" hides that every address is inferred.
6. **Runtime is acceptable for interactive use.** ~19 s per company means a
   50-company campaign is roughly 16 minutes single-threaded, and the queue can
   run companies in parallel.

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

The run resets the database, seeds the ten companies, executes the pipeline for
each, and rewrites `docs/poc_results.json`.
