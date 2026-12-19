from __future__ import annotations

import csv
import io
import json
import logging
import os
import time
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.api.deps import get_db, require_api_key
from app.api.schemas import (
    ApplicationContactCreate,
    ApplicationContactOut,
    ApplicationContactUpdate,
    ApplicationCreate,
    ApplicationDetailOut,
    ApplicationOut,
    ApplicationUpdate,
    CampaignContactOut,
    CampaignCreate,
    CampaignOut,
    CampaignUpdate,
    CandidateCVCreate,
    CandidateCVOut,
    CandidateCVUpdate,
    CandidateProfileCreate,
    CandidateProfileOut,
    CandidateProfileUpdate,
    CompanyCreate,
    CompanyDetail,
    CompanyOut,
    CompanyUpdate,
    ContactMethodOut,
    EvidenceOut,
    ExportContact,
    ExportRecord,
    HealthOut,
    JobCVOut,
    JobDetailOut,
    JobListOut,
    JobMatchOut,
    JobOut,
    JobScoreRequest,
    MaintenanceOut,
    OverviewOut,
    PersonDetail,
    PersonOut,
    PersonUpdate,
    ProviderStatus,
    ReviewRequest,
    RunCreate,
    RunDetail,
    RunOut,
    SettingsOut,
    SettingsUpdate,
    SuppressionCreate,
    SuppressionOut,
    TailorCVRequest,
    TaskOut,
)
from app.config import get_settings
from app.enums import (
    CLASSIFICATION_RANK,
    ApplicationStatus,
    ContactClassification,
    OutreachStatus,
    ReviewStatus,
)
from app.models import (
    ApplicationContact,
    AppSetting,
    Campaign,
    CampaignContact,
    CandidateCV,
    CandidateProfile,
    Company,
    ContactMethod,
    ContactVerification,
    DiscoveryRun,
    EmploymentHistory,
    Evidence,
    JobApplication,
    JobCV,
    JobMatch,
    JobOpening,
    Person,
    ProfessionalProfile,
    ProviderUsage,
    SuppressionEntry,
)
from app.pipeline.runner import create_run
from app.services.dedupe import find_or_create_company, get_company_by_domain
from app.services.job_presenter import JobSortKey, SortOrder
from app.services.scoring import parse_score_breakdown
from app.services.suppression import (
    email_suppressed,
    normalize_suppression_value,
    person_suppression_reason,
    reconcile_all_people,
)

logger = logging.getLogger(__name__)

api = APIRouter(prefix="/api")
protected = APIRouter(prefix="/api", dependencies=[Depends(require_api_key)])

ELIGIBLE_CLASSIFICATIONS = {
    ContactClassification.PUBLICLY_PUBLISHED.value,
    ContactClassification.PROVIDER_VERIFIED.value,
    ContactClassification.DOMAIN_VALIDATED.value,
}


def _is_exportable_contact(method: ContactMethod) -> bool:
    """Pattern-inferred contacts are never exportable, whatever MX says."""
    return (
        method.classification in ELIGIBLE_CLASSIFICATIONS and method.provider != "pattern_inference"
    )


def _utcnow() -> datetime:
    return datetime.now(UTC)


def _best_contact(methods: list[ContactMethod]) -> ContactMethod | None:
    best = None
    for method in methods:
        if method.type != "email":
            continue
        if best is None:
            best = method
            continue
        try:
            a = CLASSIFICATION_RANK[ContactClassification(method.classification)]
            b = CLASSIFICATION_RANK[ContactClassification(best.classification)]
        except ValueError:
            continue
        if a > b:
            best = method
    return best


def _is_eligible(db: Session, person: Person, best: ContactMethod | None) -> bool:
    return bool(
        person.review_status == ReviewStatus.APPROVED.value
        and not person.suppressed
        and person_suppression_reason(db, person) is None
        and best is not None
        and _is_exportable_contact(best)
    )


def _recompute_outreach(db: Session, person: Person, methods: list[ContactMethod]) -> None:
    best = _best_contact(methods)
    if person.suppressed or person_suppression_reason(db, person):
        person.suppressed = True
        person.outreach_status = OutreachStatus.SUPPRESSED.value
        return
    if person.review_status != ReviewStatus.APPROVED.value:
        person.outreach_status = OutreachStatus.NEEDS_REVIEW.value
        return
    if _is_eligible(db, person, best):
        person.outreach_status = OutreachStatus.APPROVED.value
    else:
        person.outreach_status = OutreachStatus.NOT_ELIGIBLE.value


def _person_out(db: Session, person: Person, company_name: str | None = None) -> dict:
    methods = db.scalars(select(ContactMethod).where(ContactMethod.person_id == person.id)).all()
    best = _best_contact(methods)
    if company_name is None and person.current_company_id:
        company = db.get(Company, person.current_company_id)
        company_name = company.name if company else None
    return dict(
        id=str(person.id),
        full_name=person.full_name,
        current_title=person.current_title,
        current_company_id=str(person.current_company_id) if person.current_company_id else None,
        company_name=company_name,
        department=person.department,
        seniority=person.seniority,
        location_city=person.location_city,
        location_country=person.location_country,
        primary_profile_url=person.primary_profile_url,
        linkedin_url=person.linkedin_url,
        relevance_score=person.relevance_score,
        confidence=person.confidence,
        hiring_influence=person.hiring_influence,
        review_status=person.review_status,
        outreach_status=person.outreach_status,
        suppressed=person.suppressed,
        headline=person.headline,
        notes=person.notes,
        approved_at=person.approved_at,
        discovered_at=person.discovered_at,
        best_contact_classification=best.classification if best else None,
        email=best.value if best else None,
    )


# ---------------------------------------------------------------------------
# health and overview
# ---------------------------------------------------------------------------


_HEALTH_CACHE: dict[str, tuple[float, tuple[bool, str, int | None]]] = {}
_HEALTH_TTL_SECONDS = 30.0


@api.get("/health", response_model=HealthOut)
def health(db: Session = Depends(get_db)) -> HealthOut:
    db_ok = True
    try:
        db.execute(select(1))
    except Exception:
        db.rollback()
        db_ok = False
    providers: list[ProviderStatus] = []
    if db_ok:
        try:
            providers = _provider_status(db)
        except Exception as exc:
            logger.warning("provider health check failed: %s", exc)
    return HealthOut(status="ok" if db_ok else "degraded", database=db_ok, providers=providers)


def _provider_status(db: Session) -> list[ProviderStatus]:
    from app.providers.email import LocalEmailVerifier
    from app.providers.jobspy import JobSpyJobProvider
    from app.providers.llm import OllamaProvider
    from app.providers.scraping import (
        Crawl4AIScrapingProvider,
        FirecrawlLocalScrapingProvider,
        NativeScrapingProvider,
    )
    from app.providers.search_searxng import SearXNGSearchProvider

    settings = get_settings()
    candidates = [
        SearXNGSearchProvider(),
        NativeScrapingProvider(),
        JobSpyJobProvider(),
    ]
    if settings.firecrawl_local_enabled:
        candidates.append(FirecrawlLocalScrapingProvider())
    if settings.crawl4ai_enabled:
        candidates.append(Crawl4AIScrapingProvider())
    if settings.ollama_enabled:
        candidates.append(OllamaProvider())
    candidates.append(LocalEmailVerifier())
    from app.providers.email import HunterVerifier

    candidates.append(
        HunterVerifier(
            settings.hunter_api_key,
            enabled=settings.hunter_enabled,
        )
    )

    since = _utcnow() - timedelta(hours=24)
    usage_rows = db.execute(
        select(
            ProviderUsage.provider,
            func.count(ProviderUsage.id),
            func.coalesce(func.sum(ProviderUsage.cost_usd), 0.0),
        )
        .where(ProviderUsage.created_at >= since)
        .group_by(ProviderUsage.provider)
    ).all()
    usage = {row[0]: (row[1], float(row[2])) for row in usage_rows}

    out: list[ProviderStatus] = []
    for provider in candidates:
        cached = _HEALTH_CACHE.get(provider.name)
        if cached and (time.monotonic() - cached[0]) < _HEALTH_TTL_SECONDS:
            healthy, detail, latency = cached[1]
        else:
            try:
                health_result = provider.health_check()
                healthy, detail, latency = (
                    health_result.healthy,
                    health_result.detail,
                    health_result.latency_ms,
                )
            except Exception as exc:
                healthy, detail, latency = False, str(exc), None
            _HEALTH_CACHE[provider.name] = (time.monotonic(), (healthy, detail, latency))
        requests, cost = usage.get(provider.name, (0, 0.0))
        out.append(
            ProviderStatus(
                name=provider.name,
                capabilities=list(provider.capabilities),
                enabled=provider.enabled(),
                paid=provider.paid,
                healthy=healthy,
                detail=detail[:300],
                latency_ms=latency,
                requests_24h=requests,
                cost_24h_usd=round(cost, 4),
            )
        )
    return out


_DEFAULT_JOB_HUNT_PATH = Path(__file__).resolve().parent.parent / "data" / "firecrawl_job_hunt.json"


@protected.get("/job-hunt")
def job_hunt() -> dict[str, Any]:
    """Structured Firecrawl Alexandria job-hunt report shown on the Job hunt page.

    The report is operator data and is not committed. Put it at
    backend/app/data/firecrawl_job_hunt.json (git-ignored, untracked) or point
    JOB_HUNT_DATA_PATH at a private file; see firecrawl_job_hunt.example.json.
    """
    override = os.environ.get("JOB_HUNT_DATA_PATH")
    path = Path(override).expanduser() if override else _DEFAULT_JOB_HUNT_PATH
    if not path.exists():
        raise HTTPException(404, "job hunt report not loaded")
    return json.loads(path.read_text(encoding="utf-8"))


@protected.get("/overview", response_model=OverviewOut)
def overview(db: Session = Depends(get_db)) -> OverviewOut:
    companies = db.scalar(select(func.count(Company.id))) or 0
    companies_uae = (
        db.scalar(
            select(func.count(Company.id)).where(Company.hq_country == "United Arab Emirates")
        )
        or 0
    )
    people = db.scalar(select(func.count(Person.id))) or 0
    needs_review = (
        db.scalar(
            select(func.count(Person.id)).where(
                Person.review_status.in_(
                    [ReviewStatus.PENDING.value, ReviewStatus.NEEDS_REVIEW.value]
                ),
                Person.suppressed.is_(False),
            )
        )
        or 0
    )
    approved = (
        db.scalar(
            select(func.count(Person.id)).where(
                Person.review_status == ReviewStatus.APPROVED.value,
                Person.suppressed.is_(False),
            )
        )
        or 0
    )
    contacts = db.scalar(select(func.count(ContactMethod.id))) or 0
    # Strict count: a domain with MX records is not a verified mailbox, so
    # "verified" here means an actual provider/SMTP acceptance only.
    verified = (
        db.scalar(
            select(func.count(ContactMethod.id)).where(
                ContactMethod.classification == ContactClassification.PROVIDER_VERIFIED.value
            )
        )
        or 0
    )
    jobs = db.scalar(select(func.count(JobOpening.id)).where(JobOpening.is_active.is_(True))) or 0
    jobs_total = db.scalar(select(func.count(JobOpening.id))) or 0
    jobs_scored = (
        db.scalar(
            select(func.count(func.distinct(JobMatch.job_id)))
            .join(JobOpening, JobOpening.id == JobMatch.job_id)
            .where(JobOpening.is_active.is_(True))
        )
        or 0
    )
    settings = get_settings()
    jobs_high_match = (
        db.scalar(
            select(func.count(JobOpening.id)).where(
                JobOpening.is_active.is_(True),
                JobOpening.relevance_score >= settings.candidate_match_threshold,
            )
        )
        or 0
    )
    provider_rows = db.execute(
        select(JobOpening.provider, func.count(JobOpening.id))
        .where(JobOpening.is_active.is_(True))
        .group_by(JobOpening.provider)
    ).all()
    jobs_by_provider = {(provider or "direct/ats"): int(count) for provider, count in provider_rows}
    candidate_profiles = db.scalar(select(func.count(CandidateProfile.id))) or 0
    applications = db.scalar(select(func.count(JobApplication.id))) or 0
    active_application_statuses = [
        status.value
        for status in ApplicationStatus
        if status
        not in {
            ApplicationStatus.NOT_RELEVANT,
            ApplicationStatus.REJECTED,
            ApplicationStatus.CLOSED,
            ApplicationStatus.EXPIRED,
        }
    ]
    applications_active = (
        db.scalar(
            select(func.count(JobApplication.id)).where(
                JobApplication.status.in_(active_application_statuses)
            )
        )
        or 0
    )
    shortlisted_jobs = (
        db.scalar(
            select(func.count(JobApplication.id)).where(
                JobApplication.status == ApplicationStatus.SHORTLISTED.value
            )
        )
        or 0
    )
    from app.services.applications import list_pending_followups

    followups_due = len(list_pending_followups(db, limit=1000))
    from app.models import DiscoveryRun

    active_runs = (
        db.scalar(
            select(func.count(DiscoveryRun.id)).where(
                DiscoveryRun.status.in_(["pending", "running"])
            )
        )
        or 0
    )
    campaigns = db.scalar(select(func.count(Campaign.id))) or 0

    classification_rows = db.execute(
        select(ContactMethod.classification, func.count(ContactMethod.id)).group_by(
            ContactMethod.classification
        )
    ).all()
    email_classifications = {row[0]: row[1] for row in classification_rows}

    recent_runs = db.scalars(
        select(DiscoveryRun).order_by(DiscoveryRun.created_at.desc()).limit(8)
    ).all()

    people_counts = dict(
        db.execute(
            select(Person.current_company_id, func.count(Person.id))
            .where(Person.current_company_id.isnot(None))
            .group_by(Person.current_company_id)
        ).all()
    )
    top_companies = []
    company_rows = db.execute(
        select(Company.id, Company.name, Company.domain, Company.industry).limit(200)
    ).all()
    scored = []
    for cid, name, domain, industry in company_rows:
        count = people_counts.get(cid, 0)
        if not count:
            continue
        avg = db.scalar(
            select(func.avg(Person.relevance_score)).where(Person.current_company_id == cid)
        )
        scored.append(
            {
                "id": str(cid),
                "name": name,
                "domain": domain,
                "industry": industry,
                "people": count,
                "avg_score": round(float(avg or 0), 1),
            }
        )
    top_companies = sorted(scored, key=lambda c: (-c["people"], -c["avg_score"]))[:8]

    return OverviewOut(
        companies=companies,
        companies_uae=companies_uae,
        people=people,
        people_needs_review=needs_review,
        people_approved=approved,
        contacts=contacts,
        contacts_verified=verified,
        jobs=jobs,
        jobs_total=jobs_total,
        jobs_scored=jobs_scored,
        jobs_high_match=jobs_high_match,
        jobs_by_provider=jobs_by_provider,
        candidate_profiles=candidate_profiles,
        applications=applications,
        applications_active=applications_active,
        followups_due=followups_due,
        shortlisted_jobs=shortlisted_jobs,
        active_runs=active_runs,
        campaigns=campaigns,
        email_classifications=email_classifications,
        recent_runs=[RunOut.model_validate(r) for r in recent_runs],
        top_companies=top_companies,
        providers=_provider_status(db),
        generated_at=_utcnow(),
    )


# ---------------------------------------------------------------------------
# companies
# ---------------------------------------------------------------------------


@protected.get("/companies")
def list_companies(
    db: Session = Depends(get_db),
    query: str | None = None,
    status: str | None = None,
    industry: str | None = None,
    city: str | None = None,
    review_status: str | None = None,
    uae_only: bool = False,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=25, ge=1, le=200),
) -> dict:
    stmt = select(Company)
    if query:
        like = f"%{query.strip()}%"
        stmt = stmt.where(or_(Company.name.ilike(like), Company.domain.ilike(like)))
    if status:
        stmt = stmt.where(Company.status == status)
    if industry:
        stmt = stmt.where(Company.industry == industry)
    if city:
        stmt = stmt.where(Company.hq_city == city)
    if review_status:
        stmt = stmt.where(Company.review_status == review_status)
    if uae_only:
        stmt = stmt.where(Company.hq_country == "United Arab Emirates")
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = db.scalars(
        stmt.order_by(Company.created_at.desc()).offset((page - 1) * page_size).limit(page_size)
    ).all()
    items = []
    for company in rows:
        data = CompanyOut.model_validate(company).model_dump()
        data["people_count"] = (
            db.scalar(select(func.count(Person.id)).where(Person.current_company_id == company.id))
            or 0
        )
        data["open_jobs"] = (
            db.scalar(
                select(func.count(JobOpening.id)).where(
                    JobOpening.company_id == company.id, JobOpening.is_active.is_(True)
                )
            )
            or 0
        )
        items.append(data)
    return {"items": items, "total": total, "page": page, "page_size": page_size}


@protected.get("/companies/{company_id}", response_model=CompanyDetail)
def get_company(company_id: uuid.UUID, db: Session = Depends(get_db)) -> CompanyDetail:
    company = db.get(Company, company_id)
    if not company:
        raise HTTPException(404, "company not found")
    people = db.scalars(
        select(Person)
        .where(Person.current_company_id == company.id)
        .order_by(Person.relevance_score.desc())
        .limit(8)
    ).all()
    detail = CompanyDetail.model_validate(company)
    detail.people_count = (
        db.scalar(select(func.count(Person.id)).where(Person.current_company_id == company.id)) or 0
    )
    detail.open_jobs = (
        db.scalar(
            select(func.count(JobOpening.id)).where(
                JobOpening.company_id == company.id, JobOpening.is_active.is_(True)
            )
        )
        or 0
    )
    detail.top_people = [PersonOut.model_validate(_person_out(db, p, company.name)) for p in people]
    return detail


@protected.post("/companies", response_model=CompanyOut, status_code=201)
def create_company(payload: CompanyCreate, db: Session = Depends(get_db)) -> CompanyOut:
    existing = get_company_by_domain(db, payload.domain)
    if existing:
        raise HTTPException(409, f"domain already exists: {existing.name}")
    company, _ = find_or_create_company(
        db,
        name=payload.name,
        domain=payload.domain,
        website_url=payload.website_url,
        source_url=payload.website_url,
        source_type="manual",
        confidence=0.9,
    )
    if payload.industry:
        company.industry = payload.industry
    if payload.hq_city:
        company.hq_city = payload.hq_city
        company.hq_country = "United Arab Emirates"
    db.commit()
    db.refresh(company)
    return CompanyOut.model_validate(company)


@protected.patch("/companies/{company_id}", response_model=CompanyOut)
def update_company(
    company_id: uuid.UUID, payload: CompanyUpdate, db: Session = Depends(get_db)
) -> CompanyOut:
    company = db.get(Company, company_id)
    if not company:
        raise HTTPException(404, "company not found")
    for field, value in payload.model_dump(exclude_unset=True).items():
        setattr(company, field, value)
    db.commit()
    db.refresh(company)
    return CompanyOut.model_validate(company)


@protected.post("/companies/{company_id}/refresh", response_model=RunOut, status_code=202)
def refresh_company(company_id: uuid.UUID, db: Session = Depends(get_db)) -> RunOut:
    company = db.get(Company, company_id)
    if not company:
        raise HTTPException(404, "company not found")
    run = create_run(db, company_id=company.id, triggered_by="api")
    db.commit()
    db.refresh(run)
    return RunOut.model_validate(run)


@protected.get("/companies/{company_id}/jobs", response_model=list[JobOut])
def company_jobs(company_id: uuid.UUID, db: Session = Depends(get_db)) -> list[JobOut]:
    rows = db.scalars(
        select(JobOpening)
        .where(JobOpening.company_id == company_id)
        .order_by(JobOpening.last_seen_at.desc(), JobOpening.created_at.desc())
        .limit(500)
    ).all()
    return [JobOut.model_validate(r) for r in rows]


@protected.get("/companies/{company_id}/evidence", response_model=list[EvidenceOut])
def company_evidence(company_id: uuid.UUID, db: Session = Depends(get_db)) -> list[EvidenceOut]:
    rows = db.scalars(
        select(Evidence)
        .where(Evidence.entity_type == "company", Evidence.entity_id == company_id)
        .order_by(Evidence.extracted_at.desc())
        .limit(500)
    ).all()
    return [EvidenceOut.model_validate(r) for r in rows]


# ---------------------------------------------------------------------------
# people
# ---------------------------------------------------------------------------


@protected.get("/people")
def list_people(
    db: Session = Depends(get_db),
    company_id: uuid.UUID | None = None,
    department: str | None = None,
    seniority: str | None = None,
    review_status: str | None = None,
    outreach_status: str | None = None,
    min_score: float | None = None,
    query: str | None = None,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=25, ge=1, le=200),
) -> dict:
    stmt = select(Person, Company.name).join(
        Company, Company.id == Person.current_company_id, isouter=True
    )
    if company_id:
        stmt = stmt.where(Person.current_company_id == company_id)
    if department:
        stmt = stmt.where(Person.department == department)
    if seniority:
        stmt = stmt.where(Person.seniority == seniority)
    if review_status:
        stmt = stmt.where(Person.review_status == review_status)
    if outreach_status:
        stmt = stmt.where(Person.outreach_status == outreach_status)
    if min_score is not None:
        stmt = stmt.where(Person.relevance_score >= min_score)
    if query:
        like = f"%{query.strip()}%"
        stmt = stmt.where(or_(Person.full_name.ilike(like), Person.current_title.ilike(like)))
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = db.execute(
        stmt.order_by(Person.relevance_score.desc(), Person.confidence.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()
    items = [PersonOut.model_validate(_person_out(db, p, name)) for p, name in rows]
    return {"items": items, "total": total, "page": page, "page_size": page_size}


@protected.get("/people/{person_id}", response_model=PersonDetail)
def get_person(person_id: uuid.UUID, db: Session = Depends(get_db)) -> PersonDetail:
    person = db.get(Person, person_id)
    if not person:
        raise HTTPException(404, "person not found")
    company = db.get(Company, person.current_company_id) if person.current_company_id else None
    methods = db.scalars(select(ContactMethod).where(ContactMethod.person_id == person.id)).all()
    contacts = []
    for method in methods:
        checks = db.scalars(
            select(ContactVerification)
            .where(ContactVerification.contact_method_id == method.id)
            .order_by(ContactVerification.checked_at.desc())
            .limit(20)
        ).all()
        item = ContactMethodOut.model_validate(method)
        item.checks = [
            {
                "check": c.check,
                "result": c.result,
                "detail": c.detail,
                "provider": c.provider,
                "checked_at": c.checked_at.isoformat(),
            }
            for c in checks
        ]
        contacts.append(item)

    evidence_rows = db.scalars(
        select(Evidence)
        .where(Evidence.entity_type == "person", Evidence.entity_id == person.id)
        .order_by(Evidence.extracted_at.desc())
        .limit(200)
    ).all()
    breakdown = None
    for row in evidence_rows:
        if row.field == "relevance_score" and row.snippet:
            breakdown = parse_score_breakdown(row.snippet)
            if breakdown:
                break

    detail = PersonDetail.model_validate(_person_out(db, person, company.name if company else None))
    detail.contact_methods = contacts
    detail.employment = [
        __import__("app.api.schemas", fromlist=["EmploymentOut"]).EmploymentOut.model_validate(e)
        for e in db.scalars(
            select(EmploymentHistory).where(EmploymentHistory.person_id == person.id)
        ).all()
    ]
    detail.profiles = [
        __import__("app.api.schemas", fromlist=["ProfileOut"]).ProfileOut.model_validate(p)
        for p in db.scalars(
            select(ProfessionalProfile).where(ProfessionalProfile.person_id == person.id)
        ).all()
    ]
    detail.score_breakdown = breakdown
    detail.evidence = [EvidenceOut.model_validate(r) for r in evidence_rows]
    return detail


@protected.patch("/people/{person_id}", response_model=PersonOut)
def update_person(
    person_id: uuid.UUID, payload: PersonUpdate, db: Session = Depends(get_db)
) -> PersonOut:
    person = db.get(Person, person_id)
    if not person:
        raise HTTPException(404, "person not found")
    data = payload.model_dump(exclude_unset=True)
    methods = db.scalars(select(ContactMethod).where(ContactMethod.person_id == person.id)).all()
    if "notes" in data:
        person.notes = data["notes"]
    if "review_status" in data and data["review_status"] is not None:
        person.review_status = data["review_status"]
        if person.review_status == ReviewStatus.APPROVED.value:
            person.approved_at = person.approved_at or _utcnow()
        else:
            person.approved_at = None
    if "outreach_status" in data and data["outreach_status"] is not None:
        best = _best_contact(methods)
        requested = data["outreach_status"]
        if requested == OutreachStatus.APPROVED.value and not _is_eligible(db, person, best):
            raise HTTPException(
                409,
                "cannot approve outreach: the person needs review approval, must not be "
                "suppressed, and needs a published, verified or domain-validated email",
            )
        person.outreach_status = requested
    elif "review_status" in data:
        _recompute_outreach(db, person, methods)
    db.commit()
    db.refresh(person)
    company = db.get(Company, person.current_company_id) if person.current_company_id else None
    return PersonOut.model_validate(_person_out(db, person, company.name if company else None))


@protected.post("/people/{person_id}/review", response_model=PersonOut)
def review_person(
    person_id: uuid.UUID, payload: ReviewRequest, db: Session = Depends(get_db)
) -> PersonOut:
    person = db.get(Person, person_id)
    if not person:
        raise HTTPException(404, "person not found")
    methods = db.scalars(select(ContactMethod).where(ContactMethod.person_id == person.id)).all()
    if payload.decision == "approve":
        if person_suppression_reason(db, person):
            raise HTTPException(409, "person is on the suppression list")
        person.review_status = ReviewStatus.APPROVED.value
        person.approved_at = _utcnow()
        _recompute_outreach(db, person, methods)
    else:
        person.review_status = ReviewStatus.REJECTED.value
        person.approved_at = None
        person.outreach_status = OutreachStatus.NOT_ELIGIBLE.value
    db.commit()
    db.refresh(person)
    company = db.get(Company, person.current_company_id) if person.current_company_id else None
    return PersonOut.model_validate(_person_out(db, person, company.name if company else None))


@protected.post("/people/{person_id}/suppress", response_model=PersonOut)
def suppress_person(
    person_id: uuid.UUID, payload: ReviewRequest | None = None, db: Session = Depends(get_db)
) -> PersonOut:
    person = db.get(Person, person_id)
    if not person:
        raise HTTPException(404, "person not found")
    person.suppressed = True
    person.review_status = ReviewStatus.REJECTED.value
    person.outreach_status = OutreachStatus.SUPPRESSED.value
    existing = db.scalar(
        select(SuppressionEntry).where(
            SuppressionEntry.type == "person",
            SuppressionEntry.normalized_value == person.normalized_name,
        )
    )
    if not existing:
        db.add(
            SuppressionEntry(
                type="person",
                value=person.full_name,
                normalized_value=person.normalized_name,
                reason=(payload.reason if payload else None) or "operator suppression",
            )
        )
    db.commit()
    db.refresh(person)
    company = db.get(Company, person.current_company_id) if person.current_company_id else None
    return PersonOut.model_validate(_person_out(db, person, company.name if company else None))


# ---------------------------------------------------------------------------
# jobs, candidate matching and applications
# ---------------------------------------------------------------------------


def _job_or_404(db: Session, job_id: uuid.UUID) -> JobOpening:
    job = db.get(JobOpening, job_id)
    if job is None:
        raise HTTPException(404, "job not found")
    return job


@protected.get("/jobs", response_model=JobListOut)
def list_jobs(
    q: str = Query(""),
    query: str = Query(""),
    company: str = Query(""),
    city: str = Query(""),
    provider: str = Query(""),
    board: str = Query(""),
    workplace_type: str = Query(""),
    min_score: float | None = Query(default=None, ge=0, le=100),
    active: str = Query(default="true"),
    profile_id: uuid.UUID | None = None,
    sort: JobSortKey = Query(default="score"),
    order: SortOrder | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
) -> JobListOut:
    from app.services.job_presenter import job_base_payload, search_job_openings

    active_norm = active.strip().lower()
    active_filter: bool | None = (
        None if active_norm in {"all", "any", ""} else active_norm in {"1", "true", "yes", "active"}
    )
    rows, total = search_job_openings(
        db,
        query=q or query,
        company=company,
        city=city,
        provider=provider,
        board=board,
        workplace_type=workplace_type,
        min_score=min_score,
        active=active_filter,
        profile_id=profile_id,
        sort=sort,
        order=order,
        limit=limit,
        offset=offset,
    )
    return JobListOut(
        items=[job_base_payload(db, job, company_row) for job, company_row in rows],
        total=total,
        limit=limit,
        offset=offset,
    )


@protected.get("/jobs/{job_id}", response_model=JobDetailOut)
def get_job(job_id: uuid.UUID, db: Session = Depends(get_db)) -> dict[str, Any]:
    from app.services.job_presenter import job_detail_payload

    job = _job_or_404(db, job_id)
    return job_detail_payload(db, job)


@protected.get("/jobs/{job_id}/matches", response_model=list[JobMatchOut])
def get_job_matches(
    job_id: uuid.UUID,
    profile_id: uuid.UUID | None = None,
    db: Session = Depends(get_db),
) -> list[dict[str, Any]]:
    from app.services.job_presenter import job_matches_payload

    job = _job_or_404(db, job_id)
    return job_matches_payload(db, job, profile_id=profile_id)


@protected.post("/jobs/{job_id}/score", response_model=list[JobMatchOut])
def score_job(
    job_id: uuid.UUID,
    payload: JobScoreRequest | None = None,
    db: Session = Depends(get_db),
) -> list[dict[str, Any]]:
    from app.services.job_matching import score_job_for_profiles
    from app.services.job_presenter import job_matches_payload

    job = _job_or_404(db, job_id)
    profiles: list[CandidateProfile] | None = None
    if payload and payload.profile_id:
        profile = db.get(CandidateProfile, payload.profile_id)
        if profile is None:
            raise HTTPException(404, "candidate profile not found")
        profiles = [profile]
    score_job_for_profiles(db, job, profiles)
    db.commit()
    return job_matches_payload(db, job)


@protected.post("/jobs/{job_id}/tailored-cv", response_model=JobCVOut)
def generate_tailored_cv(
    job_id: uuid.UUID,
    payload: TailorCVRequest | None = None,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    from app.services.cv_tailoring import tailor_cv_for_job
    from app.services.job_presenter import job_cv_payload

    job = _job_or_404(db, job_id)
    payload = payload or TailorCVRequest()
    profile: CandidateProfile | None = None
    if payload.profile_id is not None:
        profile = db.get(CandidateProfile, payload.profile_id)
        if profile is None:
            raise HTTPException(404, "candidate profile not found")
    else:
        best = db.scalar(
            select(JobMatch)
            .where(JobMatch.job_id == job.id)
            .order_by(JobMatch.score.desc())
            .limit(1)
        )
        if best is not None:
            profile = db.get(CandidateProfile, best.profile_id)
        if profile is None:
            profile = db.scalar(
                select(CandidateProfile)
                .where(CandidateProfile.is_active.is_(True))
                .order_by(CandidateProfile.created_at.asc())
                .limit(1)
            )
    if profile is None:
        raise HTTPException(404, "no candidate profile available")
    row = tailor_cv_for_job(db, job, profile, force=payload.force)
    db.commit()
    db.refresh(row)
    return job_cv_payload(row)


@protected.get("/job-cvs/{cv_id}/pdf")
def download_tailored_cv(cv_id: uuid.UUID, db: Session = Depends(get_db)) -> Response:
    from fastapi.responses import FileResponse

    row = db.get(JobCV, cv_id)
    if row is None:
        raise HTTPException(404, "tailored CV not found")
    if row.status != "generated" or not row.file_path:
        raise HTTPException(404, "tailored CV PDF not generated")
    path = Path(row.file_path)
    if not path.is_file():
        raise HTTPException(404, "tailored CV PDF file is missing")
    return FileResponse(path, media_type="application/pdf", filename=path.name)


@protected.get("/jobs/{job_id}/contacts", response_model=list[dict[str, Any]])
def get_job_contacts(
    job_id: uuid.UUID,
    role: str = Query(""),
    db: Session = Depends(get_db),
) -> list[dict[str, Any]]:
    from app.services.job_presenter import job_contacts_payload

    job = _job_or_404(db, job_id)
    roles = {role} if role else None
    return job_contacts_payload(db, job, roles=roles)


@protected.post("/jobs/{job_id}/contacts/score", response_model=list[dict[str, Any]])
def score_job_contact_rows(job_id: uuid.UUID, db: Session = Depends(get_db)) -> list[dict]:
    from app.services.job_contacts import score_job_contacts
    from app.services.job_presenter import job_contacts_payload

    job = _job_or_404(db, job_id)
    score_job_contacts(db, job)
    db.commit()
    return job_contacts_payload(db, job)


@protected.get("/candidate-profiles", response_model=list[CandidateProfileOut])
def list_candidate_profiles(db: Session = Depends(get_db)) -> list[CandidateProfile]:
    return list(db.scalars(select(CandidateProfile).order_by(CandidateProfile.name)).all())


@protected.post("/candidate-profiles", response_model=CandidateProfileOut, status_code=201)
def create_candidate_profile(
    payload: CandidateProfileCreate, db: Session = Depends(get_db)
) -> CandidateProfile:
    if db.scalar(select(CandidateProfile).where(CandidateProfile.name == payload.name)):
        raise HTTPException(409, "candidate profile name already exists")
    profile = CandidateProfile(**payload.model_dump())
    db.add(profile)
    db.commit()
    db.refresh(profile)
    return profile


@protected.get("/candidate-profiles/{profile_id}", response_model=CandidateProfileOut)
def get_candidate_profile(profile_id: uuid.UUID, db: Session = Depends(get_db)) -> CandidateProfile:
    profile = db.get(CandidateProfile, profile_id)
    if profile is None:
        raise HTTPException(404, "candidate profile not found")
    return profile


@protected.patch("/candidate-profiles/{profile_id}", response_model=CandidateProfileOut)
def update_candidate_profile(
    profile_id: uuid.UUID,
    payload: CandidateProfileUpdate,
    db: Session = Depends(get_db),
) -> CandidateProfile:
    profile = db.get(CandidateProfile, profile_id)
    if profile is None:
        raise HTTPException(404, "candidate profile not found")
    for field, value in payload.model_dump(exclude_unset=True).items():
        setattr(profile, field, value)
    db.commit()
    db.refresh(profile)
    return profile


@protected.post(
    "/candidate-profiles/{profile_id}/cvs", response_model=CandidateCVOut, status_code=201
)
def create_candidate_cv(
    profile_id: uuid.UUID,
    payload: CandidateCVCreate,
    db: Session = Depends(get_db),
) -> CandidateCV:
    profile = db.get(CandidateProfile, profile_id)
    if profile is None:
        raise HTTPException(404, "candidate profile not found")
    if db.scalar(
        select(CandidateCV).where(
            CandidateCV.profile_id == profile_id, CandidateCV.name == payload.name
        )
    ):
        raise HTTPException(409, "CV name already exists for this profile")
    if payload.is_default:
        for existing in db.scalars(
            select(CandidateCV).where(CandidateCV.profile_id == profile_id)
        ).all():
            existing.is_default = False
    cv = CandidateCV(profile_id=profile_id, **payload.model_dump())
    db.add(cv)
    db.commit()
    db.refresh(cv)
    return cv


@protected.patch("/candidate-cvs/{cv_id}", response_model=CandidateCVOut)
def update_candidate_cv(
    cv_id: uuid.UUID, payload: CandidateCVUpdate, db: Session = Depends(get_db)
) -> CandidateCV:
    cv = db.get(CandidateCV, cv_id)
    if cv is None:
        raise HTTPException(404, "CV not found")
    changes = payload.model_dump(exclude_unset=True)
    if changes.get("is_default"):
        for existing in db.scalars(
            select(CandidateCV).where(
                CandidateCV.profile_id == cv.profile_id, CandidateCV.id != cv.id
            )
        ).all():
            existing.is_default = False
    for field, value in changes.items():
        setattr(cv, field, value)
    db.commit()
    db.refresh(cv)
    return cv


def _application_payloads(rows: list[JobApplication], db: Session) -> list[dict[str, Any]]:
    from app.services.job_presenter import application_payload

    return [application_payload(db, app) for app in rows]


@protected.get("/applications", response_model=list[ApplicationOut])
def list_applications(
    status: str = Query(""),
    job_id: uuid.UUID | None = None,
    profile_id: uuid.UUID | None = None,
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
) -> list[dict[str, Any]]:
    stmt = select(JobApplication)
    if status:
        stmt = stmt.where(JobApplication.status == status.strip().lower())
    if job_id:
        stmt = stmt.where(JobApplication.job_id == job_id)
    if profile_id:
        stmt = stmt.where(JobApplication.profile_id == profile_id)
    rows = list(
        db.scalars(
            stmt.order_by(JobApplication.updated_at.desc()).limit(limit).offset(offset)
        ).all()
    )
    return _application_payloads(rows, db)


@protected.get("/applications/followups", response_model=list[ApplicationOut])
def list_application_followups(
    limit: int = Query(default=100, ge=1, le=500), db: Session = Depends(get_db)
) -> list[dict[str, Any]]:
    from app.services.applications import list_pending_followups

    rows = list_pending_followups(db, limit=limit)
    return _application_payloads(rows, db)


@protected.get("/applications/export")
def export_shortlisted_applications(
    profile_id: uuid.UUID | None = None,
    statuses: str = Query(""),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    from app.services.applications import ApplicationStatusError, shortlisted_export

    status_set = {item.strip() for item in statuses.split(",") if item.strip()} or None
    try:
        records = shortlisted_export(db, profile_id=profile_id, statuses=status_set)
    except ApplicationStatusError as exc:
        raise HTTPException(422, str(exc)) from exc
    return {"approved_only": True, "count": len(records), "records": records}


@protected.post("/applications", response_model=ApplicationDetailOut, status_code=201)
def create_application_route(
    payload: ApplicationCreate, db: Session = Depends(get_db)
) -> dict[str, Any]:
    from app.services.applications import (
        ApplicationError,
        ApplicationStatusError,
        DuplicateApplicationError,
        create_application,
    )
    from app.services.job_presenter import application_payload

    job = db.get(JobOpening, payload.job_id)
    if job is None:
        raise HTTPException(404, "job not found")
    if payload.profile_id and not db.get(CandidateProfile, payload.profile_id):
        raise HTTPException(404, "candidate profile not found")
    try:
        app = create_application(
            db,
            job=job,
            profile_id=payload.profile_id,
            cv=payload.cv_id,
            status=payload.status,
            notes=payload.notes,
            follow_up_at=payload.follow_up_at,
            applied_at=payload.applied_at,
            interview_at=payload.interview_at,
            created_by="api",
        )
    except DuplicateApplicationError as exc:
        db.rollback()
        raise HTTPException(409, str(exc)) from exc
    except ApplicationStatusError as exc:
        db.rollback()
        raise HTTPException(422, str(exc)) from exc
    except ApplicationError as exc:
        db.rollback()
        raise HTTPException(400, str(exc)) from exc
    db.commit()
    db.refresh(app)
    return application_payload(db, app, include_history=True)


@protected.get("/applications/contacts/{contact_id}", response_model=ApplicationContactOut)
def get_application_contact(contact_id: uuid.UUID, db: Session = Depends(get_db)) -> dict[str, Any]:
    from app.services.job_presenter import application_contact_payload

    contact = db.get(ApplicationContact, contact_id)
    if contact is None:
        raise HTTPException(404, "application contact not found")
    return application_contact_payload(contact, db.get(Person, contact.person_id))


@protected.patch("/applications/contacts/{contact_id}", response_model=ApplicationContactOut)
def update_application_contact_route(
    contact_id: uuid.UUID,
    payload: ApplicationContactUpdate,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    from app.services.applications import (
        ApplicationError,
        InvalidTransitionError,
        OutreachNotAllowedError,
        update_application_contact,
    )
    from app.services.job_presenter import application_contact_payload

    contact = db.get(ApplicationContact, contact_id)
    if contact is None:
        raise HTTPException(404, "application contact not found")
    kwargs: dict[str, Any] = {}
    changes = payload.model_dump(exclude_unset=True)
    if "notes" in changes:
        kwargs["notes"] = changes["notes"]
    if "follow_up_at" in changes:
        kwargs["follow_up_at"] = changes["follow_up_at"]
    try:
        updated = update_application_contact(
            db, contact, payload.status, created_by="api", **kwargs
        )
    except InvalidTransitionError as exc:
        db.rollback()
        raise HTTPException(409, str(exc)) from exc
    except OutreachNotAllowedError as exc:
        db.rollback()
        raise HTTPException(403, str(exc)) from exc
    except ApplicationError as exc:
        db.rollback()
        raise HTTPException(400, str(exc)) from exc
    db.commit()
    db.refresh(updated)
    return application_contact_payload(updated, db.get(Person, updated.person_id))


@protected.get("/applications/{application_id}", response_model=ApplicationDetailOut)
def get_application(application_id: uuid.UUID, db: Session = Depends(get_db)) -> dict[str, Any]:
    from app.services.job_presenter import application_payload

    app = db.get(JobApplication, application_id)
    if app is None:
        raise HTTPException(404, "application not found")
    return application_payload(db, app, include_history=True)


@protected.patch("/applications/{application_id}", response_model=ApplicationDetailOut)
def update_application_route(
    application_id: uuid.UUID,
    payload: ApplicationUpdate,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    from app.services.applications import (
        ApplicationError,
        ApplicationStatusError,
        InvalidTransitionError,
        transition_application,
        update_application,
    )
    from app.services.job_presenter import application_payload

    app = db.get(JobApplication, application_id)
    if app is None:
        raise HTTPException(404, "application not found")
    changes = payload.model_dump(exclude_unset=True)
    try:
        if "status" in changes and changes["status"] is not None:
            status = changes.pop("status")
            transition_kwargs: dict[str, Any] = {}
            for key in ("follow_up_at", "interview_at", "cv_id"):
                if key in changes:
                    value = changes.pop(key)
                    transition_kwargs["cv" if key == "cv_id" else key] = value
            note = changes.pop("note", None)
            transition_application(
                db,
                app,
                status,
                note=note,
                created_by="api",
                **transition_kwargs,
            )
        update_kwargs: dict[str, Any] = {}
        if "notes" in changes:
            update_kwargs["notes"] = changes["notes"]
        if "follow_up_at" in changes:
            update_kwargs["follow_up_at"] = changes["follow_up_at"]
        if "cv_id" in changes:
            update_kwargs["cv"] = changes["cv_id"]
        if "note" in changes:
            update_kwargs["note"] = changes["note"]
        if update_kwargs:
            update_application(db, app, created_by="api", **update_kwargs)
    except ApplicationStatusError as exc:
        db.rollback()
        raise HTTPException(422, str(exc)) from exc
    except InvalidTransitionError as exc:
        db.rollback()
        raise HTTPException(409, str(exc)) from exc
    except ApplicationError as exc:
        db.rollback()
        raise HTTPException(400, str(exc)) from exc
    db.commit()
    db.refresh(app)
    return application_payload(db, app, include_history=True)


@protected.post(
    "/applications/{application_id}/contacts",
    response_model=ApplicationContactOut,
    status_code=201,
)
def create_application_contact_route(
    application_id: uuid.UUID,
    payload: ApplicationContactCreate,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    from app.services.applications import (
        ApplicationError,
        DuplicateOutreachError,
        OutreachNotAllowedError,
        record_application_contact,
    )
    from app.services.job_presenter import application_contact_payload

    app = db.get(JobApplication, application_id)
    if app is None:
        raise HTTPException(404, "application not found")
    person = db.get(Person, payload.person_id)
    if person is None:
        raise HTTPException(404, "person not found")
    try:
        contact = record_application_contact(
            db,
            app,
            person,
            channel=payload.channel,
            contact_method=payload.contact_method_id,
            status=payload.status,
            notes=payload.notes,
            draft_text=payload.draft_text,
            job_contact=payload.job_contact_id,
            follow_up_at=payload.follow_up_at,
            created_by="api",
        )
    except DuplicateOutreachError as exc:
        db.rollback()
        raise HTTPException(409, str(exc)) from exc
    except OutreachNotAllowedError as exc:
        db.rollback()
        raise HTTPException(403, str(exc)) from exc
    except ApplicationError as exc:
        db.rollback()
        raise HTTPException(400, str(exc)) from exc
    db.commit()
    db.refresh(contact)
    return application_contact_payload(contact, person)


@protected.post("/maintenance", response_model=MaintenanceOut)
def run_maintenance_route(db: Session = Depends(get_db)) -> dict[str, Any]:
    from app.services.automation import run_maintenance

    summary = run_maintenance(db, created_by="api")
    db.commit()
    return summary


# ---------------------------------------------------------------------------
# campaigns
# ---------------------------------------------------------------------------


@protected.get("/campaigns", response_model=list[CampaignOut])
def list_campaigns(db: Session = Depends(get_db)) -> list[CampaignOut]:
    rows = db.scalars(select(Campaign).order_by(Campaign.created_at.desc())).all()
    return [CampaignOut.model_validate(c) for c in rows]


@protected.post("/campaigns", response_model=CampaignOut, status_code=201)
def create_campaign(payload: CampaignCreate, db: Session = Depends(get_db)) -> CampaignOut:
    if db.scalar(select(Campaign).where(Campaign.name == payload.name)):
        raise HTTPException(409, "campaign name already exists")
    campaign = Campaign(**payload.model_dump())
    db.add(campaign)
    db.commit()
    db.refresh(campaign)
    return CampaignOut.model_validate(campaign)


@protected.get("/campaigns/{campaign_id}", response_model=CampaignOut)
def get_campaign(campaign_id: uuid.UUID, db: Session = Depends(get_db)) -> CampaignOut:
    campaign = db.get(Campaign, campaign_id)
    if not campaign:
        raise HTTPException(404, "campaign not found")
    return CampaignOut.model_validate(campaign)


@protected.patch("/campaigns/{campaign_id}", response_model=CampaignOut)
def update_campaign(
    campaign_id: uuid.UUID, payload: CampaignUpdate, db: Session = Depends(get_db)
) -> CampaignOut:
    campaign = db.get(Campaign, campaign_id)
    if not campaign:
        raise HTTPException(404, "campaign not found")
    for field, value in payload.model_dump(exclude_unset=True).items():
        setattr(campaign, field, value)
    db.commit()
    db.refresh(campaign)
    return CampaignOut.model_validate(campaign)


@protected.post("/campaigns/{campaign_id}/run", response_model=RunOut, status_code=202)
def run_campaign(campaign_id: uuid.UUID, db: Session = Depends(get_db)) -> RunOut:
    campaign = db.get(Campaign, campaign_id)
    if not campaign:
        raise HTTPException(404, "campaign not found")
    run = create_run(db, campaign_id=campaign.id, triggered_by="api")
    db.commit()
    db.refresh(run)
    return RunOut.model_validate(run)


@protected.post("/campaigns/{campaign_id}/discover-jobs", response_model=RunOut, status_code=202)
def discover_campaign_jobs(campaign_id: uuid.UUID, db: Session = Depends(get_db)) -> RunOut:
    campaign = db.get(Campaign, campaign_id)
    if not campaign:
        raise HTTPException(404, "campaign not found")
    run = create_run(
        db,
        campaign_id=campaign.id,
        start_stage="discover_job_listings",
        payload={"campaign_id": str(campaign.id)},
        triggered_by="api",
    )
    db.commit()
    db.refresh(run)
    return RunOut.model_validate(run)


@protected.get("/campaigns/{campaign_id}/contacts", response_model=list[CampaignContactOut])
def campaign_contacts(
    campaign_id: uuid.UUID,
    status: str | None = None,
    db: Session = Depends(get_db),
) -> list[CampaignContactOut]:
    stmt = (
        select(CampaignContact, Person, Company.name)
        .join(Person, Person.id == CampaignContact.person_id)
        .join(Company, Company.id == CampaignContact.company_id)
        .where(CampaignContact.campaign_id == campaign_id)
    )
    if status:
        stmt = stmt.where(CampaignContact.status == status)
    rows = db.execute(stmt.order_by(CampaignContact.rank)).all()
    return [
        CampaignContactOut(
            person=PersonOut.model_validate(_person_out(db, person, company_name)),
            company_name=company_name,
            relevance_score=cc.relevance_score,
            rank=cc.rank,
            status=cc.status,
        )
        for cc, person, company_name in rows
    ]


# ---------------------------------------------------------------------------
# runs
# ---------------------------------------------------------------------------


@protected.get("/runs", response_model=list[RunOut])
def list_runs(
    db: Session = Depends(get_db), limit: int = Query(default=25, ge=1, le=200)
) -> list[RunOut]:
    rows = db.scalars(
        select(DiscoveryRun).order_by(DiscoveryRun.created_at.desc()).limit(limit)
    ).all()
    return [RunOut.model_validate(r) for r in rows]


@protected.get("/runs/{run_id}", response_model=RunDetail)
def get_run(run_id: uuid.UUID, db: Session = Depends(get_db)) -> RunDetail:
    from app.models import DiscoveryRun, DiscoveryTask

    run = db.get(DiscoveryRun, run_id)
    if not run:
        raise HTTPException(404, "run not found")
    tasks = db.scalars(
        select(DiscoveryTask)
        .where(DiscoveryTask.run_id == run_id)
        .order_by(DiscoveryTask.created_at)
    ).all()
    detail = RunDetail.model_validate(run)
    detail.tasks = [TaskOut.model_validate(t) for t in tasks]
    return detail


@protected.post("/runs", response_model=RunOut, status_code=202)
def start_run(payload: RunCreate, db: Session = Depends(get_db)) -> RunOut:
    from app.pipeline.stages import STAGES

    if payload.campaign_id and not db.get(Campaign, payload.campaign_id):
        raise HTTPException(404, "campaign not found")
    if payload.company_id and not db.get(Company, payload.company_id):
        raise HTTPException(404, "company not found")
    if payload.start_stage and payload.start_stage not in STAGES:
        raise HTTPException(422, f"unknown stage: {payload.start_stage}")
    run = create_run(
        db,
        campaign_id=payload.campaign_id,
        company_id=payload.company_id,
        start_stage=payload.start_stage,
        triggered_by="api",
    )
    db.commit()
    db.refresh(run)
    return RunOut.model_validate(run)


@protected.post("/runs/{run_id}/cancel", response_model=RunOut)
def cancel_run(run_id: uuid.UUID, db: Session = Depends(get_db)) -> RunOut:
    from app.models import DiscoveryRun

    run = db.get(DiscoveryRun, run_id)
    if not run:
        raise HTTPException(404, "run not found")
    from app.models import DiscoveryTask

    run.cancel_requested = True
    if run.status in {"pending", "running"}:
        run.status = "cancelled"
        run.finished_at = _utcnow()
    pending = db.scalars(
        select(DiscoveryTask).where(
            DiscoveryTask.run_id == run.id, DiscoveryTask.status == "pending"
        )
    ).all()
    for task in pending:
        task.status = "skipped"
        task.finished_at = _utcnow()
    db.commit()
    db.refresh(run)
    return RunOut.model_validate(run)


# ---------------------------------------------------------------------------
# settings, providers, suppressions
# ---------------------------------------------------------------------------


def _overrides(db: Session) -> dict:
    row = db.get(AppSetting, "overrides")
    return dict(row.value) if row and row.value else {}


@protected.get("/settings", response_model=SettingsOut)
def get_settings_api(db: Session = Depends(get_db)) -> SettingsOut:
    settings = get_settings()
    overrides = _overrides(db)
    weights = dict(settings.weights())
    if "scoring_weights" in overrides:
        weights.update(
            {k: float(v) for k, v in overrides["scoring_weights"].items() if k in weights}
        )
    return SettingsOut(
        app_name=settings.app_name,
        environment=settings.environment,
        weights=weights,
        weighted_defaults={
            "department": settings.score_weight_department,
            "seniority": settings.score_weight_seniority,
            "employment": settings.score_weight_employment,
            "geography": settings.score_weight_geography,
            "hiring": settings.score_weight_hiring,
        },
        default_contacts_per_company=int(
            overrides.get("default_contacts_per_company", settings.default_contacts_per_company)
        ),
        min_publish_confidence=float(
            overrides.get("min_publish_confidence", settings.min_publish_confidence)
        ),
        min_relevance_score=float(
            overrides.get("min_relevance_score", settings.min_relevance_score)
        ),
        retention_days=int(overrides.get("retention_days", settings.retention_days)),
        provider_flags=settings.provider_flags(),
        smtp_probe_enabled=settings.smtp_probe_enabled,
        email_pattern_inference_enabled=settings.email_pattern_inference_enabled,
        respect_robots_txt=settings.respect_robots_txt,
    )


@protected.put("/settings", response_model=SettingsOut)
def update_settings(payload: SettingsUpdate, db: Session = Depends(get_db)) -> SettingsOut:
    row = db.get(AppSetting, "overrides")
    data = dict(row.value) if row and row.value else {}
    updates = payload.model_dump(exclude_unset=True, exclude_none=True)
    if "scoring_weights" in updates:
        effective = dict(get_settings_api(db).weights)
        unknown = set(updates["scoring_weights"]) - set(effective)
        if unknown:
            raise HTTPException(422, f"unknown scoring weight(s): {', '.join(sorted(unknown))}")
        merged_weights = {**effective, **updates["scoring_weights"]}
        total = sum(max(0.0, float(v)) for v in merged_weights.values())
        if total <= 0:
            raise HTTPException(422, "scoring weights must sum to a positive value")
        data["scoring_weights"] = {
            k: round(max(0.0, float(v)) * 100.0 / total, 2) for k, v in merged_weights.items()
        }
    for key, value in updates.items():
        if key != "scoring_weights":
            data[key] = value
    if row:
        row.value = data
    else:
        db.add(AppSetting(key="overrides", value=data))
    db.commit()
    return get_settings_api(db)


@protected.get("/providers", response_model=list[ProviderStatus])
def list_providers(db: Session = Depends(get_db)) -> list[ProviderStatus]:
    return _provider_status(db)


@protected.get("/suppressions", response_model=list[SuppressionOut])
def list_suppressions(db: Session = Depends(get_db)) -> list[SuppressionOut]:
    rows = db.scalars(select(SuppressionEntry).order_by(SuppressionEntry.created_at.desc())).all()
    return [SuppressionOut.model_validate(r) for r in rows]


@protected.post("/suppressions", response_model=SuppressionOut, status_code=201)
def add_suppression(payload: SuppressionCreate, db: Session = Depends(get_db)) -> SuppressionOut:
    normalized = normalize_suppression_value(payload.type, payload.value)
    if not normalized:
        raise HTTPException(422, "invalid suppression value")
    existing = db.scalar(
        select(SuppressionEntry).where(
            SuppressionEntry.type == payload.type,
            SuppressionEntry.normalized_value == normalized,
        )
    )
    if existing:
        return SuppressionOut.model_validate(existing)
    entry = SuppressionEntry(
        type=payload.type,
        value=payload.value.strip(),
        normalized_value=normalized,
        reason=payload.reason,
    )
    db.add(entry)
    db.flush()
    reconcile_all_people(db)
    db.commit()
    db.refresh(entry)
    return SuppressionOut.model_validate(entry)


@protected.delete("/suppressions/{entry_id}", status_code=204)
def delete_suppression(entry_id: uuid.UUID, db: Session = Depends(get_db)) -> Response:
    entry = db.get(SuppressionEntry, entry_id)
    if not entry:
        raise HTTPException(404, "suppression not found")
    db.delete(entry)
    db.flush()
    reconcile_all_people(db)
    db.commit()
    return Response(status_code=204)


# ---------------------------------------------------------------------------
# export (approved records only)
# ---------------------------------------------------------------------------


def approved_records(db: Session, campaign_id: uuid.UUID | None = None) -> list[ExportRecord]:
    stmt = (
        select(Person)
        .where(
            Person.review_status == ReviewStatus.APPROVED.value,
            Person.outreach_status == OutreachStatus.APPROVED.value,
            Person.suppressed.is_(False),
        )
        .order_by(Person.relevance_score.desc())
    )
    if campaign_id:
        stmt = stmt.join(CampaignContact, CampaignContact.person_id == Person.id).where(
            CampaignContact.campaign_id == campaign_id
        )
    records: list[ExportRecord] = []
    for person in db.scalars(stmt).all():
        # Suppression is checked at read time as well as on write.
        if person_suppression_reason(db, person):
            continue
        methods = db.scalars(
            select(ContactMethod).where(ContactMethod.person_id == person.id)
        ).all()
        company = db.get(Company, person.current_company_id) if person.current_company_id else None
        eligible = [
            m
            for m in methods
            if _is_exportable_contact(m) and not email_suppressed(db, m.value, company=company)
        ]
        if not eligible:
            continue
        if company is not None and person_suppression_reason(db, person, company=company):
            continue
        company = db.get(Company, person.current_company_id) if person.current_company_id else None
        evidence_rows = db.scalars(
            select(Evidence)
            .where(
                Evidence.entity_type == "person",
                Evidence.entity_id == person.id,
                Evidence.field.in_(["title", "email", "relevance_score"]),
            )
            .order_by(Evidence.confidence.desc())
            .limit(12)
        ).all()
        records.append(
            ExportRecord(
                company=company.name if company else "",
                domain=company.domain if company else "",
                company_industry=company.industry if company else None,
                person=person.full_name,
                title=person.current_title,
                department=person.department,
                seniority=person.seniority,
                linkedin_url=person.linkedin_url,
                location=", ".join(
                    [p for p in [person.location_city, person.location_country] if p]
                )
                or None,
                relevance_score=round(person.relevance_score, 1),
                confidence=round(person.confidence, 3),
                contacts=[
                    ExportContact(
                        email=m.value,
                        classification=m.classification,
                        is_public=m.is_public,
                        verified_at=m.verified_at,
                    )
                    for m in eligible
                ],
                evidence=[
                    {
                        "field": e.field,
                        "value": e.value,
                        "source_url": e.source_url,
                        "confidence": e.confidence,
                    }
                    for e in evidence_rows
                ],
                approved_at=person.approved_at,
            )
        )
    return records


@protected.get("/export/approved")
def export_approved(
    db: Session = Depends(get_db),
    campaign_id: uuid.UUID | None = None,
    format: str = Query(default="json", pattern="^(json|csv)$"),
) -> Response:
    records = approved_records(db, campaign_id)
    if format == "json":
        payload = {
            "exported_at": _utcnow().isoformat(),
            "approved_only": True,
            "count": len(records),
            "records": [r.model_dump(mode="json") for r in records],
        }
        return Response(
            content=json.dumps(payload, indent=2),
            media_type="application/json",
            headers={"Content-Disposition": 'attachment; filename="approved-leads.json"'},
        )
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(
        [
            "company",
            "domain",
            "industry",
            "person",
            "title",
            "department",
            "seniority",
            "linkedin_url",
            "location",
            "relevance_score",
            "confidence",
            "email",
            "email_classification",
            "email_is_public",
            "verified_at",
            "evidence_urls",
        ]
    )

    def csv_safe(value):
        text = "" if value is None else str(value)
        if text and text[0] in {"=", "+", "-", "@", "\t", "\r"}:
            return "'" + text
        return text

    for record in records:
        for contact in record.contacts:
            row = [
                record.company,
                record.domain,
                record.company_industry or "",
                record.person,
                record.title or "",
                record.department,
                record.seniority,
                record.linkedin_url or "",
                record.location or "",
                record.relevance_score,
                record.confidence,
                contact.email,
                contact.classification,
                "yes" if contact.is_public else "no",
                contact.verified_at.isoformat() if contact.verified_at else "",
                " ".join(
                    sorted(
                        {e.get("source_url") or "" for e in record.evidence if e.get("source_url")}
                    )
                ),
            ]
            writer.writerow([csv_safe(v) for v in row])
    return Response(
        content=buffer.getvalue(),
        media_type="text/csv",
        headers={"Content-Disposition": 'attachment; filename="approved-leads.csv"'},
    )


router = APIRouter()
router.include_router(api)
router.include_router(protected)
