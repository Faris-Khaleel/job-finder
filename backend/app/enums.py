from __future__ import annotations

import enum


class ContactClassification(enum.StrEnum):
    """How a contact method came to exist and how strongly it is evidenced.

    Ordering matters: higher values are stronger. Never overwrite a stronger
    classification with a weaker one.
    """

    PUBLICLY_PUBLISHED = "publicly_published"
    PROVIDER_VERIFIED = "provider_verified"
    DOMAIN_VALIDATED = "domain_validated"
    INFERRED = "inferred"
    CATCH_ALL = "catch_all"
    UNVERIFIED = "unverified"
    INVALID = "invalid"
    UNAVAILABLE = "unavailable"


CLASSIFICATION_RANK: dict[ContactClassification, int] = {
    ContactClassification.PUBLICLY_PUBLISHED: 6,
    ContactClassification.PROVIDER_VERIFIED: 5,
    ContactClassification.DOMAIN_VALIDATED: 3,
    ContactClassification.CATCH_ALL: 2,
    ContactClassification.UNVERIFIED: 2,
    ContactClassification.INFERRED: 1,
    ContactClassification.INVALID: 0,
    ContactClassification.UNAVAILABLE: 0,
}


class ReviewStatus(enum.StrEnum):
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"
    NEEDS_REVIEW = "needs_review"


class Seniority(enum.StrEnum):
    C_LEVEL = "c_level"
    VP = "vp"
    DIRECTOR = "director"
    HEAD = "head"
    MANAGER = "manager"
    LEAD = "lead"
    SENIOR_IC = "senior_ic"
    IC = "ic"
    UNKNOWN = "unknown"


class Department(enum.StrEnum):
    ENGINEERING = "engineering"
    QUALITY_ASSURANCE = "quality_assurance"
    INTEGRATION = "integration"
    HUMAN_RESOURCES = "human_resources"
    OTHER = "other"


class RunStatus(enum.StrEnum):
    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


class TaskStatus(enum.StrEnum):
    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    SKIPPED = "skipped"


class OutreachStatus(enum.StrEnum):
    NOT_ELIGIBLE = "not_eligible"
    NEEDS_REVIEW = "needs_review"
    APPROVED = "approved"
    SUPPRESSED = "suppressed"


class ApplicationStatus(enum.StrEnum):
    DISCOVERED = "discovered"
    SHORTLISTED = "shortlisted"
    NOT_RELEVANT = "not_relevant"
    READY_TO_APPLY = "ready_to_apply"
    APPLIED = "applied"
    CONTACTED_RECRUITER = "contacted_recruiter"
    FOLLOW_UP_REQUIRED = "follow_up_required"
    INTERVIEW_SCHEDULED = "interview_scheduled"
    REJECTED = "rejected"
    OFFER_RECEIVED = "offer_received"
    CLOSED = "closed"
    EXPIRED = "expired"


class JobContactRole(enum.StrEnum):
    HIRING_MANAGER = "hiring_manager"
    INTERNAL_RECRUITER = "internal_recruiter"
    AGENCY_RECRUITER = "agency_recruiter"
    EMPLOYEE = "employee"
    OTHER = "other"


class EligibilityStatus(enum.StrEnum):
    """Outcome of the mandatory eligibility gate (never changed by an LLM)."""

    ELIGIBLE = "eligible"
    NEEDS_REVIEW = "needs_review"
    INELIGIBLE = "ineligible"


class RuleStatus(enum.StrEnum):
    PASS = "pass"  # noqa: S105
    FAIL = "fail"
    NEEDS_REVIEW = "needs_review"


class ApprovalStatus(enum.StrEnum):
    """Human approval-queue state, kept separate from ApplicationStatus.

    ``ApplicationStatus`` remains the operator's job-search pipeline and keeps
    its existing 12 values. The POC approval workflow lives here so rescoring
    and existing application tooling stay backwards compatible.
    """

    QUALIFIED = "qualified"
    AWAITING_APPROVAL = "awaiting_approval"
    APPROVED = "approved"
    REJECTED = "rejected"
    NEEDS_INFO = "needs_info"


class JobStatus(enum.StrEnum):
    OPEN = "open"
    CLOSED = "closed"
    EXPIRED = "expired"
    UNVERIFIED = "unverified"


class ApplicationMode(enum.StrEnum):
    DISCOVERY = "discovery"
    DRAFT = "draft"
    APPROVAL = "approval"
    AUTOPILOT = "autopilot"


class SubmissionStatus(enum.StrEnum):
    """Application submission pipeline state, separate from legacy tracker status."""

    NONE = "none"
    READY = "ready"
    MANUAL_HANDOFF = "manual_handoff"
    SUBMITTING = "submitting"
    SUBMITTED = "submitted"
    SUBMISSION_UNCERTAIN = "submission_uncertain"
    FAILED = "failed"


class PackageStatus(enum.StrEnum):
    DRAFT = "draft"
    APPROVED = "approved"
    REJECTED = "rejected"
    SUPERSEDED = "superseded"


class AttemptState(enum.StrEnum):
    STARTED = "started"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    BLOCKED = "blocked"
    UNCERTAIN = "uncertain"


class EmailCategory(enum.StrEnum):
    APPLICATION_CONFIRMATION = "application_confirmation"
    RECRUITER_REPLY = "recruiter_reply"
    INTERVIEW_INVITATION = "interview_invitation"
    ASSESSMENT_REQUEST = "assessment_request"
    REJECTION = "rejection"
    OFFER = "offer"
    INFORMATION_REQUEST = "information_request"
    OTHER = "other"
