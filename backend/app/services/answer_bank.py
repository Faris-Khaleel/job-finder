"""Approved reusable answers for application forms.

Sensitive answers (work authorization, salary expectation, nationality,
disability, etc.) are stored only as AES-GCM ciphertext and never returned in
plaintext by the API. An answer must be explicitly approved before autopilot or
form filling can use it. Matching is deterministic keyword matching; unknown
questions stay ``needs_answer`` and block automation.
"""

from __future__ import annotations

import hashlib
import json
import re
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import AnswerBankEntry
from app.services.audit import record_audit
from app.services.secrets import decrypt_value, encrypt_value

# Canonical field key -> regex of question wording it answers.
QUESTION_PATTERNS: dict[str, re.Pattern[str]] = {
    "full_name": re.compile(
        r"\b(full\s+name|your\s+name|legal\s+name|first\s+and\s+last\s+name)\b", re.I
    ),
    "email": re.compile(r"\b(e-?mail|email\s+address)\b", re.I),
    "phone": re.compile(r"\b(phone|mobile|telephone|contact\s+number)\b", re.I),
    "work_authorization": re.compile(
        r"\b(authori[sz]ed\s+to\s+work|work\s+authori[sz]ation|right\s+to\s+work|"
        r"work\s+permit|residence\s+visa|visa\s+status|eligible\s+to\s+work)\b",
        re.I,
    ),
    "requires_sponsorship": re.compile(r"\b(visa\s+)?sponsor(?:ship)?\b", re.I),
    "notice_period": re.compile(
        r"\b(notice\s+period|when\s+can\s+you\s+start|start\s+date|availability\s+to\s+start|"
        r"available\s+to\s+start)\b",
        re.I,
    ),
    "salary_expectation": re.compile(
        r"\b(expected\s+salary|salary\s+expectation|salary\s+expectations|compensation\s+expectation|"
        r"expected\s+compensation|expected\s+pay|day\s+rate)\b",
        re.I,
    ),
    "location": re.compile(
        r"\b(current\s+location|where\s+are\s+you\s+based|your\s+location|city)\b", re.I
    ),
    "linkedin_url": re.compile(r"\blinkedin\b", re.I),
    "portfolio_url": re.compile(r"\b(portfolio|personal\s+website|github|website)\b", re.I),
    "years_experience": re.compile(r"\b(years\s+of\s+experience|how\s+many\s+years)\b", re.I),
    "relocation": re.compile(r"\b(relocat\w*|willing\s+to\s+move)\b", re.I),
    "languages": re.compile(r"\b(languages?|fluent|fluency)\b", re.I),
    "cover_letter": re.compile(
        r"\b(cover\s+letter|why\s+do\s+you\s+want|why\s+are\s+you\s+interested|motivation)\b",
        re.I,
    ),
    "nationality": re.compile(r"\b(nationality|citizenship|citizen)\b", re.I),
    "gender": re.compile(r"\b(gender|sex)\b", re.I),
    "date_of_birth": re.compile(r"\b(date\s+of\s+birth|birth\s*date|dob)\b", re.I),
    "disability": re.compile(r"\b(disability|disabled)\b", re.I),
    "veteran": re.compile(r"\b(veteran|military\s+service)\b", re.I),
    "criminal_record": re.compile(r"\b(criminal|conviction|background\s+check)\b", re.I),
    "drivers_license": re.compile(r"\b(driving\s+licen[cs]e|driver'?s\s+licen[cs]e)\b", re.I),
}

SENSITIVE_FIELDS = {
    "nationality",
    "gender",
    "date_of_birth",
    "disability",
    "veteran",
    "criminal_record",
    "salary_expectation",
    "work_authorization",
    "requires_sponsorship",
    "drivers_license",
}

_WORD_RE = re.compile(r"[a-z0-9]+")


def normalize_key(value: str) -> str:
    key = re.sub(r"[^a-z0-9]+", "_", (value or "").strip().lower())
    return key.strip("_")[:120]


def canonical_field_for_question(question_text: str) -> tuple[str | None, float]:
    for field_key, rx in QUESTION_PATTERNS.items():
        if rx.search(question_text or ""):
            return field_key, 0.9
    return None, 0.0


def question_is_sensitive(question_text: str) -> bool:
    field_key, _ = canonical_field_for_question(question_text)
    return field_key in SENSITIVE_FIELDS


def _token_set(text: str | None) -> set[str]:
    return {token for token in _WORD_RE.findall((text or "").lower()) if len(token) > 2}


def match_answer(
    question_text: str, entries: list[AnswerBankEntry]
) -> tuple[AnswerBankEntry | None, str, float]:
    """Deterministically match a question to an active answer-bank entry."""
    if not entries:
        return None, "none", 0.0
    field_key, field_conf = canonical_field_for_question(question_text)
    q_tokens = _token_set(question_text)
    best: AnswerBankEntry | None = None
    best_score = 0.0
    for entry in entries:
        if not entry.active:
            continue
        score = 0.0
        if field_key and normalize_key(entry.key) == field_key:
            score = field_conf
        entry_key_tokens = _token_set(entry.key.replace("_", " "))
        entry_q_tokens = _token_set(entry.question)
        overlap = (q_tokens & entry_key_tokens) or (q_tokens & entry_q_tokens)
        if overlap:
            score = max(score, min(0.85, 0.35 + 0.12 * len(overlap)))
        if entry.question and entry.question.strip().lower() in (question_text or "").lower():
            score = max(score, 0.92)
        if score > best_score:
            best = entry
            best_score = score
    if best is None or best_score < 0.35:
        return None, "none", round(best_score, 3)
    method = "key" if field_key and normalize_key(best.key) == field_key else "keyword"
    return best, method, round(best_score, 3)


def match_value_for_question(
    question_text: str, answers: dict[str, str]
) -> tuple[str | None, str | None]:
    """Return ``(value, answer_key)`` from a pre-resolved answer map."""
    normalized = {normalize_key(key): value for key, value in answers.items()}
    field_key, _ = canonical_field_for_question(question_text)
    if field_key and field_key in normalized:
        return normalized[field_key], field_key
    q_tokens = _token_set(question_text)
    best_key: str | None = None
    best_score = 0
    for key in normalized:
        overlap = q_tokens & _token_set(key.replace("_", " "))
        if len(overlap) > best_score:
            best_score = len(overlap)
            best_key = key
    if (
        best_key is not None
        and best_score >= 1
        and (best_score >= 2 or best_key in QUESTION_PATTERNS)
    ):
        return normalized[best_key], best_key
    return None, None


def _answer_aad(profile_id: Any, key: str) -> str:
    return f"answer:{profile_id}:{key}"


def entry_value(entry: AnswerBankEntry) -> str:
    """Decrypt/resolve the stored answer text for outbound use only."""
    if entry.is_sensitive:
        if not entry.encrypted_answer:
            return ""
        return _decrypt_entry(entry)
    if entry.answer_text:
        return entry.answer_text
    if entry.structured_value is not None:
        return json.dumps(entry.structured_value, sort_keys=True)
    return ""


def _decrypt_entry(entry: AnswerBankEntry) -> str:
    # Ciphertext and nonce are packed as "<nonce_b64>:<ciphertext_b64>" to keep
    # the answer-bank table independent from the secrets table.
    if not entry.encrypted_answer or ":" not in entry.encrypted_answer:
        raise ValueError(f"answer '{entry.key}' has no encrypted value")
    nonce, ciphertext = entry.encrypted_answer.split(":", 1)
    return decrypt_value(
        ciphertext,
        nonce,
        aad=_answer_aad(entry.profile_id, entry.key),
    )


def answer_payload(entry: AnswerBankEntry) -> dict[str, Any]:
    return {
        "id": str(entry.id),
        "profile_id": str(entry.profile_id),
        "key": entry.key,
        "category": entry.category,
        "question": entry.question,
        "is_sensitive": bool(entry.is_sensitive),
        "requires_explicit_approval": bool(entry.requires_explicit_approval),
        "version": entry.version,
        "approved": entry.approved_at is not None,
        "approved_by": entry.approved_by,
        "approved_at": entry.approved_at.isoformat() if entry.approved_at else None,
        "active": bool(entry.active),
        "has_answer": bool(entry.encrypted_answer or entry.answer_text or entry.structured_value),
        "answer_text": None if entry.is_sensitive else entry.answer_text,
        "structured_value": None if entry.is_sensitive else entry.structured_value,
        "notes": entry.notes,
        "created_at": entry.created_at.isoformat() if entry.created_at else None,
        "updated_at": entry.updated_at.isoformat() if entry.updated_at else None,
    }


def upsert_answer(
    db: Session,
    *,
    profile_id: Any,
    key: str,
    category: str = "general",
    question: str | None = None,
    answer_text: str | None = None,
    structured_value: dict[str, Any] | None = None,
    is_sensitive: bool | None = None,
    requires_explicit_approval: bool | None = None,
    active: bool = True,
    notes: str | None = None,
    actor_id: str = "operator",
    approve: bool = False,
) -> AnswerBankEntry:
    norm_key = normalize_key(key)
    if not norm_key:
        raise ValueError("answer key is required")
    if is_sensitive is None:
        is_sensitive = norm_key in SENSITIVE_FIELDS or (
            question is not None and question_is_sensitive(question)
        )
    if requires_explicit_approval is None:
        requires_explicit_approval = bool(is_sensitive)
    if not answer_text and structured_value is None:
        raise ValueError("answer_text or structured_value is required")
    existing = db.scalar(
        select(AnswerBankEntry).where(
            AnswerBankEntry.profile_id == profile_id,
            AnswerBankEntry.key == norm_key,
        )
    )
    now = datetime.now(UTC)
    encrypted_answer: str | None = None
    stored_text: str | None = answer_text
    if is_sensitive:
        plain = (
            answer_text if answer_text is not None else json.dumps(structured_value, sort_keys=True)
        )
        ciphertext, nonce = encrypt_value(plain, aad=_answer_aad(profile_id, norm_key))
        encrypted_answer = f"{nonce}:{ciphertext}"
        stored_text = None
    payload_changed = True
    if existing is None:
        entry = AnswerBankEntry(
            profile_id=profile_id,
            key=norm_key,
            category=category or "general",
            question=question,
            answer_text=stored_text,
            encrypted_answer=encrypted_answer,
            structured_value=structured_value,
            is_sensitive=bool(is_sensitive),
            requires_explicit_approval=bool(requires_explicit_approval),
            version=1,
            active=active,
            notes=notes,
        )
        db.add(entry)
        db.flush()
        action = "answer_bank.created"
        version = 1
    else:
        entry = existing
        payload_changed = any(
            [
                entry.question != question,
                entry.answer_text != stored_text,
                entry.encrypted_answer != encrypted_answer,
                entry.structured_value != structured_value,
                entry.is_sensitive != bool(is_sensitive),
                entry.category != (category or "general"),
                entry.requires_explicit_approval != bool(requires_explicit_approval),
            ]
        )
        entry.category = category or "general"
        entry.question = question
        entry.answer_text = stored_text
        entry.encrypted_answer = encrypted_answer
        entry.structured_value = structured_value
        entry.is_sensitive = bool(is_sensitive)
        entry.requires_explicit_approval = bool(requires_explicit_approval)
        entry.active = active
        entry.notes = notes
        if payload_changed:
            entry.version = int(entry.version or 1) + 1
            entry.approved_at = None
            entry.approved_by = None
        action = "answer_bank.updated"
        version = int(entry.version or 1)
    if approve:
        entry.approved_by = actor_id
        entry.approved_at = now
        action = "answer_bank.approved"
    entry.updated_at = now
    db.flush()
    record_audit(
        db,
        action=action,
        entity_type="answer_bank",
        entity_id=entry.id,
        actor_id=actor_id,
        payload={
            "profile_id": str(profile_id),
            "key": norm_key,
            "version": version,
            "is_sensitive": bool(entry.is_sensitive),
            "approved": entry.approved_at is not None,
            "payload_changed": payload_changed,
        },
        created_at=now,
    )
    return entry


def approve_answer(
    db: Session, entry: AnswerBankEntry, *, actor_id: str = "operator"
) -> AnswerBankEntry:
    now = datetime.now(UTC)
    entry.approved_by = actor_id
    entry.approved_at = now
    db.flush()
    record_audit(
        db,
        action="answer_bank.approved",
        entity_type="answer_bank",
        entity_id=entry.id,
        actor_id=actor_id,
        payload={"profile_id": str(entry.profile_id), "key": entry.key, "version": entry.version},
        created_at=now,
    )
    return entry


def list_answers(
    db: Session, profile_id: Any, *, include_inactive: bool = False
) -> list[AnswerBankEntry]:
    stmt = select(AnswerBankEntry).where(AnswerBankEntry.profile_id == profile_id)
    if not include_inactive:
        stmt = stmt.where(AnswerBankEntry.active.is_(True))
    return list(
        db.scalars(stmt.order_by(AnswerBankEntry.category.asc(), AnswerBankEntry.key.asc())).all()
    )


def deactivate_answer(
    db: Session, entry: AnswerBankEntry, *, actor_id: str = "operator"
) -> AnswerBankEntry:
    entry.active = False
    entry.updated_at = datetime.now(UTC)
    db.flush()
    record_audit(
        db,
        action="answer_bank.deactivated",
        entity_type="answer_bank",
        entity_id=entry.id,
        actor_id=actor_id,
        payload={"key": entry.key},
    )
    return entry


def content_digest(entry: AnswerBankEntry) -> str:
    raw = f"{entry.key}:{entry.version}:{entry.encrypted_answer or entry.answer_text or ''}"
    return hashlib.sha256(raw.encode()).hexdigest()


__all__ = [
    "QUESTION_PATTERNS",
    "SENSITIVE_FIELDS",
    "answer_payload",
    "approve_answer",
    "canonical_field_for_question",
    "content_digest",
    "deactivate_answer",
    "entry_value",
    "list_answers",
    "match_answer",
    "match_value_for_question",
    "normalize_key",
    "question_is_sensitive",
    "upsert_answer",
]
