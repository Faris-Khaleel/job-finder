"""Manual handoff channel: always available, never submits anything."""

from __future__ import annotations

from app.channels.base import SubmissionOutcome, SubmissionRequest, manual_outcome


class ManualChannel:
    name = "manual"
    adapter = "manual_handoff"

    def supports(self, request: SubmissionRequest) -> bool:
        return True

    def submit(self, request: SubmissionRequest) -> SubmissionOutcome:
        return manual_outcome(request, reason="No supported automated channel was selected")


__all__ = ["ManualChannel"]
