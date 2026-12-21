"""Email-application channel using an explicit posting address only.

Addresses are never guessed from name patterns. Sending requires a connected
SMTP account stored as an encrypted secret plus an approved package/CV.
"""

from __future__ import annotations

import re
import smtplib
import uuid
from collections.abc import Callable
from email.message import EmailMessage
from pathlib import Path
from typing import Any

from app.channels.base import EvidenceSpec, SubmissionOutcome, SubmissionRequest

EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
APPLY_CONTEXT_RE = re.compile(
    r"\b(apply|application|send|submit|email|e-mail|resume|cv|curriculum|contact)\b", re.I
)
NON_APPLY_LOCAL_RE = re.compile(r"^(noreply|no-reply|donotreply|privacy|support|info)$", re.I)


def extract_application_email(job_description: str | None) -> str | None:
    """Return an application address only when the posting explicitly gives one."""
    text = job_description or ""
    if not text:
        return None
    best: tuple[int, str] | None = None
    for match in EMAIL_RE.finditer(text):
        address = match.group(0).strip().rstrip(".,;:")
        local = address.split("@", 1)[0]
        if NON_APPLY_LOCAL_RE.match(local):
            continue
        context = text[max(0, match.start() - 120) : match.end() + 120]
        if APPLY_CONTEXT_RE.search(context):
            score = 1
            if local.lower() in {
                "jobs",
                "careers",
                "hr",
                "recruitment",
                "recruiting",
                "apply",
                "talent",
            }:
                score += 2
            if best is None or score > best[0]:
                best = (score, address)
    return best[1] if best else None


SmtpConfig = dict[str, Any]
Mailer = Callable[[SmtpConfig, str, str, str, list[tuple[str, bytes]]], str]


def send_via_smtp(
    config: SmtpConfig,
    to_address: str,
    subject: str,
    body: str,
    attachments: list[tuple[str, bytes]],
) -> str:
    """Send one email and return the Message-ID. Never logs credentials."""
    host = str(config.get("host") or "").strip()
    port = int(config.get("port") or 587)
    username = str(config.get("username") or "").strip()
    password = str(config.get("password") or "")
    from_address = str(config.get("from_address") or username).strip()
    from_name = str(config.get("from_name") or "").strip()
    use_tls = bool(config.get("use_tls", True))
    use_ssl = bool(config.get("use_ssl", False))
    if not host or not from_address:
        raise ValueError("SMTP config requires host and from_address/username")
    message = EmailMessage()
    message["Subject"] = subject
    message["From"] = f"{from_name} <{from_address}>" if from_name else from_address
    message["To"] = to_address
    message_id = f"<{uuid.uuid4().hex}@leadforge.local>"
    message["Message-ID"] = message_id
    message.set_content(body)
    for filename, data in attachments:
        message.add_attachment(
            data,
            maintype="application",
            subtype="pdf" if filename.lower().endswith(".pdf") else "octet-stream",
            filename=filename,
        )
    timeout = float(config.get("timeout") or 20.0)
    if use_ssl:
        with smtplib.SMTP_SSL(host, port, timeout=timeout) as server:
            if username:
                server.login(username, password)
            server.send_message(message)
    else:
        with smtplib.SMTP(host, port, timeout=timeout) as server:
            if use_tls:
                server.starttls()
            if username:
                server.login(username, password)
            server.send_message(message)
    return message_id


class EmailChannel:
    name = "email"
    adapter = "smtp_email"

    def __init__(
        self,
        *,
        account_config: SmtpConfig | None = None,
        mailer: Mailer | None = None,
    ) -> None:
        self.account_config = account_config
        self.mailer = mailer or send_via_smtp

    def supports(self, request: SubmissionRequest) -> bool:
        return bool(request.application_email and self.account_config)

    def submit(self, request: SubmissionRequest) -> SubmissionOutcome:
        if not request.application_email:
            return SubmissionOutcome(
                state="blocked",
                channel=self.name,
                adapter=self.adapter,
                error_code="no_application_email",
                error_message="posting does not state an application email address",
            )
        if not self.account_config:
            return SubmissionOutcome(
                state="blocked",
                channel=self.name,
                adapter=self.adapter,
                error_code="email_account_missing",
                error_message="no connected SMTP email account is configured",
            )
        cv_path = Path(request.cv_path) if request.cv_path else None
        if cv_path is None or not cv_path.exists():
            return SubmissionOutcome(
                state="blocked",
                channel=self.name,
                adapter=self.adapter,
                error_code="cv_file_missing",
                error_message="CV attachment file is missing; generate or import a CV first",
            )
        subject = f"Application: {request.job_title} - {request.profile_name or 'Candidate'}"
        body = request.cover_letter_md or request.introduction or ""
        if not body.strip():
            return SubmissionOutcome(
                state="blocked",
                channel=self.name,
                adapter=self.adapter,
                error_code="empty_cover_letter",
                error_message="approved package has no cover letter body",
            )
        attachments = [(request.cv_filename or cv_path.name, cv_path.read_bytes())]
        try:
            message_id = self.mailer(
                dict(self.account_config),
                request.application_email,
                subject,
                body,
                attachments,
            )
        except smtplib.SMTPRecipientsRefused as exc:
            return SubmissionOutcome(
                state="blocked",
                channel=self.name,
                adapter=self.adapter,
                error_code="recipient_refused",
                error_message=str(exc)[:300],
            )
        except Exception as exc:
            # A timeout/reset while sending may still have reached the employer.
            return SubmissionOutcome(
                state="uncertain",
                channel=self.name,
                adapter=self.adapter,
                error_code="email_send_ambiguous",
                error_message=f"{type(exc).__name__}: {str(exc)[:300]}",
                evidence=[
                    EvidenceSpec(
                        kind="email_receipt",
                        content=f"to={request.application_email}\nsubject={subject}\nambiguous=true",
                        mime="text/plain",
                        redacted=True,
                    )
                ],
            )
        receipt = (
            f"to={request.application_email}\nsubject={subject}\nmessage_id={message_id}\n"
            f"attachment={request.cv_filename or cv_path.name}"
        )
        return SubmissionOutcome(
            state="succeeded",
            channel=self.name,
            adapter=self.adapter,
            confirmation_ref=message_id,
            evidence=[
                EvidenceSpec(
                    kind="email_receipt",
                    content=receipt,
                    mime="text/plain",
                    redacted=True,
                )
            ],
            metadata={
                "to": request.application_email,
                "subject": subject,
                "message_id": message_id,
            },
        )


__all__ = ["EmailChannel", "SmtpConfig", "extract_application_email", "send_via_smtp"]
