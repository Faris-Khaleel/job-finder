# POC results: ten UAE companies

Run: 15 December 2026, 17:28 UTC. Raw output: `docs/poc_results.json`.
This file is a description of that JSON; if they disagree, the JSON wins.

Environment: macOS ARM64, 14 logical CPUs, Python 3.12.13, PostgreSQL 16 in
Docker, SearXNG on localhost:8888, Firecrawl Local on localhost:3002
(`FIRECRAWL_CLOUD=off`). No paid provider was enabled or called.

## Headline

| Metric | Value |
| --- | --- |
| Companies completed | **10 / 10** |
| Failed tasks | 0 |
| People discovered | **40** |
| People with an email | 40 |
| Emails classified `domain_validated` | 40 |
| Mailbox-verified emails | **0** |
| Job openings captured | 116 |
| Wall clock | **258.6 s** (25.9 s/company) |
| Peak RSS | **163.6 MB** |
| Paid cost | **$0.00** |
| Provider usage rows | 295 |

Two numbers need reading carefully:

- **Email coverage is 100% only because of pattern inference.** Every person got
  a guessed `first.last@domain` address that passed syntax, DNS and MX checks.
  That makes the domain valid. It says nothing about the mailbox. A smaller,
  honest number would be "0 mailboxes confirmed".
- **All 40 people have a target title because the stage filters on target
  titles.** It is not an accuracy measurement; it says the filter ran.

## Per company

| Company | Domain | People | Emails | Jobs | Seconds | Task failures | HQ extracted | Industry extracted |
| --- | --- | ---: | ---: | ---: | ---: | ---: | --- | --- |
| Tabby | tabby.ai | 10 | 10 | 41 | 15.4 | 0 | Dubai | Fintech |
| Tamara | tamara.co | 0 | 0 | 39 | 48.9 | 0 | Sharjah | Fintech |
| NymCard | nymcard.com | 3 | 3 | 4 | 16.9 | 0 | Dubai | Fintech |
| Wio | wio.io | 5 | 5 | 0 | 20.0 | 0 | Abu Dhabi | Banking |
| Careem | careem.com | 12 | 12 | 7 | 19.6 | 0 | Dubai | Fintech |
| Talabat | talabat.com | 6 | 6 | 8 | 16.8 | 0 | Abu Dhabi | Logistics |
| Property Finder | propertyfinder.ae | 0 | 0 | 0 | 18.2 | 0 | Ras Al Khaimah | Fintech |
| Bayut | bayut.com | 1 | 1 | 0 | 58.5 | 0 | Ras Al Khaimah | Artificial Intelligence |
| Astra Tech | astratech.ae | 3 | 3 | 17 | 26.3 | 0 | Abu Dhabi | Fintech |
| Justlife | justlife.com | 0 | 0 | 0 | 18.0 | 0 | Abu Dhabi | Insurtech |

Company evidence rows per company ranged from 7 to 12. Every company had a
careers URL after enrichment; Astra Tech's is an RSS feed
(`careers.astratech.ae/jobs.rss`), which is why its job count is zero.

## What worked

- **Every company completed.** Ten runs, six tasks each, zero failed tasks. The
  queue, retries and stage hand-offs held up.
- **Job discovery is the strongest signal.** 116 openings, including 41 at Tabby,
  39 at Tamara and 17 at Astra Tech, from ATS feeds and careers pages. These are
  facts, not inferences.
- **People discovery finds engineers and QA staff where LinkedIn snippets are
  indexed.** Careem (12), Tabby (10) and Talabat (6) are useful starting points
  for a human reviewer.
- **Company enrichment is cheap and reliable.** Domain, industry, careers URL
  and LinkedIn URL were found for all ten. HQ extraction was often wrong (see
  below), so "found" is not "correct".
- **Cost is genuinely zero.** No API keys, no paid calls, 295 provider-usage
  rows all at $0.

## What did not work

### 1. Search-based company discovery has zero recall

14 queries produced 49 candidates in 10.4 s and found **none** of the ten seed
domains (`seed_recall: 0.0`). The candidate list is mostly job boards and
directories: `startupjobs.ae`, `fintechcareers.com`, `ycombinator.com`,
`michaelpage.ae`, `jooble.org`, even `microsoft.com` and `softonic.com`.

Search engines answer "UAE fintech companies" with listicles, not company home
pages. This provider is not a usable discovery mechanism on its own. The ten
companies in this run were seeded by name, which is why the rest of the POC
could proceed. Fixing recall means directories and job boards as first-class
providers, not a better query string.

### 2. Three companies produced no people

Tamara, Property Finder and Justlife returned zero contacts. Tamara's name is a
common first name, so profile queries surface people called Tamara rather than
people who work there; those are correctly rejected. Property Finder and
Justlife simply did not return profiles that named the company in the snippet.
An empty result is recorded as empty, not filled with guesses.

Before the title-taxonomy fix, Property Finder and Bayut did produce contacts —
business-development and account-management roles. Those were removed because
they do not match the campaign's engineering/QA target titles. Losing two
low-relevance contacts is the correct outcome, but it shows that people yield
depends heavily on what the search engine has indexed.

### 3. Company identity is still name-based

Astra Tech is the UAE fintech **and** a Swedish medical-device company. Snippet
filtering removed AstraZeneca and Astra Polymers, but a profile that literally
says "Astra Tech · Greater Gothenburg" passes the company-token check. Three
contacts remain; at least one is likely a Swedish namesake.

Name equality is not identity equality. The fix is geography/domain/legal-name
evidence, which is tracked in `TASKS.md`, not a looser or tighter name rule.

### 4. Extracted facts are sometimes wrong

- Tamara is Dubai-based; the extractor wrote **Sharjah**.
- Property Finder and Bayut are Dubai-based; both came out as **Ras Al Khaimah**.
- Property Finder's industry is **Fintech**; Bayut's is **Artificial
  Intelligence**; Justlife's is **Insurtech**; Careem's is **Fintech**; Talabat's
  is **Logistics**.
- Only **2 of 10** companies end up with a usable description. The extractor
  now rejects markdown badges, image links and nav/footer copy instead of
  storing them; the other eight have no description rather than a wrong one.

These are extraction errors from meta tags and page text, not provider failures.
They are stored with evidence and confidence so a reviewer can see the source.
The scoring model uses geography, so a wrong HQ city can depress a real
contact's score.

### 5. Employment "precision" is circular

`employment_precision_proxy` is 1.0 for every company with contacts. It is
computed with the same company-name check that decided to ingest the profile, so
it cannot fail. It is a count of "affiliation string present", not independent
verification. Do not quote it as accuracy.

Real verification would need an independent source (the company's own team page,
a press release, a conference bio) or a human confirming the profile.

### 6. No mailbox verification

Port 25 is blocked from this network, so SMTP RCPT probes could not run. All 40
addresses are `domain_validated`. Zero are `provider_verified`. A paid verifier
or a host with port 25 would change that; the interface exists and is disabled.

## Cost per contact

$0.00 of paid spend divided by 40 contacts is $0.00 per contact. That number is
true and misleading: the addresses are inferred and domain-validated, not
mailbox-verified, and the labour is a laptop running for 3.5 minutes. The useful
cost statement is: **no marginal API cost, 26 seconds of local compute per
company, 164 MB peak memory.**

## Comparison with the earlier run

An earlier run of the same harness produced 47 contacts. The difference is the
title-taxonomy fix: "Business Development Manager", "Account Manager" and
similar go-to-market roles no longer match engineering/QA target titles, and
`normalize_title` no longer classifies "business development" as engineering.
The 40-contact run is the honest one.

## Conclusions for the build

1. **Keep SearXNG + Firecrawl Local.** They are free, self-hosted and complete
   the run. Firecrawl Local cannot search, but it scrapes well.
2. **Do not ship search-based company discovery as the only path.** Seed lists,
   ATS boards and directories must carry discovery.
3. **Treat people discovery as candidate generation, not truth.** The review
   workflow is not optional.
4. **Fix company identity before scaling.** Same-name companies corrupt the
   dataset in a way that is hard to see later.
5. **Report email coverage as classifications, never as a single percentage.**
   "100% coverage" hides that every address is inferred.
6. **Runtime is acceptable for interactive use.** ~26 s per company means a
   50-company campaign is roughly 22 minutes single-threaded, and the queue can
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
