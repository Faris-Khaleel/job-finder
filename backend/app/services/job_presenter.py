"""JSON-safe payload builders shared by the REST API and MCP server.

Kept in one place so both surfaces report the same provenance, scores,
matching skills, application history and approved-only contact emails.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session

from app.enums import CLASSIFICATION_RANK, ContactClassification
from app.models import (
    ApplicationContact,
    ApplicationEvent,
    AuditEvent,
    CandidateCV,
    CandidateProfile,
    Company,
    CompanyWatchlist,
    DiscoveryRun,
    DiscoveryTask,
    JobApplication,
    JobContact,
    JobCV,
    JobMatch,
    JobOpening,
    JobSource,
    Person,
    Schedule,
)
from app.services.job_contacts import eligible_email_methods, is_exportable_contact
from app.services.suppression import email_suppressed


def iso(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


def _aware(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def cv_payload(cv: CandidateCV | None) -> dict[str, Any] | None:
    if cv is None:
        return None
    return {
        "id": str(cv.id),
        "profile_id": str(cv.profile_id),
        "name": cv.name,
        "version": cv.version,
        "file_path": cv.file_path,
        "summary": cv.summary,
        "target_roles": cv.target_roles,
        "keywords": cv.keywords,
        "skills": cv.skills,
        "is_default": cv.is_default,
        "is_active": cv.is_active,
        "notes": cv.notes,
    }


def job_cv_payload(cv: JobCV) -> dict[str, Any]:
    generated = cv.status == "generated" and bool(cv.file_path)
    return {
        "id": str(cv.id),
        "job_id": str(cv.job_id),
        "profile_id": str(cv.profile_id),
        "base_cv_id": str(cv.base_cv_id) if cv.base_cv_id else None,
        "status": cv.status,
        "method": cv.method,
        "model": cv.model,
        "description_source": cv.description_source,
        "matched_keywords": cv.matched_keywords or [],
        "missing_keywords": cv.missing_keywords or [],
        "fact_check": cv.fact_check,
        "error": cv.error,
        "generated_at": iso(cv.generated_at),
        "download_url": f"/api/job-cvs/{cv.id}/pdf" if generated else None,
        "filename": Path(cv.file_path).name if cv.file_path else None,
    }


def profile_payload(profile: CandidateProfile, cvs: list[CandidateCV] | None = None) -> dict:
    return {
        "id": str(profile.id),
        "name": profile.name,
        "summary": profile.summary,
        "current_title": profile.current_title,
        "positions": profile.positions,
        "years_experience": profile.years_experience,
        "target_titles": profile.target_titles,
        "target_locations": profile.target_locations,
        "target_countries": profile.target_countries,
        "work_modes": profile.work_modes,
        "employment_types": profile.employment_types,
        "industries": profile.industries,
        "skills": profile.skills,
        "salary_min": profile.salary_min,
        "salary_currency": profile.salary_currency,
        "salary_period": profile.salary_period,
        "work_authorization": profile.work_authorization,
        "requires_sponsorship": profile.requires_sponsorship,
        "excluded_titles": profile.excluded_titles,
        "excluded_keywords": profile.excluded_keywords,
        "excluded_companies": profile.excluded_companies,
        "min_match_score": profile.min_match_score,
        "application_mode": profile.application_mode,
        "work_authorization_countries": profile.work_authorization_countries,
        "work_authorization_status": profile.work_authorization_status,
        "notice_period_days": profile.notice_period_days,
        "languages": profile.languages,
        "relocation_allowed": profile.relocation_allowed,
        "autopilot_min_score": profile.autopilot_min_score,
        "max_applications_per_day": profile.max_applications_per_day,
        "seniority_target": profile.seniority_target,
        "role_families": profile.role_families,
        "is_active": profile.is_active,
        "notes": profile.notes,
        "cvs": [cv_payload(cv) for cv in (cvs or [])],
    }


def job_base_payload(
    db: Session,
    job: JobOpening,
    company: Company | None = None,
    *,
    include_description: bool = False,
) -> dict[str, Any]:
    if company is None and job.company_id:
        company = db.get(Company, job.company_id)
    data: dict[str, Any] = {
        "id": str(job.id),
        "company_id": str(job.company_id),
        "company_name": company.name if company else None,
        "company_domain": company.domain if company else None,
        "title": job.title,
        "department": job.department,
        "location": job.location,
        "location_city": job.location_city,
        "location_country": job.location_country,
        "url": job.url,
        "source": job.source,
        "provider": job.provider,
        "board": job.board,
        "external_id": job.external_id,
        "workplace_type": job.workplace_type,
        "employment_type": job.employment_type,
        "seniority": job.seniority,
        "salary_min": job.salary_min,
        "salary_max": job.salary_max,
        "salary_currency": job.salary_currency,
        "salary_interval": job.salary_interval,
        "skills": job.skills or [],
        "experience_range": job.experience_range,
        "posted_at": iso(job.posted_at),
        "expires_at": iso(job.expires_at),
        "is_active": job.is_active,
        "status": job.status,
        "fingerprint": job.fingerprint,
        "content_hash": job.content_hash,
        "description_hash": job.description_hash,
        "description_fetched_at": iso(job.description_fetched_at),
        "description_insufficient": bool(job.description_insufficient),
        "last_verified_at": iso(job.last_verified_at),
        "closed_at": iso(job.closed_at),
        "close_reason": job.close_reason,
        "repost_of_id": str(job.repost_of_id) if job.repost_of_id else None,
        "relevance_score": job.relevance_score,
        "relevance_breakdown": job.relevance_breakdown,
        "first_seen_at": iso(job.created_at),
        "last_seen_at": iso(job.last_seen_at),
    }
    if include_description:
        data["description"] = job.description
    return data


def job_match_payload(match: JobMatch, profile_name: str | None = None) -> dict[str, Any]:
    cv = match.recommended_cv
    breakdown = match.breakdown or {}
    return {
        "id": str(match.id),
        "job_id": str(match.job_id),
        "profile_id": str(match.profile_id),
        "profile_name": profile_name,
        "score": match.score,
        "matching_skills": match.matching_skills or [],
        "missing_skills": match.missing_skills or [],
        "disqualifiers": match.disqualifiers or [],
        "reasons": match.reasons or [],
        "breakdown": breakdown,
        "scoring_version": match.scoring_version,
        "llm_used": match.llm_used,
        "passed_threshold": bool(match.passed_threshold or breakdown.get("passed_threshold")),
        "threshold": match.threshold if match.threshold is not None else breakdown.get("threshold"),
        "disqualified": bool(match.disqualifiers),
        "eligibility_status": match.eligibility_status,
        "eligibility_reasons": match.eligibility_reasons or [],
        "explanation": match.explanation or {},
        "skip_reason": match.skip_reason,
        "hard_blockers": (match.explanation or {}).get("hard_blockers") or [],
        "qualified_at": iso(match.qualified_at),
        "recommended_cv_id": str(match.recommended_cv_id) if match.recommended_cv_id else None,
        "recommended_cv": cv_payload(cv) if cv is not None else None,
        "scored_at": iso(match.scored_at),
    }


def job_contacts_payload(
    db: Session,
    job: JobOpening,
    *,
    roles: set[str] | None = None,
) -> list[dict[str, Any]]:
    company = db.get(Company, job.company_id) if job.company_id else None
    rows = db.scalars(
        select(JobContact)
        .where(JobContact.job_id == job.id)
        .order_by(JobContact.relevance_score.desc(), JobContact.created_at.asc())
    ).all()
    out: list[dict[str, Any]] = []
    for row in rows:
        if roles is not None and row.role_type not in roles:
            continue
        person = db.get(Person, row.person_id)
        if person is None:
            continue
        methods = list(person.contact_methods or [])
        exportable_available = not person.suppressed and any(
            is_exportable_contact(m) and not email_suppressed(db, m.value, company=company)
            for m in methods
        )
        eligible = eligible_email_methods(db, person, company=company, require_approved=True)
        eligible.sort(
            key=lambda m: (
                -_classification_rank(m.classification),
                -float(m.confidence or 0.0),
            )
        )
        out.append(
            {
                "id": str(row.id),
                "job_id": str(row.job_id),
                "person_id": str(person.id),
                "full_name": person.full_name,
                "title": person.current_title,
                "department": person.department,
                "seniority": person.seniority,
                "location_city": person.location_city,
                "location_country": person.location_country,
                "linkedin_url": person.linkedin_url,
                "primary_profile_url": person.primary_profile_url,
                "role_type": row.role_type,
                "relevance_score": row.relevance_score,
                "confidence": row.confidence,
                "reasons": row.reasons or [],
                "breakdown": row.breakdown,
                "status": row.status,
                "review_status": person.review_status,
                "outreach_status": person.outreach_status,
                "suppressed": person.suppressed,
                "has_exportable_email": exportable_available,
                "approved_for_outreach": person.review_status == "approved"
                and person.outreach_status == "approved"
                and not person.suppressed,
                # Approved, exportable, non-suppressed addresses only. Inferred
                # or unapproved contact values are never returned here.
                "emails": [
                    {
                        "email": method.value,
                        "classification": method.classification,
                        "is_public": method.is_public,
                        "provider": method.provider,
                        "verified_at": iso(method.verified_at),
                    }
                    for method in eligible
                ],
                "scored_at": iso(row.scored_at),
            }
        )
    return out


def _classification_rank(classification: str | None) -> int:
    try:
        return CLASSIFICATION_RANK[ContactClassification(classification or "")]
    except ValueError:
        return -1


def job_detail_payload(db: Session, job: JobOpening) -> dict[str, Any]:
    company = db.get(Company, job.company_id) if job.company_id else None
    data = job_base_payload(db, job, company, include_description=True)
    sources = db.scalars(
        select(JobSource).where(JobSource.job_id == job.id).order_by(JobSource.last_seen_at.desc())
    ).all()
    data["sources"] = [
        {
            "id": str(source.id),
            "provider": source.provider,
            "board": source.board,
            "external_id": source.external_id,
            "url": source.url,
            "apply_url": source.apply_url,
            "title": source.title,
            "company_name": source.company_name,
            "location": source.location,
            "posted_at": iso(source.posted_at),
            "expires_at": iso(source.expires_at),
            "is_active": source.is_active,
            "status": source.status,
            "http_status": source.http_status,
            "missing_polls": source.missing_polls,
            "last_successful_poll_at": iso(source.last_successful_poll_at),
            "first_seen_at": iso(source.first_seen_at),
            "last_seen_at": iso(source.last_seen_at),
        }
        for source in sources
    ]
    match_rows = db.execute(
        select(JobMatch, CandidateProfile.name)
        .join(CandidateProfile, CandidateProfile.id == JobMatch.profile_id)
        .where(JobMatch.job_id == job.id)
        .order_by(JobMatch.score.desc())
    ).all()
    data["matches"] = [job_match_payload(match, name) for match, name in match_rows]
    qualification = None
    if match_rows:
        top_match = match_rows[0][0]
        qualification = {
            "match_id": str(top_match.id),
            "profile_id": str(top_match.profile_id),
            "score": top_match.score,
            "threshold": top_match.threshold,
            "passed_threshold": bool(top_match.passed_threshold),
            "scoring_version": top_match.scoring_version,
            "eligibility_status": top_match.eligibility_status,
            "eligibility_reasons": top_match.eligibility_reasons or [],
            "explanation": top_match.explanation or {},
            "skip_reason": top_match.skip_reason,
            "hard_blockers": (top_match.explanation or {}).get("hard_blockers") or [],
            "recommended_cv": (
                cv_payload(db.get(CandidateCV, top_match.recommended_cv_id))
                if top_match.recommended_cv_id
                else None
            ),
            "scored_at": iso(top_match.scored_at),
            "qualified_at": iso(top_match.qualified_at),
        }
    data["qualification"] = qualification
    from app.services.job_lifecycle import lifecycle_rows, provenance_rows

    data["provenance"] = [
        {
            "id": str(row.id),
            "field": row.field,
            "value_summary": row.value_summary,
            "source_id": str(row.source_id) if row.source_id else None,
            "source_url": row.source_url,
            "extractor": row.extractor,
            "confidence": row.confidence,
            "observed_at": iso(row.observed_at),
        }
        for row in provenance_rows(db, job.id)
    ]
    data["lifecycle"] = [
        {
            "id": str(row.id),
            "event": row.event,
            "source_id": str(row.source_id) if row.source_id else None,
            "detail": row.detail,
            "actor": row.actor,
            "observed_at": iso(row.observed_at),
        }
        for row in lifecycle_rows(db, job.id)
    ]
    if job.repost_of_id:
        prior = db.get(JobOpening, job.repost_of_id)
        data["repost_of"] = (
            {"id": str(prior.id), "title": prior.title, "url": prior.url} if prior else None
        )
    else:
        data["repost_of"] = None
    tailored_rows = db.scalars(
        select(JobCV).where(JobCV.job_id == job.id).order_by(JobCV.generated_at.desc())
    ).all()
    data["tailored_cvs"] = [job_cv_payload(cv) for cv in tailored_rows]
    data["contacts"] = job_contacts_payload(db, job)
    app_rows = db.scalars(
        select(JobApplication)
        .where(JobApplication.job_id == job.id)
        .order_by(JobApplication.created_at.asc())
    ).all()
    data["applications"] = [application_payload(db, app) for app in app_rows]
    return data


def job_matches_payload(
    db: Session, job: JobOpening, *, profile_id: Any | None = None
) -> list[dict[str, Any]]:
    stmt = (
        select(JobMatch, CandidateProfile.name)
        .join(CandidateProfile, CandidateProfile.id == JobMatch.profile_id)
        .where(JobMatch.job_id == job.id)
    )
    if profile_id is not None:
        stmt = stmt.where(JobMatch.profile_id == profile_id)
    rows = db.execute(stmt.order_by(JobMatch.score.desc())).all()
    return [job_match_payload(match, name) for match, name in rows]


def application_event_payload(event: ApplicationEvent) -> dict[str, Any]:
    return {
        "id": str(event.id),
        "application_id": str(event.application_id),
        "kind": event.kind,
        "from_status": event.from_status,
        "to_status": event.to_status,
        "note": event.note,
        "payload": event.payload,
        "occurred_at": iso(event.occurred_at),
        "created_by": event.created_by,
        "actor_type": event.actor_type,
        "actor_id": event.actor_id,
        "created_at": iso(event.created_at),
    }


def application_contact_payload(contact: ApplicationContact, person: Person | None = None) -> dict:
    return {
        "id": str(contact.id),
        "application_id": str(contact.application_id),
        "person_id": str(contact.person_id),
        "person_name": person.full_name if person else None,
        "job_contact_id": str(contact.job_contact_id) if contact.job_contact_id else None,
        "role_type": contact.role_type,
        "channel": contact.channel,
        "status": contact.status,
        "draft_text": contact.draft_text,
        "notes": contact.notes,
        "contacted_at": iso(contact.contacted_at),
        "follow_up_at": iso(contact.follow_up_at),
        "created_at": iso(contact.created_at),
        "updated_at": iso(contact.updated_at),
    }


def application_payload(
    db: Session, application: JobApplication, *, include_history: bool = False
) -> dict[str, Any]:
    job = db.get(JobOpening, application.job_id)
    company = db.get(Company, job.company_id) if job and job.company_id else None
    cv = db.get(CandidateCV, application.cv_id) if application.cv_id else None
    match = None
    if application.profile_id is not None:
        match = db.scalar(
            select(JobMatch).where(
                JobMatch.job_id == application.job_id,
                JobMatch.profile_id == application.profile_id,
            )
        )
    data: dict[str, Any] = {
        "id": str(application.id),
        "job_id": str(application.job_id),
        "job_title": job.title if job else None,
        "company_id": str(job.company_id) if job else None,
        "company_name": company.name if company else None,
        "company_domain": company.domain if company else None,
        "location": job.location if job else None,
        "workplace_type": job.workplace_type if job else None,
        "job_url": job.url if job else None,
        "job_is_active": job.is_active if job else None,
        "job_status": job.status if job else None,
        "provider": job.provider if job else None,
        "board": job.board if job else None,
        "profile_id": str(application.profile_id) if application.profile_id else None,
        "cv_id": str(application.cv_id) if application.cv_id else None,
        "cv": cv_payload(cv),
        "status": application.status,
        "notes": application.notes,
        "follow_up_at": iso(application.follow_up_at),
        "applied_at": iso(application.applied_at),
        "interview_at": iso(application.interview_at),
        "last_contact_at": iso(application.last_contact_at),
        "closed_at": iso(application.closed_at),
        "created_by": application.created_by,
        "created_at": iso(application.created_at),
        "updated_at": iso(application.updated_at),
        "approval_status": application.approval_status,
        "score": match.score if match else None,
        "eligibility_status": match.eligibility_status if match else None,
        "passed_threshold": bool(match.passed_threshold) if match else None,
        "skip_reason": match.skip_reason if match else None,
        "qualified_at": iso(match.qualified_at) if match else None,
        "recommended_cv": (
            cv_payload(db.get(CandidateCV, match.recommended_cv_id))
            if match and match.recommended_cv_id
            else None
        ),
        "decision_reason": application.decision_reason,
        "blocked_reason": application.blocked_reason,
        "manual_handoff_reason": application.manual_handoff_reason,
        "approved_by": application.approved_by,
        "approved_at": iso(application.approved_at),
        "decision_by": application.decision_by,
        "decided_at": iso(application.decided_at),
        "decision_locked": bool(application.decision_locked),
        "mode_at_submission": application.mode_at_submission,
        "submission_fingerprint": application.submission_fingerprint,
        "next_action_at": iso(application.next_action_at),
        "submission_status": application.submission_status,
        "submission_channel": application.submission_channel,
        "submission_confirmation_ref": application.submission_confirmation_ref,
        "submission_note": application.submission_note,
        "submitted_at": iso(application.submitted_at),
        "approved_package_id": (
            str(application.approved_package_id) if application.approved_package_id else None
        ),
        "match": (
            {
                "id": str(match.id),
                "score": match.score,
                "threshold": match.threshold,
                "passed_threshold": bool(match.passed_threshold),
                "scoring_version": match.scoring_version,
                "eligibility_status": match.eligibility_status,
                "eligibility_reasons": match.eligibility_reasons or [],
                "explanation": match.explanation or {},
                "skip_reason": match.skip_reason,
                "hard_blockers": (match.explanation or {}).get("hard_blockers") or [],
                "matching_skills": match.matching_skills or [],
                "missing_skills": match.missing_skills or [],
                "disqualifiers": match.disqualifiers or [],
                "reasons": match.reasons or [],
                "recommended_cv_id": (
                    str(match.recommended_cv_id) if match.recommended_cv_id else None
                ),
                "recommended_cv": (
                    cv_payload(db.get(CandidateCV, match.recommended_cv_id))
                    if match.recommended_cv_id
                    else None
                ),
                "scored_at": iso(match.scored_at),
            }
            if match
            else None
        ),
    }
    if include_history:
        events = db.scalars(
            select(ApplicationEvent)
            .where(ApplicationEvent.application_id == application.id)
            .order_by(ApplicationEvent.occurred_at.asc(), ApplicationEvent.created_at.asc())
        ).all()
        contacts = db.scalars(
            select(ApplicationContact)
            .where(ApplicationContact.application_id == application.id)
            .order_by(ApplicationContact.created_at.asc())
        ).all()
        data["events"] = [application_event_payload(event) for event in events]
        data["contacts"] = [
            application_contact_payload(contact, db.get(Person, contact.person_id))
            for contact in contacts
        ]
    return data


JobSortKey = Literal["role", "location", "board", "skills", "salary", "posted", "score"]
SortOrder = Literal["asc", "desc"]

JOB_SORT_DEFAULT_ORDER: dict[JobSortKey, SortOrder] = {
    "role": "asc",
    "location": "asc",
    "board": "asc",
    "skills": "asc",
    "salary": "desc",
    "posted": "desc",
    "score": "desc",
}


def _lower_text(expr: Any) -> Any:
    return func.lower(func.nullif(func.trim(expr), ""))


def _job_sort_expressions(sort: str, order: str | None) -> list[Any]:
    """Primary + deterministic tie-breakers for the job list sort columns."""
    key = sort if sort in JOB_SORT_DEFAULT_ORDER else "score"
    direction = order if order in {"asc", "desc"} else JOB_SORT_DEFAULT_ORDER[key]
    descending = direction == "desc"

    if key == "role":
        primary = _lower_text(JobOpening.title)
        ties = [
            _lower_text(Company.name).asc().nulls_last(),
            JobOpening.title.asc(),
            JobOpening.id.asc(),
        ]
    elif key == "location":
        location_text = func.coalesce(
            func.nullif(func.trim(JobOpening.location_city), ""),
            func.nullif(func.trim(JobOpening.location_country), ""),
            func.nullif(func.trim(JobOpening.location), ""),
        )
        primary = func.lower(location_text)
        ties = [
            _lower_text(JobOpening.location_country).asc().nulls_last(),
            _lower_text(JobOpening.title).asc().nulls_last(),
            JobOpening.id.asc(),
        ]
    elif key == "board":
        board_text = func.coalesce(
            func.nullif(func.trim(JobOpening.board), ""),
            func.nullif(func.trim(JobOpening.provider), ""),
            func.nullif(func.trim(JobOpening.source), ""),
            "direct",
        )
        primary = func.lower(board_text)
        ties = [
            _lower_text(JobOpening.provider).asc().nulls_last(),
            _lower_text(JobOpening.title).asc().nulls_last(),
            JobOpening.id.asc(),
        ]
    elif key == "skills":
        first_skill = JobOpening.skills[0].as_string()
        primary = func.lower(func.nullif(func.trim(first_skill), ""))
        ties = [
            _lower_text(JobOpening.title).asc().nulls_last(),
            JobOpening.id.asc(),
        ]
    elif key == "salary":
        primary = func.coalesce(JobOpening.salary_max, JobOpening.salary_min)
        ties = [
            func.coalesce(JobOpening.salary_min, JobOpening.salary_max).desc().nulls_last(),
            _lower_text(JobOpening.title).asc().nulls_last(),
            JobOpening.id.asc(),
        ]
    elif key == "posted":
        primary = JobOpening.posted_at
        ties = [
            JobOpening.relevance_score.desc().nulls_last(),
            JobOpening.last_seen_at.desc().nulls_last(),
            JobOpening.id.asc(),
        ]
    else:
        primary = JobOpening.relevance_score
        if not descending:
            ties = [
                JobOpening.last_seen_at.desc().nulls_last(),
                JobOpening.created_at.desc().nulls_last(),
                JobOpening.title.asc(),
                JobOpening.id.asc(),
            ]
        else:
            # Preserve the original default ordering for score-descending lists.
            return [
                primary.desc().nulls_last(),
                JobOpening.last_seen_at.desc().nulls_last(),
                JobOpening.created_at.desc().nulls_last(),
            ]

    ordered = primary.desc() if descending else primary.asc()
    return [ordered.nulls_last(), *ties]


def search_job_openings(
    db: Session,
    *,
    query: str = "",
    company: str = "",
    city: str = "",
    provider: str = "",
    board: str = "",
    workplace_type: str = "",
    min_score: float | None = None,
    active: bool | None = True,
    profile_id: Any | None = None,
    sort: str = "score",
    order: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> tuple[list[tuple[JobOpening, Company | None]], int]:
    stmt = select(JobOpening, Company).join(
        Company, Company.id == JobOpening.company_id, isouter=True
    )
    if query:
        like = f"%{query.strip()}%"
        stmt = stmt.where(
            or_(
                JobOpening.title.ilike(like),
                JobOpening.description.ilike(like),
                JobOpening.location.ilike(like),
                Company.name.ilike(like),
                Company.domain.ilike(like),
            )
        )
    if company:
        like = f"%{company.strip()}%"
        stmt = stmt.where(or_(Company.name.ilike(like), Company.domain.ilike(like)))
    if city:
        like = f"%{city.strip()}%"
        stmt = stmt.where(
            or_(JobOpening.location_city.ilike(like), JobOpening.location.ilike(like))
        )
    if provider:
        stmt = stmt.where(JobOpening.provider == provider.strip().lower())
    if board:
        stmt = stmt.where(JobOpening.board == board.strip().lower())
    if workplace_type:
        stmt = stmt.where(JobOpening.workplace_type == workplace_type.strip().lower())
    if active is not None:
        stmt = stmt.where(JobOpening.is_active.is_(active))
    if profile_id is not None:
        stmt = stmt.join(
            JobMatch,
            (JobMatch.job_id == JobOpening.id) & (JobMatch.profile_id == profile_id),
        )
        if min_score is not None:
            stmt = stmt.where(JobMatch.score >= float(min_score))
    elif min_score is not None:
        stmt = stmt.where(JobOpening.relevance_score >= float(min_score))
    total_stmt = select(func.count()).select_from(stmt.order_by(None).subquery())
    total = int(db.scalar(total_stmt) or 0)
    rows = db.execute(
        stmt.order_by(*_job_sort_expressions(sort, order))
        .limit(max(1, min(200, int(limit))))
        .offset(max(0, int(offset)))
    ).all()
    return [(job, company) for job, company in rows], total



# ---------------------------------------------------------------------------
# POC platform presenters: approval queue, schedules, health, logs
# ---------------------------------------------------------------------------


def schedule_payload(schedule: Schedule, active_run: DiscoveryRun | None = None) -> dict[str, Any]:
    return {
        "id": str(schedule.id),
        "name": schedule.name,
        "kind": schedule.kind,
        "timezone": schedule.timezone,
        "recurrence": schedule.recurrence or {},
        "enabled": bool(schedule.enabled),
        "paused_at": iso(schedule.paused_at),
        "next_run_at": iso(schedule.next_run_at),
        "last_run_at": iso(schedule.last_run_at),
        "config": schedule.config or {},
        "created_by": schedule.created_by,
        "updated_by": schedule.updated_by,
        "created_at": iso(schedule.created_at),
        "updated_at": iso(schedule.updated_at),
        "active_run": (
            {
                "id": str(active_run.id),
                "status": active_run.status,
                "stage": active_run.stage,
                "started_at": iso(active_run.started_at),
            }
            if active_run is not None
            else None
        ),
    }


def watchlist_payload(
    row: CompanyWatchlist,
    company: Company | None,
    *,
    active_jobs: int | None = None,
) -> dict[str, Any]:
    return {
        "id": str(row.id),
        "company_id": str(row.company_id),
        "company_name": company.name if company else None,
        "company_domain": company.domain if company else None,
        "careers_url": company.careers_url if company else None,
        "hq_city": company.hq_city if company else None,
        "hq_country": company.hq_country if company else None,
        "priority": row.priority,
        "enabled": bool(row.enabled),
        "check_interval_minutes": int(row.check_interval_minutes or 60),
        "last_checked_at": iso(row.last_checked_at),
        "active_jobs": active_jobs,
        "created_at": iso(row.created_at),
        "updated_at": iso(row.updated_at),
    }


def audit_event_payload(event: AuditEvent) -> dict[str, Any]:
    return {
        "id": str(event.id),
        "actor_type": event.actor_type,
        "actor_id": event.actor_id,
        "action": event.action,
        "entity_type": event.entity_type,
        "entity_id": event.entity_id,
        "payload": event.payload or {},
        "created_at": iso(event.created_at),
    }


def execution_log_payload(task: DiscoveryTask, run: DiscoveryRun | None) -> dict[str, Any]:
    return {
        "id": str(task.id),
        "run_id": str(task.run_id),
        "run_kind": run.run_kind if run else None,
        "run_status": run.status if run else None,
        "run_error": run.error if run else None,
        "triggered_by": run.triggered_by if run else None,
        "schedule_id": str(run.schedule_id) if run and run.schedule_id else None,
        "stage": task.stage,
        "task_type": task.task_type,
        "company_id": str(task.company_id) if task.company_id else None,
        "status": task.status,
        "attempts": task.attempts,
        "max_attempts": task.max_attempts,
        "error": task.error,
        "result": task.result,
        "payload": task.payload or {},
        "created_at": iso(task.created_at),
        "started_at": iso(task.started_at),
        "finished_at": iso(task.finished_at),
        "available_at": iso(task.available_at),
    }


APPROVAL_SORTS = ("score", "qualified_at", "created_at", "updated_at", "company", "title")


def search_approval_queue(
    db: Session,
    *,
    q: str | None = None,
    state: list[str] | None = None,
    min_score: float | None = None,
    max_score: float | None = None,
    eligibility: list[str] | None = None,
    source: str | None = None,
    location: str | None = None,
    company: str | None = None,
    profile_id: Any | None = None,
    date_from: datetime | None = None,
    date_to: datetime | None = None,
    sort: str = "score",
    order: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> tuple[list[tuple[JobApplication, JobMatch | None]], int, dict[str, int]]:
    """Filtered, deterministically sorted approval queue query."""
    from app.services.approval_queue import APPROVAL_STATUSES

    def _joins(stmt: Any) -> Any:
        return (
            stmt.select_from(JobApplication)
            .join(JobOpening, JobOpening.id == JobApplication.job_id)
            .outerjoin(Company, Company.id == JobOpening.company_id)
            .outerjoin(
                JobMatch,
                and_(
                    JobMatch.job_id == JobApplication.job_id,
                    JobMatch.profile_id == JobApplication.profile_id,
                ),
            )
        )

    filters: list[Any] = []
    state_filters: list[Any] = []
    if q and q.strip():
        like = f"%{q.strip()}%"
        filters.append(
            or_(
                JobOpening.title.ilike(like),
                Company.name.ilike(like),
                JobOpening.location.ilike(like),
                JobOpening.location_city.ilike(like),
            )
        )
    if state:
        state_filters.append(JobApplication.approval_status.in_(state))
    if min_score is not None:
        filters.append(JobMatch.score >= float(min_score))
    if max_score is not None:
        filters.append(JobMatch.score <= float(max_score))
    if eligibility:
        filters.append(JobMatch.eligibility_status.in_(eligibility))
    if source:
        text = source.strip().lower()
        filters.append(
            or_(
                func.lower(JobOpening.provider) == text,
                func.lower(JobOpening.board) == text,
                func.lower(JobOpening.source) == text,
            )
        )
    if location:
        like = f"%{location.strip()}%"
        filters.append(
            or_(
                JobOpening.location_city.ilike(like),
                JobOpening.location.ilike(like),
                JobOpening.location_country.ilike(like),
            )
        )
    if company:
        like = f"%{company.strip()}%"
        filters.append(or_(Company.name.ilike(like), Company.domain.ilike(like)))
    if profile_id is not None:
        filters.append(JobApplication.profile_id == profile_id)
    if date_from is not None:
        filters.append(JobApplication.created_at >= date_from)
    if date_to is not None:
        filters.append(JobApplication.created_at <= date_to)

    all_filters = [*filters, *state_filters]
    base = _joins(select(JobApplication, JobMatch))
    for condition in all_filters:
        base = base.where(condition)

    count_stmt = _joins(select(func.count(JobApplication.id)))
    for condition in all_filters:
        count_stmt = count_stmt.where(condition)
    total = int(db.scalar(count_stmt) or 0)

    counts: dict[str, int] = {status: 0 for status in APPROVAL_STATUSES}
    counts_stmt = _joins(
        select(JobApplication.approval_status, func.count(JobApplication.id))
    )
    for condition in filters:
        counts_stmt = counts_stmt.where(condition)
    counts_stmt = counts_stmt.group_by(JobApplication.approval_status)
    for status_value, count in db.execute(counts_stmt).all():
        key = str(status_value or "qualified")
        counts[key] = counts.get(key, 0) + int(count or 0)

    sort_key = sort if sort in APPROVAL_SORTS else "score"
    default_direction = "asc" if sort_key in {"company", "title"} else "desc"
    direction = order if order in {"asc", "desc"} else default_direction
    descending = direction == "desc"
    if sort_key == "score":
        primary = JobMatch.score
    elif sort_key == "qualified_at":
        primary = JobMatch.qualified_at
    elif sort_key == "created_at":
        primary = JobApplication.created_at
    elif sort_key == "updated_at":
        primary = JobApplication.updated_at
    elif sort_key == "company":
        primary = _lower_text(Company.name)
    else:
        primary = _lower_text(JobOpening.title)
    ordered = primary.desc() if descending else primary.asc()
    order_by = [
        ordered.nulls_last(),
        JobMatch.score.desc().nulls_last(),
        JobApplication.updated_at.desc().nulls_last(),
        JobApplication.id.asc(),
    ]
    rows = db.execute(
        base.order_by(*order_by).limit(max(1, min(200, int(limit)))).offset(max(0, int(offset)))
    ).all()
    return [(app, match) for app, match in rows], total, counts



def approval_queue_row(
    db: Session, application: JobApplication, match: JobMatch | None
) -> dict[str, Any]:
    """Row payload for the approval queue list."""
    row = application_payload(db, application)
    profile = (
        db.get(CandidateProfile, application.profile_id)
        if application.profile_id is not None
        else None
    )
    latest = db.scalar(
        select(ApplicationEvent)
        .where(ApplicationEvent.application_id == application.id)
        .order_by(ApplicationEvent.occurred_at.desc(), ApplicationEvent.created_at.desc())
        .limit(1)
    )
    job = db.get(JobOpening, application.job_id)
    row.update(
        {
            "profile_name": profile.name if profile else None,
            "latest_event": application_event_payload(latest) if latest else None,
            "job_status": job.status if job else None,
            "job_is_active": bool(job.is_active) if job else None,
            "job_description_insufficient": bool(job.description_insufficient) if job else None,
            "source": (
                (job.board or job.provider or job.source) if job else None
            ),
            "decision_locked": bool(application.decision_locked),
            "eligibility_reasons": (
                (match.eligibility_reasons or []) if match else []
            ),
        }
    )
    return row
