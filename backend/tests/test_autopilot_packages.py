from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import Settings
from app.models import (
    AnswerBankEntry,
    ApplicationPackage,
    AuditEvent,
    CandidateCV,
    CandidateProfile,
    Company,
    JobApplication,
    JobMatch,
    JobOpening,
)
from app.services.answer_bank import (
    answer_payload,
    approve_answer,
    entry_value,
    list_answers,
    match_answer,
    upsert_answer,
)
from app.services.application_packages import (
    PackageError,
    approve_cv_variant,
    approve_package,
    create_package,
    get_package,
    package_is_fresh,
    package_payload,
    package_questions,
    reject_package,
    resolve_package_answers,
)
from app.services.approval_queue import ApprovalError, decide_application, queue_for_approval

NOW = datetime(2026, 12, 21, 9, 0, tzinfo=UTC)


def _settings() -> Settings:
    return Settings(
        _env_file=None, candidate_match_threshold=60.0, candidate_semantic_enabled=False
    )


def _company(db: Session) -> Company:
    company = Company(
        name="Acme Fintech",
        normalized_name="acme fintech",
        domain="acme-finance.ae",
        website_url="https://acme-finance.ae",
        review_status="approved",
    )
    db.add(company)
    db.flush()
    return company


def _profile(db: Session, **overrides) -> CandidateProfile:
    base = dict(
        name="Faris Khaleel",
        current_title="Senior QA Automation Engineer",
        summary="QA automation engineer focused on API and UI test automation.",
        years_experience=6.0,
        target_titles=["QA Automation Engineer", "SDET"],
        target_locations=["Dubai, United Arab Emirates"],
        target_countries=["United Arab Emirates"],
        work_modes=["hybrid", "onsite", "remote"],
        skills=["Python", "Playwright", "REST API testing", "CI/CD"],
        salary_min=25000.0,
        salary_currency="AED",
        salary_period="monthly",
        min_match_score=60.0,
        work_authorization_countries=["United Arab Emirates"],
        requires_sponsorship=False,
        languages=["English"],
        relocation_allowed=False,
        role_families=["qa"],
        seniority_target="senior",
        application_mode="approval",
        is_active=True,
    )
    base.update(overrides)
    profile = CandidateProfile(**base)
    db.add(profile)
    db.flush()
    return profile


def _cv(db: Session, profile: CandidateProfile) -> CandidateCV:
    cv = CandidateCV(
        profile_id=profile.id,
        name="Faris Khaleel — Base CV",
        is_default=True,
        is_active=True,
        content_md=(
            "# Faris Khaleel\n\n## Summary\n\nQA automation engineer with 6 years of "
            "experience across API testing and UI automation using Python and Playwright.\n\n"
            "## Work Experience\n\n- Built REST API test suites with Python and pytest.\n"
            "- Automated UI regression tests with Playwright and CI/CD.\n"
        ),
        skills=["Python", "Playwright", "REST API testing", "CI/CD"],
    )
    db.add(cv)
    db.flush()
    return cv


def _job(db: Session, company: Company, **overrides) -> JobOpening:
    now = datetime.now(UTC)
    base = dict(
        company_id=company.id,
        title="QA Automation Engineer",
        department="quality_assurance",
        location="Dubai, United Arab Emirates",
        location_city="Dubai",
        location_country="United Arab Emirates",
        url=f"https://www.bayt.com/en/uae/jobs/{uuid.uuid4().hex[:8]}/",
        source="jobspy:bayt",
        provider="jobspy",
        board="bayt",
        external_id=uuid.uuid4().hex[:8],
        description=(
            "Own API and UI automation using Python, Playwright and CI/CD. "
            "Build test frameworks and work closely with backend engineers. "
            "Send your CV to jobs@acme-finance.ae. This is a hybrid role in Dubai. "
            "Fluency in English is required."
        ),
        workplace_type="hybrid",
        employment_type="full-time",
        seniority="Mid-Senior level",
        salary_min=25000.0,
        salary_max=30000.0,
        salary_currency="AED",
        salary_interval="monthly",
        skills=["Python", "Playwright", "REST API testing"],
        experience_range="3-5 years",
        posted_at=now - timedelta(days=1),
        last_seen_at=now,
        last_verified_at=now,
        is_active=True,
        status="open",
    )
    base.update(overrides)
    job = JobOpening(**base)
    db.add(job)
    db.flush()
    return job


def _application(
    db: Session, job: JobOpening, profile: CandidateProfile, **overrides
) -> JobApplication:
    base = dict(
        job_id=job.id,
        profile_id=profile.id,
        approval_status="awaiting_approval",
        status="discovered",
        submission_status="none",
    )
    base.update(overrides)
    application = JobApplication(**base)
    db.add(application)
    db.flush()
    return application


def _eligible_match(db: Session, job: JobOpening, profile: CandidateProfile) -> JobMatch:
    match = JobMatch(
        job_id=job.id,
        profile_id=profile.id,
        score=92.0,
        threshold=60.0,
        passed_threshold=True,
        scoring_version="weighted-v2",
        eligibility_status="eligible",
        eligibility_reasons=[],
        explanation={"version": "weighted-v2", "eligibility": {"status": "eligible", "rules": []}},
        disqualifiers=[],
        reasons=[],
        scored_at=NOW,
        qualified_at=NOW,
    )
    db.add(match)
    db.flush()
    return match


def _seed_answers(db: Session, profile: CandidateProfile) -> list[AnswerBankEntry]:
    entries = []
    plain = {
        "full_name": "Faris Khaleel",
        "email": "faris@example.com",
        "phone": "+971500000000",
        "work_authorization": "Authorized to work in the UAE on a residence visa.",
        "requires_sponsorship": "No",
        "notice_period": "30 days",
        "languages": "English, Arabic",
    }
    for key, value in plain.items():
        entries.append(
            upsert_answer(
                db,
                profile_id=profile.id,
                key=key,
                answer_text=value,
                actor_id="faris",
                approve=True,
            )
        )
    return entries


def test_answer_bank_encrypts_sensitive_values_and_resets_approval_on_change(
    db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.services.secrets import decrypt_value as real_decrypt
    from app.services.secrets import encrypt_value as real_encrypt

    monkeypatch.setattr(
        "app.services.answer_bank.encrypt_value",
        lambda value, aad="": real_encrypt(value, aad=aad, settings=_settings()),
    )
    monkeypatch.setattr(
        "app.services.answer_bank.decrypt_value",
        lambda ciphertext, nonce, aad="": real_decrypt(
            ciphertext, nonce, aad=aad, settings=_settings()
        ),
    )
    company = _company(db)
    profile = _profile(db)
    assert company.domain == "acme-finance.ae"
    entry = upsert_answer(
        db,
        profile_id=profile.id,
        key="work_authorization",
        question="Are you authorized to work in the UAE?",
        answer_text="Authorized on UAE residence visa",
        is_sensitive=True,
        actor_id="faris",
        approve=True,
    )
    assert entry.is_sensitive is True
    assert entry.answer_text is None
    assert entry.encrypted_answer and "Authorized" not in entry.encrypted_answer
    payload = answer_payload(entry)
    assert payload["answer_text"] is None
    assert payload["structured_value"] is None
    assert payload["approved"] is True
    assert "Authorized" not in str(payload)
    assert entry_value(entry) == "Authorized on UAE residence visa"
    assert entry.approved_at is not None

    updated = upsert_answer(
        db,
        profile_id=profile.id,
        key="work_authorization",
        question="Are you authorized to work in the UAE?",
        answer_text="Authorized on UAE residence visa until 2028",
        is_sensitive=True,
        actor_id="faris",
        approve=False,
    )
    assert updated.version == 2
    assert updated.approved_at is None
    assert entry_value(updated) == "Authorized on UAE residence visa until 2028"
    approve_answer(db, updated, actor_id="faris")
    assert updated.approved_at is not None

    # Non-sensitive answers are plain and match by canonical question wording.
    plain_entry = upsert_answer(
        db,
        profile_id=profile.id,
        key="notice_period",
        answer_text="30 days",
        actor_id="faris",
        approve=True,
    )
    assert plain_entry.is_sensitive is False
    assert plain_entry.answer_text == "30 days"
    matched, method, confidence = match_answer(
        "What is your notice period?", list_answers(db, profile.id)
    )
    assert matched is not None and matched.key == "notice_period"
    assert method == "key" and confidence >= 0.9
    assert any(
        "answer_bank" in (event.action or "") for event in db.scalars(select(AuditEvent)).all()
    )


def test_extract_questions_package_generation_and_sensitive_snapshot(db: Session) -> None:
    company = _company(db)
    profile = _profile(db)
    cv = _cv(db, profile)
    job = _job(db, company)
    application = _application(db, job, profile)
    _seed_answers(db, profile)

    package = create_package(db, application, actor_id="faris")
    assert package.version == 1
    assert package.status == "draft"
    assert package.fact_check["passed"] is True
    assert package.content_hash and package_is_fresh(package)
    assert package.cv_id == cv.id
    assert package.cover_letter_md
    assert "QA Automation Engineer" in package.cover_letter_md
    assert "Acme Fintech" in package.cover_letter_md
    assert "Faris Khaleel" in package.cover_letter_md
    assert "Python" in package.cover_letter_md or "Playwright" in package.cover_letter_md
    assert "99999" not in package.cover_letter_md
    questions = package_questions(db, package)
    assert {q.field_key for q in questions} >= {
        "full_name",
        "email",
        "phone",
        "work_authorization",
        "requires_sponsorship",
        "notice_period",
    }
    assert all(q.status == "matched" for q in questions if q.required)
    answers = {item["field_key"]: item for item in package.answers}
    assert answers["work_authorization"]["is_sensitive"] is True
    assert answers["work_authorization"]["value"] is None
    assert answers["full_name"]["value"] == "Faris Khaleel"
    assert all(q.source for q in questions)

    payload = package_payload(db, package)
    assert payload["fact_check"]["passed"] is True
    auth_item = next(
        item for item in payload["answers"] if item["field_key"] == "work_authorization"
    )
    assert auth_item["value_preview"] is None
    assert auth_item["has_sensitive_value"] is True
    assert "residence visa" not in str(payload)
    assert payload["questions"]

    resolved, blockers = resolve_package_answers(db, package)
    assert blockers == []
    resolved_map = {item["field_key"]: item["value"] for item in resolved}
    assert (
        resolved_map["work_authorization"] == "Authorized to work in the UAE on a residence visa."
    )
    assert resolved_map["email"] == "faris@example.com"


def test_missing_or_unapproved_or_changed_answers_block_resolution(db: Session) -> None:
    company = _company(db)
    profile = _profile(db)
    _cv(db, profile)
    job = _job(db, company)
    application = _application(db, job, profile)
    # Only two unapproved answers -> package records needs_approval / needs_answer.
    upsert_answer(
        db,
        profile_id=profile.id,
        key="full_name",
        answer_text="Faris Khaleel",
        actor_id="faris",
        approve=False,
    )
    package = create_package(db, application)
    statuses = {item["field_key"]: item["status"] for item in package.answers}
    assert statuses["full_name"] == "needs_approval"
    assert statuses["email"] == "needs_answer"
    _resolved, blockers = resolve_package_answers(db, package)
    assert any("full_name" in blocker for blocker in blockers)
    assert any("email" in blocker for blocker in blockers)

    # Generate a complete package, then mutate an answer after generation.
    _seed_answers(db, profile)
    complete = create_package(db, application)
    _resolved, blockers2 = resolve_package_answers(db, complete)
    assert blockers2 == []
    entry = db.scalar(
        select(AnswerBankEntry).where(
            AnswerBankEntry.profile_id == profile.id, AnswerBankEntry.key == "notice_period"
        )
    )
    assert entry is not None
    upsert_answer(
        db,
        profile_id=profile.id,
        key="notice_period",
        answer_text="60 days",
        actor_id="faris",
        approve=True,
    )
    _resolved3, blockers3 = resolve_package_answers(db, complete)
    assert any("notice_period" in blocker and "changed" in blocker for blocker in blockers3)


def test_fact_gate_rejects_invented_numbers_and_skills_and_editing_versions(
    db: Session,
) -> None:
    company = _company(db)
    profile = _profile(db)
    _cv(db, profile)
    job = _job(db, company)
    application = _application(db, job, profile)
    _seed_answers(db, profile)

    bad = create_package(
        db,
        application,
        cover_letter_md="I led a team of 17 engineers using Kubernetes and Rust.",
    )
    assert bad.fact_check["passed"] is False
    assert "17" in bad.fact_check["new_numbers"]
    assert "Kubernetes" in bad.fact_check["unsupported_skills"]
    with pytest.raises(PackageError):
        approve_package(db, application, package_id=bad.id)

    # New version from an edit supersedes the previous one and changes the hash.
    good = create_package(
        db,
        application,
        cover_letter_md=(
            "Dear Hiring Team,\n\nI am applying for the QA Automation Engineer role at "
            "Acme Fintech. I have 6 years of experience with Python and Playwright.\n\n"
            "Sincerely,\nFaris Khaleel"
        ),
    )
    assert good.version == 2
    assert good.fact_check["passed"] is True
    assert good.content_hash != bad.content_hash
    old = db.get(ApplicationPackage, bad.id)
    assert old is not None and old.status == "superseded"
    payload = package_payload(db, good)
    assert payload["fresh"] is True
    # Tampering stored content invalidates the hash binding.
    good.cover_letter_md = (good.cover_letter_md or "") + " Extra claim."
    assert package_is_fresh(good) is False


def test_package_approval_binds_hash_locks_and_rejects(db: Session) -> None:
    company = _company(db)
    profile = _profile(db)
    _cv(db, profile)
    job = _job(db, company)
    match = _eligible_match(db, job, profile)
    application = _application(db, job, profile)
    queue_for_approval(db, application, occurred_at=NOW)
    _seed_answers(db, profile)
    package = create_package(db, application, actor_id="faris")

    # Application approval alone without package binding cannot submit; package
    # approval through decide_application path binds package.
    approved = approve_package(db, application, package_id=package.id, actor_id="faris")
    assert approved.status == "approved"
    assert application.approved_package_id == package.id
    assert application.approval_status == "approved"
    assert application.decision_locked is True
    assert application.manual_handoff_reason
    assert match.id

    # Rejecting the package clears the binding but not the locked human
    # application decision; a new version is required for submission.
    rejected = reject_package(
        db, application, package_id=package.id, reason="wrong CV", actor_id="faris"
    )
    assert rejected.status == "rejected"
    assert application.approved_package_id is None
    with pytest.raises(PackageError):
        approve_package(db, application, package_id=package.id, actor_id="faris")

    # A decision locked as rejected blocks approval via package flow.
    other_job = _job(db, company, external_id="other")
    _eligible_match(db, other_job, profile)
    other_app = _application(db, other_job, profile)
    decide_application(db, other_app, "rejected", reason="skip", actor_id="faris", occurred_at=NOW)
    _seed_answers(db, profile)
    other_pkg = create_package(db, other_app, actor_id="faris")
    with pytest.raises((ApprovalError, PackageError)):
        approve_package(db, other_app, package_id=other_pkg.id, actor_id="faris")
    # Fresh package from get_package helper.
    assert get_package(db, application.id) is not None


def test_cv_variant_approval_and_audit(db: Session) -> None:
    company = _company(db)
    profile = _profile(db)
    cv = _cv(db, profile)
    assert cv.approved_for_autopilot is False
    approve_cv_variant(
        db,
        cv,
        approved=True,
        actor_id="faris",
        role_family="qa",
        variant_key="qa-senior",
    )
    assert cv.approved_for_autopilot is True
    assert cv.approved_by == "faris" and cv.approved_at is not None
    assert cv.content_hash and len(cv.content_hash) == 64
    assert cv.role_family == "qa" and cv.variant_key == "qa-senior"
    actions = [event.action for event in db.scalars(select(AuditEvent)).all()]
    assert "candidate_cv.autopilot_approved" in actions
    approve_cv_variant(db, cv, approved=False, actor_id="faris")
    assert cv.approved_for_autopilot is False
    assert company.id
