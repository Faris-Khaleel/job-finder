# Provider comparison

All statements below were checked against the running software or its source,
not just README claims. The "Verified" column says how.

| Provider | License | Self-hosted search? | Scraping | People / company data | Paid | Verdict |
| --- | --- | --- | --- | --- | --- | --- |
| **SearXNG** | AGPL-3.0 | **Yes** | No | No (returns web results) | No | **Default search layer.** Live-tested at `127.0.0.1:8888`. |
| **Firecrawl Local** | AGPL-3.0 | **No** | Yes (scrape, map, crawl, batch) | No | No (self-host) | Optional scraper. `/v2/search` returns `501 CLOUD_ONLY` with `FIRECRAWL_CLOUD=off`. |
| **Firecrawl Cloud** | proprietary service | n/a | Yes | UltraSearch datasets | Yes | Disabled by default; only via key + flag. |
| **UltraSearch** | proprietary | **No** | n/a | 250M people / 75M companies claimed | Yes | Not self-hostable; no open equivalent found. |
| **Crawl4AI** | Apache-2.0 | No (search uses third-party SERP APIs) | Yes (Playwright) | No | No for scraping | Alternate scraper behind the same interface. |
| **Playwright** | Apache-2.0 | No | Yes (JS rendering) | No | No | Last-resort renderer; slower, heavier. |
| **OpenLeads** | AGPL-3.0 | Partial (its own sources) | Yes | US-centric lead sources | No | Full SQLite app, not a library. Not integrated. |
| **OpenEnrich** | AGPL-3.0 | No | No | Email finding/verification | No (uses SMTP) | Immature (10 commits, ~15 stars at review). Logic reimplemented natively. |
| **KeeLead** | unclear/early | No | Yes | "62 sources" advertised | No | 8 commits; not viable. Evaluated only. |
| **Hunter** | paid API | n/a | n/a | Email finder/verifier | Yes | Optional verifier, off by default. |
| **Prospeo** | paid API | n/a | n/a | Email finder | Yes | Flag reserved; no implementation yet. |
| **Ollama** | MIT | Yes | n/a | Local LLM extraction | No | Optional; off by default, not required. |
| **python-jobspy** | MIT | No (job-board scrape) | Yes (job boards) | Job listings only | No | Pinned `1.5.0`, opt-in (`JOBSPY_ENABLED=true`), wrapped by LeadForge's robots-gated `JobSpyJobProvider`. Bayt is the practical UAE board; LinkedIn/Indeed blocked by robots; Glassdoor not UAE-native and flaky. |

## The two questions that mattered

### 1. Can Firecrawl Local search without Firecrawl Cloud?

**No.** In the self-hosted image, `POST /v2/search` is a proxy to Firecrawl
Cloud. With `FIRECRAWL_CLOUD=off` the endpoint answers:

```
HTTP/1.1 501 Not Implemented
{"error": "CLOUD_ONLY"}
```

Scrape, map, crawl and batch-scrape are local and work offline. Search is not.
That is why SearXNG is the discovery layer and Firecrawl Local is only a
scraper.

### 2. Does UltraSearch have a self-hosted equivalent?

**No.** UltraSearch is a dataset exposed through Firecrawl Cloud/Alexandria
(`/v2/search` with people/company sources). There is no open-source package,
dataset dump or self-hosted endpoint. Every open alternative we tested is a
search engine or a scraper, not a people index. LeadForge therefore builds its
own person records from public pages and search snippets, with evidence.

## Why SearXNG is the default

- Independent: runs on the operator's machine, no API key, no per-query cost.
- Engine routing matters. For people queries:
  - `bing` returns brand pages and job ads, almost no profiles.
  - `yahoo` returns public LinkedIn profile snippets for
    `"{company} {title} linkedin"`.
  - `mojeek` adds little for this query shape.
  - `startpage` returns no profile URLs; `qwant` returned zero results.
- `SEARXNG_PEOPLE_ENGINES=yahoo,mojeek` is the tested default.
- Query syntax matters: `site:` and quoted operators frequently return zero
  results on these engines; plain-language queries work better.
- The engine landscape changes. The engine list is configuration, not code.

## Why no paid provider is required

The latest POC produced 31 contacts across 7 of 10 companies (3 companies had zero contacts: two empty, one blocked homepage). All 31 emails were pattern-inferred and remain internal-only with **$0** of paid API
spend. Paid providers exist as optional interfaces for operators who want
mailbox verification or a larger people index. They cannot be enabled by
configuration drift: the code requires both a key and an explicit
`*_ENABLED=true`.


## Job boards: why JobSpy is a wrapped adapter, not the platform

`python-jobspy==1.5.0` is MIT licensed and useful for one job: fetching raw rows
from boards LeadForge does not implement itself. It has no storage, dedupe,
evidence, contacts, candidate matching or application tracking, and it does not
check `robots.txt`. LeadForge therefore pays the integration cost in its own
provider wrapper:

- robots pre-check per board endpoint (fails closed; LinkedIn and Indeed are
  blocked before any request in the live PoC);
- one `scrape_jobs` call per site inside a bounded pool so partial failure is
  isolated; per-site rate limiter, timeout, retries/backoff and cancellation;
- Bayt-safe kwargs (no robots-disallowed filter/sort params) plus local
  age/location filtering and `City, UAE` query formatting;
- per-site usage accounting (`provider_usage.operation = search_<site>`),
  health without network, preserved raw payload and source URL per record;
- normalization into canonical `JobOpening` + per-provider `JobSource` with
  conservative cross-provider dedupe.

See [`docs/JOBSPY_GUIDE.md`](JOBSPY_GUIDE.md) for configuration, UAE coverage,
deployment, testing and limitations, and
[`docs/JOBSPY_UAE_POC.md`](JOBSPY_UAE_POC.md) for the real live UAE results
(4 queries, 25 Bayt rows, blocked LinkedIn/Indeed, Glassdoor timeouts — all
recorded verbatim in `docs/jobspy_poc_results.json`). Direct ATS/careers pages
remain the first-party `ATSJobDiscovery` provider.
