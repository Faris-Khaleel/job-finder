"""Per-job contact role classification and relevance ranking.

Job contacts are suggestions, not approved outreach. Scoring only ranks people
already tied to the hiring company; export helpers enforce approval and
suppression checks at read time so inferred or suppressed addresses can never
leak out of a job contact list.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import Settings, get_settings
from app.enums import CLASSIFICATION_RANK, ContactClassification, JobContactRole
from app.models import (
    Company,
    ContactMethod,
    EmploymentHistory,
    JobContact,
    JobOpening,
    Person,
)
from app.services.job_matching import job_department_matches
from app.services.normalize import strip_diacritics
from app.services.suppression import (
    email_suppressed,
    person_suppression_reason,
)
from app.services.titles import classify_title

EXPORTABLE_CLASSIFICATIONS = {
    "publicly_published",
    "provider_verified",
    "domain_validated",
}

_SENIORITY_WEIGHT: dict[str, float] = {
    "c_level": 0.80,
    "vp": 0.85,
    "director": 0.90,
    "head": 0.95,
    "manager": 1.00,
    "lead": 0.80,
    "senior_ic": 0.55,
    "ic": 0.45,
    "unknown": 0.30,
}

_MANAGER_SENIORITIES = {"c_level", "vp", "director", "head", "manager", "lead"}
_CORE_DEPARTMENTS = {"engineering", "quality_assurance", "integration"}

DEFAULT_CONTACT_WEIGHTS: dict[str, float] = {
    "role": 35.0,
    "department": 25.0,
    "seniority": 20.0,
    "contactability": 20.0,
}

APP_CONTACT_ROLES = {role.value for role in JobContactRole}


def is_exportable_contact(method: ContactMethod) -> bool:
    """Same rule as approved export: inferred/pattern addresses never qualify."""
    return (
        method.classification in EXPORTABLE_CLASSIFICATIONS
        and method.provider != "pattern_inference"
    )


def eligible_email_methods(
    db: Session,
    person: Person,
    *,
    company: Company | None = None,
    require_approved: bool = True,
) -> list[ContactMethod]:
    """Return email methods allowed by read-time export policy."""
    if person.suppressed:
        return []
    if person_suppression_reason(db, person, company=company) is not None:
        return []
    if require_approved and (
        person.review_status != "approved" or person.outreach_status != "approved"
    ):
        return []
    methods = db.scalars(
        select(ContactMethod).where(
            ContactMethod.person_id == person.id, ContactMethod.type == "email"
        )
    ).all()
    eligible: list[ContactMethod] = []
    for method in methods:
        if not is_exportable_contact(method):
            continue
        if email_suppressed(db, method.value, company=company):
            continue
        eligible.append(method)
    eligible.sort(key=lambda m: (-_classification_rank(m.classification), -m.confidence))
    return eligible


def _classification_rank(classification: str | None) -> int:
    try:
        return CLASSIFICATION_RANK[ContactClassification(classification or "")]
    except ValueError:
        return -1


def _company_people(db: Session, company_id: uuid.UUID) -> list[Person]:
    stmt_current = select(Person).where(Person.current_company_id == company_id)
    people = {
        person.id: person
        for person in db.scalars(
            stmt_current.where(Person.suppressed.is_(False)).where(
                Person.review_status != "rejected"
            )
        ).all()
    }
    history_ids = db.scalars(
        select(EmploymentHistory.person_id).where(
            EmploymentHistory.company_id == company_id,
            EmploymentHistory.is_current.is_(True),
        )
    ).all()
    if history_ids:
        extra = db.scalars(
            select(Person).where(
                Person.id.in_(history_ids),
                Person.suppressed.is_(False),
                Person.review_status != "rejected",
            )
        ).all()
        for person in extra:
            people.setdefault(person.id, person)
    company = db.get(Company, company_id)
    result: list[Person] = []
    for person in people.values():
        if person_suppression_reason(db, person, company=company) is not None:
            continue
        result.append(person)
    return result


def _person_is_manager(person: Person) -> bool:
    if person.seniority in _MANAGER_SENIORITIES:
        return True
    if person.current_title:
        match = classify_title(person.current_title)
        if match.is_people_manager:
            return True
    return bool(
        person.current_title
        and any(
            token in strip_diacritics(person.current_title).lower()
            for token in ("manager", "head", "director", "lead", "vp")
        )
    )


def classify_job_contact(job: JobOpening, person: Person) -> tuple[str, float, str]:
    """Return (role_type, role_fit 0-1, reason)."""
    department_match = job_department_matches(job, person.department)
    title_hit = ""
    if job.title and person.current_title:
        job_words = {w for w in strip_diacritics(job.title).lower().split() if len(w) >= 3}
        person_words = {
            w for w in strip_diacritics(person.current_title).lower().split() if len(w) >= 3
        }
        overlap = job_words & person_words
        if overlap:
            title_hit = f"title shares {', '.join(sorted(overlap)[:3])}"

    if person.department == "human_resources":
        if person.current_company_id and person.current_company_id != job.company_id:
            return (
                JobContactRole.AGENCY_RECRUITER.value,
                0.65,
                "recruiter at another company linked to the posting",
            )
        fit = 0.75 if title_hit else 0.65
        reason = "internal recruiter / talent contact"
        detail = f"{reason} ({title_hit})" if title_hit else reason
        return JobContactRole.INTERNAL_RECRUITER.value, fit, detail

    if department_match:
        if _person_is_manager(person):
            reason = "people manager in the posting's department"
            if title_hit:
                reason = f"{reason}; {title_hit}"
            return JobContactRole.HIRING_MANAGER.value, 1.0, reason
        reason = "same department as the role"
        if title_hit:
            reason = f"{reason}; {title_hit}"
        return JobContactRole.EMPLOYEE.value, 0.45, reason

    if (
        person.department in _CORE_DEPARTMENTS
        and (job.department or classify_title(job.title).department.value) in _CORE_DEPARTMENTS
    ):
        if person.seniority in _MANAGER_SENIORITIES and _person_is_manager(person):
            return (
                JobContactRole.HIRING_MANAGER.value,
                0.70,
                "senior leader in an adjacent technical department",
            )
        return (
            JobContactRole.EMPLOYEE.value,
            0.35,
            "adjacent technical department, not confirmed for this role",
        )

    return JobContactRole.OTHER.value, 0.10, "different department from the posting"


def _contactability(db: Session, person: Person, company: Company | None) -> tuple[float, str]:
    methods = db.scalars(
        select(ContactMethod).where(
            ContactMethod.person_id == person.id, ContactMethod.type == "email"
        )
    ).all()
    exportable = [
        method
        for method in methods
        if is_exportable_contact(method) and not email_suppressed(db, method.value, company=company)
    ]
    approved = person.review_status == "approved" and person.outreach_status == "approved"
    if exportable and approved and not person.suppressed:
        return 1.0, "approved exportable email on file"
    if exportable:
        return 0.65, "exportable email on file, but person not yet approved for outreach"
    if methods:
        return 0.25, "only non-exportable email evidence (e.g. inferred)"
    if person.primary_profile_url or person.linkedin_url:
        return 0.30, "no email on file; profile URL available for manual review"
    return 0.10, "no contact method on file"


def score_job_contact(
    db: Session,
    job: JobOpening,
    person: Person,
    *,
    weights: dict[str, float] | None = None,
    now: datetime | None = None,
) -> tuple[str, float, float, list[str], dict[str, Any]]:
    now = now or datetime.now(UTC)
    company = db.get(Company, job.company_id) if job.company_id else None
    role_type, role_fit, role_reason = classify_job_contact(job, person)
    department_score = (
        1.0
        if job_department_matches(job, person.department)
        else (
            0.55
            if person.department in _CORE_DEPARTMENTS
            and role_type
            in {
                JobContactRole.HIRING_MANAGER.value,
                JobContactRole.EMPLOYEE.value,
            }
            else (0.55 if role_type == JobContactRole.INTERNAL_RECRUITER.value else 0.10)
        )
    )
    seniority_score = _SENIORITY_WEIGHT.get(person.seniority, 0.30)
    contactability, contact_reason = _contactability(db, person, company)
    configured = dict(DEFAULT_CONTACT_WEIGHTS)
    if weights:
        configured.update(weights)
    total_weight = sum(configured.values()) or 1.0
    raw = {
        "role": role_fit,
        "department": department_score,
        "seniority": seniority_score,
        "contactability": contactability,
    }
    breakdown_components = {
        name: {
            "score": round(raw[name], 3),
            "weight": round(configured[name] / total_weight * 100.0, 2),
            "contribution": round(raw[name] * configured[name] / total_weight * 100.0, 2),
        }
        for name in raw
    }
    score = round(
        sum(raw[name] * configured[name] / total_weight * 100.0 for name in raw),
        1,
    )
    reasons = [role_reason, contact_reason]
    if person.seniority:
        reasons.append(f"seniority: {person.seniority}")
    if person.department:
        reasons.append(f"department: {person.department}")
    if person.freshness_expires_at is not None:
        expires = person.freshness_expires_at
        if expires.tzinfo is None:
            expires = expires.replace(tzinfo=UTC)
        if expires < now:
            reasons.append("profile freshness window has expired")
    confidence = round(
        max(0.0, min(1.0, float(person.confidence or 0.0) * (0.55 + 0.45 * role_fit))),
        3,
    )
    breakdown = {
        "components": breakdown_components,
        "weights": configured,
        "role_type": role_type,
        "contactability": contactability,
        "profile_confidence": person.confidence,
        "employment_confidence": person.confidence,
        "computed_with": "deterministic-contact-v1",
        "scored_at": now.isoformat(),
    }
    return role_type, score, confidence, reasons, breakdown


def _upsert_job_contact(
    db: Session,
    job: JobOpening,
    person: Person,
    *,
    role_type: str,
    score: float,
    confidence: float,
    reasons: list[str],
    breakdown: dict[str, Any],
    now: datetime,
) -> JobContact:
    row = db.scalar(
        select(JobContact).where(JobContact.job_id == job.id, JobContact.person_id == person.id)
    )
    if row is None:
        row = JobContact(
            job_id=job.id,
            person_id=person.id,
            status="suggested",
        )
        db.add(row)
    row.role_type = role_type if role_type in APP_CONTACT_ROLES else JobContactRole.OTHER.value
    row.relevance_score = score
    row.confidence = confidence
    row.reasons = reasons
    row.breakdown = breakdown
    row.scored_at = now
    if not row.status:
        row.status = "suggested"
    db.flush()
    return row


def score_job_contacts(
    db: Session,
    job: JobOpening,
    *,
    limit: int | None = None,
    now: datetime | None = None,
    settings: Settings | None = None,
) -> list[JobContact]:
    now = now or datetime.now(UTC)
    settings = settings or get_settings()
    max_contacts = limit if limit is not None else settings.job_contacts_per_job
    max_contacts = max(0, max_contacts)
    candidates = _company_people(db, job.company_id) if job.company_id else []
    scored: list[tuple[float, Person, tuple[str, float, float, list[str], dict[str, Any]]]] = []
    for person in candidates:
        result = score_job_contact(db, job, person, now=now)
        scored.append((result[1], person, result))
    scored.sort(key=lambda item: (-item[0], item[1].full_name or ""))
    chosen = scored[:max_contacts] if max_contacts else []

    kept_ids: set[uuid.UUID] = set()
    rows: list[JobContact] = []
    for score, person, result in chosen:
        role_type, _role_fit, confidence, reasons, breakdown = result
        row = _upsert_job_contact(
            db,
            job,
            person,
            role_type=role_type,
            score=score,
            confidence=confidence,
            reasons=reasons,
            breakdown=breakdown,
            now=now,
        )
        kept_ids.add(row.id)
        rows.append(row)

    existing = db.scalars(select(JobContact).where(JobContact.job_id == job.id)).all()
    for row in existing:
        if row.id in kept_ids:
            continue
        if row.status == "suggested":
            db.delete(row)
    db.flush()
    return rows


def score_contacts_for_jobs(
    db: Session,
    *,
    job_ids: list[uuid.UUID] | None = None,
    company_id: uuid.UUID | None = None,
    now: datetime | None = None,
    settings: Settings | None = None,
    limit: int | None = None,
) -> dict[str, Any]:
    now = now or datetime.now(UTC)
    stmt = select(JobOpening).where(JobOpening.is_active.is_(True))
    if job_ids is not None:
        if not job_ids:
            return {"jobs": 0, "contacts": 0}
        stmt = stmt.where(JobOpening.id.in_(job_ids))
    if company_id is not None:
        stmt = stmt.where(JobOpening.company_id == company_id)
    stmt = stmt.order_by(JobOpening.relevance_score.desc(), JobOpening.last_seen_at.desc())
    if limit is not None:
        stmt = stmt.limit(limit)
    jobs = list(db.scalars(stmt).all())
    contacts_scored = 0
    for job in jobs:
        rows = score_job_contacts(db, job, now=now, settings=settings)
        contacts_scored += len(rows)
    return {"jobs": len(jobs), "contacts": contacts_scored}


__all__ = [
    "DEFAULT_CONTACT_WEIGHTS",
    "EXPORTABLE_CLASSIFICATIONS",
    "classify_job_contact",
    "eligible_email_methods",
    "is_exportable_contact",
    "score_contacts_for_jobs",
    "score_job_contact",
    "score_job_contacts",
]
