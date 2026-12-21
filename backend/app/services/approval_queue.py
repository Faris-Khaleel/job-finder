"""Approval queue workflow on top of ``JobApplication``.

Approval is a human decision that prepares manual handoff. Nothing in this
module submits an application or contacts an employer. Approval status is
stored separately from the legacy ``ApplicationStatus`` so existing pipeline
semantics and exports stay compatible.

Workflow::

    qualified ──► awaiting_approval ──► approved   (locked)
                      │  ▲          ├──► rejected   (locked)
                      ▼  │          └──► needs_info ──► approved/rejected
                  needs_info

Human decisions are locked: automated re-scoring can never overwrite an
approved/rejected row, and ``approved``/``rejected`` rows reject further
approval transitions.
"""

from __future__ import annotations

import contextlib
import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.enums import ApplicationStatus
from app.models import CandidateProfile, JobApplication, JobMatch, JobOpening
from app.services.applications import (
    _add_event,
    _timestamp,
    create_application,
    transition_application,
)
from app.services.audit import record_audit

APPROVAL_STATUSES: tuple[str, ...] = (
    "qualified",
    "awaiting_approval",
    "approved",
    "rejected",
    "needs_info",
)
LOCKED_APPROVAL_STATUSES = {"approved", "rejected"}
APPROVAL_TRANSITIONS: dict[str, set[str]] = {
    "qualified": {"awaiting_approval", "rejected", "needs_info"},
    "awaiting_approval": {"approved", "rejected", "needs_info", "qualified"},
    "needs_info": {"awaiting_approval", "approved", "rejected"},
    "approved": set(),
    "rejected": set(),
}
QUEUE_ELIGIBILITY = {"eligible", "needs_review"}
MANUAL_HANDOFF_NOTE = (
    "Approved for manual handoff. LeadForge does not submit applications or contact employers."
)


class ApprovalError(ValueError):
    """Base error for approval queue rules."""


class InvalidApprovalTransition(ApprovalError):
    """Requested approval status change is not allowed."""


class DecisionLockedError(ApprovalError):
    """The human decision is locked and cannot be changed."""


class ApprovalBlockedError(ApprovalError):
    """A hard blocker prevents approving this job."""


def normalize_approval_status(value: str) -> str:
    normalized = str(value or "").strip().lower()
    if normalized not in APPROVAL_STATUSES:
        allowed = ", ".join(APPROVAL_STATUSES)
        raise InvalidApprovalTransition(f"unknown approval status '{value}' ({allowed})")
    return normalized


class _Unset:
    pass


_UNSET = _Unset()


def _approval_event(
    db: Session,
    application: JobApplication,
    *,
    kind: str,
    from_status: str | None,
    to_status: str,
    note: str | None = None,
    payload: dict[str, Any] | None = None,
    actor_type: str = "human",
    actor_id: str | None = "operator",
    occurred_at: datetime | None = None,
):
    return _add_event(
        db,
        application,
        kind=kind,
        note=note,
        from_status=from_status,
        to_status=to_status,
        payload=payload,
        created_by=actor_id or "system",
        occurred_at=occurred_at,
        actor_type=actor_type,
        actor_id=actor_id,
    )


def queue_for_approval(
    db: Session,
    application: JobApplication,
    *,
    actor_type: str = "automation",
    actor_id: str = "system",
    note: str | None = None,
    occurred_at: datetime | None = None,
) -> JobApplication:
    """Move a qualified row into the human approval queue."""
    at = _timestamp(occurred_at)
    current = normalize_approval_status(application.approval_status)
    if current in LOCKED_APPROVAL_STATUSES:
        return application
    if current == "awaiting_approval":
        return application
    if "awaiting_approval" not in APPROVAL_TRANSITIONS.get(current, set()):
        raise InvalidApprovalTransition(
            f"cannot queue application from approval status '{current}'"
        )
    application.approval_status = "awaiting_approval"
    application.updated_at = at
    if application.next_action_at is None:
        application.next_action_at = at
    db.flush()
    _approval_event(
        db,
        application,
        kind="approval_queued",
        from_status=current,
        to_status="awaiting_approval",
        note=note or "qualified job queued for human approval",
        payload={"job_id": str(application.job_id)},
        actor_type=actor_type,
        actor_id=actor_id,
        occurred_at=at,
    )
    return application


def _match_for_application(db: Session, application: JobApplication) -> JobMatch | None:
    if application.profile_id is not None:
        match = db.scalar(
            select(JobMatch).where(
                JobMatch.job_id == application.job_id,
                JobMatch.profile_id == application.profile_id,
            )
        )
        if match is not None:
            return match
    return db.scalar(
        select(JobMatch)
        .where(JobMatch.job_id == application.job_id)
        .order_by(JobMatch.score.desc())
        .limit(1)
    )


def approval_blocks_reason(db: Session, application: JobApplication) -> str | None:
    """Return a human-readable blocker if approval would be unsafe."""
    job = db.get(JobOpening, application.job_id)
    if job is None:
        return "job no longer exists"
    if not job.is_active or job.status not in {"open"}:
        return f"job posting is {job.status or 'inactive'}"
    match = _match_for_application(db, application)
    if match is None:
        return "no qualification match on file"
    if not match.passed_threshold:
        return match.skip_reason or "job does not pass the qualification threshold"
    if match.eligibility_status == "ineligible":
        return "eligibility gate marked this job ineligible"
    if match.disqualifiers:
        return "; ".join(str(item) for item in match.disqualifiers)
    return None


def _approve_legacy_status(db: Session, application: JobApplication, at: datetime, actor_id: str):
    """Move the legacy pipeline status to ready_to_apply without submitting."""
    with contextlib.suppress(Exception):
        # A legacy status that cannot transition (for example already applied)
        # does not block recording the approval decision.
        transition_application(
            db,
            application,
            ApplicationStatus.READY_TO_APPLY,
            note="approved for manual handoff",
            created_by=actor_id,
            occurred_at=at,
            actor_type="human",
            actor_id=actor_id,
        )


def decide_application(
    db: Session,
    application: JobApplication,
    decision: str,
    *,
    reason: str | None = None,
    actor_id: str = "operator",
    actor_type: str = "human",
    occurred_at: datetime | None = None,
) -> JobApplication:
    """Apply a human approval-queue decision with locking and audit."""
    target = normalize_approval_status(decision)
    if target not in {"approved", "rejected", "needs_info"}:
        raise InvalidApprovalTransition(
            "decision must be one of approved, rejected, needs_info"
        )
    if application.decision_locked or application.approval_status in LOCKED_APPROVAL_STATUSES:
        raise DecisionLockedError(
            f"application already has a locked decision '{application.approval_status}'"
        )
    current = normalize_approval_status(application.approval_status)
    if target not in APPROVAL_TRANSITIONS.get(current, set()):
        raise InvalidApprovalTransition(
            f"cannot move approval status from '{current}' to '{target}'"
        )
    at = _timestamp(occurred_at)
    job = db.get(JobOpening, application.job_id)
    match = _match_for_application(db, application)
    profile = (
        db.get(CandidateProfile, application.profile_id)
        if application.profile_id is not None
        else None
    )
    if target == "approved":
        blocker = approval_blocks_reason(db, application)
        if blocker:
            application.blocked_reason = blocker
            db.flush()
            raise ApprovalBlockedError(f"approval blocked: {blocker}")
        application.approval_status = "approved"
        application.decision_locked = True
        application.approved_by = actor_id
        application.approved_at = at
        application.decision_by = actor_id
        application.decided_at = at
        application.decision_reason = reason
        application.blocked_reason = None
        application.manual_handoff_reason = MANUAL_HANDOFF_NOTE
        application.mode_at_submission = (profile.application_mode if profile else "approval")
        application.updated_at = at
        if job is not None:
            application.submission_fingerprint = job.fingerprint
        _approve_legacy_status(db, application, at, actor_id)
    elif target == "rejected":
        application.approval_status = "rejected"
        application.decision_locked = True
        application.decision_by = actor_id
        application.decided_at = at
        application.decision_reason = reason
        application.updated_at = at
        with contextlib.suppress(Exception):
            transition_application(
                db,
                application,
                ApplicationStatus.NOT_RELEVANT,
                note=reason or "rejected in approval queue",
                created_by=actor_id,
                occurred_at=at,
                actor_type=actor_type,
                actor_id=actor_id,
            )
    else:
        application.approval_status = "needs_info"
        application.decision_by = actor_id
        application.decided_at = at
        application.decision_reason = reason
        application.updated_at = at
    db.flush()
    payload = {
        "decision": target,
        "reason": reason,
        "profile_id": str(application.profile_id) if application.profile_id else None,
        "job_id": str(application.job_id),
        "score": match.score if match else None,
        "scoring_version": match.scoring_version if match else None,
        "eligibility_status": match.eligibility_status if match else None,
        "manual_handoff": target == "approved",
    }
    _approval_event(
        db,
        application,
        kind="approval_decision",
        from_status=current,
        to_status=target,
        note=reason,
        payload=payload,
        actor_type=actor_type,
        actor_id=actor_id,
        occurred_at=at,
    )
    record_audit(
        db,
        action=f"application.approval.{target}",
        entity_type="job_application",
        entity_id=application.id,
        actor_type=actor_type,
        actor_id=actor_id,
        payload=payload,
        created_at=at,
    )
    return application


def update_approval_state(
    db: Session,
    application: JobApplication,
    *,
    approval_status: str | None = None,
    notes: Any = _UNSET,
    decision_reason: Any = _UNSET,
    actor_id: str = "operator",
    actor_type: str = "human",
    occurred_at: datetime | None = None,
    apply_decision: bool = True,
) -> JobApplication:
    """PATCH-style approval update supporting decision and metadata changes."""
    if approval_status is not None and apply_decision:
        target = normalize_approval_status(approval_status)
        if target in {"approved", "rejected", "needs_info"}:
            reason = decision_reason if isinstance(decision_reason, str) else None
            decide_application(
                db,
                application,
                target,
                reason=reason,
                actor_id=actor_id,
                actor_type=actor_type,
                occurred_at=occurred_at,
            )
        else:
            if application.decision_locked:
                raise DecisionLockedError("application decision is locked")
            current = normalize_approval_status(application.approval_status)
            if target != current:
                if target not in APPROVAL_TRANSITIONS.get(current, set()):
                    raise InvalidApprovalTransition(
                        f"cannot move approval status from '{current}' to '{target}'"
                    )
                at = _timestamp(occurred_at)
                application.approval_status = target
                application.updated_at = at
                _approval_event(
                    db,
                    application,
                    kind="approval_status_change",
                    from_status=current,
                    to_status=target,
                    note=decision_reason if isinstance(decision_reason, str) else None,
                    actor_type=actor_type,
                    actor_id=actor_id,
                    occurred_at=at,
                )
    at = _timestamp(occurred_at)
    changed: dict[str, Any] = {}
    if notes is not _UNSET and notes != application.notes:
        application.notes = notes
        changed["notes"] = notes
    if (
        decision_reason is not _UNSET
        and decision_reason != application.decision_reason
        and not application.decision_locked
    ):
        application.decision_reason = decision_reason
        changed["decision_reason"] = decision_reason
    if changed:
        application.updated_at = at
        _approval_event(
            db,
            application,
            kind="update",
            from_status=application.approval_status,
            to_status=application.approval_status,
            payload={"changes": changed},
            actor_type=actor_type,
            actor_id=actor_id,
            occurred_at=at,
        )
    db.flush()
    return application


def sync_approval_for_match(
    db: Session,
    match: JobMatch,
    job: JobOpening,
    profile: CandidateProfile,
    *,
    actor: str = "system",
    now: datetime | None = None,
) -> JobApplication | None:
    """Create/advance an approval-queue row for a qualifying match.

    Human decisions are never touched. Jobs that are not qualified (ineligible
    or below threshold) do not get a new row.
    """
    now = now or datetime.now(UTC)
    eligible_for_queue = (
        bool(match.passed_threshold)
        and match.eligibility_status in QUEUE_ELIGIBILITY
        and not match.disqualifiers
    )
    if not eligible_for_queue:
        return None
    existing = db.scalar(select(JobApplication).where(JobApplication.job_id == job.id))
    if existing is not None:
        if existing.decision_locked or existing.approval_status in LOCKED_APPROVAL_STATUSES:
            return existing
        if existing.profile_id is None:
            existing.profile_id = profile.id
        if existing.cv_id is None and match.recommended_cv_id is not None:
            existing.cv_id = match.recommended_cv_id
        if existing.approval_status == "qualified":
            queue_for_approval(
                db,
                existing,
                actor_type="automation",
                actor_id=actor,
                occurred_at=now,
            )
        return existing
    application = create_application(
        db,
        job=job,
        profile_id=profile.id,
        cv=match.recommended_cv_id,
        created_by=actor,
        occurred_at=now,
        approval_status="qualified",
        actor_type="automation",
    )
    application.mode_at_submission = profile.application_mode or "approval"
    queue_for_approval(
        db,
        application,
        actor_type="automation",
        actor_id=actor,
        note="qualified match queued for human approval",
        occurred_at=now,
    )
    return application


def approval_history(db: Session, application_id: uuid.UUID):
    from app.models import ApplicationEvent

    return list(
        db.scalars(
            select(ApplicationEvent)
            .where(ApplicationEvent.application_id == application_id)
            .order_by(ApplicationEvent.occurred_at.asc(), ApplicationEvent.created_at.asc())
        ).all()
    )
