"""Application submission channels."""

from app.channels.base import EvidenceSpec, SubmissionOutcome, SubmissionRequest, manual_outcome
from app.channels.email import EmailChannel, extract_application_email, send_via_smtp
from app.channels.manual import ManualChannel
from app.channels.playwright_form import PlaywrightFormChannel, host_allowed

__all__ = [
    "EmailChannel",
    "EvidenceSpec",
    "ManualChannel",
    "PlaywrightFormChannel",
    "SubmissionOutcome",
    "SubmissionRequest",
    "extract_application_email",
    "host_allowed",
    "manual_outcome",
    "send_via_smtp",
]
