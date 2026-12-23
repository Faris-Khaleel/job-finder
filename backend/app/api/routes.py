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

from app.api.deps import get_db, require_api_key, require_scope
from app.api.schemas import (
    AnswerBankCreate,
    AnswerBankUpdate,
    ApiKeyCreateRequest,
    ApplicationContactCreate,
    ApplicationContactOut,
    ApplicationContactUpdate,
    ApplicationCreate,
    ApplicationDetailOut,
    ApplicationOut,
    ApplicationProfileUpdate,
    ApplicationUpdate,
    ApprovalQueueOut,
    AutomationPolicyUpdate,
    CampaignContactOut,
    CampaignCreate,
    CampaignOut,
    CampaignUpdate,
    CandidateCVApproveRequest,
    CandidateCVCreate,
    CandidateCVOut,
    CandidateCVUpdate,
    CandidateProfileCreate,
    CandidateProfileOut,
    CandidateProfileUpdate,
    CompanyAutomationRequest,
    CompanyCreate,
    CompanyDetail,
    CompanyOut,
    CompanyUpdate,
    ContactMethodOut,
    EmailAccountConnectRequest,
    EmailClassifyRequest,
    EmailDraftActionRequest,
    EmailLinkRequest,
    EmergencyStopRequest,
    EvidenceOut,
    ExportContact,
    ExportRecord,
    HealthOut,
    InterviewCreateRequest,
    InterviewUpdateRequest,
    JobCVOut,
    JobDetailOut,
    JobIntakeRequest,
    JobListOut,
    JobMatchOut,
    JobOut,
    JobScoreRequest,
    MaintenanceOut,
    ManualHandoffConfirmRequest,
    OutreachApproveRequest,
    OverviewOut,
    PackageApproveRequest,
    PackageRejectRequest,
    PackageRequest,
    PersonDetail,
    PersonOut,
    PersonUpdate,
    ProviderStatus,
    ReplyDraftCreateRequest,
    RescoreRequest,
    ReviewRequest,
    RunCreate,
    RunDetail,
    RunOut,
    ScheduleCreate,
    ScheduleUpdate,
    SecretCreateRequest,
    SettingsOut,
    SettingsUpdate,
    SubmissionReconcileRequest,
    SubmitApplicationRequest,
    SuppressionCreate,
    SuppressionOut,
    TailorCVRequest,
    TaskOut,
    WatchlistCreate,
    WatchlistUpdate,
    WithdrawApplicationRequest,
)
from app.config import get_settings
from app.enums import (
    CLASSIFICATION_RANK,
    ApplicationMode,
    ApplicationStatus,
    ContactClassification,
    OutreachStatus,
    ReviewStatus,
)
from app.models import (
    AnswerBankEntry,
    ApiKey,
    ApplicationContact,
    AppSetting,
    Campaign,
    CampaignContact,
    CandidateCV,
    CandidateProfile,
    Company,
    CompanyWatchlist,
    ContactMethod,
    ContactVerification,
    DiscoveryRun,
    DiscoveryTask,
    EmailAccount,
    EmailClassification,
    EmailMessage,
    EmailReplyDraft,
    EmailThread,
    EmploymentHistory,
    Evidence,
    Interview,
    JobApplication,
    JobCV,
    JobMatch,
    JobOpening,
    Person,
    ProfessionalProfile,
    ProviderState,
    ProviderUsage,
    Schedule,
    Secret,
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


def _validate_application_mode(value: Any, *, default: str = "approval") -> str:
    text = str(value or default).strip().lower()
    try:
        return ApplicationMode(text).value
    except ValueError as exc:
        allowed = ", ".join(mode.value for mode in ApplicationMode)
        raise HTTPException(422, f"application_mode must be one of: {allowed}") from exc


def _parse_filter_date(value: str | None, *, end_of_day: bool = False) -> datetime | None:
    if value is None:
        return None
    text = value.strip()
    if not text:
        return None
    if len(text) == 10:
        try:
            parsed = datetime.strptime(text, "%Y-%m-%d").replace(tzinfo=UTC)
        except ValueError as exc:
            raise HTTPException(422, "date filters must be YYYY-MM-DD or an ISO datetime") from exc
        if end_of_day:
            parsed = parsed.replace(hour=23, minute=59, second=59, microsecond=999999)
        return parsed
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError as exc:
        raise HTTPException(422, "date filters must be YYYY-MM-DD or an ISO datetime") from exc
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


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
    from app.services.audit import record_audit

    changes = payload.model_dump(exclude_unset=True)
    actor_id = changes.pop("actor_id", None) or "api"
    if "automation_allowed" in changes and changes["automation_allowed"] is not None:
        allowed = bool(changes["automation_allowed"])
        company.automation_allowed = allowed
        company.automation_allowed_by = actor_id if allowed else None
        company.automation_allowed_at = _utcnow() if allowed else None
        if allowed:
            company.automation_block_reason = None
        record_audit(
            db,
            action="company.automation_permission",
            entity_type="company",
            entity_id=company.id,
            actor_id=actor_id,
            payload={"allowed": allowed, "reason": changes.get("automation_block_reason")},
        )
    if "automation_block_reason" in changes:
        company.automation_block_reason = changes["automation_block_reason"]
    for field, value in changes.items():
        if field in {"automation_allowed", "automation_block_reason"}:
            continue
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


@protected.post("/jobs/intake")
def intake_job_route(
    payload: JobIntakeRequest,
    response: Response,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Manual public job URL intake (Workday/Oracle, job boards, careers pages)."""
    from app.services.audit import record_audit
    from app.services.job_intake import IntakeError, intake_job_url

    try:
        result = intake_job_url(
            db, payload.url, company_name=payload.company_name, actor="operator"
        )
    except IntakeError as exc:
        db.commit()
        headers = {"X-Run-Id": str(exc.run_id)} if exc.run_id else None
        raise HTTPException(exc.status_code, str(exc), headers=headers) from exc
    job = result.job
    response.status_code = 201 if result.created_job else 200
    summary = {
        "job_id": str(job.id),
        "run_id": str(result.run.id),
        "company_id": str(job.company_id),
        "company_name": db.get(Company, job.company_id).name if job.company_id else None,
        "title": job.title,
        "url": job.url,
        "created_job": result.created_job,
        "duplicate_prevented": result.duplicate_prevented,
        "detected_ats": result.detected_ats,
        "detected_board": result.detected_board,
        "extractor": result.extractor,
        "description_insufficient": result.description_insufficient,
        "run_status": result.run.status,
    }
    record_audit(
        db,
        action="job.manual_intake",
        entity_type="job_opening",
        entity_id=job.id,
        actor_type="human",
        actor_id="operator",
        payload=summary,
    )
    db.commit()
    return summary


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
    data = payload.model_dump()
    data["application_mode"] = _validate_application_mode(data.get("application_mode"))
    profile = CandidateProfile(**data)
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
    from app.services.audit import record_audit

    changes = payload.model_dump(exclude_unset=True)
    if "application_mode" in changes:
        if changes["application_mode"] is None:
            changes.pop("application_mode")
        else:
            changes["application_mode"] = _validate_application_mode(changes["application_mode"])
    applied: dict[str, Any] = {}
    for field, value in changes.items():
        if getattr(profile, field) != value:
            applied[field] = {"from": getattr(profile, field), "to": value}
            setattr(profile, field, value)
    if applied:
        record_audit(
            db,
            action="candidate_profile.updated",
            entity_type="candidate_profile",
            entity_id=profile.id,
            actor_type="human",
            actor_id="api",
            payload={"changes": applied},
        )
    db.commit()
    db.refresh(profile)
    return profile


@protected.post("/candidate-profiles/{profile_id}/rescore")
def rescore_candidate_profile(
    profile_id: uuid.UUID,
    payload: RescoreRequest | None = None,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Re-score active (or selected) jobs with ``weighted-v2`` and queue approvals."""
    from app.services.audit import record_audit
    from app.services.job_matching import score_active_jobs
    from app.services.qualification import QUALIFICATION_VERSION

    profile = db.get(CandidateProfile, profile_id)
    if profile is None:
        raise HTTPException(404, "candidate profile not found")
    payload = payload or RescoreRequest()
    actor_id = payload.actor_id or "api"
    result = score_active_jobs(
        db,
        profile,
        job_ids=payload.job_ids,
        limit=payload.limit,
        queue_approval=True,
    )
    queued = (
        db.scalar(
            select(func.count(JobApplication.id)).where(
                JobApplication.profile_id == profile.id,
                JobApplication.approval_status == "awaiting_approval",
            )
        )
        or 0
    )
    summary = {
        "profile_id": str(profile.id),
        "scoring_version": QUALIFICATION_VERSION,
        **result,
        "queued_approvals": int(queued),
    }
    record_audit(
        db,
        action="candidate_profile.rescored",
        entity_type="candidate_profile",
        entity_id=profile.id,
        actor_type="human",
        actor_id=actor_id,
        payload=summary,
    )
    db.commit()
    return summary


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
    from app.services.approval_queue import (
        ApprovalError,
        normalize_approval_status,
        update_approval_state,
    )
    from app.services.audit import record_audit
    from app.services.job_presenter import application_payload

    job = db.get(JobOpening, payload.job_id)
    if job is None:
        raise HTTPException(404, "job not found")
    profile = None
    if payload.profile_id:
        profile = db.get(CandidateProfile, payload.profile_id)
        if profile is None:
            raise HTTPException(404, "candidate profile not found")
    actor_id = payload.actor_id or "api"
    requested_approval = payload.approval_status
    if requested_approval is not None:
        try:
            requested_approval = normalize_approval_status(requested_approval)
        except ApprovalError as exc:
            raise HTTPException(422, str(exc)) from exc
    mode = (
        _validate_application_mode(payload.mode)
        if payload.mode is not None
        else (
            _validate_application_mode(profile.application_mode, default="approval")
            if profile is not None
            else "approval"
        )
    )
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
            created_by=actor_id,
            approval_status="qualified",
            actor_type="human",
        )
        app.mode_at_submission = mode
        if payload.cv_id is not None and app.cv_id is None:
            # Keep explicit cv selection behaviour from create_application.
            pass
        if requested_approval and requested_approval != "qualified":
            update_approval_state(
                db,
                app,
                approval_status=requested_approval,
                actor_id=actor_id,
                occurred_at=None,
            )
        record_audit(
            db,
            action="application.created",
            entity_type="job_application",
            entity_id=app.id,
            actor_type="human",
            actor_id=actor_id,
            payload={
                "job_id": str(job.id),
                "profile_id": str(payload.profile_id) if payload.profile_id else None,
                "requested_approval_status": requested_approval,
                "mode": mode,
            },
        )
    except DuplicateApplicationError as exc:
        db.rollback()
        raise HTTPException(409, str(exc)) from exc
    except ApplicationStatusError as exc:
        db.rollback()
        raise HTTPException(422, str(exc)) from exc
    except ApprovalError as exc:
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
    from app.services.approval_queue import (
        ApprovalBlockedError,
        ApprovalError,
        DecisionLockedError,
        InvalidApprovalTransition,
        update_approval_state,
    )
    from app.services.job_presenter import application_payload

    app = db.get(JobApplication, application_id)
    if app is None:
        raise HTTPException(404, "application not found")
    changes = payload.model_dump(exclude_unset=True)
    actor_id = changes.pop("actor_id", None) or "api"
    decision = changes.pop("decision", None)
    approval_status = changes.pop("approval_status", None)
    decision_reason_present = "decision_reason" in changes
    if decision and approval_status and decision != approval_status:
        raise HTTPException(422, "decision and approval_status disagree")
    target_approval = decision or approval_status
    approval_requested = bool(decision) or approval_status is not None or decision_reason_present
    try:
        if approval_requested:
            kwargs: dict[str, Any] = {"actor_id": actor_id}
            if decision_reason_present:
                kwargs["decision_reason"] = changes.pop("decision_reason")
            if "notes" in changes and target_approval is not None:
                kwargs["notes"] = changes.pop("notes")
            effective_target = target_approval
            if (
                target_approval == "needs_info"
                and app.approval_status == "needs_info"
                and not app.decision_locked
            ):
                effective_target = None
            update_approval_state(db, app, approval_status=effective_target, **kwargs)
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
                created_by=actor_id,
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
            update_application(db, app, created_by=actor_id, **update_kwargs)
    except ApprovalBlockedError as exc:
        # Persist blocked_reason for the operator while leaving state untouched.
        db.commit()
        raise HTTPException(409, str(exc)) from exc
    except DecisionLockedError as exc:
        db.rollback()
        raise HTTPException(409, str(exc)) from exc
    except InvalidApprovalTransition as exc:
        db.rollback()
        raise HTTPException(422, str(exc)) from exc
    except ApprovalError as exc:
        db.rollback()
        raise HTTPException(422, str(exc)) from exc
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


def _schedule_payload(db: Session, schedule: Schedule) -> dict[str, Any]:
    from app.services.job_presenter import schedule_payload

    active = db.scalar(
        select(DiscoveryRun)
        .where(
            DiscoveryRun.schedule_id == schedule.id,
            DiscoveryRun.status.in_(["pending", "running"]),
        )
        .limit(1)
    )
    return schedule_payload(schedule, active)


def _watchlist_payload(db: Session, row: CompanyWatchlist) -> dict[str, Any]:
    from app.services.job_presenter import watchlist_payload

    company = db.get(Company, row.company_id)
    active_jobs = (
        db.scalar(
            select(func.count(JobOpening.id)).where(
                JobOpening.company_id == row.company_id,
                JobOpening.is_active.is_(True),
            )
        )
        or 0
    )
    return watchlist_payload(row, company, active_jobs=int(active_jobs))


@protected.get("/runs", response_model=list[RunOut])
def list_runs(
    status: str | None = None,
    run_kind: str | None = None,
    schedule_id: uuid.UUID | None = None,
    db: Session = Depends(get_db),
    limit: int = Query(default=25, ge=1, le=200),
) -> list[RunOut]:
    stmt = select(DiscoveryRun)
    if status:
        stmt = stmt.where(DiscoveryRun.status == status.strip().lower())
    if run_kind:
        stmt = stmt.where(DiscoveryRun.run_kind == run_kind.strip().lower())
    if schedule_id:
        stmt = stmt.where(DiscoveryRun.schedule_id == schedule_id)
    rows = db.scalars(stmt.order_by(DiscoveryRun.created_at.desc()).limit(limit)).all()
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


# ---------------------------------------------------------------------------
# POC platform: approvals, schedules, watchlist, automation, health, analytics
# ---------------------------------------------------------------------------


@protected.get("/approvals", response_model=ApprovalQueueOut)
def list_approvals(
    q: str = Query(""),
    state: str = Query(""),
    eligibility: str = Query(""),
    min_score: float | None = Query(default=None, ge=0, le=100),
    max_score: float | None = Query(default=None, ge=0, le=100),
    source: str | None = None,
    location: str | None = None,
    company: str | None = None,
    profile_id: uuid.UUID | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
    sort: str = Query("score"),
    order: str | None = None,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
) -> ApprovalQueueOut:
    from app.services.approval_queue import (
        ApprovalError,
        normalize_approval_status,
    )
    from app.services.job_presenter import (
        APPROVAL_SORTS,
        approval_queue_row,
        search_approval_queue,
    )

    states: list[str] = []
    if state.strip():
        for item in state.split(","):
            if not item.strip():
                continue
            try:
                states.append(normalize_approval_status(item))
            except ApprovalError as exc:
                raise HTTPException(422, str(exc)) from exc
    eligible_filters: list[str] = []
    if eligibility.strip():
        allowed_eligibility = {"eligible", "needs_review", "ineligible"}
        for item in eligibility.split(","):
            text = item.strip().lower()
            if not text:
                continue
            if text not in allowed_eligibility:
                raise HTTPException(422, "eligibility must be eligible, needs_review or ineligible")
            eligible_filters.append(text)
    if min_score is not None and max_score is not None and min_score > max_score:
        raise HTTPException(422, "min_score cannot exceed max_score")
    rows, total, counts = search_approval_queue(
        db,
        q=q,
        state=states or None,
        min_score=min_score,
        max_score=max_score,
        eligibility=eligible_filters or None,
        source=source,
        location=location,
        company=company,
        profile_id=profile_id,
        date_from=_parse_filter_date(date_from),
        date_to=_parse_filter_date(date_to, end_of_day=True),
        sort=sort,
        order=order,
        limit=limit,
        offset=offset,
    )
    sort_key = sort if sort in APPROVAL_SORTS else "score"
    resolved_order = (
        order
        if order in {"asc", "desc"}
        else ("asc" if sort_key in {"company", "title"} else "desc")
    )
    items = [approval_queue_row(db, app, match) for app, match in rows]
    return ApprovalQueueOut(
        items=items,
        total=total,
        counts=counts,
        limit=limit,
        offset=offset,
        sort=sort_key,
        order=resolved_order,
    )


@protected.get("/schedules")
def list_schedules(db: Session = Depends(get_db)) -> list[dict[str, Any]]:
    from app.services.schedules import ensure_default_schedules

    schedules = ensure_default_schedules(db)
    db.commit()
    return [_schedule_payload(db, schedule) for schedule in schedules]


@protected.post("/schedules", status_code=201)
def create_schedule_route(payload: ScheduleCreate, db: Session = Depends(get_db)) -> dict[str, Any]:
    from app.services.schedules import create_schedule

    try:
        schedule = create_schedule(
            db,
            name=payload.name.strip(),
            kind=payload.kind.strip().lower(),
            recurrence=payload.recurrence,
            timezone=payload.timezone,
            enabled=payload.enabled,
            config=payload.config,
            actor_id=payload.actor_id or "api",
        )
    except ValueError as exc:
        db.rollback()
        raise HTTPException(422, str(exc)) from exc
    db.commit()
    db.refresh(schedule)
    return _schedule_payload(db, schedule)


@protected.patch("/schedules/{schedule_id}")
def update_schedule_route(
    schedule_id: uuid.UUID,
    payload: ScheduleUpdate,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    from app.services.schedules import (
        pause_schedule,
        resume_schedule,
        update_schedule,
    )

    schedule = db.get(Schedule, schedule_id)
    if schedule is None:
        raise HTTPException(404, "schedule not found")
    changes = payload.model_dump(exclude_unset=True)
    actor_id = changes.pop("actor_id", None) or "api"
    try:
        enabled = changes.pop("enabled", None)
        if changes:
            schedule = update_schedule(db, schedule, changes, actor_id=actor_id)
        if enabled is True and (not schedule.enabled or schedule.paused_at is not None):
            schedule = resume_schedule(db, schedule, actor_id=actor_id)
        elif enabled is False and schedule.enabled:
            schedule = pause_schedule(db, schedule, actor_id=actor_id)
    except ValueError as exc:
        db.rollback()
        raise HTTPException(422, str(exc)) from exc
    db.commit()
    db.refresh(schedule)
    return _schedule_payload(db, schedule)


@protected.post("/schedules/{schedule_id}/run-now", response_model=RunOut, status_code=202)
def run_schedule_now_route(schedule_id: uuid.UUID, db: Session = Depends(get_db)) -> RunOut:
    from app.services.schedules import run_schedule_now

    schedule = db.get(Schedule, schedule_id)
    if schedule is None:
        raise HTTPException(404, "schedule not found")
    try:
        run = run_schedule_now(db, schedule, actor_id="api")
    except ValueError as exc:
        db.rollback()
        code = 409 if "active run" in str(exc) else 422
        raise HTTPException(code, str(exc)) from exc
    db.commit()
    db.refresh(run)
    return RunOut.model_validate(run)


@protected.get("/schedules/{schedule_id}/runs", response_model=list[RunOut])
def list_schedule_runs(
    schedule_id: uuid.UUID,
    limit: int = Query(default=50, ge=1, le=200),
    db: Session = Depends(get_db),
) -> list[RunOut]:
    from app.services.schedules import schedule_runs

    schedule = db.get(Schedule, schedule_id)
    if schedule is None:
        raise HTTPException(404, "schedule not found")
    return [RunOut.model_validate(run) for run in schedule_runs(db, schedule.id, limit=limit)]


@protected.get("/watchlist")
def list_watchlist(db: Session = Depends(get_db)) -> list[dict[str, Any]]:
    from app.services.schedules import watchlist_rows

    return [_watchlist_payload(db, row) for row in watchlist_rows(db)]


@protected.post("/watchlist", status_code=201)
def add_watchlist_route(payload: WatchlistCreate, db: Session = Depends(get_db)) -> dict[str, Any]:
    from app.services.audit import record_audit
    from app.services.schedules import WATCHLIST_PRIORITIES

    priority = payload.priority.strip().lower()
    if priority not in WATCHLIST_PRIORITIES:
        raise HTTPException(422, f"priority must be one of: {', '.join(WATCHLIST_PRIORITIES)}")
    company = db.get(Company, payload.company_id)
    if company is None:
        raise HTTPException(404, "company not found")
    if db.scalar(select(CompanyWatchlist).where(CompanyWatchlist.company_id == payload.company_id)):
        raise HTTPException(409, "company is already on the watchlist")
    actor_id = payload.actor_id or "api"
    row = CompanyWatchlist(
        company_id=payload.company_id,
        priority=priority,
        enabled=payload.enabled,
        check_interval_minutes=payload.check_interval_minutes,
    )
    db.add(row)
    db.flush()
    record_audit(
        db,
        action="watchlist.added",
        entity_type="company_watchlist",
        entity_id=row.id,
        actor_type="human",
        actor_id=actor_id,
        payload={
            "company_id": str(payload.company_id),
            "priority": priority,
            "check_interval_minutes": payload.check_interval_minutes,
        },
    )
    db.commit()
    db.refresh(row)
    return _watchlist_payload(db, row)


@protected.patch("/watchlist/{watchlist_id}")
def update_watchlist_route(
    watchlist_id: uuid.UUID,
    payload: WatchlistUpdate,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    from app.services.audit import record_audit
    from app.services.schedules import WATCHLIST_PRIORITIES

    row = db.get(CompanyWatchlist, watchlist_id)
    if row is None:
        raise HTTPException(404, "watchlist entry not found")
    changes = payload.model_dump(exclude_unset=True)
    actor_id = changes.pop("actor_id", None) or "api"
    applied: dict[str, Any] = {}
    if "priority" in changes and changes["priority"] is not None:
        priority = str(changes["priority"]).strip().lower()
        if priority not in WATCHLIST_PRIORITIES:
            raise HTTPException(422, f"priority must be one of: {', '.join(WATCHLIST_PRIORITIES)}")
        if priority != row.priority:
            applied["priority"] = {"from": row.priority, "to": priority}
            row.priority = priority
    if "enabled" in changes and changes["enabled"] is not None:
        enabled = bool(changes["enabled"])
        if enabled != row.enabled:
            applied["enabled"] = {"from": row.enabled, "to": enabled}
            row.enabled = enabled
    if "check_interval_minutes" in changes and changes["check_interval_minutes"] is not None:
        interval = int(changes["check_interval_minutes"])
        if interval != row.check_interval_minutes:
            applied["check_interval_minutes"] = {
                "from": row.check_interval_minutes,
                "to": interval,
            }
            row.check_interval_minutes = interval
    if applied:
        record_audit(
            db,
            action="watchlist.updated",
            entity_type="company_watchlist",
            entity_id=row.id,
            actor_type="human",
            actor_id=actor_id,
            payload={"changes": applied},
        )
    db.commit()
    db.refresh(row)
    return _watchlist_payload(db, row)


@protected.delete("/watchlist/{watchlist_id}", status_code=204)
def delete_watchlist_route(watchlist_id: uuid.UUID, db: Session = Depends(get_db)) -> Response:
    from app.services.audit import record_audit

    row = db.get(CompanyWatchlist, watchlist_id)
    if row is None:
        raise HTTPException(404, "watchlist entry not found")
    record_audit(
        db,
        action="watchlist.removed",
        entity_type="company_watchlist",
        entity_id=row.id,
        actor_type="human",
        actor_id="api",
        payload={"company_id": str(row.company_id)},
    )
    db.delete(row)
    db.commit()
    return Response(status_code=204)


@protected.get("/automation-policy")
def get_automation_policy(db: Session = Depends(get_db)) -> dict[str, Any]:
    from app.services.automation_policy import get_policy, policy_payload

    policy = get_policy(db)
    db.commit()
    return policy_payload(policy)


@protected.patch("/automation-policy")
def update_automation_policy(
    payload: AutomationPolicyUpdate, db: Session = Depends(get_db)
) -> dict[str, Any]:
    from app.services.automation_policy import (
        get_policy,
        policy_payload,
        set_emergency_stop,
        update_policy,
    )

    changes = payload.model_dump(exclude_unset=True)
    actor_id = changes.pop("actor_id", None) or "api"
    changes = {key: value for key, value in changes.items() if value is not None}
    try:
        if "emergency_stop" in changes:
            set_emergency_stop(db, bool(changes.pop("emergency_stop")), actor_id=actor_id)
        update_policy(db, changes, actor_id=actor_id)
    except ValueError as exc:
        db.rollback()
        raise HTTPException(422, str(exc)) from exc
    policy = get_policy(db)
    db.commit()
    return policy_payload(policy)


@protected.post("/automation/emergency-stop")
def emergency_stop_route(
    payload: EmergencyStopRequest | None = None, db: Session = Depends(get_db)
) -> dict[str, Any]:
    from app.services.automation_policy import (
        get_policy,
        policy_payload,
        set_emergency_stop,
    )

    actor_id = (payload.actor_id if payload else None) or "api"
    reason = payload.reason if payload else None
    set_emergency_stop(db, True, actor_id=actor_id, reason=reason)
    policy = get_policy(db)
    db.commit()
    return {**policy_payload(policy), "halted": True}


@protected.post("/automation/resume")
def resume_automation_route(
    payload: EmergencyStopRequest | None = None, db: Session = Depends(get_db)
) -> dict[str, Any]:
    from app.services.automation_policy import (
        get_policy,
        policy_payload,
        set_emergency_stop,
    )

    actor_id = (payload.actor_id if payload else None) or "api"
    reason = payload.reason if payload else None
    set_emergency_stop(db, False, actor_id=actor_id, reason=reason)
    policy = get_policy(db)
    db.commit()
    return {**policy_payload(policy), "halted": False}


@protected.get("/providers/health")
def providers_health(db: Session = Depends(get_db)) -> dict[str, Any]:
    from app.config import get_settings as _get_settings
    from app.providers.jobs import (
        ATS_LABELS,
        DETECT_ONLY_ATS,
        SUPPORTED_ATS,
    )
    from app.providers.jobspy import SUPPORTED_SITES
    from app.services.poc_analytics import spend_summary
    from app.services.provider_state import (
        is_circuit_open,
        provider_state_payload,
    )

    states = {
        state.provider: state
        for state in db.scalars(select(ProviderState).order_by(ProviderState.provider.asc())).all()
    }
    providers: list[dict[str, Any]] = []
    for status in _provider_status(db):
        base = status.model_dump()
        state = states.get(status.name)
        base["state"] = provider_state_payload(state) if state is not None else None
        base["circuit_open"] = is_circuit_open(db, status.name)
        providers.append(base)
    for name, state in states.items():
        if any(item["name"] == name for item in providers):
            continue
        payload = provider_state_payload(state)
        providers.append(
            {
                "name": name,
                "capabilities": [],
                "enabled": True,
                "paid": False,
                "healthy": state.status != "failed",
                "detail": state.last_error,
                "latency_ms": None,
                "requests_24h": 0,
                "cost_24h_usd": 0.0,
                "state": payload,
                "circuit_open": is_circuit_open(db, name),
            }
        )
    settings = _get_settings()
    configured_sites = [
        site.strip().lower() for site in (settings.jobspy_sites or "").split(",") if site.strip()
    ]
    last_blocked: list[str] = []
    recent_tasks = db.scalars(
        select(DiscoveryTask)
        .where(DiscoveryTask.stage == "scheduled_discovery")
        .order_by(DiscoveryTask.created_at.desc())
        .limit(10)
    ).all()
    for task in recent_tasks:
        result = task.result or {}
        blocked = (result.get("stats") or {}).get("blocked_boards")
        if blocked:
            last_blocked = sorted({str(item) for item in blocked})
            break
    from app.services.automation_policy import automation_halted

    return {
        "generated_at": _utcnow().isoformat(),
        "halted": automation_halted(db),
        "providers": providers,
        "boards": {
            "jobspy_sites_configured": configured_sites,
            "jobspy_sites_supported": list(SUPPORTED_SITES),
            "robots_gated": True,
            "last_blocked_boards": last_blocked,
            "supported_ats": sorted(SUPPORTED_ATS),
            "manual_intake_only": sorted(DETECT_ONLY_ATS),
            "ats_labels": ATS_LABELS,
        },
        "spend": spend_summary(db),
    }


@protected.get("/analytics/poc-summary")
def poc_summary_route(db: Session = Depends(get_db)) -> dict[str, Any]:
    from app.services.poc_analytics import poc_summary

    return poc_summary(db)


@protected.get("/audit-events")
def list_audit_events_route(
    entity_type: str | None = None,
    entity_id: str | None = None,
    action: str | None = None,
    limit: int = Query(default=200, ge=1, le=500),
    db: Session = Depends(get_db),
) -> list[dict[str, Any]]:
    from app.services.audit import list_audit_events
    from app.services.job_presenter import audit_event_payload

    events = list_audit_events(
        db,
        entity_type=entity_type,
        entity_id=entity_id,
        action=action,
        limit=limit,
    )
    return [audit_event_payload(event) for event in events]


@protected.get("/execution-logs")
def execution_logs_route(
    run_id: uuid.UUID | None = None,
    stage: str | None = None,
    status: str | None = None,
    limit: int = Query(default=100, ge=1, le=250),
    db: Session = Depends(get_db),
) -> list[dict[str, Any]]:
    from app.services.job_presenter import execution_log_payload

    stmt = select(DiscoveryTask, DiscoveryRun).join(
        DiscoveryRun, DiscoveryRun.id == DiscoveryTask.run_id
    )
    if run_id:
        stmt = stmt.where(DiscoveryTask.run_id == run_id)
    if stage:
        stmt = stmt.where(DiscoveryTask.stage == stage.strip().lower())
    if status:
        stmt = stmt.where(DiscoveryTask.status == status.strip().lower())
    rows = db.execute(
        stmt.order_by(DiscoveryTask.created_at.desc(), DiscoveryTask.id.desc()).limit(limit)
    ).all()
    return [execution_log_payload(task, run) for task, run in rows]


# ---------------------------------------------------------------------------
# Phase 2/3/4: answer bank, packages, submission, email, outreach, interviews
# ---------------------------------------------------------------------------


@protected.post("/companies/{company_id}/automation-permission", response_model=CompanyOut)
def set_company_automation_permission(
    company_id: uuid.UUID,
    payload: CompanyAutomationRequest,
    db: Session = Depends(get_db),
) -> CompanyOut:
    from app.services.audit import record_audit

    company = db.get(Company, company_id)
    if company is None:
        raise HTTPException(404, "company not found")
    actor_id = payload.actor_id or "api"
    company.automation_allowed = bool(payload.allowed)
    company.automation_allowed_by = actor_id if payload.allowed else None
    company.automation_allowed_at = _utcnow() if payload.allowed else None
    company.automation_block_reason = None if payload.allowed else payload.reason
    record_audit(
        db,
        action="company.automation_permission",
        entity_type="company",
        entity_id=company.id,
        actor_id=actor_id,
        payload={"allowed": bool(payload.allowed), "reason": payload.reason},
    )
    db.commit()
    db.refresh(company)
    return CompanyOut.model_validate(company)


@protected.get("/answer-bank")
def list_answer_bank(
    profile_id: uuid.UUID | None = None,
    include_inactive: bool = False,
    db: Session = Depends(get_db),
) -> list[dict[str, Any]]:
    from app.services.answer_bank import answer_payload, list_answers

    if profile_id is not None:
        profile = db.get(CandidateProfile, profile_id)
        if profile is None:
            raise HTTPException(404, "candidate profile not found")
        rows = list_answers(db, profile.id, include_inactive=include_inactive)
        return [answer_payload(row) for row in rows]
    profiles = list(db.scalars(select(CandidateProfile).order_by(CandidateProfile.name)).all())
    out: list[dict[str, Any]] = []
    for profile in profiles:
        out.extend(
            answer_payload(row)
            for row in list_answers(db, profile.id, include_inactive=include_inactive)
        )
    return out


@protected.get("/application-profile")
def get_application_profile_route(
    profile_id: uuid.UUID | None = None,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    from app.services.application_profile import build_profile_payload

    profile: CandidateProfile | None = None
    if profile_id is not None:
        profile = db.get(CandidateProfile, profile_id)
    else:
        profile = db.scalar(
            select(CandidateProfile)
            .order_by(CandidateProfile.created_at.asc(), CandidateProfile.name.asc())
            .limit(1)
        )
    if profile is None:
        raise HTTPException(404, "candidate profile not found")
    return build_profile_payload(db, profile)


@protected.patch(
    "/application-profile",
    dependencies=[Depends(require_scope("settings:write"))],
)
def update_application_profile_route(
    payload: ApplicationProfileUpdate,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    from app.services.application_profile import build_profile_payload, save_profile_answers

    profile = db.get(CandidateProfile, payload.profile_id)
    if profile is None:
        raise HTTPException(404, "candidate profile not found")
    try:
        saved = save_profile_answers(
            db,
            profile,
            payload.answers,
            actor_id=payload.actor_id or "api",
        )
    except ValueError as exc:
        db.rollback()
        raise HTTPException(422, str(exc)) from exc
    db.commit()
    db.refresh(profile)
    result = build_profile_payload(db, profile)
    result["saved_keys"] = [entry.key for entry in saved]
    return result


@protected.post(
    "/answer-bank",
    status_code=201,
    dependencies=[Depends(require_scope("settings:write"))],
)
def create_answer_bank_route(
    payload: AnswerBankCreate, db: Session = Depends(get_db)
) -> dict[str, Any]:
    from app.services.answer_bank import answer_payload, upsert_answer

    profile = db.get(CandidateProfile, payload.profile_id)
    if profile is None:
        raise HTTPException(404, "candidate profile not found")
    try:
        entry = upsert_answer(
            db,
            profile_id=profile.id,
            key=payload.key,
            category=payload.category,
            question=payload.question,
            answer_text=payload.answer_text,
            structured_value=payload.structured_value,
            is_sensitive=payload.is_sensitive,
            requires_explicit_approval=payload.requires_explicit_approval,
            active=payload.active,
            notes=payload.notes,
            actor_id=payload.actor_id or "api",
            approve=payload.approve,
        )
    except ValueError as exc:
        db.rollback()
        raise HTTPException(422, str(exc)) from exc
    db.commit()
    db.refresh(entry)
    return answer_payload(entry)


@protected.patch(
    "/answer-bank/{entry_id}",
    dependencies=[Depends(require_scope("settings:write"))],
)
def update_answer_bank_route(
    entry_id: uuid.UUID, payload: AnswerBankUpdate, db: Session = Depends(get_db)
) -> dict[str, Any]:
    from app.services.answer_bank import answer_payload, approve_answer, upsert_answer
    from app.services.audit import record_audit

    entry = db.get(AnswerBankEntry, entry_id)
    if entry is None:
        raise HTTPException(404, "answer bank entry not found")
    changes = payload.model_dump(exclude_unset=True)
    actor_id = changes.pop("actor_id", None) or "api"
    approve_flag = changes.pop("approve", None)
    has_value_change = any(
        key in changes and changes[key] is not None
        for key in ("answer_text", "structured_value", "is_sensitive")
    )
    if has_value_change:
        if (
            entry.is_sensitive
            and changes.get("answer_text") is None
            and "structured_value" not in changes
        ):
            raise HTTPException(422, "provide a new value when editing a sensitive answer")
        try:
            entry = upsert_answer(
                db,
                profile_id=entry.profile_id,
                key=entry.key,
                category=changes.get("category") or entry.category,
                question=changes.get("question", entry.question),
                answer_text=changes.get("answer_text"),
                structured_value=changes.get("structured_value"),
                is_sensitive=changes.get("is_sensitive"),
                requires_explicit_approval=changes.get(
                    "requires_explicit_approval", entry.requires_explicit_approval
                ),
                active=changes.get("active", entry.active),
                notes=changes.get("notes", entry.notes),
                actor_id=actor_id,
                approve=bool(approve_flag),
            )
        except ValueError as exc:
            db.rollback()
            raise HTTPException(422, str(exc)) from exc
    else:
        applied: dict[str, Any] = {}
        for field in (
            "category",
            "question",
            "requires_explicit_approval",
            "active",
            "notes",
        ):
            if field in changes and getattr(entry, field) != changes[field]:
                applied[field] = {"from": getattr(entry, field), "to": changes[field]}
                setattr(entry, field, changes[field])
        if applied:
            record_audit(
                db,
                action="answer_bank.updated",
                entity_type="answer_bank",
                entity_id=entry.id,
                actor_id=actor_id,
                payload={"changes": applied, "key": entry.key, "version": entry.version},
            )
        if approve_flag:
            approve_answer(db, entry, actor_id=actor_id)
        db.flush()
    db.commit()
    db.refresh(entry)
    return answer_payload(entry)


@protected.post(
    "/answer-bank/{entry_id}/approve",
    dependencies=[Depends(require_scope("settings:write"))],
)
def approve_answer_bank_route(
    entry_id: uuid.UUID,
    payload: AnswerBankUpdate | None = None,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    from app.services.answer_bank import answer_payload, approve_answer

    entry = db.get(AnswerBankEntry, entry_id)
    if entry is None:
        raise HTTPException(404, "answer bank entry not found")
    approve_answer(db, entry, actor_id=(payload.actor_id if payload else None) or "api")
    db.commit()
    db.refresh(entry)
    return answer_payload(entry)


@protected.delete(
    "/answer-bank/{entry_id}",
    status_code=204,
    dependencies=[Depends(require_scope("settings:write"))],
)
def deactivate_answer_bank_route(entry_id: uuid.UUID, db: Session = Depends(get_db)) -> Response:
    from app.services.answer_bank import deactivate_answer

    entry = db.get(AnswerBankEntry, entry_id)
    if entry is None:
        raise HTTPException(404, "answer bank entry not found")
    deactivate_answer(db, entry, actor_id="api")
    db.commit()
    return Response(status_code=204)


@protected.post(
    "/candidate-cvs/{cv_id}/approve",
    response_model=CandidateCVOut,
    dependencies=[Depends(require_scope("applications:approve"))],
)
def approve_candidate_cv_route(
    cv_id: uuid.UUID,
    payload: CandidateCVApproveRequest,
    db: Session = Depends(get_db),
) -> CandidateCV:
    from app.services.application_packages import approve_cv_variant

    cv = db.get(CandidateCV, cv_id)
    if cv is None:
        raise HTTPException(404, "candidate CV not found")
    approve_cv_variant(
        db,
        cv,
        approved=payload.approved,
        actor_id=payload.actor_id or "api",
        role_family=payload.role_family,
        variant_key=payload.variant_key,
    )
    db.commit()
    db.refresh(cv)
    return cv


@protected.get("/candidate-cvs/{cv_id}/preview")
def preview_candidate_cv_route(cv_id: uuid.UUID, db: Session = Depends(get_db)) -> dict[str, Any]:
    cv = db.get(CandidateCV, cv_id)
    if cv is None:
        raise HTTPException(404, "candidate CV not found")
    return {
        "id": str(cv.id),
        "profile_id": str(cv.profile_id),
        "name": cv.name,
        "version": cv.version,
        "content_md": cv.content_md,
        "content_hash": cv.content_hash,
        "variant_key": cv.variant_key,
        "role_family": cv.role_family,
        "approved_for_autopilot": bool(cv.approved_for_autopilot),
        "approved_by": cv.approved_by,
        "approved_at": cv.approved_at.isoformat() if cv.approved_at else None,
        "file_path": cv.file_path,
    }


def _application_or_404(db: Session, application_id: uuid.UUID) -> JobApplication:
    application = db.get(JobApplication, application_id)
    if application is None:
        raise HTTPException(404, "application not found")
    return application


@protected.get("/applications/{application_id}/package")
def get_application_package(
    application_id: uuid.UUID,
    package_id: uuid.UUID | None = None,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    from app.services.application_packages import get_package, package_payload

    application = _application_or_404(db, application_id)
    package = get_package(db, application.id, package_id)
    if package is None:
        raise HTTPException(404, "no package exists for this application")
    return package_payload(db, package)


@protected.post(
    "/applications/{application_id}/package",
    status_code=201,
    dependencies=[Depends(require_scope("jobs:write", "applications:approve"))],
)
def create_application_package(
    application_id: uuid.UUID,
    payload: PackageRequest | None = None,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    from app.services.application_packages import (
        PackageError,
        create_package,
        package_payload,
    )

    application = _application_or_404(db, application_id)
    payload = payload or PackageRequest()
    try:
        package = create_package(
            db,
            application,
            actor_id=payload.actor_id or "api",
            cover_letter_md=payload.cover_letter_md,
            introduction=payload.introduction,
            recruiter_message=payload.recruiter_message,
            source_html=payload.source_html,
            extra_questions=payload.extra_questions,
        )
    except PackageError as exc:
        db.rollback()
        raise HTTPException(422, str(exc)) from exc
    db.commit()
    db.refresh(package)
    return package_payload(db, package)


@protected.patch(
    "/applications/{application_id}/package",
    dependencies=[Depends(require_scope("jobs:write", "applications:approve"))],
)
def edit_application_package(
    application_id: uuid.UUID,
    payload: PackageRequest,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    from app.services.application_packages import (
        PackageError,
        create_package,
        package_payload,
    )

    application = _application_or_404(db, application_id)
    try:
        package = create_package(
            db,
            application,
            actor_id=payload.actor_id or "api",
            cover_letter_md=payload.cover_letter_md,
            introduction=payload.introduction,
            recruiter_message=payload.recruiter_message,
            source_html=payload.source_html,
            extra_questions=payload.extra_questions,
        )
    except PackageError as exc:
        db.rollback()
        raise HTTPException(422, str(exc)) from exc
    db.commit()
    db.refresh(package)
    return package_payload(db, package)


def _approve_package_route(
    db: Session,
    application: JobApplication,
    package_id: uuid.UUID | None,
    *,
    require_autopilot_cv: bool = False,
    actor_id: str = "api",
) -> dict[str, Any]:
    from app.services.application_packages import PackageError, approve_package, package_payload
    from app.services.approval_queue import ApprovalBlockedError, ApprovalError

    try:
        package = approve_package(
            db,
            application,
            package_id=package_id,
            actor_id=actor_id,
            require_autopilot_cv=require_autopilot_cv,
        )
    except ApprovalBlockedError as exc:
        db.commit()
        raise HTTPException(409, str(exc)) from exc
    except ApprovalError as exc:
        db.rollback()
        raise HTTPException(422, str(exc)) from exc
    except PackageError as exc:
        db.rollback()
        raise HTTPException(422, str(exc)) from exc
    db.commit()
    db.refresh(package)
    return package_payload(db, package)


@protected.post(
    "/applications/{application_id}/approve",
    dependencies=[Depends(require_scope("applications:approve"))],
)
def approve_application_package_route(
    application_id: uuid.UUID,
    payload: PackageApproveRequest | None = None,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    application = _application_or_404(db, application_id)
    payload = payload or PackageApproveRequest()
    return _approve_package_route(
        db,
        application,
        payload.package_id,
        require_autopilot_cv=payload.require_autopilot_cv,
        actor_id=payload.actor_id or "api",
    )


@protected.post(
    "/applications/{application_id}/package/{package_id}/approve",
    dependencies=[Depends(require_scope("applications:approve"))],
)
def approve_application_package_by_id_route(
    application_id: uuid.UUID,
    package_id: uuid.UUID,
    payload: PackageApproveRequest | None = None,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    application = _application_or_404(db, application_id)
    payload = payload or PackageApproveRequest()
    return _approve_package_route(
        db,
        application,
        package_id,
        require_autopilot_cv=payload.require_autopilot_cv,
        actor_id=payload.actor_id or "api",
    )


@protected.post(
    "/applications/{application_id}/package/reject",
    dependencies=[Depends(require_scope("applications:approve"))],
)
def reject_application_package_route(
    application_id: uuid.UUID,
    payload: PackageRejectRequest | None = None,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    from app.services.application_packages import PackageError, package_payload, reject_package

    application = _application_or_404(db, application_id)
    payload = payload or PackageRejectRequest()
    try:
        package = reject_package(
            db,
            application,
            package_id=payload.package_id,
            reason=payload.reason,
            actor_id=payload.actor_id or "api",
        )
    except PackageError as exc:
        db.rollback()
        raise HTTPException(422, str(exc)) from exc
    db.commit()
    db.refresh(package)
    return package_payload(db, package)


@protected.post(
    "/applications/{application_id}/reject",
    dependencies=[Depends(require_scope("applications:approve"))],
)
def reject_application_decision_route(
    application_id: uuid.UUID,
    payload: PackageRejectRequest | None = None,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    from app.services.approval_queue import ApprovalError, decide_application
    from app.services.job_presenter import application_payload

    application = _application_or_404(db, application_id)
    payload = payload or PackageRejectRequest()
    try:
        decide_application(
            db,
            application,
            "rejected",
            reason=payload.reason,
            actor_id=payload.actor_id or "api",
        )
    except ApprovalError as exc:
        db.rollback()
        raise HTTPException(409, str(exc)) from exc
    db.commit()
    db.refresh(application)
    return application_payload(db, application)


@protected.post(
    "/applications/{application_id}/request-info",
    dependencies=[Depends(require_scope("applications:approve"))],
)
def request_info_application_route(
    application_id: uuid.UUID,
    payload: PackageRejectRequest | None = None,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    from app.services.approval_queue import ApprovalError, decide_application
    from app.services.job_presenter import application_payload

    application = _application_or_404(db, application_id)
    payload = payload or PackageRejectRequest()
    try:
        decide_application(
            db,
            application,
            "needs_info",
            reason=payload.reason,
            actor_id=payload.actor_id or "api",
        )
    except ApprovalError as exc:
        db.rollback()
        raise HTTPException(409, str(exc)) from exc
    db.commit()
    db.refresh(application)
    return application_payload(db, application)


@protected.get("/applications/{application_id}/submission")
def get_application_submission(
    application_id: uuid.UUID, db: Session = Depends(get_db)
) -> dict[str, Any]:
    from app.services.submission import submission_payload

    application = _application_or_404(db, application_id)
    return submission_payload(db, application)


@protected.post(
    "/applications/{application_id}/submit",
    dependencies=[Depends(require_scope("applications:submit"))],
)
def submit_application_route(
    application_id: uuid.UUID,
    payload: SubmitApplicationRequest | None = None,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    from app.services.submission import (
        SubmissionError,
        submission_result_payload,
        submit_application,
    )

    application = _application_or_404(db, application_id)
    payload = payload or SubmitApplicationRequest()
    try:
        result = submit_application(
            db,
            application,
            actor_id=payload.actor_id or "api",
            mode=payload.mode,
            channel_name=payload.channel,
            reason=payload.reason,
        )
    except SubmissionError as exc:
        db.rollback()
        raise HTTPException(409, str(exc)) from exc
    db.commit()
    db.refresh(application)
    return submission_result_payload(result, db)


@protected.post(
    "/applications/{application_id}/manual-handoff/confirm",
    dependencies=[Depends(require_scope("applications:submit"))],
)
def confirm_manual_handoff_route(
    application_id: uuid.UUID,
    payload: ManualHandoffConfirmRequest | None = None,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    from app.services.submission import (
        SubmissionError,
        confirm_manual_handoff,
        submission_result_payload,
    )

    application = _application_or_404(db, application_id)
    payload = payload or ManualHandoffConfirmRequest()
    try:
        result = confirm_manual_handoff(
            db,
            application,
            actor_id=payload.actor_id or "api",
            confirmation_ref=payload.confirmation_ref,
            note=payload.note,
            evidence_content=payload.evidence_content,
        )
    except SubmissionError as exc:
        db.rollback()
        raise HTTPException(409, str(exc)) from exc
    db.commit()
    db.refresh(application)
    return submission_result_payload(result, db)


@protected.post(
    "/applications/{application_id}/reconcile",
    dependencies=[Depends(require_scope("applications:submit"))],
)
def reconcile_application_route(
    application_id: uuid.UUID,
    payload: SubmissionReconcileRequest,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    from app.services.submission import (
        SubmissionError,
        reconcile_application,
        submission_result_payload,
    )

    application = _application_or_404(db, application_id)
    try:
        result = reconcile_application(
            db,
            application,
            decision=payload.decision,
            actor_id=payload.actor_id or "api",
            confirmation_ref=payload.confirmation_ref,
            note=payload.note,
        )
    except SubmissionError as exc:
        db.rollback()
        raise HTTPException(409, str(exc)) from exc
    db.commit()
    db.refresh(application)
    return submission_result_payload(result, db)


@protected.post(
    "/applications/{application_id}/withdraw",
    dependencies=[Depends(require_scope("applications:submit"))],
)
def withdraw_application_route(
    application_id: uuid.UUID,
    payload: WithdrawApplicationRequest | None = None,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    import contextlib as _contextlib

    from app.enums import ApplicationStatus
    from app.services.applications import _add_event, transition_application
    from app.services.audit import record_audit

    application = _application_or_404(db, application_id)
    payload = payload or WithdrawApplicationRequest()
    actor_id = payload.actor_id or "api"
    with _contextlib.suppress(Exception):
        transition_application(
            db,
            application,
            ApplicationStatus.CLOSED,
            note=payload.reason or "withdrawn by operator",
            created_by=actor_id,
            actor_type="human",
            actor_id=actor_id,
        )
    application.submission_status = "failed"
    application.submission_note = payload.reason or "withdrawn by operator"
    application.updated_at = _utcnow()
    _add_event(
        db,
        application,
        kind="withdrawn",
        note=application.submission_note,
        payload={"reason": payload.reason},
        created_by=actor_id,
        actor_type="human",
        actor_id=actor_id,
    )
    record_audit(
        db,
        action="application.withdrawn",
        entity_type="job_application",
        entity_id=application.id,
        actor_id=actor_id,
        payload={"reason": payload.reason},
    )
    db.commit()
    db.refresh(application)
    return {
        "state": "withdrawn",
        "application_id": str(application.id),
        "submission_status": application.submission_status,
        "message": "Application marked withdrawn/closed.",
    }


@protected.get("/applications/{application_id}/outreach")
def list_application_outreach(
    application_id: uuid.UUID, db: Session = Depends(get_db)
) -> list[dict[str, Any]]:
    from app.services.email_platform import outreach_payload

    application = _application_or_404(db, application_id)
    rows = list(
        db.scalars(
            select(ApplicationContact)
            .where(ApplicationContact.application_id == application.id)
            .order_by(ApplicationContact.created_at.asc())
        ).all()
    )
    return [outreach_payload(row, db.get(Person, row.person_id)) for row in rows]


@protected.post(
    "/applications/{application_id}/outreach-drafts",
    status_code=201,
    dependencies=[Depends(require_scope("email:send"))],
)
def create_outreach_drafts_route(
    application_id: uuid.UUID,
    payload: OutreachApproveRequest | None = None,
    db: Session = Depends(get_db),
) -> list[dict[str, Any]]:
    from app.services.email_platform import (
        EmailPlatformError,
        create_outreach_drafts,
        outreach_payload,
    )

    application = _application_or_404(db, application_id)
    try:
        rows = create_outreach_drafts(
            db, application, actor_id=(payload.actor_id if payload else None) or "api"
        )
    except EmailPlatformError as exc:
        db.rollback()
        raise HTTPException(422, str(exc)) from exc
    db.commit()
    return [outreach_payload(row, db.get(Person, row.person_id)) for row in rows]


@protected.post(
    "/outreach/{contact_id}/approve",
    dependencies=[Depends(require_scope("email:send"))],
)
def approve_outreach_route(
    contact_id: uuid.UUID,
    payload: OutreachApproveRequest | None = None,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    from app.services.email_platform import (
        EmailPlatformError,
        approve_outreach_draft,
        outreach_payload,
    )

    contact = db.get(ApplicationContact, contact_id)
    if contact is None:
        raise HTTPException(404, "outreach draft not found")
    try:
        approve_outreach_draft(
            db, contact, actor_id=(payload.actor_id if payload else None) or "api"
        )
    except EmailPlatformError as exc:
        db.rollback()
        raise HTTPException(409, str(exc)) from exc
    db.commit()
    db.refresh(contact)
    return outreach_payload(contact, db.get(Person, contact.person_id))


@protected.post(
    "/outreach/{contact_id}/send",
    dependencies=[Depends(require_scope("email:send"))],
)
def send_outreach_route(
    contact_id: uuid.UUID,
    payload: OutreachApproveRequest | None = None,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    from app.services.email_platform import (
        EmailPlatformError,
        approve_and_send_outreach,
        outreach_payload,
    )

    contact = db.get(ApplicationContact, contact_id)
    if contact is None:
        raise HTTPException(404, "outreach draft not found")
    try:
        approve_and_send_outreach(
            db, contact, actor_id=(payload.actor_id if payload else None) or "api"
        )
    except EmailPlatformError as exc:
        db.rollback()
        raise HTTPException(409, str(exc)) from exc
    db.commit()
    db.refresh(contact)
    return outreach_payload(contact, db.get(Person, contact.person_id))


@protected.get("/secrets", dependencies=[Depends(require_scope("secrets:manage"))])
def list_secrets_route(db: Session = Depends(get_db)) -> list[dict[str, Any]]:
    from app.services.secrets import secret_payload

    rows = list(db.scalars(select(Secret).order_by(Secret.name.asc())).all())
    return [secret_payload(row) for row in rows]


@protected.post(
    "/secrets",
    status_code=201,
    dependencies=[Depends(require_scope("secrets:manage"))],
)
def create_secret_route(
    payload: SecretCreateRequest, db: Session = Depends(get_db)
) -> dict[str, Any]:
    from app.services.secrets import secret_payload, store_secret

    try:
        row = store_secret(
            db,
            name=payload.name,
            value=payload.value,
            kind=payload.kind,
            scopes=payload.scopes,
            actor_id=payload.actor_id or "api",
        )
    except ValueError as exc:
        db.rollback()
        raise HTTPException(422, str(exc)) from exc
    db.commit()
    db.refresh(row)
    return secret_payload(row)


@protected.delete(
    "/secrets/{secret_id}",
    status_code=204,
    dependencies=[Depends(require_scope("secrets:manage"))],
)
def delete_secret_route(secret_id: uuid.UUID, db: Session = Depends(get_db)) -> Response:
    from app.services.secrets import delete_secret

    row = db.get(Secret, secret_id)
    if row is None:
        raise HTTPException(404, "secret not found")
    delete_secret(db, row, actor_id="api")
    db.commit()
    return Response(status_code=204)


@protected.get("/api-keys", dependencies=[Depends(require_scope("api_keys:manage"))])
def list_api_keys_route(db: Session = Depends(get_db)) -> list[dict[str, Any]]:
    from app.services.api_keys import api_key_payload

    rows = list(db.scalars(select(ApiKey).order_by(ApiKey.created_at.desc())).all())
    return [api_key_payload(row) for row in rows]


@protected.post(
    "/api-keys",
    status_code=201,
    dependencies=[Depends(require_scope("api_keys:manage"))],
)
def create_api_key_route(
    payload: ApiKeyCreateRequest, db: Session = Depends(get_db)
) -> dict[str, Any]:
    from app.services.api_keys import api_key_payload, create_api_key

    try:
        row, token = create_api_key(
            db,
            name=payload.name,
            scopes=payload.scopes,
            actor_id=payload.actor_id or "api",
            expires_at=payload.expires_at,
        )
    except ValueError as exc:
        db.rollback()
        raise HTTPException(422, str(exc)) from exc
    db.commit()
    db.refresh(row)
    return api_key_payload(row, plaintext=token)


@protected.delete(
    "/api-keys/{key_id}",
    dependencies=[Depends(require_scope("api_keys:manage"))],
)
def revoke_api_key_route(key_id: uuid.UUID, db: Session = Depends(get_db)) -> dict[str, Any]:
    from app.services.api_keys import api_key_payload, revoke_api_key

    row = db.get(ApiKey, key_id)
    if row is None:
        raise HTTPException(404, "api key not found")
    revoke_api_key(db, row, actor_id="api")
    db.commit()
    db.refresh(row)
    return api_key_payload(row)


@protected.get("/email/accounts")
def list_email_accounts(db: Session = Depends(get_db)) -> list[dict[str, Any]]:
    from app.services.email_platform import account_payload

    rows = list(db.scalars(select(EmailAccount).order_by(EmailAccount.created_at.asc())).all())
    return [account_payload(row) for row in rows]


@protected.post(
    "/email/accounts/connect",
    status_code=201,
    dependencies=[Depends(require_scope("settings:write"))],
)
def connect_email_account_route(
    payload: EmailAccountConnectRequest, db: Session = Depends(get_db)
) -> dict[str, Any]:
    from app.services.email_platform import (
        EmailPlatformError,
        account_payload,
        connect_imap_account,
        oauth_authorization_url,
    )

    provider = payload.provider.lower()
    actor_id = payload.actor_id or "api"
    if provider in {"imap", "smtp"}:
        if not payload.config:
            raise HTTPException(422, "IMAP/SMTP connect requires config (host, username, password)")
        try:
            account = connect_imap_account(
                db,
                email_address=payload.email_address,
                config=payload.config,
                actor_id=actor_id,
            )
        except EmailPlatformError as exc:
            db.rollback()
            raise HTTPException(422, str(exc)) from exc
        db.commit()
        db.refresh(account)
        return account_payload(account)
    try:
        url = oauth_authorization_url(provider, payload.email_address)
    except EmailPlatformError as exc:
        raise HTTPException(422, str(exc)) from exc
    return {
        "provider": provider,
        "email_address": payload.email_address,
        "authorization_url": url,
        "status": "redirect_required",
    }


@api.get("/email/oauth/callback")
def email_oauth_callback_route(
    code: str,
    state: str,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    from app.services.email_platform import (
        EmailPlatformError,
        account_payload,
        complete_oauth_callback,
    )

    try:
        account = complete_oauth_callback(db, code=code, state=state)
    except EmailPlatformError as exc:
        db.rollback()
        raise HTTPException(400, str(exc)) from exc
    db.commit()
    db.refresh(account)
    return account_payload(account)


@protected.post(
    "/email/accounts/{account_id}/sync",
    dependencies=[Depends(require_scope("settings:write"))],
)
def sync_email_account_route(
    account_id: uuid.UUID, db: Session = Depends(get_db)
) -> dict[str, Any]:
    from app.services.email_platform import sync_account

    account = db.get(EmailAccount, account_id)
    if account is None:
        raise HTTPException(404, "email account not found")
    stats = sync_account(db, account)
    db.commit()
    return stats


@protected.delete(
    "/email/accounts/{account_id}",
    status_code=204,
    dependencies=[Depends(require_scope("settings:write"))],
)
def delete_email_account_route(account_id: uuid.UUID, db: Session = Depends(get_db)) -> Response:
    from app.services.audit import record_audit

    account = db.get(EmailAccount, account_id)
    if account is None:
        raise HTTPException(404, "email account not found")
    secret = db.get(Secret, account.secret_id) if account.secret_id else None
    record_audit(
        db,
        action="email_account.disconnected",
        entity_type="email_account",
        entity_id=account.id,
        actor_id="api",
        payload={"email_address": account.email_address, "provider": account.provider},
    )
    db.delete(account)
    if secret is not None:
        db.delete(secret)
    db.commit()
    return Response(status_code=204)


@protected.get("/emails")
def list_email_threads(
    classification: str | None = None,
    needs_reply: bool | None = None,
    link_status: str | None = None,
    account_id: uuid.UUID | None = None,
    limit: int = Query(default=100, ge=1, le=300),
    db: Session = Depends(get_db),
) -> list[dict[str, Any]]:
    from app.services.email_platform import thread_list_payload

    stmt = select(EmailThread)
    if classification:
        stmt = stmt.where(EmailThread.classification == classification.strip().lower())
    if needs_reply is not None:
        stmt = stmt.where(EmailThread.needs_reply.is_(needs_reply))
    if link_status:
        stmt = stmt.where(EmailThread.link_status == link_status.strip().lower())
    if account_id:
        stmt = stmt.where(EmailThread.account_id == account_id)
    rows = list(
        db.scalars(
            stmt.order_by(
                EmailThread.last_message_at.desc().nullslast(), EmailThread.created_at.desc()
            ).limit(limit)
        ).all()
    )
    return [thread_list_payload(db, row) for row in rows]


@protected.get("/emails/{thread_id}")
def get_email_thread(thread_id: uuid.UUID, db: Session = Depends(get_db)) -> dict[str, Any]:
    from app.services.email_platform import thread_list_payload

    thread = db.get(EmailThread, thread_id)
    if thread is None:
        raise HTTPException(404, "email thread not found")
    return thread_list_payload(db, thread)


@protected.post("/emails/{thread_id}/classify")
def classify_email_thread_route(
    thread_id: uuid.UUID,
    payload: EmailClassifyRequest,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    from app.services.audit import record_audit
    from app.services.email_platform import NEEDS_REPLY_CATEGORIES, thread_list_payload

    thread = db.get(EmailThread, thread_id)
    if thread is None:
        raise HTTPException(404, "email thread not found")
    latest = db.scalar(
        select(EmailMessage)
        .where(EmailMessage.thread_id == thread.id)
        .order_by(EmailMessage.received_at.desc(), EmailMessage.created_at.desc())
        .limit(1)
    )
    now = _utcnow()
    actor_id = payload.actor_id or "api"
    if latest is not None:
        row = EmailClassification(
            message_id=latest.id,
            category=payload.category,
            confidence=1.0,
            evidence={"human_override": True},
            method="human",
            status="overridden",
            human_category=payload.category,
            decided_by=actor_id,
            decided_at=now,
        )
        db.add(row)
        db.flush()
    thread.classification = payload.category
    thread.classification_status = "overridden"
    thread.needs_reply = payload.category in NEEDS_REPLY_CATEGORIES
    record_audit(
        db,
        action="email.thread.classified",
        entity_type="email_thread",
        entity_id=thread.id,
        actor_id=actor_id,
        payload={"category": payload.category, "locked": True},
        created_at=now,
    )
    db.commit()
    db.refresh(thread)
    return thread_list_payload(db, thread)


@protected.post("/emails/{thread_id}/link")
def link_email_thread_route(
    thread_id: uuid.UUID,
    payload: EmailLinkRequest,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    from app.services.audit import record_audit
    from app.services.email_platform import thread_list_payload

    thread = db.get(EmailThread, thread_id)
    if thread is None:
        raise HTTPException(404, "email thread not found")
    application = db.get(JobApplication, payload.application_id)
    if application is None:
        raise HTTPException(404, "application not found")
    thread.application_id = application.id
    thread.link_status = "confirmed"
    record_audit(
        db,
        action="email.thread.linked",
        entity_type="email_thread",
        entity_id=thread.id,
        actor_id=payload.actor_id or "api",
        payload={"application_id": str(application.id)},
    )
    db.commit()
    db.refresh(thread)
    return thread_list_payload(db, thread)


@protected.post("/emails/{thread_id}/draft-reply", status_code=201)
def create_email_reply_draft_route(
    thread_id: uuid.UUID,
    payload: ReplyDraftCreateRequest | None = None,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    from app.services.email_platform import (
        EmailPlatformError,
        create_reply_draft,
        reply_draft_payload,
    )

    thread = db.get(EmailThread, thread_id)
    if thread is None:
        raise HTTPException(404, "email thread not found")
    payload = payload or ReplyDraftCreateRequest()
    try:
        draft = create_reply_draft(
            db,
            thread,
            body_md=payload.body_md,
            actor_id=payload.actor_id or "api",
        )
    except EmailPlatformError as exc:
        db.rollback()
        raise HTTPException(422, str(exc)) from exc
    db.commit()
    db.refresh(draft)
    return reply_draft_payload(draft)


def _draft_or_404(db: Session, draft_id: uuid.UUID) -> EmailReplyDraft:
    draft = db.get(EmailReplyDraft, draft_id)
    if draft is None:
        raise HTTPException(404, "email draft not found")
    return draft


@protected.post(
    "/email-drafts/{draft_id}/approve",
    dependencies=[Depends(require_scope("email:send"))],
)
def approve_email_draft_route(
    draft_id: uuid.UUID,
    payload: EmailDraftActionRequest | None = None,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    import hashlib as _hashlib

    from app.services.audit import record_audit
    from app.services.email_platform import reply_draft_payload

    draft = _draft_or_404(db, draft_id)
    if draft.status != "draft":
        raise HTTPException(409, f"draft is {draft.status}, not draft")
    if not (draft.fact_check or {}).get("passed"):
        raise HTTPException(422, "draft failed the fact gate")
    if _hashlib.sha256(draft.body_md.encode()).hexdigest() != draft.content_hash:
        raise HTTPException(409, "draft content changed after generation")
    actor_id = (payload.actor_id if payload else None) or "api"
    draft.status = "approved"
    draft.approved_by = actor_id
    draft.approved_at = _utcnow()
    record_audit(
        db,
        action="email.reply_draft.approved",
        entity_type="email_reply_draft",
        entity_id=draft.id,
        actor_id=actor_id,
        payload={"thread_id": str(draft.thread_id), "content_hash": draft.content_hash},
    )
    db.commit()
    db.refresh(draft)
    return reply_draft_payload(draft)


@protected.post(
    "/email-drafts/{draft_id}/send",
    dependencies=[Depends(require_scope("email:send"))],
)
def send_email_draft_route(
    draft_id: uuid.UUID,
    payload: EmailDraftActionRequest | None = None,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    from app.services.email_platform import (
        EmailPlatformError,
        approve_and_send_reply,
        reply_draft_payload,
    )

    draft = _draft_or_404(db, draft_id)
    try:
        approve_and_send_reply(db, draft, actor_id=(payload.actor_id if payload else None) or "api")
    except EmailPlatformError as exc:
        db.rollback()
        raise HTTPException(409, str(exc)) from exc
    db.commit()
    db.refresh(draft)
    return reply_draft_payload(draft)


@protected.post(
    "/email-drafts/{draft_id}/discard",
    dependencies=[Depends(require_scope("email:send"))],
)
def discard_email_draft_route(
    draft_id: uuid.UUID,
    payload: EmailDraftActionRequest | None = None,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    from app.services.audit import record_audit
    from app.services.email_platform import reply_draft_payload

    draft = _draft_or_404(db, draft_id)
    if draft.status in {"sent", "sending"}:
        raise HTTPException(409, "sent/sending drafts cannot be discarded")
    draft.status = "discarded"
    record_audit(
        db,
        action="email.reply_draft.discarded",
        entity_type="email_reply_draft",
        entity_id=draft.id,
        actor_id=(payload.actor_id if payload else None) or "api",
        payload={"thread_id": str(draft.thread_id)},
    )
    db.commit()
    db.refresh(draft)
    return reply_draft_payload(draft)


@protected.get("/interviews")
def list_interviews_route(
    month: str | None = None,
    status: str | None = None,
    application_id: uuid.UUID | None = None,
    db: Session = Depends(get_db),
) -> list[dict[str, Any]]:
    from zoneinfo import ZoneInfo

    from app.services.email_platform import interview_payload

    stmt = select(Interview)
    if status:
        stmt = stmt.where(Interview.status == status.strip().lower())
    if application_id:
        stmt = stmt.where(Interview.application_id == application_id)
    if month:
        try:
            year_text, month_text = month.strip().split("-", 1)
            year, month_num = int(year_text), int(month_text)
            if not (1 <= month_num <= 12):
                raise ValueError
        except ValueError as exc:
            raise HTTPException(422, "month must be YYYY-MM") from exc
        tz = ZoneInfo("Asia/Dubai")
        start_local = datetime(year, month_num, 1, tzinfo=tz)
        end_local = (
            datetime(year + 1, 1, 1, tzinfo=tz)
            if month_num == 12
            else datetime(year, month_num + 1, 1, tzinfo=tz)
        )
        stmt = stmt.where(
            Interview.starts_at >= start_local.astimezone(UTC),
            Interview.starts_at < end_local.astimezone(UTC),
        )
    rows = list(
        db.scalars(
            stmt.order_by(Interview.starts_at.asc().nullslast(), Interview.created_at.asc())
        ).all()
    )
    return [interview_payload(row) for row in rows]


@protected.post("/interviews", status_code=201)
def create_interview_route(
    payload: InterviewCreateRequest, db: Session = Depends(get_db)
) -> dict[str, Any]:
    from app.services.email_platform import (
        EmailPlatformError,
        create_interview,
        interview_payload,
    )

    data = payload.model_dump(exclude={"actor_id"})
    try:
        row = create_interview(db, actor_id=payload.actor_id or "api", **data)
    except EmailPlatformError as exc:
        db.rollback()
        raise HTTPException(422, str(exc)) from exc
    db.commit()
    db.refresh(row)
    return interview_payload(row)


@protected.patch("/interviews/{interview_id}")
def update_interview_route(
    interview_id: uuid.UUID,
    payload: InterviewUpdateRequest,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    from app.services.email_platform import (
        EmailPlatformError,
        interview_payload,
        update_interview,
    )

    row = db.get(Interview, interview_id)
    if row is None:
        raise HTTPException(404, "interview not found")
    changes = payload.model_dump(exclude_unset=True)
    actor_id = changes.pop("actor_id", None) or "api"
    try:
        update_interview(db, row, changes, actor_id=actor_id)
    except EmailPlatformError as exc:
        db.rollback()
        raise HTTPException(422, str(exc)) from exc
    db.commit()
    db.refresh(row)
    return interview_payload(row)


@protected.get("/interviews/{interview_id}.ics")
def interview_ics_route(interview_id: uuid.UUID, db: Session = Depends(get_db)) -> Response:
    from app.services.email_platform import interview_ics

    row = db.get(Interview, interview_id)
    if row is None:
        raise HTTPException(404, "interview not found")
    return Response(
        content=interview_ics(row),
        media_type="text/calendar; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="interview-{row.id}.ics"'},
    )


@protected.get("/daily-summaries")
def list_daily_summaries_route(
    limit: int = Query(default=14, ge=1, le=90), db: Session = Depends(get_db)
) -> list[dict[str, Any]]:
    from app.models import DailySummary

    rows = list(
        db.scalars(
            select(DailySummary).order_by(DailySummary.summary_date.desc()).limit(limit)
        ).all()
    )
    return [
        {
            "id": str(row.id),
            "summary_date": row.summary_date,
            "payload": row.payload or {},
            "markdown": row.markdown,
            "created_at": row.created_at.isoformat() if row.created_at else None,
        }
        for row in rows
    ]


@protected.post("/daily-summaries/generate", status_code=201)
def generate_daily_summary_route(
    summary_date: str | None = None, db: Session = Depends(get_db)
) -> dict[str, Any]:
    from app.services.email_platform import build_daily_summary

    result = build_daily_summary(db, summary_date=summary_date)
    db.commit()
    return result


router = APIRouter()
router.include_router(api)
router.include_router(protected)
