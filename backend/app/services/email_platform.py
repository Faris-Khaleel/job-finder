"""Email monitoring, deterministic classification, replies, outreach and interviews.

Safety rules:

* deterministic rules classify first; raw HTML is never rendered;
* confirmation emails can provide submission evidence (including resolving an
  uncertain submission); offers/assessments/interview slots are never accepted
  automatically;
* reply drafts and recruiter outreach always require explicit human approval,
  in every mode including autopilot;
* sending requires ``automation_policy.email_send_enabled`` plus a connected,
  enabled account and is audited;
* suppression and approved/exportable email rules are enforced at send time.
"""

from __future__ import annotations

import base64
import contextlib
import hashlib
import json
import re
import uuid
from datetime import UTC, date, datetime, timedelta
from typing import Any
from urllib.parse import urlencode

import httpx
from bs4 import BeautifulSoup
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.channels.base import EvidenceSpec
from app.config import Settings, get_settings
from app.enums import ApplicationStatus
from app.models import (
    ApplicationContact,
    CandidateProfile,
    Company,
    ContactMethod,
    EmailAccount,
    EmailClassification,
    EmailMessage,
    EmailReplyDraft,
    EmailThread,
    Interview,
    JobApplication,
    JobOpening,
    Person,
    Secret,
)
from app.providers.email_connectors import EmailConnector, build_connector
from app.services.applications import _add_event, transition_application
from app.services.audit import record_audit
from app.services.automation_policy import get_policy
from app.services.cv_tailoring import resolve_base_cv
from app.services.job_contacts import eligible_email_methods, is_exportable_contact
from app.services.job_matching import extract_skills, skill_key
from app.services.job_presenter import job_contacts_payload
from app.services.provider_state import record_provider_failure, record_provider_success
from app.services.secrets import decrypt_value, encrypt_value, get_secret_value, store_secret
from app.services.submission import _store_evidence
from app.services.suppression import email_suppressed

EMAIL_CATEGORIES = (
    "application_confirmation",
    "recruiter_reply",
    "interview_invitation",
    "assessment_request",
    "rejection",
    "offer",
    "information_request",
    "other",
)

CATEGORY_RULES: list[tuple[str, float, tuple[str, ...]]] = [
    (
        "offer",
        0.9,
        (
            r"\bjob\s+offer\b",
            r"\boffer\s+letter\b",
            r"\boffer\s+of\s+employment\b",
            r"\bpleased\s+to\s+offer\b",
            r"\bexcited\s+to\s+offer\b",
        ),
    ),
    (
        "rejection",
        0.88,
        (
            r"\bnot\s+moving\s+forward\b",
            r"\bdecided\s+not\s+to\s+proceed\b",
            r"\bregret\s+to\s+inform\b",
            r"\bnot\s+selected\b",
            r"\bunsuccessful\b",
            r"\bwon'?t\s+be\s+proceeding\b",
            r"\bwill\s+not\s+be\s+moving\s+forward\b",
            r"\bunfortunately\b.{0,80}\b(application|position|role|candidate)\b",
        ),
    ),
    (
        "interview_invitation",
        0.86,
        (
            r"\binterview\b",
            r"\bschedule\s+(?:a\s+)?(?:call|chat|meeting|interview)\b",
            r"\bbook\s+a\s+time\b",
            r"\binvite\s+you\s+to\s+(?:an?\s+)?(?:interview|chat|call|meet)\b",
            r"\bmeet\s+with\s+(?:the|our)\s+team\b",
            r"\bavailability\s+for\s+(?:a\s+)?(?:call|interview)\b",
        ),
    ),
    (
        "assessment_request",
        0.84,
        (
            r"\bcoding\s+(?:test|challenge|assessment)\b",
            r"\btake[-\s]?home\b",
            r"\btechnical\s+(?:test|assessment|exercise)\b",
            r"\bonline\s+assessment\b",
            r"\bhackerrank\b",
            r"\bcodility\b",
            r"\bassessment\b",
        ),
    ),
    (
        "information_request",
        0.78,
        (
            r"\bplease\s+(?:provide|send|share|confirm|complete)\b",
            r"\badditional\s+information\b",
            r"\bclarif(?:y|ication)\b",
            r"\bplease\s+find\s+attached\s+form\b",
            r"\bwe\s+need\s+(?:more\s+)?(?:details|documents|information)\b",
        ),
    ),
    (
        "application_confirmation",
        0.9,
        (
            r"\bthank\s+you\s+for\s+applying\b",
            r"\bapplication\s+(?:has\s+been\s+)?received\b",
            r"\bwe\s+have\s+received\s+your\s+application\b",
            r"\breceived\s+your\s+application\b",
            r"\bapplication\s+submitted\b",
            r"\bapplication\s+confirmation\b",
            r"\bthanks\s+for\s+applying\b",
        ),
    ),
    (
        "recruiter_reply",
        0.7,
        (
            r"\brecruiter\b",
            r"\breaching\s+out\b",
            r"\byour\s+profile\b",
            r"\bregarding\s+your\s+application\b",
            r"\bfollowing\s+up\s+on\s+your\s+application\b",
            r"\binterested\s+in\s+your\s+background\b",
        ),
    ),
]
COMPILED_RULES = [
    (category, confidence, [re.compile(pattern, re.I) for pattern in patterns])
    for category, confidence, patterns in CATEGORY_RULES
]
NEEDS_REPLY_CATEGORIES = {
    "recruiter_reply",
    "interview_invitation",
    "assessment_request",
    "information_request",
}
_INJECTION_RE = re.compile(
    r"(ignore\s+(all\s+)?previous\s+instructions|system\s+prompt|you\s+are\s+an\s+ai|"
    r"disregard\s+the\s+above|assistant\s*:)",
    re.I,
)
_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_URL_RE = re.compile(r"https?://\S+", re.I)
_PHONE_RE = re.compile(r"\+?\d[\d\s().-]{7,}\d")
_NUMBER_RE = re.compile(r"\d[\d,]*(?:\.\d+)?\+?")


class EmailPlatformError(ValueError):
    """Email/outreach/interview operation failed."""


def _now() -> datetime:
    return datetime.now(UTC)


def _as_uuid(value: Any) -> uuid.UUID | None:
    if value is None:
        return None
    if isinstance(value, uuid.UUID):
        return value
    try:
        return uuid.UUID(str(value))
    except (ValueError, TypeError):
        return None


def _aware(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def _strip_html(value: str | None) -> str:
    if not value:
        return ""
    if "<" not in value and ">" not in value:
        return value.strip()
    return BeautifulSoup(value, "lxml").get_text("\n").strip()


def classify_email(
    subject: str | None,
    body_text: str | None,
    from_address: str | None = None,
) -> dict[str, Any]:
    """Deterministic rule classifier; returns category/confidence/evidence."""
    subject_text = subject or ""
    body = body_text or ""
    evidence: list[dict[str, str]] = []
    best: tuple[str, float, list[dict[str, str]]] | None = None
    for category, confidence, patterns in COMPILED_RULES:
        matches: list[dict[str, str]] = []
        for rx in patterns:
            for source_name, text in (("subject", subject_text), ("body", body)):
                match = rx.search(text)
                if match:
                    start = max(0, match.start() - 50)
                    end = min(len(text), match.end() + 70)
                    matches.append(
                        {
                            "source": source_name,
                            "match": match.group(0)[:120],
                            "snippet": re.sub(r"\s+", " ", text[start:end]).strip()[:180],
                        }
                    )
                    break
            if len(matches) >= 2:
                break
        if matches:
            score = confidence + 0.03 * (len(matches) - 1)
            evidence.append({"rule": category, "matches": matches})  # keep compact
            if best is None or score > best[1]:
                best = (category, min(0.99, round(score, 2)), matches)
    if best is None:
        return {
            "category": "other",
            "confidence": 0.3,
            "evidence": [],
            "method": "rules",
            "untrusted": bool(_INJECTION_RE.search(f"{subject_text}\n{body}")),
        }
    category, confidence, matches = best
    return {
        "category": category,
        "confidence": confidence,
        "evidence": matches,
        "method": "rules",
        "untrusted": bool(_INJECTION_RE.search(f"{subject_text}\n{body}")),
    }


def _parse_suggested_time(text: str) -> datetime | None:
    """Best-effort interview time extraction; None is honest when unclear."""
    pattern = re.compile(
        r"\b(?:(?:Mon|Tue|Wed|Thu|Fri|Sat|Sun)[a-z]*day?,?\s+)?"
        r"(?:\d{1,2}\s+(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*|"
        r"(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\s+\d{1,2})"
        r"(?:,?\s+\d{4})?(?:\s+(?:at\s+)?\d{1,2}(?::\d{2})?\s*(?:AM|PM|am|pm)?)"
        r"(?:\s*(?:GST|Gulf\s+Standard\s+Time|Asia/Dubai|UTC))?",
        re.I,
    )
    match = pattern.search(text or "")
    if not match:
        return None
    candidate = match.group(0).strip()
    try:
        from dateutil import parser as date_parser

        parsed = date_parser.parse(candidate, fuzzy=True, tzinfos={"GST": "Asia/Dubai"})
        if parsed.year == datetime.now(UTC).year and not re.search(r"\d{4}", candidate):
            now = datetime.now(UTC)
            parsed = parsed.replace(year=now.year)
            if parsed < now - timedelta(days=30):
                parsed = parsed.replace(year=now.year + 1)
        # Interview wording without timezone is treated as Asia/Dubai local.
        if parsed.tzinfo is None:
            from zoneinfo import ZoneInfo

            parsed = parsed.replace(tzinfo=ZoneInfo("Asia/Dubai"))
        return parsed.astimezone(UTC)
    except Exception:
        return None


def _find_application_candidates(
    db: Session, account: EmailAccount, data: dict[str, Any]
) -> list[JobApplication]:
    sender = (data.get("from_address") or "").lower()
    sender_domain = sender.split("@", 1)[1] if "@" in sender else ""
    for_address = (account.email_address or "").lower()
    blob = f"{data.get('subject') or ''} {data.get('body_text') or ''}".lower()
    rows = db.execute(
        select(JobApplication, JobOpening, Company)
        .join(JobOpening, JobOpening.id == JobApplication.job_id)
        .join(Company, Company.id == JobOpening.company_id)
        .where(JobApplication.submission_status != "none")
    ).all()
    domain_matches: list[JobApplication] = []
    title_matches: list[JobApplication] = []
    for application, job, company in rows:
        company_domain = (company.domain or "").lower().removeprefix("www.")
        domain_match = bool(
            sender_domain and company_domain and sender_domain.endswith(company_domain)
        )
        title_tokens = [
            token for token in re.findall(r"[a-z0-9]+", job.title.lower()) if len(token) > 3
        ]
        title_match = bool(title_tokens) and any(token in blob for token in title_tokens)
        subject_company = company.name.lower() in (data.get("subject") or "").lower()
        if domain_match or subject_company:
            domain_matches.append(application)
        elif title_match and (
            (for_address and for_address in blob) or company.name.lower() in blob
        ):
            title_matches.append(application)
    if len(domain_matches) == 1:
        return domain_matches
    if not domain_matches and len(title_matches) == 1:
        return title_matches
    return domain_matches or title_matches


def _application_context(
    db: Session, application: JobApplication
) -> tuple[JobOpening | None, Company | None, CandidateProfile | None]:
    job = db.get(JobOpening, application.job_id)
    company = db.get(Company, job.company_id) if job and job.company_id else None
    profile = (
        db.get(CandidateProfile, application.profile_id)
        if application.profile_id is not None
        else None
    )
    return job, company, profile


def _confirm_application_from_email(
    db: Session,
    application: JobApplication,
    message: EmailMessage,
    *,
    classification: EmailClassification,
    now: datetime,
) -> bool:
    if application.submission_status == "submitted":
        return False
    application.submission_status = "submitted"
    application.submission_channel = application.submission_channel or "email_confirmation"
    application.submission_confirmation_ref = message.provider_message_id
    application.submitted_at = application.submitted_at or _aware(message.received_at) or now
    application.submission_note = "confirmation email received"
    application.blocked_reason = None
    application.next_action_at = None
    application.updated_at = now
    with contextlib.suppress(Exception):
        transition_application(
            db,
            application,
            ApplicationStatus.APPLIED,
            note="confirmation email received",
            created_by="email_sync",
            occurred_at=now,
            actor_type="provider",
            actor_id="email_sync",
        )
    job = db.get(JobOpening, application.job_id)
    _add_event(
        db,
        application,
        kind="submission_confirmed_email",
        note=f"confirmation email from {message.from_address}",
        payload={
            "provider_message_id": message.provider_message_id,
            "category": classification.category,
            "thread_id": str(message.thread_id),
        },
        created_by="email_sync",
        occurred_at=now,
        actor_type="provider",
        actor_id="email_sync",
    )
    _store_evidence(
        db,
        application,
        None,
        [
            EvidenceSpec(
                kind="email_receipt",
                content=(
                    f"provider_message_id={message.provider_message_id}\n"
                    f"from={message.from_address}\nsubject={message.subject or ''}\n"
                    f"job_id={job.id if job else ''}"
                ),
                mime="text/plain",
            )
        ],
        now=now,
    )
    record_audit(
        db,
        action="application.submission.confirmed_email",
        entity_type="job_application",
        entity_id=application.id,
        actor_type="provider",
        actor_id="email_sync",
        payload={
            "provider_message_id": message.provider_message_id,
            "thread_id": str(message.thread_id),
        },
        created_at=now,
    )
    return True


def ingest_message(
    db: Session,
    account: EmailAccount,
    data: dict[str, Any],
    *,
    now: datetime | None = None,
) -> dict[str, Any]:
    now = now or _now()
    provider_message_id = str(data.get("provider_message_id") or "").strip()
    if not provider_message_id:
        raise EmailPlatformError("message is missing provider_message_id")
    existing = db.scalar(
        select(EmailMessage).where(EmailMessage.provider_message_id == provider_message_id)
    )
    if existing is not None:
        return {"created": False, "message": existing, "classification": None}
    provider_thread_id = str(data.get("provider_thread_id") or "").strip() or None
    thread = None
    if provider_thread_id:
        thread = db.scalar(
            select(EmailThread).where(
                EmailThread.account_id == account.id,
                EmailThread.provider_thread_id == provider_thread_id,
            )
        )
    subject = (data.get("subject") or "")[:1024]
    if thread is None:
        thread = EmailThread(
            account_id=account.id,
            provider_thread_id=provider_thread_id,
            subject=subject or None,
            participants=[],
            classification_status="suggested",
            link_status="unlinked",
            needs_reply=False,
        )
        db.add(thread)
        db.flush()
    body_text = _strip_html(data.get("body_text") or "")
    sender = (data.get("from_address") or "").lower()
    to_addresses = [str(item).lower() for item in (data.get("to_addresses") or []) if item]
    cc_addresses = [str(item).lower() for item in (data.get("cc_addresses") or []) if item]
    received_at = _aware(data.get("received_at")) or now
    message = EmailMessage(
        thread_id=thread.id,
        provider_message_id=provider_message_id,
        direction=str(data.get("direction") or "inbound"),
        from_address=sender,
        to_addresses=to_addresses,
        cc_addresses=cc_addresses,
        subject=subject or None,
        snippet=(data.get("snippet") or " ".join(body_text.split())[:500])[:500],
        body_text=body_text[:20000],
        received_at=received_at if data.get("direction", "inbound") == "inbound" else None,
        sent_at=_aware(data.get("sent_at"))
        or (now if data.get("direction") == "outbound" else None),
        attachments=data.get("attachments") or [],
        raw_ref=data.get("raw_ref"),
        content_hash=hashlib.sha256(body_text.encode()).hexdigest(),
        untrusted_flags={},
    )
    db.add(message)
    db.flush()
    participants = sorted({addr for addr in [sender, *to_addresses, *cc_addresses] if addr})
    thread.participants = participants
    if thread.subject is None and subject:
        thread.subject = subject
    thread.last_message_at = received_at

    classification_row: EmailClassification | None = None
    result = classify_email(subject, body_text, sender)
    if message.untrusted_flags is None:
        message.untrusted_flags = {}
    if result.get("untrusted"):
        message.untrusted_flags = {**(message.untrusted_flags or {}), "prompt_injection_like": True}
    if message.direction == "inbound":
        classification_row = EmailClassification(
            message_id=message.id,
            category=result["category"],
            confidence=float(result["confidence"]),
            evidence={"matches": result["evidence"], "untrusted": result.get("untrusted", False)},
            method="rules",
            status="suggested",
        )
        db.add(classification_row)
        db.flush()
        # Human-confirmed classification wins over later automated suggestions.
        if thread.classification_status != "overridden":
            thread.classification = classification_row.category
            thread.classification_status = "suggested"
            thread.needs_reply = classification_row.category in NEEDS_REPLY_CATEGORIES

    # Application linking, deterministic and honest about ambiguity.
    linked_application: JobApplication | None = None
    if thread.application_id is not None:
        linked_application = db.get(JobApplication, thread.application_id)
    elif message.direction == "inbound":
        candidates = _find_application_candidates(db, account, data)
        if len(candidates) == 1:
            linked_application = candidates[0]
            thread.application_id = linked_application.id
            thread.link_status = "linked"
        elif len(candidates) > 1:
            thread.link_status = "ambiguous"
        else:
            thread.link_status = "unlinked"

    confirmed = False
    created_interview: Interview | None = None
    if classification_row is not None and linked_application is not None:
        if classification_row.category == "application_confirmation":
            confirmed = _confirm_application_from_email(
                db,
                linked_application,
                message,
                classification=classification_row,
                now=now,
            )
        elif classification_row.category == "interview_invitation":
            existing_interview = db.scalar(
                select(Interview).where(
                    Interview.thread_id == thread.id,
                    Interview.status.in_(["suggested", "scheduled"]),
                )
            )
            if existing_interview is None:
                created_interview = Interview(
                    application_id=linked_application.id,
                    thread_id=thread.id,
                    round_name="Interview",
                    kind="video",
                    starts_at=_parse_suggested_time(f"{subject}\n{body_text}"),
                    timezone="Asia/Dubai",
                    status="suggested",
                    source="email",
                    confirmed_by_human=False,
                    notes=f"Suggested from email from {sender}",
                )
                db.add(created_interview)
                db.flush()
                record_audit(
                    db,
                    action="interview.suggested_from_email",
                    entity_type="interview",
                    entity_id=created_interview.id,
                    actor_type="provider",
                    actor_id="email_sync",
                    payload={
                        "application_id": str(linked_application.id),
                        "thread_id": str(thread.id),
                        "starts_at": created_interview.starts_at.isoformat()
                        if created_interview.starts_at
                        else None,
                    },
                    created_at=now,
                )
    db.flush()
    return {
        "created": True,
        "message": message,
        "classification": classification_row,
        "thread": thread,
        "application_id": str(linked_application.id) if linked_application else None,
        "confirmed": confirmed,
        "interview": created_interview,
    }


def _secret_config(
    db: Session, account: EmailAccount, settings: Settings | None = None
) -> dict[str, Any]:
    if account.secret_id is None:
        raise EmailPlatformError("email account has no secret configured")
    secret = db.get(Secret, account.secret_id)
    if secret is None:
        raise EmailPlatformError("email account secret is missing")
    raw = get_secret_value(db, secret, actor_id="email_sync", settings=settings)
    try:
        config = json.loads(raw)
    except ValueError as exc:
        raise EmailPlatformError("email account secret is not valid JSON") from exc
    if not isinstance(config, dict):
        raise EmailPlatformError("email account secret must be a JSON object")
    config.setdefault("email_address", account.email_address)
    return config


def sync_account(
    db: Session,
    account: EmailAccount,
    *,
    connector: EmailConnector | None = None,
    http_factory=None,
    imap_factory=None,
    initial_days: int | None = None,
    limit: int = 100,
    now: datetime | None = None,
    settings: Settings | None = None,
) -> dict[str, Any]:
    settings = settings or get_settings()
    now = now or _now()
    stats = {
        "messages_seen": 0,
        "messages_new": 0,
        "linked": 0,
        "confirmations": 0,
        "interviews_suggested": 0,
        "error": None,
    }
    try:
        config = _secret_config(db, account, settings=settings)
        conn = connector or build_connector(
            account, config, http_factory=http_factory, imap_factory=imap_factory
        )
        messages, cursor = conn.fetch(
            cursor=account.sync_cursor or {},
            initial_days=initial_days or settings.email_sync_initial_days,
            limit=limit,
        )
        stats["messages_seen"] = len(messages)
        for data in messages:
            outcome = ingest_message(db, account, data, now=now)
            if not outcome.get("created"):
                continue
            stats["messages_new"] += 1
            if outcome.get("application_id"):
                stats["linked"] += 1
            if outcome.get("confirmed"):
                stats["confirmations"] += 1
            if outcome.get("interview") is not None:
                stats["interviews_suggested"] += 1
        account.sync_cursor = cursor
        account.last_sync_at = now
        account.last_error = None
        db.flush()
        record_provider_success(db, "email_sync", now=now)
        record_audit(
            db,
            action="email_account.synced",
            entity_type="email_account",
            entity_id=account.id,
            actor_type="automation",
            actor_id="email_sync",
            payload=stats,
            created_at=now,
        )
    except Exception as exc:
        account.last_error = f"{type(exc).__name__}: {str(exc)[:500]}"
        stats["error"] = account.last_error
        db.flush()
        record_provider_failure(db, "email_sync", account.last_error, now=now)
        record_audit(
            db,
            action="email_account.sync_failed",
            entity_type="email_account",
            entity_id=account.id,
            actor_type="automation",
            actor_id="email_sync",
            payload={"error": account.last_error},
            created_at=now,
        )
    return stats


def _reply_fact_check(
    db: Session,
    thread: EmailThread,
    text: str,
) -> dict[str, Any]:
    application = db.get(JobApplication, thread.application_id) if thread.application_id else None
    job, company, profile = (
        _application_context(db, application) if application is not None else (None, None, None)
    )
    cv = resolve_base_cv(db, profile) if profile is not None else None
    base_md = (cv.content_md if cv else None) or ""
    allowed_numbers = {m.replace(",", "") for m in _NUMBER_RE.findall(base_md)}
    if profile is not None:
        for value in (profile.years_experience, profile.notice_period_days, profile.salary_min):
            if value is not None:
                allowed_numbers |= {m.replace(",", "") for m in _NUMBER_RE.findall(f"{value:g}")}
    if job is not None:
        for value in (job.title, job.location):
            allowed_numbers |= {m.replace(",", "") for m in _NUMBER_RE.findall(value or "")}
    if company is not None:
        allowed_numbers |= {m.replace(",", "") for m in _NUMBER_RE.findall(company.name or "")}
    messages = list(
        db.scalars(select(EmailMessage).where(EmailMessage.thread_id == thread.id)).all()
    )
    thread_text = "\n".join(f"{m.subject or ''} {m.body_text or ''}" for m in messages)
    allowed_numbers |= {m.replace(",", "") for m in _NUMBER_RE.findall(thread_text)}
    new_numbers = sorted({m.replace(",", "") for m in _NUMBER_RE.findall(text)} - allowed_numbers)
    base_keys = {
        skill_key(str(value))
        for value in [
            *((profile.skills if profile else None) or []),
            *((cv.skills if cv else None) or []),
            *extract_skills(base_md),
        ]
        if value
    }
    skill_scan = text
    if job is not None:
        skill_scan = skill_scan.replace(job.title, " ")
    if company is not None:
        skill_scan = skill_scan.replace(company.name, " ")
    unsupported_skills = [
        skill for skill in extract_skills(skill_scan) if skill_key(skill) not in base_keys
    ]
    now_contacts: list[str] = []
    base_lower = base_md.lower()
    thread_lower = thread_text.lower()
    for pattern in (_EMAIL_RE, _URL_RE, _PHONE_RE):
        for match in pattern.findall(text):
            candidate = match.strip()
            if candidate.lower() not in base_lower and candidate.lower() not in thread_lower:
                now_contacts.append(candidate[:80])
    checks = {
        "numbers_ok": not new_numbers,
        "skills_subset": not unsupported_skills,
        "no_new_contact_details": not now_contacts,
    }
    return {
        "passed": all(checks.values()),
        "checks": checks,
        "new_numbers": new_numbers,
        "unsupported_skills": unsupported_skills[:10],
        "new_contact_details": now_contacts[:10],
    }


def _default_reply_body(db: Session, thread: EmailThread) -> str:
    application = db.get(JobApplication, thread.application_id) if thread.application_id else None
    job, company, profile = (
        _application_context(db, application) if application is not None else (None, None, None)
    )
    role = job.title if job else "the role"
    company_name = company.name if company else "your team"
    name = profile.name if profile else "Candidate"
    return (
        f"Hello,\n\nThank you for your message regarding the {role} role at {company_name}. "
        "I am interested in moving forward and would be glad to provide any additional "
        "information you need.\n\nBest regards,\n"
        f"{name}"
    )


def create_reply_draft(
    db: Session,
    thread: EmailThread,
    *,
    body_md: str | None = None,
    actor_id: str = "operator",
) -> EmailReplyDraft:
    if thread.classification in {"offer"}:
        raise EmailPlatformError("offers require explicit human handling; no automatic reply draft")
    inbound = db.scalar(
        select(EmailMessage)
        .where(EmailMessage.thread_id == thread.id, EmailMessage.direction == "inbound")
        .order_by(EmailMessage.received_at.desc(), EmailMessage.created_at.desc())
        .limit(1)
    )
    body = (body_md or "").strip() or _default_reply_body(db, thread)
    checks = _reply_fact_check(db, thread, body)
    if not checks["passed"]:
        raise EmailPlatformError(
            "reply draft failed the fact gate: "
            + ", ".join(key for key, ok in checks["checks"].items() if not ok)
        )
    now = _now()
    digest = hashlib.sha256(body.encode()).hexdigest()
    draft = EmailReplyDraft(
        thread_id=thread.id,
        in_reply_to_message_id=inbound.id if inbound else None,
        body_md=body,
        content_hash=digest,
        fact_check=checks,
        status="draft",
    )
    db.add(draft)
    db.flush()
    record_audit(
        db,
        action="email.reply_draft.created",
        entity_type="email_reply_draft",
        entity_id=draft.id,
        actor_id=actor_id,
        payload={"thread_id": str(thread.id), "content_hash": digest},
        created_at=now,
    )
    return draft


def approve_and_send_reply(
    db: Session,
    draft: EmailReplyDraft,
    *,
    actor_id: str = "operator",
    connector: EmailConnector | None = None,
    http_factory=None,
    imap_factory=None,
    now: datetime | None = None,
    settings: Settings | None = None,
) -> EmailReplyDraft:
    now = now or _now()
    settings = settings or get_settings()
    policy = get_policy(db)
    if not policy.email_send_enabled:
        raise EmailPlatformError("email sending is disabled by policy (email_send_enabled=false)")
    if draft.status != "approved":
        raise EmailPlatformError(
            f"reply draft is {draft.status}; approve it explicitly before sending"
        )
    if hashlib.sha256(draft.body_md.encode()).hexdigest() != draft.content_hash:
        raise EmailPlatformError("reply draft changed after generation; regenerate it")
    thread = db.get(EmailThread, draft.thread_id)
    if thread is None:
        raise EmailPlatformError("email thread not found")
    account = db.get(EmailAccount, thread.account_id)
    if account is None or not account.enabled:
        raise EmailPlatformError("email account is not connected or enabled")
    inbound = (
        db.get(EmailMessage, draft.in_reply_to_message_id) if draft.in_reply_to_message_id else None
    )
    if inbound is None:
        inbound = db.scalar(
            select(EmailMessage)
            .where(EmailMessage.thread_id == thread.id, EmailMessage.direction == "inbound")
            .order_by(EmailMessage.received_at.desc())
            .limit(1)
        )
    if inbound is None:
        raise EmailPlatformError("no inbound message to reply to")
    if email_suppressed(db, inbound.from_address):
        raise EmailPlatformError("recipient is on the suppression list")
    config = _secret_config(db, account, settings=settings)
    conn = connector or build_connector(
        account, config, http_factory=http_factory, imap_factory=imap_factory
    )
    draft.approved_by = actor_id
    draft.approved_at = now
    draft.status = "sending"
    db.flush()
    subject = thread.subject or "Your application"
    if not subject.lower().startswith("re:"):
        subject = f"Re: {subject}"
    try:
        message_id = conn.send(
            to_address=inbound.from_address,
            subject=subject,
            body=draft.body_md,
            in_reply_to_provider_id=inbound.provider_message_id,
        )
    except Exception as exc:
        draft.status = "failed"
        draft.error = f"{type(exc).__name__}: {str(exc)[:400]}"
        db.flush()
        record_audit(
            db,
            action="email.reply.send_failed",
            entity_type="email_reply_draft",
            entity_id=draft.id,
            actor_id=actor_id,
            payload={"error": draft.error},
            created_at=_now(),
        )
        raise EmailPlatformError(f"reply send failed: {draft.error}") from exc
    outbound = EmailMessage(
        thread_id=thread.id,
        provider_message_id=str(message_id),
        direction="outbound",
        from_address=account.email_address,
        to_addresses=[inbound.from_address],
        subject=subject,
        snippet=" ".join(draft.body_md.split())[:500],
        body_text=draft.body_md,
        sent_at=now,
        content_hash=draft.content_hash,
    )
    db.add(outbound)
    draft.status = "sent"
    draft.sent_message_id = str(message_id)
    draft.error = None
    thread.needs_reply = False
    thread.last_message_at = now
    db.flush()
    record_audit(
        db,
        action="email.reply.sent",
        entity_type="email_reply_draft",
        entity_id=draft.id,
        actor_id=actor_id,
        payload={
            "thread_id": str(thread.id),
            "provider_message_id": str(message_id),
            "content_hash": draft.content_hash,
        },
        created_at=now,
    )
    return draft


def _draft_outreach_text(db: Session, application: JobApplication, person: Person) -> str:
    job, company, profile = _application_context(db, application)
    first = (person.full_name or "there").split()[0]
    role = job.title if job else "the role"
    company_name = company.name if company else "your team"
    name = profile.name if profile else "Candidate"
    return (
        f"Hello {first},\n\nI am reaching out about the {role} opportunity at {company_name}. "
        "I believe my background is relevant to the role and I would welcome a short "
        "conversation if you are the right person to speak with.\n\nBest regards,\n"
        f"{name}"
    )


def create_outreach_drafts(
    db: Session,
    application: JobApplication,
    *,
    actor_id: str = "operator",
    max_contacts: int = 2,
) -> list[ApplicationContact]:
    job = db.get(JobOpening, application.job_id)
    if job is None:
        raise EmailPlatformError("job not found")
    now = _now()
    company = db.get(Company, job.company_id) if job.company_id else None
    # Rolling 30-day cap per company (all applications).
    since = now - timedelta(days=30)
    recent_contacts = (
        db.scalar(
            select(func.count(ApplicationContact.id))
            .join(JobApplication, JobApplication.id == ApplicationContact.application_id)
            .join(JobOpening, JobOpening.id == JobApplication.job_id)
            .where(JobOpening.company_id == job.company_id)
            .where(ApplicationContact.status.in_(["contacted", "responded"]))
            .where(ApplicationContact.contacted_at >= since)
        )
        or 0
    )
    remaining = max(0, min(max_contacts, 2) - int(recent_contacts))
    if remaining == 0:
        return []
    contacts = job_contacts_payload(db, job)
    preferred = {"hiring_manager": 0, "internal_recruiter": 1}
    candidates = []
    for contact in contacts:
        role = str(contact.get("role_type") or "other")
        if role not in preferred:
            continue
        emails = contact.get("emails") or []
        if not emails:
            continue
        candidates.append((preferred[role], float(contact.get("relevance_score") or 0), contact))
    candidates.sort(key=lambda item: (item[0], -item[1]))
    created: list[ApplicationContact] = []
    for _rank, _score, contact in candidates:
        if len(created) >= remaining:
            break
        person = db.get(Person, _as_uuid(contact.get("person_id")))
        if person is None:
            continue
        existing = db.scalar(
            select(ApplicationContact).where(
                ApplicationContact.application_id == application.id,
                ApplicationContact.person_id == person.id,
                ApplicationContact.channel == "email",
            )
        )
        if existing is not None:
            continue
        method = next(
            (
                m
                for m in eligible_email_methods(db, person, company=company)
                if m.value == contact["emails"][0]["email"] and is_exportable_contact(m)
            ),
            None,
        )
        if method is None:
            continue
        text = _draft_outreach_text(db, application, person)
        digest = hashlib.sha256(text.encode()).hexdigest()
        row = ApplicationContact(
            application_id=application.id,
            person_id=person.id,
            contact_method_id=method.id,
            channel="email",
            status="planned",
            draft_text=text,
            content_hash=digest,
            notes="outreach draft requires explicit approval before sending",
        )
        db.add(row)
        db.flush()
        created.append(row)
        record_audit(
            db,
            action="outreach.draft_created",
            entity_type="application_contact",
            entity_id=row.id,
            actor_id=actor_id,
            payload={"application_id": str(application.id), "person_id": str(person.id)},
            created_at=now,
        )
    return created


def _thread_for_application(db: Session, application: JobApplication) -> EmailThread | None:
    return db.scalar(
        select(EmailThread).where(EmailThread.application_id == application.id).limit(1)
    )


def approve_outreach_draft(
    db: Session,
    contact: ApplicationContact,
    *,
    actor_id: str = "operator",
) -> ApplicationContact:
    if contact.status != "planned" or not contact.draft_text:
        raise EmailPlatformError("outreach draft is not planned/ready")
    if hashlib.sha256(contact.draft_text.encode()).hexdigest() != contact.content_hash:
        raise EmailPlatformError("outreach draft changed after generation; regenerate it")
    now = _now()
    contact.approved_by = actor_id
    contact.approved_at = now
    db.flush()
    record_audit(
        db,
        action="outreach.approved",
        entity_type="application_contact",
        entity_id=contact.id,
        actor_id=actor_id,
        payload={"content_hash": contact.content_hash},
        created_at=now,
    )
    return contact


def approve_and_send_outreach(
    db: Session,
    contact: ApplicationContact,
    *,
    actor_id: str = "operator",
    connector: EmailConnector | None = None,
    http_factory=None,
    imap_factory=None,
    now: datetime | None = None,
    settings: Settings | None = None,
) -> ApplicationContact:
    now = now or _now()
    settings = settings or get_settings()
    policy = get_policy(db)
    if not policy.email_send_enabled:
        raise EmailPlatformError("email sending is disabled by policy (email_send_enabled=false)")
    if contact.status != "planned" or not contact.draft_text:
        raise EmailPlatformError("outreach draft is not planned/ready")
    if contact.approved_by is None:
        raise EmailPlatformError("outreach draft must be explicitly approved before sending")
    if hashlib.sha256(contact.draft_text.encode()).hexdigest() != contact.content_hash:
        raise EmailPlatformError("outreach draft changed after generation; regenerate it")
    application = db.get(JobApplication, contact.application_id)
    person = db.get(Person, contact.person_id)
    if application is None or person is None:
        raise EmailPlatformError("outreach application/person not found")
    if person.suppressed:
        raise EmailPlatformError("person is suppressed")
    job = db.get(JobOpening, application.job_id)
    company = db.get(Company, job.company_id) if job and job.company_id else None
    method = db.get(ContactMethod, contact.contact_method_id) if contact.contact_method_id else None
    if method is None:
        method = next(
            (
                m
                for m in eligible_email_methods(db, person, company=company)
                if is_exportable_contact(m)
            ),
            None,
        )
    if method is None or not is_exportable_contact(method):
        raise EmailPlatformError("no approved exportable email for this contact")
    if email_suppressed(db, method.value, company=company):
        raise EmailPlatformError("email is suppressed")
    account = db.scalar(
        select(EmailAccount)
        .where(EmailAccount.enabled.is_(True))
        .order_by(EmailAccount.created_at.asc())
    )
    if account is None:
        raise EmailPlatformError("no connected email account is enabled")
    config = _secret_config(db, account, settings=settings)
    conn = connector or build_connector(
        account, config, http_factory=http_factory, imap_factory=imap_factory
    )
    subject = f"Regarding the {job.title if job else 'role'} opportunity"
    try:
        message_id = conn.send(to_address=method.value, subject=subject, body=contact.draft_text)
    except Exception as exc:
        record_audit(
            db,
            action="outreach.send_failed",
            entity_type="application_contact",
            entity_id=contact.id,
            actor_id=actor_id,
            payload={"error": f"{type(exc).__name__}: {str(exc)[:300]}"},
            created_at=_now(),
        )
        raise EmailPlatformError(
            f"outreach send failed: {type(exc).__name__}: {str(exc)[:300]}"
        ) from exc
    contact.status = "contacted"
    contact.contacted_at = now
    contact.approved_by = actor_id
    contact.approved_at = now
    contact.sent_message_id = str(message_id)
    contact.contact_method_id = method.id
    application.last_contact_at = now
    application.updated_at = now
    # Keep an outbound record in the email timeline when a thread exists.
    thread = _thread_for_application(db, application)
    if thread is not None:
        db.add(
            EmailMessage(
                thread_id=thread.id,
                provider_message_id=str(message_id),
                direction="outbound",
                from_address=account.email_address,
                to_addresses=[method.value],
                subject=subject,
                snippet=" ".join(contact.draft_text.split())[:500],
                body_text=contact.draft_text,
                sent_at=now,
                content_hash=contact.content_hash,
            )
        )
    db.flush()
    _add_event(
        db,
        application,
        kind="contact_logged",
        note=f"outreach sent to {person.full_name}",
        payload={
            "contact_id": str(contact.id),
            "person_id": str(person.id),
            "provider_message_id": str(message_id),
        },
        created_by=actor_id,
        occurred_at=now,
        actor_type="human",
        actor_id=actor_id,
    )
    record_audit(
        db,
        action="outreach.sent",
        entity_type="application_contact",
        entity_id=contact.id,
        actor_id=actor_id,
        payload={
            "application_id": str(application.id),
            "person_id": str(person.id),
            "provider_message_id": str(message_id),
        },
        created_at=now,
    )
    return contact


def create_interview(
    db: Session,
    *,
    application_id: Any | None = None,
    thread_id: Any | None = None,
    round_name: str | None = None,
    kind: str = "video",
    starts_at: datetime | None = None,
    ends_at: datetime | None = None,
    timezone: str = "Asia/Dubai",
    location: str | None = None,
    meeting_url: str | None = None,
    interviewers: list[Any] | None = None,
    status: str = "scheduled",
    source: str = "manual",
    confirmed_by_human: bool = True,
    notes: str | None = None,
    actor_id: str = "operator",
) -> Interview:
    if application_id is not None and db.get(JobApplication, application_id) is None:
        raise EmailPlatformError("application not found")
    if starts_at is not None and ends_at is not None and ends_at < starts_at:
        raise EmailPlatformError("interview ends_at must be after starts_at")
    row = Interview(
        application_id=application_id,
        thread_id=thread_id,
        round_name=round_name,
        kind=kind,
        starts_at=starts_at,
        ends_at=ends_at,
        timezone=timezone or "Asia/Dubai",
        location=location,
        meeting_url=meeting_url,
        interviewers=interviewers or [],
        status=status,
        source=source,
        confirmed_by_human=confirmed_by_human,
        notes=notes,
    )
    db.add(row)
    db.flush()
    record_audit(
        db,
        action="interview.created",
        entity_type="interview",
        entity_id=row.id,
        actor_id=actor_id,
        payload={
            "application_id": str(application_id) if application_id else None,
            "status": status,
            "source": source,
        },
    )
    return row


def update_interview(
    db: Session,
    row: Interview,
    changes: dict[str, Any],
    *,
    actor_id: str = "operator",
) -> Interview:
    allowed = {
        "round_name",
        "kind",
        "starts_at",
        "ends_at",
        "timezone",
        "location",
        "meeting_url",
        "interviewers",
        "status",
        "confirmed_by_human",
        "notes",
    }
    applied: dict[str, Any] = {}
    for key, value in changes.items():
        if key in allowed and getattr(row, key) != value:
            setattr(row, key, value)
            applied[key] = value.isoformat() if isinstance(value, datetime) else value
    if row.starts_at is not None and row.ends_at is not None and row.ends_at < row.starts_at:
        raise EmailPlatformError("interview ends_at must be after starts_at")
    if "confirmed_by_human" in applied and row.confirmed_by_human and row.source == "email":
        row.status = "scheduled"
    if applied:
        record_audit(
            db,
            action="interview.updated",
            entity_type="interview",
            entity_id=row.id,
            actor_id=actor_id,
            payload={"changes": applied},
        )
    db.flush()
    return row


def _ics_escape(value: str | None) -> str:
    return (
        (value or "")
        .replace("\\", "\\\\")
        .replace("\n", "\\n")
        .replace(",", "\\,")
        .replace(";", "\\;")
    )


def interview_ics(row: Interview) -> str:
    def fmt(dt: datetime) -> str:
        aware = _aware(dt) or datetime.now(UTC)
        return aware.astimezone(UTC).strftime("%Y%m%dT%H%M%SZ")

    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//LeadForge//Interviews//EN",
        "CALSCALE:GREGORIAN",
        "BEGIN:VEVENT",
        f"UID:{row.id}@leadforge.local",
        f"DTSTAMP:{fmt(datetime.now(UTC))}",
    ]
    if row.starts_at is not None:
        lines.append(f"DTSTART:{fmt(row.starts_at)}")
    if row.ends_at is not None:
        lines.append(f"DTEND:{fmt(row.ends_at)}")
    lines.append(f"SUMMARY:{_ics_escape(row.round_name or 'Interview')}")
    if row.location:
        lines.append(f"LOCATION:{_ics_escape(row.location)}")
    description = " ".join(filter(None, [row.meeting_url, row.notes]))
    if description:
        lines.append(f"DESCRIPTION:{_ics_escape(description)}")
    lines.append(f"STATUS:{'CONFIRMED' if row.confirmed_by_human else 'TENTATIVE'}")
    lines.append("END:VEVENT")
    lines.append("END:VCALENDAR")
    return "\r\n".join(lines) + "\r\n"


def account_payload(account: EmailAccount) -> dict[str, Any]:
    return {
        "id": str(account.id),
        "provider": account.provider,
        "email_address": account.email_address,
        "secret_id": str(account.secret_id) if account.secret_id else None,
        "scopes": account.scopes or [],
        "enabled": bool(account.enabled),
        "last_sync_at": account.last_sync_at.isoformat() if account.last_sync_at else None,
        "last_error": account.last_error,
        "created_at": account.created_at.isoformat() if account.created_at else None,
    }


def message_payload(
    message: EmailMessage, classification: EmailClassification | None = None
) -> dict[str, Any]:
    return {
        "id": str(message.id),
        "thread_id": str(message.thread_id),
        "provider_message_id": message.provider_message_id,
        "direction": message.direction,
        "from_address": message.from_address,
        "to_addresses": message.to_addresses or [],
        "cc_addresses": message.cc_addresses or [],
        "subject": message.subject,
        "snippet": message.snippet,
        "body_text": message.body_text,
        "received_at": message.received_at.isoformat() if message.received_at else None,
        "sent_at": message.sent_at.isoformat() if message.sent_at else None,
        "attachments": message.attachments or [],
        "untrusted_flags": message.untrusted_flags or {},
        "classification": (
            {
                "id": str(classification.id),
                "category": classification.category,
                "confidence": classification.confidence,
                "evidence": classification.evidence or {},
                "method": classification.method,
                "status": classification.status,
                "human_category": classification.human_category,
                "decided_by": classification.decided_by,
                "decided_at": classification.decided_at.isoformat()
                if classification.decided_at
                else None,
            }
            if classification is not None
            else None
        ),
    }


def thread_list_payload(db: Session, thread: EmailThread) -> dict[str, Any]:
    messages = list(
        db.scalars(
            select(EmailMessage)
            .where(EmailMessage.thread_id == thread.id)
            .order_by(EmailMessage.received_at.asc(), EmailMessage.created_at.asc())
        ).all()
    )
    classifications = {
        row.message_id: row
        for row in db.scalars(
            select(EmailClassification).where(
                EmailClassification.message_id.in_([m.id for m in messages])
            )
        ).all()
    }
    drafts = list(
        db.scalars(
            select(EmailReplyDraft)
            .where(EmailReplyDraft.thread_id == thread.id)
            .order_by(EmailReplyDraft.created_at.desc())
        ).all()
    )
    application = db.get(JobApplication, thread.application_id) if thread.application_id else None
    job = db.get(JobOpening, application.job_id) if application else None
    company = db.get(Company, job.company_id) if job and job.company_id else None
    return {
        "id": str(thread.id),
        "account_id": str(thread.account_id),
        "provider_thread_id": thread.provider_thread_id,
        "subject": thread.subject,
        "participants": thread.participants or [],
        "application_id": str(thread.application_id) if thread.application_id else None,
        "job_title": job.title if job else None,
        "company_name": company.name if company else None,
        "classification": thread.classification,
        "classification_status": thread.classification_status,
        "link_status": thread.link_status,
        "needs_reply": bool(thread.needs_reply),
        "last_message_at": thread.last_message_at.isoformat() if thread.last_message_at else None,
        "messages": [message_payload(m, classifications.get(m.id)) for m in messages],
        "drafts": [reply_draft_payload(d) for d in drafts],
    }


def reply_draft_payload(draft: EmailReplyDraft) -> dict[str, Any]:
    return {
        "id": str(draft.id),
        "thread_id": str(draft.thread_id),
        "in_reply_to_message_id": str(draft.in_reply_to_message_id)
        if draft.in_reply_to_message_id
        else None,
        "body_md": draft.body_md,
        "content_hash": draft.content_hash,
        "fact_check": draft.fact_check or {},
        "status": draft.status,
        "approved_by": draft.approved_by,
        "approved_at": draft.approved_at.isoformat() if draft.approved_at else None,
        "sent_message_id": draft.sent_message_id,
        "error": draft.error,
        "created_at": draft.created_at.isoformat() if draft.created_at else None,
    }


def outreach_payload(contact: ApplicationContact, person: Person | None) -> dict[str, Any]:
    return {
        "id": str(contact.id),
        "application_id": str(contact.application_id),
        "person_id": str(contact.person_id),
        "person_name": person.full_name if person else None,
        "person_title": person.current_title if person else None,
        "channel": contact.channel,
        "role_type": contact.role_type,
        "status": contact.status,
        "draft_text": contact.draft_text,
        "content_hash": contact.content_hash,
        "approved_by": contact.approved_by,
        "approved_at": contact.approved_at.isoformat() if contact.approved_at else None,
        "contacted_at": contact.contacted_at.isoformat() if contact.contacted_at else None,
        "sent_message_id": contact.sent_message_id,
        "notes": contact.notes,
        "created_at": contact.created_at.isoformat() if contact.created_at else None,
    }


def interview_payload(row: Interview) -> dict[str, Any]:
    return {
        "id": str(row.id),
        "application_id": str(row.application_id) if row.application_id else None,
        "thread_id": str(row.thread_id) if row.thread_id else None,
        "round_name": row.round_name,
        "kind": row.kind,
        "starts_at": row.starts_at.isoformat() if row.starts_at else None,
        "ends_at": row.ends_at.isoformat() if row.ends_at else None,
        "timezone": row.timezone,
        "location": row.location,
        "meeting_url": row.meeting_url,
        "interviewers": row.interviewers or [],
        "status": row.status,
        "source": row.source,
        "confirmed_by_human": bool(row.confirmed_by_human),
        "notes": row.notes,
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
    }


def build_daily_summary(db: Session, *, summary_date: str | None = None) -> dict[str, Any]:
    from app.models import DailySummary
    from app.services.poc_analytics import poc_summary

    day = summary_date or date.today().isoformat()
    summary = poc_summary(db)
    upcoming_interviews = list(
        db.scalars(
            select(Interview)
            .where(Interview.starts_at >= datetime.now(UTC))
            .order_by(Interview.starts_at.asc())
            .limit(10)
        ).all()
    )
    threads_needing_reply = int(
        db.scalar(select(func.count(EmailThread.id)).where(EmailThread.needs_reply.is_(True))) or 0
    )
    uncertain = int(
        db.scalar(
            select(func.count(JobApplication.id)).where(
                JobApplication.submission_status == "submission_uncertain"
            )
        )
        or 0
    )
    submitted = int(
        db.scalar(
            select(func.count(JobApplication.id)).where(
                JobApplication.submission_status == "submitted"
            )
        )
        or 0
    )
    payload = {
        "summary_date": day,
        "generated_at": datetime.now(UTC).isoformat(),
        "awaiting_approval": summary["approvals"]["awaiting_approval"],
        "approved": summary["approvals"]["approved"],
        "submitted": submitted,
        "submission_uncertain": uncertain,
        "needs_reply_threads": threads_needing_reply,
        "upcoming_interviews": [interview_payload(row) for row in upcoming_interviews],
        "qualified_jobs": summary["qualification"]["qualified"],
        "jobs_active": summary["jobs"]["active"],
        "matches_total": summary["qualification"]["matches_total"],
    }
    markdown = (
        f"# LeadForge daily summary — {day}\n\n"
        f"- Active jobs: {payload['jobs_active']}\n"
        f"- Qualified jobs: {payload['qualified_jobs']}\n"
        f"- Awaiting approval: {payload['awaiting_approval']}\n"
        f"- Approved: {payload['approved']}\n"
        f"- Submitted: {payload['submitted']}\n"
        f"- Submission uncertain: {payload['submission_uncertain']}\n"
        f"- Email threads needing reply: {payload['needs_reply_threads']}\n"
        f"- Upcoming interviews: {len(upcoming_interviews)}\n"
    )
    row = db.scalar(select(DailySummary).where(DailySummary.summary_date == day))
    if row is None:
        row = DailySummary(summary_date=day, payload=payload, markdown=markdown)
        db.add(row)
    else:
        row.payload = payload
        row.markdown = markdown
    db.flush()
    return {"summary_date": day, "payload": payload, "markdown": markdown}


def oauth_state_token(payload: dict[str, Any]) -> str:
    plain = json.dumps(payload, sort_keys=True)
    ciphertext, nonce = encrypt_value(plain, aad="oauth_state")
    return base64.urlsafe_b64encode(f"{nonce}:{ciphertext}".encode()).decode()


def decode_oauth_state(token: str) -> dict[str, Any]:
    raw = base64.urlsafe_b64decode(token.encode()).decode()
    nonce, ciphertext = raw.split(":", 1)
    plain = decrypt_value(ciphertext, nonce, aad="oauth_state")
    data = json.loads(plain)
    if not isinstance(data, dict):
        raise EmailPlatformError("invalid OAuth state")
    return data


def oauth_authorization_url(
    provider: str,
    email_address: str,
    *,
    settings: Settings | None = None,
) -> str:
    settings = settings or get_settings()
    redirect_uri = (
        settings.email_oauth_redirect_url or f"{settings.api_base_url}/api/email/oauth/callback"
    )
    state = oauth_state_token({"provider": provider, "email": email_address})
    provider = provider.lower()
    if provider == "gmail":
        if not (settings.gmail_client_id and settings.gmail_client_secret):
            raise EmailPlatformError("Gmail OAuth client credentials are not configured")
        params = {
            "client_id": settings.gmail_client_id,
            "redirect_uri": redirect_uri,
            "response_type": "code",
            "scope": "https://www.googleapis.com/auth/gmail.readonly https://www.googleapis.com/auth/gmail.send",
            "access_type": "offline",
            "prompt": "consent",
            "login_hint": email_address,
            "state": state,
        }
        return "https://accounts.google.com/o/oauth2/v2/auth?" + urlencode(params)
    if provider in {"microsoft", "graph", "microsoft365"}:
        if not (settings.microsoft_client_id and settings.microsoft_client_secret):
            raise EmailPlatformError("Microsoft OAuth client credentials are not configured")
        tenant = settings.microsoft_tenant_id or "common"
        params = {
            "client_id": settings.microsoft_client_id,
            "redirect_uri": redirect_uri,
            "response_type": "code",
            "response_mode": "query",
            "scope": "offline_access https://graph.microsoft.com/Mail.ReadWrite https://graph.microsoft.com/Mail.Send",
            "login_hint": email_address,
            "state": state,
        }
        return f"https://login.microsoftonline.com/{tenant}/oauth2/v2.0/authorize?" + urlencode(
            params
        )
    raise EmailPlatformError("OAuth connect supports gmail and microsoft providers")


def complete_oauth_callback(
    db: Session,
    *,
    code: str,
    state: str,
    http_factory=None,
    settings: Settings | None = None,
) -> EmailAccount:
    settings = settings or get_settings()
    payload = decode_oauth_state(state)
    provider = str(payload.get("provider") or "").lower()
    email_address = str(payload.get("email") or "").lower()
    if not code or not email_address:
        raise EmailPlatformError("OAuth callback requires code and email state")
    redirect_uri = (
        settings.email_oauth_redirect_url or f"{settings.api_base_url}/api/email/oauth/callback"
    )
    factory = http_factory or (lambda: httpx.Client(timeout=20.0))
    if provider == "gmail":
        token_url = "https://oauth2.googleapis.com/token"  # noqa: S105
        data = {
            "code": code,
            "client_id": settings.gmail_client_id,
            "client_secret": settings.gmail_client_secret,
            "redirect_uri": redirect_uri,
            "grant_type": "authorization_code",
        }
    elif provider in {"microsoft", "graph", "microsoft365"}:
        tenant = settings.microsoft_tenant_id or "common"
        token_url = f"https://login.microsoftonline.com/{tenant}/oauth2/v2.0/token"
        data = {
            "code": code,
            "client_id": settings.microsoft_client_id,
            "client_secret": settings.microsoft_client_secret,
            "redirect_uri": redirect_uri,
            "grant_type": "authorization_code",
            "scope": "offline_access https://graph.microsoft.com/Mail.ReadWrite https://graph.microsoft.com/Mail.Send",
        }
        provider = "microsoft"
    else:
        raise EmailPlatformError("unsupported OAuth provider")
    with factory() as client:
        resp = client.post(token_url, data=data)
        if resp.status_code >= 400:
            raise EmailPlatformError(f"OAuth token exchange failed: HTTP {resp.status_code}")
        tokens = resp.json()
    secret_config = {
        "client_id": settings.gmail_client_id
        if provider == "gmail"
        else settings.microsoft_client_id,
        "client_secret": settings.gmail_client_secret
        if provider == "gmail"
        else settings.microsoft_client_secret,
        "refresh_token": tokens.get("refresh_token"),
        "access_token": tokens.get("access_token"),
        "email_address": email_address,
        "tenant_id": settings.microsoft_tenant_id or "common",
    }
    secret = store_secret(
        db,
        name=f"email:{email_address}",
        value=secret_config,
        kind=f"email_{provider}",
        scopes=["email_read", "email_send"],
        actor_id="oauth_callback",
        settings=settings,
    )
    account = db.scalar(select(EmailAccount).where(EmailAccount.email_address == email_address))
    if account is None:
        account = EmailAccount(
            provider=provider,
            email_address=email_address,
            secret_id=secret.id,
            scopes=["email_read", "email_send"],
            enabled=True,
        )
        db.add(account)
    else:
        account.provider = provider
        account.secret_id = secret.id
        account.enabled = True
        account.scopes = ["email_read", "email_send"]
    db.flush()
    record_audit(
        db,
        action="email_account.oauth_connected",
        entity_type="email_account",
        entity_id=account.id,
        actor_id="oauth_callback",
        payload={"provider": provider, "email_address": email_address},
    )
    return account


def connect_imap_account(
    db: Session,
    *,
    email_address: str,
    config: dict[str, Any],
    actor_id: str = "operator",
    settings: Settings | None = None,
) -> EmailAccount:
    if not email_address or not config.get("host"):
        raise EmailPlatformError("IMAP account requires email_address and config.host")
    address = email_address.strip().lower()
    secret = store_secret(
        db,
        name=f"email:{address}",
        value=config,
        kind="email_imap",
        scopes=["email_read", "email_send"],
        actor_id=actor_id,
        settings=settings,
    )
    account = db.scalar(select(EmailAccount).where(EmailAccount.email_address == address))
    if account is None:
        account = EmailAccount(
            provider="imap",
            email_address=address,
            secret_id=secret.id,
            scopes=["email_read", "email_send"],
            enabled=True,
        )
        db.add(account)
    else:
        account.provider = "imap"
        account.secret_id = secret.id
        account.enabled = True
    db.flush()
    record_audit(
        db,
        action="email_account.imap_connected",
        entity_type="email_account",
        entity_id=account.id,
        actor_id=actor_id,
        payload={"email_address": address},
    )
    return account


__all__ = [
    "EMAIL_CATEGORIES",
    "EmailPlatformError",
    "account_payload",
    "approve_and_send_outreach",
    "approve_and_send_reply",
    "approve_outreach_draft",
    "build_daily_summary",
    "classify_email",
    "complete_oauth_callback",
    "connect_imap_account",
    "create_interview",
    "create_outreach_drafts",
    "create_reply_draft",
    "decode_oauth_state",
    "ingest_message",
    "interview_ics",
    "interview_payload",
    "message_payload",
    "oauth_authorization_url",
    "outreach_payload",
    "reply_draft_payload",
    "sync_account",
    "thread_list_payload",
    "update_interview",
]
