"""Limited live UAE JobSpy proof of concept.

Runs four real searches through the robots-gated JobSpy provider, ingests
returned rows through LeadForge's normalisation/dedupe pipeline in an isolated
in-memory database, and writes an honest JSON report (including blocked
boards, per-site failures and empty results — never estimated counts).

Usage:
    JOBSPY_ENABLED=true .venv/bin/python -m scripts.jobspy_uae_poc
"""

from __future__ import annotations

import argparse
import json
import time
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.config import Settings
from app.db import Base
from app.models import Campaign, JobOpening, JobSource
from app.providers.base import JobSearchQuery
from app.providers.jobspy import JobSpyJobProvider
from app.services.job_discovery import format_search_location
from app.services.jobs import ingest_job_record

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_OUTPUT = ROOT.parent / "docs" / "jobspy_poc_results.json"

SEARCHES = [
    {"search_term": "QA Automation Engineer", "location": "Dubai"},
    {"search_term": "SDET", "location": "UAE"},
    {"search_term": "Software Engineer", "location": "Abu Dhabi"},
    {"search_term": "Python Developer", "location": "Dubai"},
]


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--limit", type=int, default=10, help="results requested per query")
    parser.add_argument("--output", default=str(DEFAULT_OUTPUT))
    args = parser.parse_args()

    settings = Settings(
        jobspy_enabled=True,
        jobspy_results_per_query=args.limit,
    )
    provider = JobSpyJobProvider(settings=settings)
    engine = create_engine(
        "sqlite+pysqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
        future=True,
    )
    Base.metadata.create_all(engine)
    SessionLocal = sessionmaker(bind=engine, expire_on_commit=False, class_=Session)
    db = SessionLocal()
    campaign = Campaign(
        name="UAE JobSpy PoC",
        target_country="United Arab Emirates",
        target_cities=["Dubai", "Abu Dhabi", "UAE"],
        job_search_terms=[item["search_term"] for item in SEARCHES],
        job_boards=settings.jobspy_sites.split(","),
        jobs_per_query=args.limit,
    )
    db.add(campaign)
    db.flush()

    report: dict = {
        "generated_at": datetime.now(UTC).isoformat(),
        "provider": provider.name,
        "sites_configured": [s.strip() for s in settings.jobspy_sites.split(",") if s.strip()],
        "respect_robots_txt": settings.respect_robots_txt,
        "results_requested_per_query": args.limit,
        "max_age_days": settings.jobspy_max_age_days,
        "searches": [],
    }
    totals = {
        "queries": 0,
        "jobs_returned": 0,
        "jobs_created": 0,
        "jobs_merged": 0,
        "sources_created": 0,
        "skipped_missing_company": 0,
        "ingest_errors": 0,
        "requests": 0,
        "seconds": 0.0,
    }
    site_totals: dict[str, dict] = {}

    for search in SEARCHES:
        query_location = format_search_location(
            search["location"], campaign.target_country, is_remote=False
        )
        query = JobSearchQuery(
            search_term=search["search_term"],
            location=query_location,
            results_wanted=args.limit,
            hours_old=settings.jobspy_max_age_days * 24,
            fetch_description=settings.jobspy_fetch_description,
        )
        started = time.monotonic()
        result = provider.search(query)
        elapsed = round(time.monotonic() - started, 2)
        ingest_stats = {
            "jobs_created": 0,
            "jobs_merged": 0,
            "sources_created": 0,
            "sources_updated": 0,
            "skipped_missing_company": 0,
            "ingest_errors": 0,
        }
        samples: list[dict] = []
        for record in result.jobs:
            try:
                ingested = ingest_job_record(db, record, campaign=campaign)
            except Exception as exc:  # report honestly, keep going
                ingest_stats["ingest_errors"] += 1
                ingest_stats.setdefault("ingest_error_samples", []).append(
                    f"{type(exc).__name__}: {exc}"[:300]
                )
                continue
            if ingested is None:
                ingest_stats["skipped_missing_company"] += 1
                continue
            if ingested.created_job:
                ingest_stats["jobs_created"] += 1
            else:
                ingest_stats["jobs_merged"] += 1
            if ingested.created_source:
                ingest_stats["sources_created"] += 1
            else:
                ingest_stats["sources_updated"] += 1
            if len(samples) < args.limit:
                job = ingested.job
                samples.append(
                    {
                        "title": job.title,
                        "company": ingested.source.company_name,
                        "location": job.location,
                        "location_city": job.location_city,
                        "workplace_type": job.workplace_type,
                        "employment_type": job.employment_type,
                        "salary_min": job.salary_min,
                        "salary_max": job.salary_max,
                        "salary_currency": job.salary_currency,
                        "salary_interval": job.salary_interval,
                        "skills": job.skills,
                        "posted_at": job.posted_at.isoformat() if job.posted_at else None,
                        "url": ingested.source.url,
                        "apply_url": ingested.source.apply_url,
                        "provider": ingested.source.provider,
                        "board": ingested.source.board,
                        "external_id": ingested.source.external_id,
                    }
                )
        db.commit()

        by_site = (result.stats or {}).get("by_site", {})
        for site, stats in by_site.items():
            bucket = site_totals.setdefault(
                site,
                {
                    "requests": 0,
                    "jobs": 0,
                    "failures": 0,
                    "blocked_queries": 0,
                    "queries_succeeded": 0,
                },
            )
            bucket["requests"] += int(stats.get("attempts") or stats.get("requests") or 0)
            bucket["jobs"] += int(stats.get("jobs") or stats.get("returned") or 0)
            if stats.get("error"):
                bucket["failures"] += 1
            else:
                bucket["queries_succeeded"] += 1

        for site in result.blocked:
            bucket = site_totals.setdefault(
                site,
                {
                    "requests": 0,
                    "jobs": 0,
                    "failures": 0,
                    "blocked_queries": 0,
                    "queries_succeeded": 0,
                },
            )
            bucket["blocked_queries"] += 1

        report["searches"].append(
            {
                "search_term": search["search_term"],
                "location": search["location"],
                "query_location": query_location,
                "hours_old": settings.jobspy_max_age_days * 24,
                "elapsed_seconds": elapsed,
                "jobs_returned": len(result.jobs),
                "stats": result.stats,
                "errors": result.errors,
                "blocked": result.blocked,
                "ingestion": ingest_stats,
                "sample_jobs": samples,
            }
        )
        totals["queries"] += 1
        totals["jobs_returned"] += len(result.jobs)
        totals["jobs_created"] += ingest_stats["jobs_created"]
        totals["jobs_merged"] += ingest_stats["jobs_merged"]
        totals["sources_created"] += ingest_stats["sources_created"]
        totals["skipped_missing_company"] += ingest_stats["skipped_missing_company"]
        totals["ingest_errors"] += ingest_stats["ingest_errors"]
        totals["requests"] += int((result.stats or {}).get("requests") or 0)
        totals["seconds"] = round(totals["seconds"] + elapsed, 2)

    canonical_jobs = db.scalar(select(func.count(JobOpening.id))) or 0
    canonical_sources = db.scalar(select(func.count(JobSource.id))) or 0
    report["totals"] = {
        **totals,
        "canonical_jobs": canonical_jobs,
        "canonical_sources": canonical_sources,
        "by_site": site_totals,
    }
    report["limitations"] = [
        "Only public, robots-allowed boards were queried; blocked boards are reported "
        "with the reason and made no requests.",
        "JobSpy results depend on public search pages; zero or partial results are "
        "reported as observed.",
        "The in-memory PoC database is isolated from the operator database; no live "
        "data was modified.",
        "No login-walled pages, CAPTCHA solving or authenticated scraping was used.",
    ]
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")
    print(json.dumps(report["totals"], indent=2, default=str))
    print(f"wrote {output}")
    db.close()
    engine.dispose()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
