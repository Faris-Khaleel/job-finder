"""Application submission channel contracts."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class EvidenceSpec:
    kind: str
    content: bytes | str | None = None
    path: str | None = None
    mime: str = "text/plain"
    redacted: bool = True
    filename: str | None = None


@dataclass
class SubmissionRequest:
    application_id: str
    package_id: str
    job_id: str
    job_title: str
    company_name: str | None
    company_domain: str | None
    job_url: str
    apply_url: str | None
    job_description: str | None
    cover_letter_md: str | None
    introduction: str | None
    recruiter_message: str | None
    answers: dict[str, str]
    cv_path: str | None
    cv_filename: str | None
    application_email: str | None = None
    source_provider: str | None = None
    source_board: str | None = None
    profile_name: str | None = None
    profile_email: str | None = None
    locale: str = "en-US"


@dataclass
class SubmissionOutcome:
    state: str  # succeeded | failed | blocked | uncertain | manual_handoff
    channel: str
    adapter: str
    confirmation_ref: str | None = None
    error_code: str | None = None
    error_message: str | None = None
    evidence: list[EvidenceSpec] = field(default_factory=list)
    manual_handoff_instructions: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)


def manual_outcome(
    request: SubmissionRequest,
    *,
    reason: str | None = None,
    code: str = "manual_handoff_required",
) -> SubmissionOutcome:
    instructions = (
        "Manual handoff: open the original posting, review the approved package, "
        "submit it yourself, and then record the confirmation in LeadForge. "
        "LeadForge did not submit or contact the employer."
    )
    if reason:
        instructions = f"{instructions} Reason: {reason}"
    return SubmissionOutcome(
        state="manual_handoff",
        channel="manual",
        adapter="manual",
        error_code=code,
        error_message=reason,
        manual_handoff_instructions=instructions,
        metadata={"apply_url": request.apply_url or request.job_url},
    )


__all__ = ["EvidenceSpec", "SubmissionOutcome", "SubmissionRequest", "manual_outcome"]
