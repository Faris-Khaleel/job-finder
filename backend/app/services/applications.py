"""Application lifecycle, outreach tracking and approved-only job export.

Nothing in this module sends an email, submits an application or contacts a
person. It records manual actions, validates status transitions, appends an
audit event for every change and refuses duplicate applications or outreach.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.enums import ApplicationStatus
from app.models import (
    ApplicationContact,
    ApplicationEvent,
    CandidateCV,
    Company,
    ContactMethod,
    JobApplication,
    JobContact,
    JobMatch,
    JobOpening,
    JobSource,
    Person,
)
from app.services.job_contacts import eligible_email_methods, is_exportable_contact
from app.services.suppression import (
    email_suppressed,
    person_suppression_reason,
)

_UNSET = object()

ALLOWED_TRANSITIONS: dict[ApplicationStatus, set[ApplicationStatus]] = {
    ApplicationStatus.DISCOVERED: {
        ApplicationStatus.SHORTLISTED,
        ApplicationStatus.NOT_RELEVANT,
        ApplicationStatus.READY_TO_APPLY,
        ApplicationStatus.APPLIED,
        ApplicationStatus.CLOSED,
        ApplicationStatus.EXPIRED,
    },
    ApplicationStatus.SHORTLISTED: {
        ApplicationStatus.NOT_RELEVANT,
        ApplicationStatus.READY_TO_APPLY,
        ApplicationStatus.APPLIED,
        ApplicationStatus.CLOSED,
        ApplicationStatus.EXPIRED,
    },
    ApplicationStatus.NOT_RELEVANT: {
        ApplicationStatus.SHORTLISTED,
        ApplicationStatus.CLOSED,
    },
    ApplicationStatus.READY_TO_APPLY: {
        ApplicationStatus.SHORTLISTED,
        ApplicationStatus.NOT_RELEVANT,
        ApplicationStatus.APPLIED,
        ApplicationStatus.CLOSED,
        ApplicationStatus.EXPIRED,
    },
    ApplicationStatus.APPLIED: {
        ApplicationStatus.CONTACTED_RECRUITER,
        ApplicationStatus.FOLLOW_UP_REQUIRED,
        ApplicationStatus.INTERVIEW_SCHEDULED,
        ApplicationStatus.REJECTED,
        ApplicationStatus.OFFER_RECEIVED,
        ApplicationStatus.CLOSED,
        ApplicationStatus.EXPIRED,
    },
    ApplicationStatus.CONTACTED_RECRUITER: {
        ApplicationStatus.FOLLOW_UP_REQUIRED,
        ApplicationStatus.INTERVIEW_SCHEDULED,
        ApplicationStatus.REJECTED,
        ApplicationStatus.OFFER_RECEIVED,
        ApplicationStatus.CLOSED,
        ApplicationStatus.EXPIRED,
    },
    ApplicationStatus.FOLLOW_UP_REQUIRED: {
        ApplicationStatus.CONTACTED_RECRUITER,
        ApplicationStatus.INTERVIEW_SCHEDULED,
        ApplicationStatus.REJECTED,
        ApplicationStatus.OFFER_RECEIVED,
        ApplicationStatus.CLOSED,
        ApplicationStatus.EXPIRED,
    },
    ApplicationStatus.INTERVIEW_SCHEDULED: {
        ApplicationStatus.FOLLOW_UP_REQUIRED,
        ApplicationStatus.REJECTED,
        ApplicationStatus.OFFER_RECEIVED,
        ApplicationStatus.CLOSED,
    },
    ApplicationStatus.REJECTED: {ApplicationStatus.CLOSED},
    ApplicationStatus.OFFER_RECEIVED: {ApplicationStatus.CLOSED},
    ApplicationStatus.CLOSED: {ApplicationStatus.SHORTLISTED},
    ApplicationStatus.EXPIRED: {ApplicationStatus.SHORTLISTED, ApplicationStatus.CLOSED},
}

TERMINAL_STATUSES = {
    ApplicationStatus.REJECTED,
    ApplicationStatus.CLOSED,
    ApplicationStatus.EXPIRED,
}

FOLLOWUP_EXCLUDED_STATUSES = {
    ApplicationStatus.NOT_RELEVANT,
    ApplicationStatus.REJECTED,
    ApplicationStatus.OFFER_RECEIVED,
    ApplicationStatus.CLOSED,
    ApplicationStatus.EXPIRED,
}

EXPORTABLE_PIPELINE_STATUSES = {
    ApplicationStatus.SHORTLISTED,
    ApplicationStatus.READY_TO_APPLY,
    ApplicationStatus.APPLIED,
    ApplicationStatus.CONTACTED_RECRUITER,
    ApplicationStatus.FOLLOW_UP_REQUIRED,
    ApplicationStatus.INTERVIEW_SCHEDULED,
    ApplicationStatus.OFFER_RECEIVED,
}

CONTACT_STATUSES = {"planned", "contacted", "responded", "bounced", "skipped"}
CONTACT_TRANSITIONS: dict[str, set[str]] = {
    "planned": {"contacted", "skipped"},
    "skipped": {"planned"},
    "contacted": {"responded", "bounced"},
    "responded": set(),
    "bounced": {"planned"},
}


class ApplicationError(ValueError):
    """Base error for application lifecycle and outreach rules."""


class ApplicationStatusError(ApplicationError):
    """Unknown status string."""


class InvalidTransitionError(ApplicationError):
    """Status transition is not allowed from the current state."""


class DuplicateApplicationError(ApplicationError):
    """An application already exists for this job."""


class DuplicateOutreachError(ApplicationError):
    """A contact record already exists for this application/person/channel."""


class OutreachNotAllowedError(ApplicationError):
    """The person/contact method is not allowed for outreach."""


def normalize_application_status(value: ApplicationStatus | str) -> ApplicationStatus:
    if isinstance(value, ApplicationStatus):
        return value
    try:
        return ApplicationStatus(str(value).strip().lower())
    except ValueError as exc:
        allowed = ", ".join(status.value for status in ApplicationStatus)
        raise ApplicationStatusError(f"unknown application status '{value}' ({allowed})") from exc


def _aware(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def _timestamp(occurred_at: datetime | None) -> datetime:
    return _aware(occurred_at) or datetime.now(UTC)


def _job_company(db: Session, application: JobApplication) -> Company | None:
    job = db.get(JobOpening, application.job_id)
    if job is None:
        return None
    return db.get(Company, job.company_id)


def _resolve_cv_for_profile(
    db: Session,
    job_id: uuid.UUID,
    profile_id: uuid.UUID | None,
    cv: CandidateCV | uuid.UUID | None,
) -> CandidateCV | None:
    if isinstance(cv, CandidateCV):
        resolved = cv
    elif cv is not None:
        resolved = db.get(CandidateCV, cv)
        if resolved is None:
            raise ApplicationError("CV not found")
    elif profile_id is not None:
        match = db.scalar(
            select(JobMatch).where(JobMatch.job_id == job_id, JobMatch.profile_id == profile_id)
        )
        resolved = (
            db.get(CandidateCV, match.recommended_cv_id)
            if match and match.recommended_cv_id
            else None
        )
    else:
        resolved = None
    if resolved is not None and profile_id is not None and resolved.profile_id != profile_id:
        raise ApplicationError("CV does not belong to the selected candidate profile")
    return resolved


def _add_event(
    db: Session,
    application: JobApplication,
    *,
    kind: str,
    note: str | None = None,
    from_status: str | None = None,
    to_status: str | None = None,
    payload: dict[str, Any] | None = None,
    created_by: str = "operator",
    occurred_at: datetime | None = None,
    actor_type: str = "human",
    actor_id: str | None = None,
) -> ApplicationEvent:
    event = ApplicationEvent(
        application_id=application.id,
        kind=kind,
        from_status=from_status,
        to_status=to_status,
        note=note,
        payload=payload,
        occurred_at=_timestamp(occurred_at),
        created_by=created_by,
        actor_type=actor_type,
        actor_id=actor_id or created_by,
    )
    db.add(event)
    db.flush()
    return event


def add_application_note(
    db: Session,
    application: JobApplication,
    note: str,
    *,
    created_by: str = "operator",
    occurred_at: datetime | None = None,
) -> ApplicationEvent:
    return _add_event(
        db,
        application,
        kind="note",
        note=note,
        to_status=application.status,
        created_by=created_by,
        occurred_at=occurred_at,
    )


def create_application(
    db: Session,
    *,
    job: JobOpening,
    profile_id: uuid.UUID | None = None,
    cv: CandidateCV | uuid.UUID | None = None,
    status: ApplicationStatus | str = ApplicationStatus.DISCOVERED,
    notes: str | None = None,
    follow_up_at: datetime | None = None,
    applied_at: datetime | None = None,
    interview_at: datetime | None = None,
    created_by: str = "operator",
    occurred_at: datetime | None = None,
    approval_status: str | None = None,
    actor_type: str = "human",
) -> JobApplication:
    """Create the single application row allowed for a job."""
    existing = db.scalar(select(JobApplication).where(JobApplication.job_id == job.id))
    if existing is not None:
        raise DuplicateApplicationError(
            f"application {existing.id} already exists for job {job.id}"
        )
    normalized = normalize_application_status(status)
    resolved_cv = _resolve_cv_for_profile(db, job.id, profile_id, cv)
    at = _timestamp(occurred_at)
    app = JobApplication(
        job_id=job.id,
        profile_id=profile_id,
        cv_id=resolved_cv.id if resolved_cv else None,
        status=normalized.value,
        notes=notes,
        follow_up_at=_aware(follow_up_at),
        applied_at=(
            _aware(applied_at)
            if applied_at
            else (at if normalized == ApplicationStatus.APPLIED else None)
        ),
        interview_at=_aware(interview_at),
        created_by=created_by,
        approval_status=approval_status or "qualified",
    )
    if normalized in TERMINAL_STATUSES:
        app.closed_at = at
    if normalized == ApplicationStatus.CONTACTED_RECRUITER:
        app.last_contact_at = at
    db.add(app)
    db.flush()
    _add_event(
        db,
        app,
        kind="created",
        note=notes,
        to_status=normalized.value,
        payload={
            "job_id": str(job.id),
            "profile_id": str(profile_id) if profile_id else None,
            "cv_id": str(resolved_cv.id) if resolved_cv else None,
            "cv_name": resolved_cv.name if resolved_cv else None,
            "cv_version": resolved_cv.version if resolved_cv else None,
            "approval_status": app.approval_status,
        },
        created_by=created_by,
        occurred_at=at,
        actor_type=actor_type,
        actor_id=created_by,
    )
    return app


def get_or_create_application(
    db: Session,
    *,
    job: JobOpening,
    profile_id: uuid.UUID | None = None,
    created_by: str = "operator",
) -> tuple[JobApplication, bool]:
    existing = db.scalar(select(JobApplication).where(JobApplication.job_id == job.id))
    if existing is not None:
        return existing, False
    return (
        create_application(db, job=job, profile_id=profile_id, created_by=created_by),
        True,
    )


def _apply_transition_metadata(
    db: Session,
    application: JobApplication,
    new_status: ApplicationStatus,
    at: datetime,
    *,
    follow_up_at: Any = _UNSET,
    interview_at: Any = _UNSET,
    cv: Any = _UNSET,
) -> dict[str, Any]:
    changed: dict[str, Any] = {}
    if follow_up_at is not _UNSET:
        value = _aware(follow_up_at) if follow_up_at is not None else None
        if value != application.follow_up_at:
            application.follow_up_at = value
            changed["follow_up_at"] = value.isoformat() if value else None
    if interview_at is not _UNSET:
        value = _aware(interview_at) if interview_at is not None else None
        if value != application.interview_at:
            application.interview_at = value
            changed["interview_at"] = value.isoformat() if value else None
    if cv is not _UNSET:
        resolved = _resolve_cv_for_profile(db, application.job_id, application.profile_id, cv)
        new_id = resolved.id if resolved else None
        if new_id != application.cv_id:
            application.cv_id = new_id
            changed["cv_id"] = str(new_id) if new_id else None
    previous_status = ApplicationStatus(application.status)
    if new_status == ApplicationStatus.APPLIED and application.applied_at is None:
        application.applied_at = at
        changed["applied_at"] = at.isoformat()
    if new_status == ApplicationStatus.CONTACTED_RECRUITER and previous_status != new_status:
        application.last_contact_at = at
        changed["last_contact_at"] = at.isoformat()
    if new_status in TERMINAL_STATUSES:
        if application.closed_at is None:
            application.closed_at = at
            changed["closed_at"] = at.isoformat()
    elif previous_status in TERMINAL_STATUSES and application.closed_at is not None:
        application.closed_at = None
        changed["closed_at"] = None
    return changed


def transition_application(
    db: Session,
    application: JobApplication,
    new_status: ApplicationStatus | str,
    *,
    note: str | None = None,
    follow_up_at: Any = _UNSET,
    interview_at: Any = _UNSET,
    cv: Any = _UNSET,
    created_by: str = "operator",
    payload: dict[str, Any] | None = None,
    occurred_at: datetime | None = None,
    actor_type: str = "human",
    actor_id: str | None = None,
) -> JobApplication:
    """Validate and apply a status transition, appending an audit event.

    Repeating the current status is idempotent: metadata may update, but no
    duplicate transition event is written unless something actually changed.
    """
    if application.status is None:
        application.status = ApplicationStatus.DISCOVERED.value
    current = normalize_application_status(application.status)
    target = normalize_application_status(new_status)
    at = _timestamp(occurred_at)

    if target != current and target not in ALLOWED_TRANSITIONS[current]:
        allowed = ", ".join(sorted(s.value for s in ALLOWED_TRANSITIONS[current])) or "none"
        raise InvalidTransitionError(
            f"cannot move application from '{current.value}' to '{target.value}' "
            f"(allowed: {allowed})"
        )

    changed = _apply_transition_metadata(
        db,
        application,
        target,
        at,
        follow_up_at=follow_up_at,
        interview_at=interview_at,
        cv=cv,
    )
    if target == current:
        if note or changed:
            application.updated_at = at
            _add_event(
                db,
                application,
                kind="update",
                note=note,
                from_status=current.value,
                to_status=target.value,
                payload={"changes": changed, **(payload or {})},
                created_by=created_by,
                occurred_at=at,
                actor_type=actor_type,
                actor_id=actor_id,
            )
        return application

    application.status = target.value
    application.updated_at = at
    event_payload = dict(payload or {})
    if changed:
        event_payload["changes"] = changed
    _add_event(
        db,
        application,
        kind="status_change",
        note=note,
        from_status=current.value,
        to_status=target.value,
        payload=event_payload or None,
        created_by=created_by,
        occurred_at=at,
        actor_type=actor_type,
        actor_id=actor_id,
    )
    return application


def update_application(
    db: Session,
    application: JobApplication,
    *,
    notes: Any = _UNSET,
    follow_up_at: Any = _UNSET,
    cv: Any = _UNSET,
    note: str | None = None,
    created_by: str = "operator",
    occurred_at: datetime | None = None,
) -> JobApplication:
    at = _timestamp(occurred_at)
    changed: dict[str, Any] = {}
    if notes is not _UNSET and notes != application.notes:
        application.notes = notes
        changed["notes"] = notes
    if follow_up_at is not _UNSET:
        value = _aware(follow_up_at) if follow_up_at is not None else None
        if value != application.follow_up_at:
            application.follow_up_at = value
            changed["follow_up_at"] = value.isoformat() if value else None
    if cv is not _UNSET:
        resolved = _resolve_cv_for_profile(db, application.job_id, application.profile_id, cv)
        new_id = resolved.id if resolved else None
        if new_id != application.cv_id:
            application.cv_id = new_id
            changed["cv_id"] = str(new_id) if new_id else None
    if not changed and not note:
        return application
    application.updated_at = at
    db.flush()
    _add_event(
        db,
        application,
        kind="note" if note and not changed else "update",
        note=note,
        to_status=application.status,
        payload={"changes": changed} if changed else None,
        created_by=created_by,
        occurred_at=at,
    )
    return application


def _validate_outreach_person(
    db: Session,
    person: Person,
    company: Company | None,
    *,
    require_approved: bool = True,
) -> None:
    if person.suppressed:
        raise OutreachNotAllowedError(f"person {person.full_name} is suppressed")
    reason = person_suppression_reason(db, person, company=company)
    if reason is not None:
        raise OutreachNotAllowedError(f"outreach blocked: {reason}")
    if require_approved and (
        person.review_status != "approved" or person.outreach_status != "approved"
    ):
        raise OutreachNotAllowedError(
            "person must be reviewed and approved for outreach before contact is logged"
        )


def _validate_email_method(
    db: Session,
    application: JobApplication,
    person: Person,
    company: Company | None,
    method: ContactMethod | None,
    *,
    require_method: bool,
) -> ContactMethod | None:
    if method is None:
        if require_method:
            eligible = eligible_email_methods(db, person, company=company, require_approved=True)
            if not eligible:
                raise OutreachNotAllowedError(
                    "no approved exportable email on file for this person"
                )
            return eligible[0]
        return None
    if method.person_id != person.id:
        raise ApplicationError("contact method does not belong to this person")
    if method.type != "email":
        raise ApplicationError("email channel requires an email contact method")
    if not is_exportable_contact(method):
        raise OutreachNotAllowedError(
            "inferred or non-exportable email methods cannot be used for outreach"
        )
    if email_suppressed(db, method.value, company=company):
        raise OutreachNotAllowedError("email is on the suppression list")
    return method


def record_application_contact(
    db: Session,
    application: JobApplication,
    person: Person,
    *,
    channel: str = "email",
    contact_method: ContactMethod | uuid.UUID | None = None,
    status: str = "planned",
    notes: str | None = None,
    draft_text: str | None = None,
    job_contact: JobContact | uuid.UUID | None = None,
    follow_up_at: datetime | None = None,
    created_by: str = "operator",
    occurred_at: datetime | None = None,
) -> ApplicationContact:
    """Record a planned or completed manual outreach action.

    Never sends anything. Duplicate (application, person, channel) rows are
    refused, and inferred/suppressed addresses can never be marked contacted.
    """
    status = status.strip().lower()
    if status not in CONTACT_STATUSES:
        raise ApplicationError(f"unknown contact status '{status}'")
    channel = channel.strip().lower()
    existing = db.scalar(
        select(ApplicationContact).where(
            ApplicationContact.application_id == application.id,
            ApplicationContact.person_id == person.id,
            ApplicationContact.channel == channel,
        )
    )
    if existing is not None:
        raise DuplicateOutreachError(
            f"contact already recorded for person {person.id} via {channel}"
        )
    company = _job_company(db, application)
    _validate_outreach_person(db, person, company, require_approved=(status == "contacted"))
    method: ContactMethod | None
    if isinstance(contact_method, uuid.UUID):
        method = db.get(ContactMethod, contact_method)
        if method is None:
            raise ApplicationError("contact method not found")
    else:
        method = contact_method
    if contact_method is None and channel != "email":
        method = None
    resolved_method = (
        _validate_email_method(
            db,
            application,
            person,
            company,
            method,
            require_method=(channel == "email" and status == "contacted"),
        )
        if channel == "email"
        else None
    )
    if channel != "email" and method is not None:
        raise ApplicationError("only email channel accepts a contact method")
    if isinstance(job_contact, uuid.UUID):
        job_contact = db.get(JobContact, job_contact)
    at = _timestamp(occurred_at)
    contact = ApplicationContact(
        application_id=application.id,
        person_id=person.id,
        contact_method_id=resolved_method.id if resolved_method else None,
        job_contact_id=job_contact.id if job_contact else None,
        role_type=job_contact.role_type if job_contact else None,
        channel=channel,
        status=status,
        draft_text=draft_text,
        notes=notes,
        contacted_at=at if status == "contacted" else None,
        follow_up_at=_aware(follow_up_at),
    )
    db.add(contact)
    if status == "contacted":
        application.last_contact_at = at
        application.updated_at = at
    db.flush()
    _add_event(
        db,
        application,
        kind="contact_logged" if status == "contacted" else "contact_planned",
        note=notes,
        to_status=application.status,
        payload={
            "contact_id": str(contact.id),
            "person_id": str(person.id),
            "person_name": person.full_name,
            "channel": channel,
            "status": status,
            "contact_method_id": str(resolved_method.id) if resolved_method else None,
            "email_classification": resolved_method.classification if resolved_method else None,
        },
        created_by=created_by,
        occurred_at=at,
    )
    return contact


def update_application_contact(
    db: Session,
    contact: ApplicationContact,
    new_status: str,
    *,
    notes: Any = _UNSET,
    follow_up_at: Any = _UNSET,
    created_by: str = "operator",
    occurred_at: datetime | None = None,
) -> ApplicationContact:
    new_status = new_status.strip().lower()
    if new_status not in CONTACT_STATUSES:
        raise ApplicationError(f"unknown contact status '{new_status}'")
    current = contact.status or "planned"
    if new_status != current and new_status not in CONTACT_TRANSITIONS.get(current, set()):
        raise InvalidTransitionError(f"cannot move contact from '{current}' to '{new_status}'")
    application = db.get(JobApplication, contact.application_id)
    person = db.get(Person, contact.person_id)
    if application is None or person is None:
        raise ApplicationError("application or person for contact not found")
    company = _job_company(db, application)
    at = _timestamp(occurred_at)
    changed = False
    if new_status != current:
        if new_status == "contacted":
            _validate_outreach_person(db, person, company, require_approved=True)
            method = (
                db.get(ContactMethod, contact.contact_method_id)
                if contact.contact_method_id
                else None
            )
            if contact.channel == "email":
                method = _validate_email_method(
                    db,
                    application,
                    person,
                    company,
                    method,
                    require_method=True,
                )
                contact.contact_method_id = method.id if method else None
        contact.status = new_status
        if new_status == "contacted":
            contact.contacted_at = at
            application.last_contact_at = at
            application.updated_at = at
        changed = True
    if notes is not _UNSET and notes != contact.notes:
        contact.notes = notes
        changed = True
    if follow_up_at is not _UNSET:
        value = _aware(follow_up_at) if follow_up_at is not None else None
        if value != contact.follow_up_at:
            contact.follow_up_at = value
            changed = True
    if not changed:
        return contact
    db.flush()
    payload: dict[str, Any] = {
        "contact_id": str(contact.id),
        "person_id": str(contact.person_id),
        "channel": contact.channel,
        "from_contact_status": current,
        "to_contact_status": new_status,
    }
    kind = (
        "contact_logged"
        if new_status != current and new_status == "contacted"
        else "contact_updated"
    )
    _add_event(
        db,
        application,
        kind=kind,
        from_status=None,
        to_status=application.status,
        payload=payload,
        created_by=created_by,
        occurred_at=at,
    )
    return contact


def application_history(db: Session, application_id: uuid.UUID) -> list[ApplicationEvent]:
    return list(
        db.scalars(
            select(ApplicationEvent)
            .where(ApplicationEvent.application_id == application_id)
            .order_by(ApplicationEvent.occurred_at.asc(), ApplicationEvent.created_at.asc())
        ).all()
    )


def list_pending_followups(
    db: Session,
    *,
    now: datetime | None = None,
    limit: int = 100,
) -> list[JobApplication]:
    now = _aware(now) or datetime.now(UTC)
    excluded = [status.value for status in FOLLOWUP_EXCLUDED_STATUSES]
    rows = db.scalars(
        select(JobApplication).where(
            JobApplication.status.notin_(excluded),
            or_(
                JobApplication.follow_up_at <= now,
                (JobApplication.status == ApplicationStatus.FOLLOW_UP_REQUIRED.value)
                & (JobApplication.follow_up_at.is_(None)),
            ),
        )
    ).all()
    rows_sorted = sorted(
        rows,
        key=lambda app: (
            app.follow_up_at is None,
            _aware(app.follow_up_at) or now,
        ),
    )
    return rows_sorted[: max(0, limit)]


def mark_due_followups(
    db: Session,
    *,
    now: datetime | None = None,
    created_by: str = "system",
) -> int:
    """Move due applied/interview applications into ``follow_up_required``.

    Only pre-follow-up statuses are moved; a row already in follow-up is left
    untouched so repeated maintenance ticks stay idempotent.
    """
    now = _aware(now) or datetime.now(UTC)
    due_statuses = {
        ApplicationStatus.APPLIED,
        ApplicationStatus.CONTACTED_RECRUITER,
        ApplicationStatus.INTERVIEW_SCHEDULED,
    }
    rows = db.scalars(
        select(JobApplication).where(
            JobApplication.status.in_([s.value for s in due_statuses]),
            JobApplication.follow_up_at.isnot(None),
        )
    ).all()
    marked = 0
    for application in rows:
        follow_up = _aware(application.follow_up_at)
        if follow_up is None or follow_up > now:
            continue
        transition_application(
            db,
            application,
            ApplicationStatus.FOLLOW_UP_REQUIRED,
            note="follow-up due",
            created_by=created_by,
            occurred_at=now,
        )
        marked += 1
    if marked:
        db.flush()
    return marked


def expire_applications_for_inactive_jobs(
    db: Session,
    *,
    now: datetime | None = None,
    created_by: str = "system",
    statuses: set[ApplicationStatus] | None = None,
) -> int:
    """Mark pre-application rows expired when their job is no longer active."""
    now = _aware(now) or datetime.now(UTC)
    eligible_statuses = statuses or {
        ApplicationStatus.DISCOVERED,
        ApplicationStatus.SHORTLISTED,
        ApplicationStatus.READY_TO_APPLY,
    }
    rows = db.execute(
        select(JobApplication, JobOpening)
        .join(JobOpening, JobOpening.id == JobApplication.job_id)
        .where(
            JobOpening.is_active.is_(False),
            JobApplication.status.in_([s.value for s in eligible_statuses]),
        )
    ).all()
    expired = 0
    for application, _job in rows:
        transition_application(
            db,
            application,
            ApplicationStatus.EXPIRED,
            note="job listing is no longer active",
            created_by=created_by,
            occurred_at=now,
        )
        expired += 1
    if expired:
        db.flush()
    return expired


def shortlisted_export(
    db: Session,
    *,
    profile_id: uuid.UUID | None = None,
    statuses: set[ApplicationStatus | str] | None = None,
) -> list[dict[str, Any]]:
    """Export active-pipeline applications with approved contacts only.

    Contact names/emails appear only when the person is approved for outreach
    and has an exportable email classification. Suppression is re-checked at
    read time. Inferred addresses never appear.
    """
    selected = (
        {normalize_application_status(s) for s in statuses}
        if statuses is not None
        else set(EXPORTABLE_PIPELINE_STATUSES)
    )
    stmt = (
        select(JobApplication, JobOpening, Company)
        .join(JobOpening, JobOpening.id == JobApplication.job_id)
        .join(Company, Company.id == JobOpening.company_id)
        .where(JobApplication.status.in_([s.value for s in selected]))
    )
    if profile_id is not None:
        stmt = stmt.where(JobApplication.profile_id == profile_id)
    stmt = stmt.order_by(JobApplication.updated_at.desc())
    rows = db.execute(stmt).all()
    records: list[dict[str, Any]] = []
    for application, job, company in rows:
        match = None
        if application.profile_id is not None:
            match = db.scalar(
                select(JobMatch).where(
                    JobMatch.job_id == job.id,
                    JobMatch.profile_id == application.profile_id,
                )
            )
        cv = db.get(CandidateCV, application.cv_id) if application.cv_id else None
        contacts_out: list[dict[str, Any]] = []
        job_contacts = db.scalars(
            select(JobContact)
            .where(JobContact.job_id == job.id)
            .order_by(JobContact.relevance_score.desc())
        ).all()
        for job_contact in job_contacts:
            person = db.get(Person, job_contact.person_id)
            if person is None:
                continue
            if person.review_status != "approved" or person.outreach_status != "approved":
                continue
            emails = eligible_email_methods(db, person, company=company, require_approved=True)
            if not emails:
                continue
            contacts_out.append(
                {
                    "person_id": str(person.id),
                    "full_name": person.full_name,
                    "title": person.current_title,
                    "department": person.department,
                    "seniority": person.seniority,
                    "role_type": job_contact.role_type,
                    "relevance_score": job_contact.relevance_score,
                    "confidence": job_contact.confidence,
                    "linkedin_url": person.linkedin_url,
                    "emails": [
                        {
                            "email": method.value,
                            "classification": method.classification,
                            "is_public": method.is_public,
                            "verified_at": method.verified_at.isoformat()
                            if method.verified_at
                            else None,
                        }
                        for method in emails
                    ],
                }
            )
        application_contacts = db.scalars(
            select(ApplicationContact).where(ApplicationContact.application_id == application.id)
        ).all()
        records.append(
            {
                "application_id": str(application.id),
                "status": application.status,
                "job_id": str(job.id),
                "title": job.title,
                "company": company.name,
                "company_domain": company.domain,
                "location": job.location,
                "workplace_type": job.workplace_type,
                "employment_type": job.employment_type,
                "provider": job.provider,
                "board": job.board,
                "url": job.url,
                "apply_url": _apply_url_for_job(db, job),
                "posted_at": job.posted_at.isoformat() if job.posted_at else None,
                "expires_at": job.expires_at.isoformat() if job.expires_at else None,
                "job_is_active": job.is_active,
                "match": {
                    "score": match.score if match else None,
                    "matching_skills": match.matching_skills if match else None,
                    "missing_skills": match.missing_skills if match else None,
                    "disqualifiers": match.disqualifiers if match else None,
                    "reasons": match.reasons if match else None,
                    "scoring_version": match.scoring_version if match else None,
                    "llm_used": match.llm_used if match else None,
                },
                "cv": {
                    "id": str(cv.id),
                    "name": cv.name,
                    "version": cv.version,
                    "file_path": cv.file_path,
                }
                if cv
                else None,
                "notes": application.notes,
                "follow_up_at": application.follow_up_at.isoformat()
                if application.follow_up_at
                else None,
                "applied_at": application.applied_at.isoformat()
                if application.applied_at
                else None,
                "interview_at": application.interview_at.isoformat()
                if application.interview_at
                else None,
                "last_contact_at": application.last_contact_at.isoformat()
                if application.last_contact_at
                else None,
                "contacts": contacts_out,
                "logged_contacts": [
                    {
                        "person_id": str(c.person_id),
                        "channel": c.channel,
                        "status": c.status,
                        "contacted_at": c.contacted_at.isoformat() if c.contacted_at else None,
                    }
                    for c in application_contacts
                ],
            }
        )
    return records


def _apply_url_for_job(db: Session, job: JobOpening) -> str | None:
    source = db.scalar(
        select(JobSource)
        .where(JobSource.job_id == job.id, JobSource.apply_url.isnot(None))
        .order_by(JobSource.last_seen_at.desc())
    )
    if source and source.apply_url:
        return source.apply_url
    raw = job.raw if isinstance(job.raw, dict) else {}
    jobspy = raw.get("jobspy") if isinstance(raw.get("jobspy"), dict) else {}
    if isinstance(jobspy.get("job_url_direct"), str):
        return jobspy["job_url_direct"]
    return None
