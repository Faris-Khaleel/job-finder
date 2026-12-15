# Research: discovery, scraping and enrichment providers

Date: December 2026. Environment: macOS ARM64, Docker, Python 3.12.13,
self-hosted SearXNG and Firecrawl Local on localhost.

The rule for this phase was simple: **a claim only counts if the software did it
in front of us or the source code says so.** Vendor pages were used to find
candidates, not to rank them.

## Questions

1. Is there a search layer that runs entirely on the operator's machine, with
   no API key and no per-query cost?
2. Can Firecrawl Local search without Firecrawl Cloud?
3. Does UltraSearch have a self-hosted equivalent?
4. Which open-source enrichment projects are mature enough to depend on, and
   which are better treated as design references?
5. What does a realistic ten-company run cost in time, memory and money?

## Method

- Read the compose files, source and API handlers for each candidate.
- Ran SearXNG locally and issued real queries through its JSON API.
- Ran Firecrawl Local with `FIRECRAWL_CLOUD=off` and called `/v2/search`,
  `/v2/scrape`, `/v2/map`.
- Compared scraped output for the same URL across native HTTP, Firecrawl Local
  and Crawl4AI.
- Built the ten-company POC to measure the chosen stack rather than estimating.

## Findings

### SearXNG — the independent search layer

**Verdict: adopted as the default search provider.** AGPL-3.0, one container,
no key, no billing.

What was verified:

- JSON output works once `formats: [html, json]` is set in
  `searxng/settings.yml`.
- People queries need engine routing. `bing` returns brand pages and job ads;
  `yahoo` returns public LinkedIn profile snippets. `startpage` returned no
  profile URLs and `qwant` returned zero results in repeated tests.
- `site:linkedin.com/in ...` and quoted phrases often return nothing on these
  engines. Plain language, e.g. `"Tamara QA Manager linkedin"`, performs better.
- The same query returns different result sets per engine, so the engine list
  must be configuration (`SEARXNG_PEOPLE_ENGINES`), not hard-coded.
- Result titles contain Unicode bidi marks (`\u200f`) and localized snippets.
  The parser strips them before name extraction.

Risks: engines change markup and rate-limit aggressively; SearXNG upgrades can
change engine behaviour. Mitigation: engine list is config, results are parsed
defensively, and the pipeline treats an empty search result as a soft failure,
not a crash.

### Firecrawl Local — a scraper, not a search engine

**Verdict: optional scraping provider; not a discovery layer.**

Tested with the official self-hosted image and `FIRECRAWL_CLOUD=off`:

| Endpoint | Result |
| --- | --- |
| `POST /v2/scrape` | 200, local |
| `POST /v2/map` | 200, local |
| `POST /v2/crawl` | 200, local |
| `POST /v2/batch/scrape` | 200, local |
| `POST /v2/search` | **501 `CLOUD_ONLY`** |

The search handler is a thin proxy to Firecrawl Cloud; there is no local index
or local SERP integration. This settles the "can Firecrawl Local replace a
search API" question: it cannot.

Firecrawl Local produced clean markdown for company sites and careers pages and
was the scraping provider used for the POC. It is heavier than native HTTP but
handles JS-heavy pages better.

### UltraSearch — cloud-only dataset

**Verdict: no self-hosted equivalent.** UltraSearch is an index of people and
companies (marketed as 250M people and 75M companies) exposed through Firecrawl
Cloud/Alexandria. There is no open dataset, package or endpoint. The Firecrawl
Local container does not contain it. Open alternatives found in this review are
search engines (SearXNG) or scrapers (Crawl4AI, Firecrawl), not people indexes.

Consequence: LeadForge constructs its own person records from public team pages
and indexed profile snippets. That is slower and smaller than a people index,
but it is auditable and free.

### Crawl4AI — mature scraper, no independent search

**Verdict: alternate scraping provider.** Apache-2.0, version 0.9.6 at review,
active project, Playwright-based. Its search helpers call third-party SERP APIs
and need keys, so it does not solve the search problem. Implemented behind the
`ScrapingProvider` interface and disabled by default.

### OpenLeads — a full application, not a component

**Verdict: not integrated.** AGPL-3.0, version 5.28.0 at review. It is a
self-contained lead-generation app with its own SQLite database and mostly
US-centric sources. Embedding it would mean running a second application and
copying data across a boundary; reimplementing the useful parts on our own
schema was cleaner.

### OpenEnrich — good ideas, too early

**Verdict: design reference only.** Node/TypeScript CLI (`npx openenrich`),
AGPL-3.0, roughly 10 commits and 15 stars at review. Its deterministic
verification sequence (syntax → domain → MX → SMTP → catch-all detection) is
sound. LeadForge reimplements that sequence natively in
`app/providers/email.py`; depending on a 10-commit package for contact
verification would be an unnecessary supply-chain risk.

### KeeLead — not viable

**Verdict: evaluated, rejected.** About 8 commits, advertises "62 sources", no
tests or stable interface. Too little code to audit and too likely to disappear.

### Paid providers

Firecrawl Cloud, Hunter and Prospeo are implemented or reserved behind
interfaces. They are disabled by default. Enabling requires both a key and an
explicit flag, and the POC used none of them.

## Cross-cutting conclusions

1. **Search and scraping are different problems.** Every self-hosted option
   that searches either proxies a cloud service (Firecrawl Local) or uses a
   third-party SERP key (Crawl4AI). SearXNG is the only tested component that
   searches independently.
2. **People data is the hard part, not pages.** Fetching a team page is easy;
   deciding that "Astra Tech" in a profile is the UAE fintech and not the
   Swedish medical-device company is hard. Name matching alone is not identity
   matching. See `docs/POC_RESULTS.md` for the measured effect.
3. **Search-result snippets are enough to find, not to trust.** Snippets give
   name, title and profile URL; they do not prove current employment. That is
   why every person carries evidence and a confidence, and why approval is
   manual.
4. **Licences are workable.** SearXNG and Firecrawl are AGPL-3.0, Crawl4AI is
   Apache-2.0. Using them as separate services over HTTP keeps LeadForge's own
   code independent of their copyleft terms; redistributing modified versions
   would trigger the usual AGPL obligations.

## Limitations of this research

- Search engines are moving targets. The engine results above are a snapshot;
  the code treats engines as configuration.
- Firecrawl Local and Crawl4AI were tested on a small page sample, not a
  benchmark corpus.
- No paid people-index provider was purchased, so their accuracy is not
  measured here. Their interfaces exist but are untested by design.
- Email verification was limited by the network: outbound port 25 is blocked
  from the test machine, so SMTP mailbox checks could not run. Addresses are
  reported as `domain_validated`, never as "verified".

## Reproduction

```bash
# SearXNG
docker compose up -d searxng
curl -s 'http://127.0.0.1:8888/search?q=Tabby+QA+Manager+linkedin&format=json' | jq '.results[0]'

# Firecrawl Local (cloud disabled)
curl -s -X POST http://127.0.0.1:3002/v2/search \
  -H 'content-type: application/json' \
  -d '{"query":"tabby.ai","limit":3}' -i | head -20
# -> HTTP/1.1 501, {"error":"CLOUD_ONLY"}

curl -s -X POST http://127.0.0.1:3002/v2/scrape \
  -H 'content-type: application/json' \
  -d '{"url":"https://tabby.ai/about","formats":["markdown"]}' | jq '.success'
# -> true
```

The ten-company measurements are in `docs/POC_RESULTS.md` and the raw output in
`docs/poc_results.json`.
