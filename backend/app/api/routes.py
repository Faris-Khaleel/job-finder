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
    CampaignContactOut,
    CampaignCreate,
    CampaignOut,
    CampaignUpdate,
    CompanyCreate,
    CompanyDetail,
    CompanyOut,
    CompanyUpdate,
    ContactMethodOut,
    EvidenceOut,
    ExportContact,
    ExportRecord,
    HealthOut,
    JobOut,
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
    TaskOut,
)
from app.config import get_settings
from app.enums import CLASSIFICATION_RANK, ContactClassification, OutreachStatus, ReviewStatus
from app.models import (
    AppSetting,
    Campaign,
    CampaignContact,
    Company,
    ContactMethod,
    ContactVerification,
    DiscoveryRun,
    EmploymentHistory,
    Evidence,
    JobOpening,
    Person,
    ProfessionalProfile,
    ProviderUsage,
    SuppressionEntry,
)
from app.pipeline.runner import create_run
from app.services.dedupe import find_or_create_company, get_company_by_domain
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
