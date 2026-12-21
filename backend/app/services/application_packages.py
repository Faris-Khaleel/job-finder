"""Fact-gated application packages: CV selection, letters, answers, approval.

A package is an immutable-content snapshot per version. Editing creates a new
version with a new hash; approval binds the application to that exact hash.
Generated letters are deterministic and grounded only in profile/CV/job facts.
Sensitive answer-bank values are never written in plaintext into a package.
"""

from __future__ import annotations

import hashlib
import json
import re
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import (
    AnswerBankEntry,
    ApplicationPackage,
    ApplicationQuestion,
    CandidateCV,
    CandidateProfile,
    Company,
    JobApplication,
    JobCV,
    JobOpening,
)
from app.services.answer_bank import (
    entry_value,
    match_answer,
    normalize_key,
    question_is_sensitive,
)
from app.services.applications import _add_event
from app.services.audit import record_audit
from app.services.cv_tailoring import resolve_base_cv
from app.services.job_matching import extract_skills, skill_key

PACKAGE_GENERATOR = "deterministic-v1"

DEFAULT_QUESTIONS: tuple[dict[str, Any], ...] = (
    {
        "field_key": "full_name",
        "question_text": "Full name",
        "field_type": "text",
        "required": True,
        "source": "standard",
    },
    {
        "field_key": "email",
        "question_text": "Email address",
        "field_type": "email",
        "required": True,
        "source": "standard",
    },
    {
        "field_key": "phone",
        "question_text": "Phone number",
        "field_type": "tel",
        "required": True,
        "source": "standard",
    },
    {
        "field_key": "work_authorization",
        "question_text": "Are you authorized to work in the role country?",
        "field_type": "textarea",
        "required": True,
        "source": "standard",
    },
    {
        "field_key": "requires_sponsorship",
        "question_text": "Will you now or in the future require visa sponsorship?",
        "field_type": "radio",
        "required": True,
        "source": "standard",
    },
    {
        "field_key": "notice_period",
        "question_text": "What is your notice period or earliest start date?",
        "field_type": "text",
        "required": True,
        "source": "standard",
    },
)

DETECTED_QUESTION_PATTERNS: tuple[tuple[str, str, re.Pattern[str]], ...] = (
    (
        "salary_expectation",
        "salary",
        re.compile(
            r"\b(expected\s+salary|salary\s+expectation|expected\s+compensation|day\s+rate)\b", re.I
        ),
    ),
    (
        "location",
        "location",
        re.compile(r"\b(current\s+location|where\s+are\s+you\s+based|your\s+location)\b", re.I),
    ),
    ("linkedin_url", "profile", re.compile(r"\blinkedin\s+(?:profile|url)?\b", re.I)),
    ("portfolio_url", "profile", re.compile(r"\b(portfolio|github|personal\s+website)\b", re.I)),
    (
        "years_experience",
        "experience",
        re.compile(r"\b(years\s+of\s+experience|how\s+many\s+years)\b", re.I),
    ),
    ("relocation", "location", re.compile(r"\b(willing\s+to\s+relocate|relocation)\b", re.I)),
    ("languages", "general", re.compile(r"\b(languages?|fluency)\b", re.I)),
    (
        "cover_letter",
        "general",
        re.compile(
            r"\b(cover\s+letter|why\s+do\s+you\s+want|why\s+are\s+you\s+interested)\b", re.I
        ),
    ),
    ("nationality", "sensitive", re.compile(r"\b(nationality|citizenship)\b", re.I)),
    ("date_of_birth", "sensitive", re.compile(r"\b(date\s+of\s+birth|birth\s*date|dob)\b", re.I)),
    ("gender", "sensitive", re.compile(r"\b(gender|sex)\b", re.I)),
    ("disability", "sensitive", re.compile(r"\b(disability|disabled)\b", re.I)),
    ("veteran", "sensitive", re.compile(r"\b(veteran|military\s+service)\b", re.I)),
    (
        "criminal_record",
        "sensitive",
        re.compile(r"\b(criminal\s+record|conviction|background\s+check)\b", re.I),
    ),
)

_NUMBER_RE = re.compile(r"\d[\d,]*(?:\.\d+)?\+?")
_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_URL_RE = re.compile(r"https?://\S+", re.I)
_PHONE_RE = re.compile(r"\+?\d[\d\s().-]{7,}\d")
_STOP_LOWER = frozenset({"i", "my", "the", "a", "an", "and", "for", "at", "to", "of", "with"})


class PackageError(ValueError):
    """Package generation/approval/validation error."""


@dataclass
class QuestionSpec:
    field_key: str
    question_text: str
    field_type: str = "text"
    required: bool = True
    source: str = "description"
    options: list[str] | None = None


def _as_uuid(value: Any) -> uuid.UUID | None:
    if value is None:
        return None
    if isinstance(value, uuid.UUID):
        return value
    try:
        return uuid.UUID(str(value))
    except (ValueError, TypeError):
        return None


def _clean_text(value: Any) -> str | None:
    if value is None:
        return None
    text = re.sub(r"\s+", " ", str(value)).strip()
    return text or None


def _hash_json(payload: Any) -> str:
    encoded = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(encoded.encode()).hexdigest()


def _numbers(text: str | None) -> set[str]:
    return {match.replace(",", "") for match in _NUMBER_RE.findall(text or "")}


def extract_questions(
    job: JobOpening,
    *,
    html: str | None = None,
    include_standard: bool = True,
    extra_questions: list[dict[str, Any]] | None = None,
) -> list[QuestionSpec]:
    """Deterministically extract likely application questions.

    Standard identity/authorization questions are always included for every
    application package so autopilot can verify answer-bank coverage. Detected
    posting-specific questions are added once each.
    """
    specs: dict[str, QuestionSpec] = {}
    if include_standard:
        for item in DEFAULT_QUESTIONS:
            specs[item["field_key"]] = QuestionSpec(
                field_key=item["field_key"],
                question_text=item["question_text"],
                field_type=item["field_type"],
                required=bool(item["required"]),
                source=item["source"],
            )
    text = " ".join(filter(None, [job.title, job.description, html or ""]))
    for field_key, _category, pattern in DETECTED_QUESTION_PATTERNS:
        match = pattern.search(text)
        if not match or field_key in specs:
            continue
        matched_text = match.group(0)
        specs[field_key] = QuestionSpec(
            field_key=field_key,
            question_text=matched_text.strip(),
            field_type="checkbox" if field_key in {"relocation"} else "text",
            required=question_is_sensitive(field_key)
            or bool(
                re.search(
                    r"\b(required|must|mandatory|please\s+(?:answer|provide))\b",
                    text[max(0, match.start() - 80) : match.end() + 80],
                    re.I,
                )
            ),
            source="description",
        )
    for extra in extra_questions or []:
        field_key = normalize_key(str(extra.get("field_key") or extra.get("name") or ""))
        if not field_key:
            continue
        specs[field_key] = QuestionSpec(
            field_key=field_key,
            question_text=str(extra.get("question_text") or extra.get("label") or field_key),
            field_type=str(extra.get("field_type") or extra.get("type") or "text"),
            required=bool(extra.get("required", True)),
            source=str(extra.get("source") or "form"),
            options=list(extra.get("options") or []) or None,
        )
    return list(specs.values())


def _cv_skill_keys(profile: CandidateProfile, cv: CandidateCV | None) -> set[str]:
    keys: set[str] = set()
    for value in profile.skills or []:
        if value:
            keys.add(skill_key(str(value)))
    for value in (cv.skills if cv else None) or []:
        if value:
            keys.add(skill_key(str(value)))
    for skill in extract_skills((cv.content_md if cv else None) or ""):
        keys.add(skill_key(skill))
    return keys


def _cv_skill_displays(profile: CandidateProfile, cv: CandidateCV | None) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for value in [
        *(profile.skills or []),
        *((cv.skills if cv else None) or []),
        *extract_skills((cv.content_md if cv else None) or ""),
    ]:
        key = skill_key(str(value))
        if key and key not in seen:
            seen.add(key)
            out.append(str(value))
    return out


def matched_job_skills(
    job: JobOpening, profile: CandidateProfile, cv: CandidateCV | None
) -> list[str]:
    job_skills = [
        *extract_skills(job.description),
        *extract_skills(job.title),
        *(job.skills or []),
    ]
    allowed = _cv_skill_keys(profile, cv)
    seen: set[str] = set()
    out: list[str] = []
    for value in job_skills:
        key = skill_key(str(value))
        if key in allowed and key not in seen:
            seen.add(key)
            out.append(str(value))
    return out[:6]


def _profile_fact_numbers(profile: CandidateProfile) -> set[str]:
    values: list[str] = []
    if profile.years_experience is not None:
        values.append(f"{profile.years_experience:g}")
    if profile.notice_period_days is not None:
        values.append(str(profile.notice_period_days))
    if profile.salary_min is not None:
        values.append(f"{profile.salary_min:g}")
    out: set[str] = set()
    for value in values:
        out |= _numbers(value)
    return out


def package_fact_check(
    *,
    profile: CandidateProfile,
    cv: CandidateCV | None,
    job: JobOpening,
    company_name: str | None,
    texts: list[str | None],
) -> dict[str, Any]:
    base_md = (cv.content_md if cv else None) or ""
    base_skills = _cv_skill_keys(profile, cv)
    allowed_numbers = (
        _numbers(base_md)
        | _profile_fact_numbers(profile)
        | _numbers(job.title)
        | _numbers(company_name)
        | _numbers(job.location)
    )
    text = "\n".join(value for value in texts if value)
    new_numbers = sorted(_numbers(text) - allowed_numbers)
    unsupported_skills = [
        skill for skill in extract_skills(text) if skill_key(skill) not in base_skills
    ]
    base_lower = base_md.lower()
    new_contacts: list[str] = []
    for pattern in (_EMAIL_RE, _URL_RE, _PHONE_RE):
        for match in pattern.findall(text):
            candidate = match.strip()
            if candidate.lower() not in base_lower:
                new_contacts.append(candidate[:80])
    checks = {
        "numbers_ok": not new_numbers,
        "skills_subset": not unsupported_skills,
        "no_new_contact_details": not new_contacts,
    }
    return {
        "passed": checks["numbers_ok"]
        and checks["skills_subset"]
        and checks["no_new_contact_details"],
        "checks": checks,
        "new_numbers": new_numbers,
        "unsupported_skills": unsupported_skills[:10],
        "new_contact_details": new_contacts[:10],
        "base_sha256": hashlib.sha256(base_md.encode()).hexdigest(),
        "job_description_sha256": hashlib.sha256((job.description or "").encode()).hexdigest(),
    }


def _deterministic_letters(
    job: JobOpening,
    company: Company | None,
    profile: CandidateProfile,
    cv: CandidateCV | None,
) -> tuple[str, str, str]:
    company_name = company.name if company else "your team"
    matched = matched_job_skills(job, profile, cv)
    title = (profile.current_title or "").strip()
    intro_bits: list[str] = []
    if title:
        intro_bits.append(f"I am currently working as a {title}")
    if profile.years_experience is not None:
        intro_bits.append(f"with {profile.years_experience:g} years of experience")
    intro = " ".join(intro_bits).strip()
    if not intro:
        intro = "I have a background directly relevant to this role"
    skills_sentence = f" My hands-on work includes {', '.join(matched[:4])}." if matched else ""
    location_sentence = f" based in {job.location}" if job.location else ""
    introduction = (
        f"{profile.name} is a {title or 'candidate'} with "
        f"{profile.years_experience:g} years of experience"
        if profile.years_experience is not None
        else f"{profile.name} is a {title or 'candidate'}"
    )
    introduction = (
        introduction.rstrip(".") + f", interested in the {job.title} role at {company_name}."
    )
    cover_letter = (
        f"Dear Hiring Team at {company_name},\n\n"
        f"I am writing to apply for the {job.title} position{location_sentence}. "
        f"{intro}.{skills_sentence}\n\n"
        f"I would welcome the opportunity to discuss how my experience fits the "
        f"{job.title} role at {company_name}.\n\n"
        f"Sincerely,\n{profile.name}"
    )
    recruiter_message = (
        f"Hello, I am {profile.name}. I am interested in the {job.title} role at "
        f"{company_name}. {intro}.{skills_sentence} I would be glad to share more "
        "details if the role is still open."
    )
    return cover_letter, introduction, recruiter_message


def _cv_hash(cv: CandidateCV | None, job_cv: JobCV | None) -> str | None:
    if job_cv and job_cv.file_path and Path(job_cv.file_path).exists():
        return hashlib.sha256(Path(job_cv.file_path).read_bytes()).hexdigest()
    if cv and cv.content_md:
        return hashlib.sha256(cv.content_md.encode()).hexdigest()
    if cv and cv.file_path and Path(cv.file_path).exists():
        return hashlib.sha256(Path(cv.file_path).read_bytes()).hexdigest()
    return None


def package_hash(
    *,
    application_id: Any,
    cv_id: Any,
    job_cv_id: Any,
    cv_file_hash: str | None,
    cover_letter_md: str | None,
    introduction: str | None,
    recruiter_message: str | None,
    answers: list[dict[str, Any]],
    generator: str,
) -> str:
    return _hash_json(
        {
            "application_id": str(application_id),
            "cv_id": str(cv_id) if cv_id else None,
            "job_cv_id": str(job_cv_id) if job_cv_id else None,
            "cv_file_hash": cv_file_hash,
            "cover_letter_md": cover_letter_md or "",
            "introduction": introduction or "",
            "recruiter_message": recruiter_message or "",
            "answers": answers,
            "generator": generator,
        }
    )


def resolve_questions(
    db: Session,
    application: JobApplication,
    questions: list[QuestionSpec],
    entries: list[AnswerBankEntry],
) -> list[dict[str, Any]]:
    resolved: list[dict[str, Any]] = []
    for spec in questions:
        entry, method, confidence = match_answer(spec.question_text, entries)
        is_sensitive = bool(
            question_is_sensitive(spec.question_text) or (entry and entry.is_sensitive)
        )
        if entry is None:
            status = "needs_answer"
            snapshot: dict[str, Any] = {
                "field_key": spec.field_key,
                "question_text": spec.question_text,
                "field_type": spec.field_type,
                "required": spec.required,
                "source": spec.source,
                "options": spec.options,
                "is_sensitive": is_sensitive,
                "answer_bank_id": None,
                "answer_key": None,
                "matched_answer_version": None,
                "match_method": method,
                "match_confidence": confidence,
                "status": status,
                "value": None,
            }
        else:
            approved = entry.approved_at is not None and entry.active
            status = "matched" if approved else "needs_approval"
            value = entry_value(entry) if (approved and not entry.is_sensitive) else None
            snapshot = {
                "field_key": spec.field_key,
                "question_text": spec.question_text,
                "field_type": spec.field_type,
                "required": spec.required,
                "source": spec.source,
                "options": spec.options,
                "is_sensitive": bool(entry.is_sensitive),
                "answer_bank_id": str(entry.id),
                "answer_key": entry.key,
                "matched_answer_version": entry.version,
                "match_method": method,
                "match_confidence": confidence,
                "status": status,
                "value": value,
            }
        resolved.append(snapshot)
    return resolved


def _sync_question_rows(
    db: Session,
    application: JobApplication,
    package: ApplicationPackage,
    answers: list[dict[str, Any]],
) -> None:
    for item in answers:
        db.add(
            ApplicationQuestion(
                application_id=application.id,
                package_id=package.id,
                source=item.get("source") or "description",
                field_key=item["field_key"],
                question_text=item["question_text"],
                field_type=item.get("field_type") or "text",
                required=bool(item.get("required", True)),
                options=item.get("options"),
                is_sensitive=bool(item.get("is_sensitive")),
                answer_bank_id=_as_uuid(item.get("answer_bank_id")),
                matched_answer_version=item.get("matched_answer_version"),
                match_method=item.get("match_method"),
                match_confidence=item.get("match_confidence"),
                status=item.get("status") or "needs_answer",
                notes=None,
            )
        )


def _event(
    db: Session,
    application: JobApplication,
    kind: str,
    *,
    note: str | None,
    payload: dict[str, Any] | None,
    actor_id: str,
    actor_type: str = "human",
    occurred_at: datetime | None = None,
) -> None:
    _add_event(
        db,
        application,
        kind=kind,
        note=note,
        payload=payload,
        created_by=actor_id,
        occurred_at=occurred_at or datetime.now(UTC),
        actor_type=actor_type,
        actor_id=actor_id,
    )


def create_package(
    db: Session,
    application: JobApplication,
    *,
    actor_id: str = "operator",
    actor_type: str = "human",
    cover_letter_md: str | None = None,
    introduction: str | None = None,
    recruiter_message: str | None = None,
    source_html: str | None = None,
    extra_questions: list[dict[str, Any]] | None = None,
) -> ApplicationPackage:
    job = db.get(JobOpening, application.job_id)
    if job is None:
        raise PackageError("job not found")
    profile = (
        db.get(CandidateProfile, application.profile_id)
        if application.profile_id is not None
        else None
    )
    if profile is None:
        raise PackageError("application has no candidate profile")
    company = db.get(Company, job.company_id) if job.company_id else None
    cv = resolve_base_cv(db, profile)
    job_cv = db.scalar(
        select(JobCV)
        .where(JobCV.job_id == job.id, JobCV.profile_id == profile.id)
        .order_by(JobCV.generated_at.desc())
        .limit(1)
    )
    if job_cv is not None and job_cv.status != "generated":
        job_cv = None
    generated_cover, generated_intro, generated_message = _deterministic_letters(
        job, company, profile, cv
    )
    cover = cover_letter_md if cover_letter_md is not None else generated_cover
    intro = introduction if introduction is not None else generated_intro
    message = recruiter_message if recruiter_message is not None else generated_message
    entries = list(
        db.scalars(
            select(AnswerBankEntry)
            .where(AnswerBankEntry.profile_id == profile.id, AnswerBankEntry.active.is_(True))
            .order_by(AnswerBankEntry.key.asc())
        ).all()
    )
    questions = extract_questions(job, html=source_html, extra_questions=extra_questions)
    answers = resolve_questions(db, application, questions, entries)
    checks = package_fact_check(
        profile=profile,
        cv=cv,
        job=job,
        company_name=company.name if company else None,
        texts=[cover, intro, message],
    )
    cv_file_hash = _cv_hash(cv, job_cv)
    content_hash = package_hash(
        application_id=application.id,
        cv_id=cv.id if cv else None,
        job_cv_id=job_cv.id if job_cv else None,
        cv_file_hash=cv_file_hash,
        cover_letter_md=cover,
        introduction=intro,
        recruiter_message=message,
        answers=answers,
        generator=PACKAGE_GENERATOR,
    )
    # Supersede prior versions; editing an approved package invalidates the
    # previous approval binding until the new package is approved.
    previous = list(
        db.scalars(
            select(ApplicationPackage)
            .where(ApplicationPackage.application_id == application.id)
            .order_by(ApplicationPackage.version.desc())
        ).all()
    )
    for old in previous:
        if old.status in {"draft", "approved"}:
            old.status = "superseded"
    version = (previous[0].version if previous else 0) + 1
    package = ApplicationPackage(
        application_id=application.id,
        profile_id=profile.id,
        version=version,
        cv_id=cv.id if cv else None,
        job_cv_id=job_cv.id if job_cv else None,
        cv_file_hash=cv_file_hash,
        cover_letter_md=cover,
        introduction=intro,
        recruiter_message=message,
        answers=answers,
        content_hash=content_hash,
        fact_check=checks,
        generator=PACKAGE_GENERATOR,
        status="draft",
    )
    db.add(package)
    db.flush()
    _sync_question_rows(db, application, package, answers)
    if application.approved_package_id is not None:
        application.approved_package_id = None
    if application.submission_status in {None, "none", "ready"}:
        application.submission_status = "ready"
    application.updated_at = datetime.now(UTC)
    db.flush()
    needed = [
        item["field_key"] for item in answers if item["status"] != "matched" and item["required"]
    ]
    _event(
        db,
        application,
        "package_generated",
        note=f"package v{version} generated",
        payload={
            "package_id": str(package.id),
            "version": version,
            "content_hash": content_hash,
            "fact_check_passed": bool(checks.get("passed")),
            "needed_fields": needed,
        },
        actor_id=actor_id,
        actor_type=actor_type,
    )
    record_audit(
        db,
        action="application.package.generated",
        entity_type="job_application",
        entity_id=application.id,
        actor_type=actor_type,
        actor_id=actor_id,
        payload={
            "package_id": str(package.id),
            "version": version,
            "content_hash": content_hash,
            "fact_check_passed": bool(checks.get("passed")),
            "needed_fields": needed,
        },
    )
    return package


def latest_package(db: Session, application: JobApplication) -> ApplicationPackage | None:
    return db.scalar(
        select(ApplicationPackage)
        .where(ApplicationPackage.application_id == application.id)
        .order_by(ApplicationPackage.version.desc())
        .limit(1)
    )


def get_package(
    db: Session, application_id: Any, package_id: Any | None = None
) -> ApplicationPackage | None:
    if package_id is not None:
        package = db.get(ApplicationPackage, package_id)
        if package is None or package.application_id != application_id:
            return None
        return package
    return db.scalar(
        select(ApplicationPackage)
        .where(ApplicationPackage.application_id == application_id)
        .order_by(ApplicationPackage.version.desc())
        .limit(1)
    )


def package_is_fresh(package: ApplicationPackage) -> bool:
    expected = package_hash(
        application_id=package.application_id,
        cv_id=package.cv_id,
        job_cv_id=package.job_cv_id,
        cv_file_hash=package.cv_file_hash,
        cover_letter_md=package.cover_letter_md,
        introduction=package.introduction,
        recruiter_message=package.recruiter_message,
        answers=package.answers or [],
        generator=package.generator,
    )
    return expected == package.content_hash


def approve_package(
    db: Session,
    application: JobApplication,
    *,
    package_id: Any | None = None,
    actor_id: str = "operator",
    actor_type: str = "human",
    require_autopilot_cv: bool = False,
) -> ApplicationPackage:
    from app.services.approval_queue import decide_application

    package = get_package(db, application.id, package_id)
    if package is None:
        raise PackageError("no application package exists")
    if package.status not in {"draft", "approved"}:
        raise PackageError(f"package is {package.status} and cannot be approved")
    if application.approval_status == "rejected":
        raise PackageError("application has been rejected; package cannot be approved")
    checks = package.fact_check or {}
    if not checks.get("passed"):
        raise PackageError("package failed the fact gate and cannot be approved")
    if not package_is_fresh(package):
        raise PackageError("package content hash is stale; regenerate before approval")
    if require_autopilot_cv:
        cv = db.get(CandidateCV, package.cv_id) if package.cv_id else None
        if cv is None or not cv.approved_for_autopilot:
            raise PackageError("the selected CV variant is not approved for autopilot")
    now = datetime.now(UTC)
    package.status = "approved"
    package.approved_by = actor_id
    package.approved_at = now
    package.rejection_reason = None
    application.approved_package_id = package.id
    application.updated_at = now
    # Bind the human application approval through the existing locked workflow.
    if application.approval_status in {"qualified", "awaiting_approval", "needs_info"}:
        decide_application(
            db,
            application,
            "approved",
            reason=f"application package v{package.version} approved",
            actor_id=actor_id,
            actor_type=actor_type,
            occurred_at=now,
        )
    db.flush()
    _event(
        db,
        application,
        "package_approved",
        note=f"package v{package.version} approved",
        payload={
            "package_id": str(package.id),
            "version": package.version,
            "content_hash": package.content_hash,
        },
        actor_id=actor_id,
        actor_type=actor_type,
        occurred_at=now,
    )
    record_audit(
        db,
        action="application.package.approved",
        entity_type="job_application",
        entity_id=application.id,
        actor_type=actor_type,
        actor_id=actor_id,
        payload={
            "package_id": str(package.id),
            "version": package.version,
            "content_hash": package.content_hash,
        },
        created_at=now,
    )
    return package


def reject_package(
    db: Session,
    application: JobApplication,
    *,
    package_id: Any | None = None,
    reason: str | None = None,
    actor_id: str = "operator",
) -> ApplicationPackage:
    package = get_package(db, application.id, package_id)
    if package is None:
        raise PackageError("no application package exists")
    package.status = "rejected"
    package.rejection_reason = reason
    if application.approved_package_id == package.id:
        application.approved_package_id = None
    application.updated_at = datetime.now(UTC)
    db.flush()
    _event(
        db,
        application,
        "package_rejected",
        note=reason or f"package v{package.version} rejected",
        payload={"package_id": str(package.id), "version": package.version, "reason": reason},
        actor_id=actor_id,
    )
    record_audit(
        db,
        action="application.package.rejected",
        entity_type="job_application",
        entity_id=application.id,
        actor_id=actor_id,
        payload={"package_id": str(package.id), "version": package.version, "reason": reason},
    )
    return package


def resolve_package_answers(
    db: Session,
    package: ApplicationPackage,
    *,
    only_required: bool = False,
) -> tuple[list[dict[str, Any]], list[str]]:
    """Resolve package answers for submission/filling.

    Returns ``(resolved, blockers)``. Sensitive values are decrypted here and
    never returned by read APIs. Any answer updated since package generation
    or missing approval becomes a blocker to prevent stale-submission drift.
    """
    resolved: list[dict[str, Any]] = []
    blockers: list[str] = []
    for item in package.answers or []:
        required = bool(item.get("required", True))
        if only_required and not required:
            continue
        if item.get("status") != "matched" or not item.get("answer_bank_id"):
            if required:
                blockers.append(f"{item.get('field_key')}: {item.get('status') or 'needs_answer'}")
            continue
        entry_id = _as_uuid(item["answer_bank_id"])
        entry = db.get(AnswerBankEntry, entry_id) if entry_id is not None else None
        if entry is None or not entry.active:
            if required:
                blockers.append(f"{item.get('field_key')}: answer missing/inactive")
            continue
        if entry.version != item.get("matched_answer_version"):
            if required:
                blockers.append(f"{item.get('field_key')}: answer changed since package generated")
            continue
        if entry.approved_at is None:
            if required:
                blockers.append(f"{item.get('field_key')}: answer needs approval")
            continue
        try:
            value = entry_value(entry)
        except Exception as exc:
            if required:
                blockers.append(f"{item.get('field_key')}: answer could not be decrypted ({exc})")
            continue
        resolved.append(
            {
                "field_key": item.get("field_key"),
                "question_text": item.get("question_text"),
                "required": required,
                "is_sensitive": bool(entry.is_sensitive),
                "value": value,
                "answer_bank_id": str(entry.id),
                "answer_version": entry.version,
            }
        )
    return resolved, blockers


def package_questions(db: Session, package: ApplicationPackage) -> list[ApplicationQuestion]:
    return list(
        db.scalars(
            select(ApplicationQuestion)
            .where(ApplicationQuestion.package_id == package.id)
            .order_by(ApplicationQuestion.created_at.asc())
        ).all()
    )


def package_payload(
    db: Session, package: ApplicationPackage, *, include_text: bool = True
) -> dict[str, Any]:
    answers = package.answers or []
    cv = db.get(CandidateCV, package.cv_id) if package.cv_id else None
    return {
        "id": str(package.id),
        "application_id": str(package.application_id),
        "profile_id": str(package.profile_id) if package.profile_id else None,
        "version": package.version,
        "cv_id": str(package.cv_id) if package.cv_id else None,
        "job_cv_id": str(package.job_cv_id) if package.job_cv_id else None,
        "cv": {
            "id": str(cv.id),
            "name": cv.name,
            "approved_for_autopilot": bool(cv.approved_for_autopilot),
        }
        if cv
        else None,
        "cv_file_hash": package.cv_file_hash,
        "content_hash": package.content_hash,
        "fact_check": package.fact_check or {},
        "generator": package.generator,
        "status": package.status,
        "approved_by": package.approved_by,
        "approved_at": package.approved_at.isoformat() if package.approved_at else None,
        "rejection_reason": package.rejection_reason,
        "cover_letter_md": package.cover_letter_md if include_text else None,
        "introduction": package.introduction if include_text else None,
        "recruiter_message": package.recruiter_message if include_text else None,
        "answers": [
            {
                **{key: value for key, value in item.items() if key != "value"},
                "value_preview": (None if item.get("is_sensitive") else (item.get("value") or "")),
                "has_sensitive_value": bool(
                    item.get("is_sensitive") and item.get("answer_bank_id")
                ),
            }
            for item in answers
        ],
        "questions": [
            {
                "id": str(row.id),
                "field_key": row.field_key,
                "question_text": row.question_text,
                "field_type": row.field_type,
                "required": bool(row.required),
                "is_sensitive": bool(row.is_sensitive),
                "status": row.status,
                "matched_answer_version": row.matched_answer_version,
                "match_method": row.match_method,
                "match_confidence": row.match_confidence,
            }
            for row in package_questions(db, package)
        ],
        "fresh": package_is_fresh(package),
        "created_at": package.created_at.isoformat() if package.created_at else None,
        "updated_at": package.updated_at.isoformat() if package.updated_at else None,
    }


def approve_cv_variant(
    db: Session,
    cv: CandidateCV,
    *,
    approved: bool = True,
    actor_id: str = "operator",
    role_family: str | None = None,
    variant_key: str | None = None,
) -> CandidateCV:
    now = datetime.now(UTC)
    cv.approved_for_autopilot = bool(approved)
    cv.approved_by = actor_id if approved else None
    cv.approved_at = now if approved else None
    if role_family is not None:
        cv.role_family = role_family
    if variant_key is not None:
        cv.variant_key = variant_key
    if cv.content_md:
        cv.content_hash = hashlib.sha256(cv.content_md.encode()).hexdigest()
    db.flush()
    record_audit(
        db,
        action="candidate_cv.autopilot_approved" if approved else "candidate_cv.autopilot_revoked",
        entity_type="candidate_cv",
        entity_id=cv.id,
        actor_id=actor_id,
        payload={
            "approved_for_autopilot": bool(approved),
            "content_hash": cv.content_hash,
            "role_family": cv.role_family,
            "variant_key": cv.variant_key,
        },
        created_at=now,
    )
    return cv


def package_count_by_status(db: Session) -> dict[str, int]:
    return {
        str(status): int(count)
        for status, count in db.execute(
            select(ApplicationPackage.status, func.count(ApplicationPackage.id)).group_by(
                ApplicationPackage.status
            )
        ).all()
    }


__all__ = [
    "DEFAULT_QUESTIONS",
    "PACKAGE_GENERATOR",
    "PackageError",
    "QuestionSpec",
    "approve_cv_variant",
    "approve_package",
    "create_package",
    "extract_questions",
    "get_package",
    "latest_package",
    "matched_job_skills",
    "package_count_by_status",
    "package_fact_check",
    "package_hash",
    "package_is_fresh",
    "package_payload",
    "package_questions",
    "reject_package",
    "resolve_package_answers",
    "resolve_questions",
]
