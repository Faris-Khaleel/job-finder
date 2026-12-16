"""Phase 1 proof of concept.

Runs the real pipeline against ten named UAE tech companies and records what
actually happened: discovery accuracy, people found, contact coverage, job
postings, runtime and resource use. No figure in the output is estimated.

Usage:
    python -m scripts.poc                 # run everything
    python -m scripts.poc --reset         # wipe dev data first
    python -m scripts.poc --skip-discovery
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import resource
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import delete, func, select

# Must be set before app.config/app.db are imported (get_settings is cached).
os.environ.setdefault("FIRECRAWL_LOCAL_ENABLED", "true")
os.environ.setdefault("SMTP_PROBE_TIMEOUT_SECONDS", "5")

from app.config import get_settings
from app.db import SessionLocal
from app.enums import CLASSIFICATION_RANK, ContactClassification
from app.models import (
    ApplicationContact,
    ApplicationEvent,
    Campaign,
    CampaignCompany,
    CampaignContact,
    CandidateCV,
    CandidateProfile,
    Company,
    CompanyDomain,
    CompanyLocation,
    CompanySource,
    ContactMethod,
    ContactVerification,
    DiscoveryRun,
    DiscoveryTask,
    EmploymentHistory,
    Evidence,
    HiringSignal,
    JobApplication,
    JobContact,
    JobMatch,
    JobOpening,
    JobSource,
    Person,
    ProfessionalProfile,
    ProviderUsage,
    SuppressionEntry,
)
from app.pipeline.runner import create_run, execute_run_sync
from app.providers.discovery import DiscoveryCriteria, SearchEngineCompanyDiscovery
from app.providers.search_searxng import SearXNGSearchProvider
from app.services.normalize import normalize_domain
from app.services.titles import matches_target_title

ROOT = Path(__file__).resolve().parents[1]
OUT_DIR = Path(os.environ["POC_OUT_DIR"]) if os.environ.get("POC_OUT_DIR") else ROOT.parent / "docs"

SEEDS = [
    {"name": "Tabby", "domain": "tabby.ai"},
    {"name": "Tamara", "domain": "tamara.co"},
    {"name": "NymCard", "domain": "nymcard.com"},
    {"name": "Wio", "domain": "wio.io"},
    {"name": "Careem", "domain": "careem.com"},
    {"name": "Talabat", "domain": "talabat.com"},
    {"name": "Property Finder", "domain": "propertyfinder.ae"},
    {"name": "Bayut", "domain": "bayut.com"},
    {"name": "Astra Tech", "domain": "astratech.ae"},
    {"name": "Justlife", "domain": "justlife.com"},
]

TARGET_TITLES = [
    "Head of QA",
    "QA Manager",
    "QA Lead",
    "Test Manager",
    "Head of Engineering",
    "Engineering Manager",
    "Director of Engineering",
    "VP of Engineering",
    "CTO",
    "Head of Integration",
    "Integration Manager",
    "Talent Acquisition Manager",
    "Technical Recruiter",
]


def reset_data(db) -> None:
    """Delete all discovery data. Intended for the local dev database only."""
    for model in (
        ApplicationContact,
        ApplicationEvent,
        JobApplication,
        JobContact,
        JobMatch,
        JobSource,
        CandidateCV,
        CandidateProfile,
        ContactVerification,
        CampaignContact,
        CampaignCompany,
        Campaign,
        ContactMethod,
        ProfessionalProfile,
        EmploymentHistory,
        Evidence,
        HiringSignal,
        JobOpening,
        Person,
        CompanyLocation,
        CompanyDomain,
        CompanySource,
        Company,
        DiscoveryTask,
        DiscoveryRun,
        ProviderUsage,
        SuppressionEntry,
    ):
        db.execute(delete(model))
    db.commit()


def rss_mb() -> float:
    value = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    # macOS reports bytes, Linux kilobytes.
    return round(value / (1024 * 1024), 1) if sys.platform == "darwin" else round(value / 1024, 1)


def run_discovery_accuracy() -> dict:
    search = SearXNGSearchProvider()
    discovery = SearchEngineCompanyDiscovery(search)
    criteria = DiscoveryCriteria(
        country="United Arab Emirates",
        cities=["Dubai", "Abu Dhabi"],
        industries=["fintech", "technology", "software"],
        max_companies=60,
    )
    started = time.monotonic()
    results = discovery.discover(criteria)
    seconds = round(time.monotonic() - started, 1)
    found_domains = {normalize_domain(r.domain) for r in results if r.domain}
    matched = []
    for seed in SEEDS:
        domain = normalize_domain(seed["domain"])
        if domain in found_domains:
            matched.append(seed["name"])
    return {
        "queries": len(discovery.build_queries(criteria)),
        "candidates": len(results),
        "seconds": seconds,
        "seed_domains_found": matched,
        "seed_recall": round(len(matched) / len(SEEDS), 2),
        "sample": [
            {"name": r.name, "domain": r.domain, "confidence": round(r.confidence, 2)}
            for r in results[:15]
        ],
    }


def company_metrics(db, company: Company) -> dict:
    people = db.scalars(select(Person).where(Person.current_company_id == company.id)).all()
    person_ids = [p.id for p in people]
    methods = (
        db.scalars(select(ContactMethod).where(ContactMethod.person_id.in_(person_ids))).all()
        if person_ids
        else []
    )
    emails = [m for m in methods if m.type == "email"]
    classification_counts: dict[str, int] = {}
    for method in emails:
        classification_counts[method.classification] = (
            classification_counts.get(method.classification, 0) + 1
        )
    jobs = db.scalars(select(JobOpening).where(JobOpening.company_id == company.id)).all()
    evidence_count = db.scalar(
        select(func.count(Evidence.id)).where(
            Evidence.entity_type == "company", Evidence.entity_id == company.id
        )
    )
    profiles = (
        db.scalars(
            select(ProfessionalProfile).where(ProfessionalProfile.person_id.in_(person_ids))
        ).all()
        if person_ids
        else []
    )
    # Employment precision proxy: does the stored evidence actually name the
    # company, or did the person come from the company's own site?
    from app.models import Evidence as EvidenceModel

    corroborated = 0
    for person in people:
        rows = db.scalars(
            select(EvidenceModel).where(
                EvidenceModel.entity_type == "person", EvidenceModel.entity_id == person.id
            )
        ).all()
        blob = " ".join(f"{r.value or ''} {r.snippet or ''}" for r in rows).lower()
        if company.name.lower() in blob or "company_site" in blob:
            corroborated += 1
    title_matches = sum(
        1 for p in people if matches_target_title(p.current_title or "", TARGET_TITLES)
    )
    best_contact = None
    for method in emails:
        classification = ContactClassification(method.classification)
        if (
            best_contact is None
            or CLASSIFICATION_RANK[classification] > CLASSIFICATION_RANK[best_contact]
        ):
            best_contact = classification
    return {
        "people": len(people),
        "people_with_target_title": title_matches,
        "linkedin_profiles": sum(1 for p in profiles if "linkedin" in (p.url or "")),
        "emails": len(emails),
        "email_classifications": classification_counts,
        "people_with_email": len({m.person_id for m in emails}),
        "jobs": len(jobs),
        "company_evidence_rows": evidence_count or 0,
        "employment_corroborated": corroborated,
        "employment_precision_proxy": round(corroborated / len(people), 2) if people else None,
        "best_contact_classification": (best_contact.value if best_contact else None),
        "hq_city": company.hq_city,
        "industry": company.industry,
        "careers_url": company.careers_url,
        "linkedin_url": company.linkedin_url,
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--reset", action="store_true")
    parser.add_argument("--skip-discovery", action="store_true")
    parser.add_argument("--companies", default="", help="comma separated subset by name")
    args = parser.parse_args()

    started_at = datetime.now(UTC)
    db = SessionLocal()
    if args.reset:
        reset_data(db)

    selected = [s for s in SEEDS if not args.companies or s["name"] in args.companies.split(",")]

    campaign = db.scalar(select(Campaign).where(Campaign.name == "UAE Tech Job Hunt (POC)"))
    if campaign is None:
        campaign = Campaign(
            name="UAE Tech Job Hunt (POC)",
            description="Phase 1 POC: QA and engineering leadership in UAE tech.",
            target_country="United Arab Emirates",
            target_cities=["Dubai", "Abu Dhabi", "Sharjah"],
            industries=["fintech", "technology", "software"],
            keywords=["QA", "quality assurance", "engineering manager"],
            target_titles=TARGET_TITLES,
            contacts_per_company=5,
            max_companies=len(SEEDS),
            scoring_config={},
            status="active",
        )
        db.add(campaign)
        db.commit()

    report: dict = {
        "meta": {
            "generated_at": started_at.isoformat(),
            "python": platform.python_version(),
            "platform": platform.platform(),
            "cpu_count": os.cpu_count(),
            "scraping_provider": (
                "firecrawl_local"
                if get_settings().firecrawl_local_enabled
                else get_settings().scraping_provider
            ),
            "paid_providers_used": [],
            "peak_rss_mb_at_start": rss_mb(),
        },
        "discovery": None,
        "companies": [],
    }

    if not args.skip_discovery:
        print("== measuring search-based discovery ==", flush=True)
        report["discovery"] = run_discovery_accuracy()
        print(json.dumps(report["discovery"], indent=2)[:800], flush=True)

    for seed in selected:
        name, domain = seed["name"], seed["domain"]
        print(f"\n== {name} ({domain}) ==", flush=True)
        company = db.scalar(select(Company).where(Company.domain == domain))
        if company is None:
            from app.services.dedupe import find_or_create_company

            company, _ = find_or_create_company(
                db,
                name=name,
                domain=domain,
                website_url=f"https://{domain}",
                source_url=f"https://{domain}",
                source_type="seed",
                confidence=0.9,
            )
            db.commit()
        link = db.scalar(
            select(CampaignCompany).where(
                CampaignCompany.campaign_id == campaign.id,
                CampaignCompany.company_id == company.id,
            )
        )
        if link is None:
            db.add(
                CampaignCompany(campaign_id=campaign.id, company_id=company.id, status="discovered")
            )
            db.commit()

        started = time.monotonic()
        run = create_run(
            db,
            campaign_id=campaign.id,
            company_id=company.id,
            triggered_by="poc",
        )
        db.commit()
        run = execute_run_sync(db, run.id, max_tasks=80)
        elapsed = round(time.monotonic() - started, 1)
        tasks = db.scalars(select(DiscoveryTask).where(DiscoveryTask.run_id == run.id)).all()
        failed = [t for t in tasks if t.status == "failed"]
        metrics = company_metrics(db, company)
        row = {
            "company": name,
            "domain": domain,
            "run_id": str(run.id),
            "status": run.status,
            "seconds": elapsed,
            "tasks": len(tasks),
            "failed_tasks": len(failed),
            "failure_reasons": sorted({(t.error or "")[:160] for t in failed}),
            **metrics,
        }
        report["companies"].append(row)
        print(
            f"  {elapsed}s | people {row['people']} | emails {row['emails']} | "
            f"jobs {row['jobs']} | status {row['status']} | failed {row['failed_tasks']}",
            flush=True,
        )

    # ---- totals ---------------------------------------------------------
    companies = report["companies"]
    total_people = sum(c["people"] for c in companies)
    total_emails = sum(c["emails"] for c in companies)
    total_seconds = round(sum(c["seconds"] for c in companies), 1)
    classified = sum(sum(c["email_classifications"].values()) for c in companies)
    verified_or_domain = sum(
        v
        for c in companies
        for k, v in c["email_classifications"].items()
        if k in {"provider_verified", "domain_validated", "publicly_published", "catch_all"}
    )
    report["totals"] = {
        "companies": len(companies),
        "companies_completed": sum(1 for c in companies if c["status"] == "completed"),
        "people": total_people,
        "people_with_email": sum(c["people_with_email"] for c in companies),
        "emails": total_emails,
        "emails_with_domain_or_better": verified_or_domain,
        "email_coverage": round(total_emails / total_people, 2) if total_people else 0,
        "jobs": sum(c["jobs"] for c in companies),
        "seconds": total_seconds,
        "seconds_per_company": round(total_seconds / len(companies), 1) if companies else 0,
        "peak_rss_mb": rss_mb(),
        "paid_cost_usd": 0.0,
        "cost_per_contact_usd": 0.0,
        "classified_checks": classified,
        "provider_usage_rows": db.scalar(select(func.count(ProviderUsage.id))),
    }

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    json_path = OUT_DIR / "poc_results.json"
    json_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(f"\nwrote {json_path}")
    print(json.dumps(report["totals"], indent=2))
    db.close()


if __name__ == "__main__":
    main()
