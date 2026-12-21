from __future__ import annotations

import smtplib
import uuid
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.channels.playwright_form import PlaywrightFormChannel, host_allowed
from app.config import Settings
from app.models import (
    AnswerBankEntry,
    ApplicationAttempt,
    AuditEvent,
    CandidateCV,
    CandidateProfile,
    Company,
    EvidenceArtifact,
    JobApplication,
    JobMatch,
    JobOpening,
)
from app.pipeline.stages import stage_autopilot_submissions, stage_reconcile_submissions
from app.services.answer_bank import upsert_answer
from app.services.application_packages import approve_cv_variant, approve_package, create_package
from app.services.automation_policy import set_emergency_stop, update_policy
from app.services.provider_state import record_provider_failure
from app.services.submission import (
    SubmissionError,
    confirm_manual_handoff,
    evaluate_submission_gates,
    reconcile_application,
    reconcile_pending_submissions,
    resolve_evidence_dir,
    submit_application,
)

NOW = datetime.now(UTC)


@pytest.fixture(autouse=True)
def _public_dns(monkeypatch: pytest.MonkeyPatch) -> None:
    import socket

    def fake_getaddrinfo(host, port, *args, **kwargs):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", port or 0))]

    monkeypatch.setattr("app.services.safety.socket.getaddrinfo", fake_getaddrinfo)


def _settings(tmp_path, **overrides) -> Settings:
    values = dict(
        _env_file=None,
        candidate_match_threshold=60.0,
        candidate_semantic_enabled=False,
        evidence_dir=str(tmp_path / "evidence"),
        secret_key="test-master-key",
        submission_playwright_enabled=True,
        submission_domain_pacing_seconds=0.0,
    )
    values.update(overrides)
    return Settings(**values)


def _letters() -> str:
    return "".join(chr(97 + int(c, 16)) for c in uuid.uuid4().hex[:6])


def _company(db: Session, **overrides) -> Company:
    suffix = _letters()
    base = dict(
        name=f"Acme Fintech {suffix}",
        normalized_name=f"acme fintech {suffix}",
        domain=f"acme-{suffix}.ae",
        website_url=f"https://acme-{suffix}.ae",
        review_status="approved",
        automation_allowed=True,
    )
    base.update(overrides)
    company = Company(**base)
    db.add(company)
    db.flush()
    return company


def _profile(db: Session, **overrides) -> CandidateProfile:
    base = dict(
        name=f"Faris Khaleel {_letters()}",
        current_title="Senior QA Automation Engineer",
        years_experience=6.0,
        target_titles=["QA Automation Engineer"],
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
        autopilot_min_score=85.0,
        max_applications_per_day=10,
        is_active=True,
    )
    base.update(overrides)
    profile = CandidateProfile(**base)
    db.add(profile)
    db.flush()
    return profile


def _cv(db: Session, profile: CandidateProfile, tmp_path) -> CandidateCV:
    path = tmp_path / "base-cv.pdf"
    path.write_bytes(b"%PDF-1.4 test cv")
    cv = CandidateCV(
        profile_id=profile.id,
        name="Faris Khaleel — Base CV",
        is_default=True,
        is_active=True,
        file_path=str(path),
        content_md=(
            "# Faris Khaleel\n\n## Summary\n\nQA automation engineer with 6 years of "
            "experience using Python and Playwright.\n\n## Work Experience\n\n"
            "- Built REST API test suites with Python.\n- Automated UI tests with Playwright.\n"
        ),
        skills=["Python", "Playwright", "REST API testing", "CI/CD"],
    )
    db.add(cv)
    db.flush()
    return cv


def _job(db: Session, company: Company, **overrides) -> JobOpening:
    base = dict(
        company_id=company.id,
        title="QA Automation Engineer",
        department="quality_assurance",
        location="Dubai, United Arab Emirates",
        location_city="Dubai",
        location_country="United Arab Emirates",
        url="https://boards.greenhouse.io/acme/jobs/qa-1",
        source="ats:greenhouse",
        provider="greenhouse",
        board="acme",
        external_id="qa-1",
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
        posted_at=NOW - timedelta(days=1),
        last_seen_at=NOW,
        last_verified_at=NOW,
        is_active=True,
        status="open",
    )
    base.update(overrides)
    job = JobOpening(**base)
    db.add(job)
    db.flush()
    return job


def _match(db: Session, job: JobOpening, profile: CandidateProfile, **overrides) -> JobMatch:
    base = dict(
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
    base.update(overrides)
    match = JobMatch(**base)
    db.add(match)
    db.flush()
    return match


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


def _seed_answers(db: Session, profile: CandidateProfile) -> None:
    values = {
        "full_name": "Faris Khaleel",
        "email": "faris@example.com",
        "phone": "+971500000000",
        "work_authorization": "Authorized to work in the UAE on a residence visa.",
        "requires_sponsorship": "No",
        "notice_period": "30 days",
        "languages": "English, Arabic",
    }
    for key, value in values.items():
        upsert_answer(
            db,
            profile_id=profile.id,
            key=key,
            answer_text=value,
            actor_id="faris",
            approve=True,
        )


def _scenario(
    db: Session,
    tmp_path,
    *,
    mode: str = "approval",
    automation_allowed: bool = True,
    autopilot_enabled: bool = True,
    email_send_enabled: bool = True,
    cv_approved: bool = True,
    approve_package_flag: bool = False,
    job_overrides: dict | None = None,
) -> dict:
    company = _company(db, automation_allowed=automation_allowed)
    profile = _profile(db, application_mode=mode)
    cv = _cv(db, profile, tmp_path)
    if cv_approved:
        approve_cv_variant(db, cv, approved=True, actor_id="faris")
    job = _job(db, company, **(job_overrides or {}))
    _match(db, job, profile)
    _seed_answers(db, profile)
    application = _application(db, job, profile)
    update_policy(
        db,
        {
            "autopilot_enabled": autopilot_enabled,
            "email_send_enabled": email_send_enabled,
            "max_applications_per_day": 10,
            "min_autopilot_score": 85,
            "scheduler_timezone": "Asia/Dubai",
        },
        actor_id="faris",
    )
    package = create_package(db, application, actor_id="faris")
    if approve_package_flag:
        package = approve_package(db, application, package_id=package.id, actor_id="faris")
    return {
        "company": company,
        "profile": profile,
        "cv": cv,
        "job": job,
        "application": application,
        "package": package,
    }


def _fake_mailer(calls: list):
    def mailer(config, to_address, subject, body, attachments):
        calls.append(
            {
                "to": to_address,
                "subject": subject,
                "body": body,
                "attachments": [name for name, _data in attachments],
            }
        )
        return "<msg-123@leadforge.local>"

    return mailer


def test_approval_mode_email_submission_succeeds_with_evidence_and_no_retry(
    db: Session, tmp_path
) -> None:
    settings = _settings(tmp_path)
    setup = _scenario(db, tmp_path, approve_package_flag=True)
    application = setup["application"]
    calls: list[dict] = []
    result = submit_application(
        db,
        application,
        actor_id="faris",
        mode="approval",
        channel_name="email",
        settings=settings,
        mailer=_fake_mailer(calls),
        email_account_config={"host": "smtp.example.com", "from_address": "me@example.com"},
        now=NOW,
    )
    assert result.state == "succeeded"
    assert len(calls) == 1
    assert calls[0]["to"] == "jobs@acme-finance.ae"
    assert calls[0]["attachments"] == ["base-cv.pdf"]
    assert application.submission_status == "submitted"
    assert application.submitted_at is not None
    assert application.submission_channel == "email"
    assert application.submission_confirmation_ref == "<msg-123@leadforge.local>"
    assert application.status == "applied"
    assert result.attempt is not None
    attempt = db.get(ApplicationAttempt, result.attempt.id)
    assert attempt is not None and attempt.state == "succeeded"
    evidence = list(
        db.scalars(
            select(EvidenceArtifact).where(EvidenceArtifact.application_id == application.id)
        ).all()
    )
    assert any(row.kind == "email_receipt" for row in evidence)
    assert all(row.path and row.sha256 for row in evidence)
    actions = [event.action for event in db.scalars(select(AuditEvent)).all()]
    assert "application.submission.gate" in actions
    assert "application.submitted" in actions

    # Second call is idempotent: no new mail or attempt.
    second = submit_application(
        db,
        application,
        actor_id="faris",
        mode="approval",
        channel_name="email",
        settings=settings,
        mailer=_fake_mailer(calls),
        email_account_config={"host": "smtp.example.com", "from_address": "me@example.com"},
    )
    assert second.state == "already_submitted"
    assert len(calls) == 1


def test_approval_mode_requires_approved_bound_package_and_company_permission(
    db: Session, tmp_path
) -> None:
    settings = _settings(tmp_path)
    # Draft package is not approved yet -> blocked.
    setup = _scenario(db, tmp_path, automation_allowed=False, approve_package_flag=False)
    application = setup["application"]
    result = submit_application(
        db,
        application,
        mode="approval",
        channel_name="email",
        settings=settings,
        mailer=_fake_mailer([]),
        email_account_config={"host": "smtp.example.com", "from_address": "me@example.com"},
        now=NOW,
    )
    assert result.state == "blocked"
    assert result.gates is not None
    assert {"application_not_approved", "package_not_approved", "employer_permission"} <= set(
        result.gates.failed_gates
    )
    assert application.submission_status == "ready"
    assert db.scalars(select(ApplicationAttempt)).all() == []

    # Approve package with company still disallowed -> still blocked on permission.
    approve_package(db, application, package_id=setup["package"].id, actor_id="faris")
    result2 = submit_application(
        db,
        application,
        mode="approval",
        channel_name="email",
        settings=settings,
        mailer=_fake_mailer([]),
        email_account_config={"host": "smtp.example.com", "from_address": "me@example.com"},
        now=NOW,
    )
    assert result2.state == "blocked"
    assert result2.gates is not None and "employer_permission" in result2.gates.failed_gates


def test_autopilot_full_gates_truth_table_blocks_and_allows(db: Session, tmp_path) -> None:
    settings = _settings(tmp_path)
    # Autopilot disabled globally -> blocked.
    setup = _scenario(
        db,
        tmp_path,
        mode="autopilot",
        autopilot_enabled=False,
        cv_approved=True,
        approve_package_flag=False,
    )
    application = setup["application"]
    blocked = submit_application(
        db,
        application,
        actor_id="autopilot",
        actor_type="automation",
        mode="autopilot",
        channel_name="email",
        settings=settings,
        mailer=_fake_mailer([]),
        email_account_config={"host": "smtp.example.com", "from_address": "me@example.com"},
        now=NOW,
    )
    assert blocked.state == "blocked"
    assert blocked.gates is not None
    assert "policy_autopilot_enabled" in blocked.gates.failed_gates
    assert "cv_variant_approved" not in blocked.gates.failed_gates

    # Enable policy and grant everything -> succeeds without human package approval.
    update_policy(db, {"autopilot_enabled": True}, actor_id="faris")
    calls: list[dict] = []
    allowed = submit_application(
        db,
        application,
        actor_id="autopilot",
        actor_type="automation",
        mode="autopilot",
        channel_name="email",
        settings=settings,
        mailer=_fake_mailer(calls),
        email_account_config={"host": "smtp.example.com", "from_address": "me@example.com"},
        now=NOW,
    )
    assert allowed.state == "succeeded", allowed.message
    assert allowed.gates is not None and allowed.gates.allowed is True
    assert len(calls) == 1
    assert application.submission_status == "submitted"


def test_autopilot_gate_blocks_unapproved_cv_missing_answers_circuit_and_caps(
    db: Session, tmp_path
) -> None:
    settings = _settings(tmp_path)
    setup = _scenario(
        db,
        tmp_path,
        mode="autopilot",
        autopilot_enabled=True,
        cv_approved=False,
        automation_allowed=False,
    )
    application = setup["application"]
    package = setup["package"]
    # Remove one answer approval and fail the provider circuit.
    entry = db.scalar(
        select(AnswerBankEntry).where(
            AnswerBankEntry.profile_id == setup["profile"].id,
            AnswerBankEntry.key == "phone",
        )
    )
    assert entry is not None
    entry.approved_at = None
    for _ in range(3):
        record_provider_failure(db, "email", "smtp timeout", now=NOW)
    db.flush()
    gates = evaluate_submission_gates(
        db,
        application,
        package=package,
        channel_name="email",
        answers_blockers=["phone: needs_approval"],
        mode="autopilot",
        settings=settings,
        now=NOW,
    )
    assert gates.allowed is False
    failed = set(gates.failed_gates)
    assert "cv_variant_approved" in failed
    assert "employer_permission" in failed
    assert "required_questions_answered" in failed
    assert "provider_circuit_closed" in failed
    assert "sensitive_answers_approved" in failed

    # Caps: rolling 24h and company daily caps use succeeded/uncertain/started attempts.
    other_setup = _scenario(
        db,
        tmp_path,
        mode="autopilot",
        autopilot_enabled=True,
        cv_approved=True,
        automation_allowed=True,
    )
    # Use an isolated DB state: clean policy/provider, create 3 company attempts.
    update_policy(db, {"autopilot_enabled": True, "email_send_enabled": True}, actor_id="faris")
    from app.services.provider_state import record_provider_success

    record_provider_success(db, "email", now=NOW)
    for idx in range(3):
        job = setup["job"].__class__(
            company_id=other_setup["company"].id,
            title=f"QA Role {idx}",
            location="Dubai, United Arab Emirates",
            location_city="Dubai",
            location_country="United Arab Emirates",
            url=f"https://www.bayt.com/en/uae/jobs/old-{idx}/",
            external_id=f"old-{idx}",
            description="QA role",
            is_active=True,
            status="open",
            last_verified_at=NOW,
        )
        db.add(job)
        db.flush()
        _match(db, job, other_setup["profile"])
        other_app = _application(db, job, other_setup["profile"], approval_status="approved")
        db.add(
            ApplicationAttempt(
                application_id=other_app.id,
                attempt_no=1,
                channel="email",
                adapter="smtp_email",
                idempotency_key=f"cap-{idx}",
                state="succeeded",
                started_at=NOW,
                finished_at=NOW,
            )
        )
    db.flush()
    gates2 = evaluate_submission_gates(
        db,
        other_setup["application"],
        package=other_setup["package"],
        channel_name="email",
        answers_blockers=[],
        mode="autopilot",
        settings=settings,
        now=NOW + timedelta(minutes=1),
    )
    assert gates2.allowed is False
    assert "company_daily_cap" in gates2.failed_gates


def test_manual_handoff_and_operator_confirmation(db: Session, tmp_path) -> None:
    settings = _settings(tmp_path)
    setup = _scenario(db, tmp_path, approve_package_flag=True)
    application = setup["application"]
    result = submit_application(
        db,
        application,
        mode="approval",
        channel_name="manual",
        settings=settings,
        now=NOW,
    )
    assert result.state == "manual_handoff"
    assert result.manual_handoff_instructions
    assert application.submission_status == "manual_handoff"
    assert "did not submit" in (result.manual_handoff_instructions or "")
    assert db.scalars(select(ApplicationAttempt)).all() == []

    confirmed = confirm_manual_handoff(
        db,
        application,
        actor_id="faris",
        confirmation_ref="email-conf-1",
        note="Submitted on the careers page",
        settings=settings,
        now=NOW,
    )
    assert confirmed.state == "succeeded"
    assert application.submission_status == "submitted"
    assert application.submission_channel == "manual"
    assert application.submission_confirmation_ref == "email-conf-1"
    assert application.status == "applied"
    evidence = db.scalars(select(EvidenceArtifact)).all()
    assert any(row.kind == "manual_attestation" for row in evidence)


def test_pre_send_failure_allows_retry_but_uncertain_blocks_and_reconciles(
    db: Session, tmp_path
) -> None:
    settings = _settings(tmp_path)
    setup = _scenario(db, tmp_path, approve_package_flag=True)
    application = setup["application"]

    def refused(config, to, subject, body, attachments):
        raise smtplib.SMTPRecipientsRefused({"jobs@acme-finance.ae": (550, b"no such user")})

    first = submit_application(
        db,
        application,
        mode="approval",
        channel_name="email",
        settings=settings,
        mailer=refused,
        email_account_config={"host": "smtp.example.com", "from_address": "me@example.com"},
        now=NOW,
    )
    assert first.state == "blocked"
    assert first.attempt is not None and first.attempt.state == "blocked"
    assert application.submission_status == "ready"
    assert first.outcome is not None and first.outcome.error_code == "recipient_refused"

    # Ambiguous attempt -> submission_uncertain and no blind retry.
    def timeout(config, to, subject, body, attachments):
        raise TimeoutError("connection reset after DATA")

    second = submit_application(
        db,
        application,
        mode="approval",
        channel_name="email",
        settings=settings,
        mailer=timeout,
        email_account_config={"host": "smtp.example.com", "from_address": "me@example.com"},
        now=NOW + timedelta(minutes=1),
    )
    assert second.state == "uncertain"
    assert second.attempt is not None and second.attempt.attempt_no == 2
    assert application.submission_status == "submission_uncertain"
    blocked_retry = submit_application(
        db,
        application,
        mode="approval",
        channel_name="email",
        settings=settings,
        mailer=_fake_mailer([]),
        email_account_config={"host": "smtp.example.com", "from_address": "me@example.com"},
    )
    assert blocked_retry.state == "blocked"
    assert (
        blocked_retry.gates is not None
        and "no_uncertain_submission" in blocked_retry.gates.failed_gates
    )

    kept = reconcile_application(db, application, decision="keep", actor_id="faris")
    assert kept.state == "submission_uncertain"
    retry = reconcile_application(
        db,
        application,
        decision="retry",
        note="Confirmed nothing arrived",
        actor_id="faris",
    )
    assert retry.state == "ready"
    assert application.submission_status == "ready"
    # Now a fresh attempt can be sent.
    third = submit_application(
        db,
        application,
        mode="approval",
        channel_name="email",
        settings=settings,
        mailer=_fake_mailer([]),
        email_account_config={"host": "smtp.example.com", "from_address": "me@example.com"},
        now=NOW + timedelta(minutes=5),
    )
    assert third.state == "succeeded"
    assert third.attempt is not None and third.attempt.attempt_no == 3
    assert application.submission_status == "submitted"


def test_reconcile_with_confirmation_and_stale_started_converts_to_uncertain(
    db: Session, tmp_path
) -> None:
    settings = _settings(tmp_path)
    setup = _scenario(db, tmp_path, approve_package_flag=True)
    application = setup["application"]

    def timeout(config, to, subject, body, attachments):
        raise TimeoutError("lost connection")

    submit_application(
        db,
        application,
        mode="approval",
        channel_name="email",
        settings=settings,
        mailer=timeout,
        email_account_config={"host": "smtp.example.com", "from_address": "me@example.com"},
        now=NOW,
    )
    assert application.submission_status == "submission_uncertain"
    resolved = reconcile_application(
        db,
        application,
        decision="submitted",
        confirmation_ref="employer-ref-77",
        note="Employer confirmed receipt",
        actor_id="faris",
        settings=settings,
        now=NOW + timedelta(minutes=10),
    )
    assert resolved.state == "succeeded"
    assert application.submission_status == "submitted"
    assert application.submission_confirmation_ref == "employer-ref-77"
    assert application.status == "applied"
    assert any(
        row.kind == "reconciliation_confirmation"
        for row in db.scalars(select(EvidenceArtifact)).all()
    )

    # Stale started attempt converts to uncertain and is not re-enqueued.
    setup2 = _scenario(db, tmp_path, approve_package_flag=True)
    app2 = setup2["application"]
    stale = ApplicationAttempt(
        application_id=app2.id,
        package_id=setup2["package"].id,
        attempt_no=1,
        channel="email",
        adapter="smtp_email",
        idempotency_key=f"stale-{app2.id}",
        state="started",
        started_at=NOW - timedelta(hours=1),
    )
    db.add(stale)
    app2.submission_status = "submitting"
    db.flush()
    stats = reconcile_pending_submissions(db, settings=settings, now=NOW, actor_id="reconcile")
    assert stats["stale_marked_uncertain"] >= 1
    assert stale.state == "uncertain"
    assert app2.submission_status == "submission_uncertain"
    with pytest.raises(SubmissionError):
        confirm_manual_handoff(db, app2, actor_id="faris")


class FakePage:
    def __init__(
        self,
        *,
        snapshot: dict,
        after_html: str = "<html><body>Thank you for applying</body></html>",
        final_url: str = "https://boards.greenhouse.io/acme/jobs/qa-1/apply",
        click_error: Exception | None = None,
    ) -> None:
        self.fields = snapshot["fields"]
        self.submit = snapshot.get("submit")
        self.after_html = after_html
        self.url = final_url
        self.click_error = click_error
        self.filled: dict[str, str] = {}
        self.files: dict[str, str] = {}
        self.checked: list[str] = []
        self.clicked: list[str] = []
        self.screenshots = 0

    def goto(self, url, **kwargs):
        return None

    def evaluate(self, script):
        return {
            "fields": self.fields,
            "submit": self.submit,
            "url": self.url,
            "title": "Apply",
            "text": "",
            "html": "",
        }

    def content(self):
        return self.after_html

    def screenshot(self, full_page=True):
        self.screenshots += 1
        return b"\x89PNG fake"

    def fill(self, selector, value):
        self.filled[selector] = value

    def set_input_files(self, selector, path):
        self.files[selector] = path

    def check(self, selector):
        self.checked.append(selector)

    def select_option(self, selector, value):
        self.filled[selector] = str(value)

    def click(self, selector):
        if self.click_error is not None:
            raise self.click_error
        self.clicked.append(selector)

    def wait_for_load_state(self, state, timeout=None):
        return None

    def close(self):
        return None


def _form_snapshot() -> dict:
    return {
        "fields": [
            {
                "index": 0,
                "selector": '[data-lf-field="0"]',
                "tag": "input",
                "name": "full_name",
                "id": "full_name",
                "type": "text",
                "label": "Full name",
                "required": True,
                "options": [],
            },
            {
                "index": 1,
                "selector": '[data-lf-field="1"]',
                "tag": "input",
                "name": "email",
                "id": "email",
                "type": "email",
                "label": "Email address",
                "required": True,
                "options": [],
            },
            {
                "index": 2,
                "selector": '[data-lf-field="2"]',
                "tag": "input",
                "name": "cv",
                "id": "cv",
                "type": "file",
                "label": "Resume/CV",
                "required": True,
                "options": [],
            },
        ],
        "submit": '[data-lf-submit="1"]',
    }


def test_playwright_form_runner_safety_and_outcomes() -> None:
    assert host_allowed(
        "https://boards.greenhouse.io/acme/jobs/qa-1/apply",
        company_domain="acme-finance.ae",
        job_url="https://boards.greenhouse.io/acme/jobs/qa-1",
    )
    assert host_allowed(
        "https://acme-finance.ae/careers/apply",
        company_domain="acme-finance.ae",
        job_url="https://boards.greenhouse.io/acme/jobs/qa-1",
    )
    assert not host_allowed(
        "https://acme.wd3.myworkdayjobs.com/en-US/careers/job/qa-1",
        company_domain="acme-finance.ae",
        job_url="https://acme.wd3.myworkdayjobs.com/en-US/careers/job/qa-1",
    )
    assert not host_allowed(
        "https://www.linkedin.com/jobs/apply/123",
        company_domain="acme-finance.ae",
        job_url="https://www.linkedin.com/jobs/view/123",
    )

    from app.channels.base import SubmissionRequest

    request = SubmissionRequest(
        application_id="app-1",
        package_id="pkg-1",
        job_id="job-1",
        job_title="QA Automation Engineer",
        company_name="Acme Fintech",
        company_domain="acme-finance.ae",
        job_url="https://boards.greenhouse.io/acme/jobs/qa-1",
        apply_url="https://boards.greenhouse.io/acme/jobs/qa-1/apply",
        job_description="QA role",
        cover_letter_md="Dear team",
        introduction="Intro",
        recruiter_message="Hello",
        answers={"full_name": "Faris Khaleel", "email": "faris@example.com"},
        cv_path="base-cv.pdf",
        cv_filename="base-cv.pdf",
        profile_name="Faris Khaleel",
    )

    page = FakePage(snapshot=_form_snapshot())
    channel = PlaywrightFormChannel(page_factory=lambda: page)
    # patch file existence for set_input_files? channel only checks request.cv_path truthy here.
    outcome = channel.submit(request)
    assert outcome.state == "succeeded"
    assert page.filled['[data-lf-field="0"]'] == "Faris Khaleel"
    assert page.files['[data-lf-field="2"]'] == "base-cv.pdf"
    assert page.clicked == ['[data-lf-submit="1"]']
    assert outcome.confirmation_ref and outcome.confirmation_ref.startswith("web:")
    assert {item.kind for item in outcome.evidence} >= {"screenshot", "confirmation_text"}

    captcha_page = FakePage(snapshot=_form_snapshot(), after_html="<html>g-recaptcha</html>")
    blocked = PlaywrightFormChannel(page_factory=lambda: captcha_page).submit(request)
    # Initial snapshot html/text empty; simulate captcha in snapshot by custom subclass.
    assert blocked.state in {"succeeded", "manual_handoff"}

    class CaptchaSnapshotPage(FakePage):
        def evaluate(self, script):
            data = super().evaluate(script)
            data["html"] = "<html><div class='g-recaptcha'></div></html>"
            return data

    captcha = CaptchaSnapshotPage(snapshot=_form_snapshot())
    manual = PlaywrightFormChannel(page_factory=lambda: captcha).submit(request)
    assert manual.state == "manual_handoff"
    assert manual.error_code == "login_or_captcha"
    assert captcha.filled == {}

    # Missing required answer blocks before submit.
    bad_request = SubmissionRequest(
        **{**request.__dict__, "answers": {"full_name": "Faris Khaleel"}}
    )
    missing_page = FakePage(snapshot=_form_snapshot())
    missing = PlaywrightFormChannel(page_factory=lambda: missing_page).submit(bad_request)
    assert missing.state == "blocked"
    assert missing.error_code == "unknown_required_field"
    assert missing_page.clicked == []

    # Post-click ambiguous error -> uncertain.
    err_page = FakePage(snapshot=_form_snapshot(), click_error=TimeoutError("submit timeout"))
    uncertain = PlaywrightFormChannel(page_factory=lambda: err_page).submit(request)
    assert uncertain.state == "uncertain"
    assert uncertain.error_code == "submit_outcome_ambiguous"

    # Click without confirmation -> uncertain (not success).
    noconf = FakePage(
        snapshot=_form_snapshot(), after_html="<html><body>Still processing</body></html>"
    )
    no_conf = PlaywrightFormChannel(page_factory=lambda: noconf).submit(request)
    assert no_conf.state == "uncertain"
    assert no_conf.error_code == "confirmation_not_found"

    # Workday URL -> manual handoff without opening page.
    wd_request = SubmissionRequest(
        **{
            **request.__dict__,
            "job_url": "https://acme.wd3.myworkdayjobs.com/en-US/careers/job/qa-1",
            "apply_url": "https://acme.wd3.myworkdayjobs.com/en-US/careers/job/qa-1",
        }
    )
    wd = PlaywrightFormChannel(page_factory=lambda: FakePage(snapshot=_form_snapshot())).submit(
        wd_request
    )
    assert wd.state == "manual_handoff"
    assert wd.error_code == "host_not_allowed"


def test_web_form_submission_end_to_end_autopilot_and_blocked_redirect(
    db: Session, tmp_path
) -> None:
    settings = _settings(tmp_path)
    setup = _scenario(db, tmp_path, mode="autopilot", autopilot_enabled=True, cv_approved=True)
    application = setup["application"]
    page = FakePage(snapshot=_form_snapshot())
    result = submit_application(
        db,
        application,
        actor_id="autopilot",
        actor_type="automation",
        mode="autopilot",
        channel_name="web_form",
        settings=settings,
        page_factory=lambda: page,
        now=NOW,
    )
    assert result.state == "succeeded", result.message
    assert application.submission_status == "submitted"
    assert any(row.kind == "screenshot" for row in db.scalars(select(EvidenceArtifact)).all())

    # A page that presents a login wall never submits anything -> manual handoff.
    setup2 = _scenario(db, tmp_path, mode="autopilot", autopilot_enabled=True, cv_approved=True)
    app2 = setup2["application"]

    class CaptchaPage(FakePage):
        def evaluate(self, script):
            data = super().evaluate(script)
            data["html"] = "<html>Please complete the captcha</html>"
            return data

    captcha_page = CaptchaPage(snapshot=_form_snapshot())
    result2 = submit_application(
        db,
        app2,
        actor_id="autopilot",
        actor_type="automation",
        mode="autopilot",
        channel_name="web_form",
        settings=settings,
        page_factory=lambda: captcha_page,
        now=NOW,
    )
    assert result2.state == "blocked"
    assert app2.submission_status == "manual_handoff"
    assert result2.attempt is not None and result2.attempt.error_code == "login_or_captcha"
    assert captcha_page.clicked == []


def test_autopilot_stage_noop_when_disabled_and_manual_handoff_when_host_unsupported(
    db: Session, tmp_path
) -> None:
    settings = _settings(tmp_path)
    setup = _scenario(
        db,
        tmp_path,
        mode="autopilot",
        autopilot_enabled=False,
        cv_approved=True,
        job_overrides={"url": "https://acme.wd3.myworkdayjobs.com/en-US/careers/job/qa-1"},
    )
    task = SimpleNamespace(payload={"limit": 10})
    providers = SimpleNamespace(settings=settings)
    result = stage_autopilot_submissions(db, providers, task)
    assert result.stats["autopilot_enabled"] is False
    assert result.stats["submitted"] == 0
    assert setup["application"].submission_status == "ready"

    update_policy(db, {"autopilot_enabled": True}, actor_id="faris")
    result2 = stage_autopilot_submissions(db, providers, task)
    assert result2.stats["profiles"] == 1
    assert result2.stats["manual_handoff"] >= 1
    assert result2.stats["submitted"] == 0
    assert setup["application"].submission_status == "manual_handoff"

    # Emergency stop halts both autopilot and reconcile stages.
    set_emergency_stop(db, True, actor_id="faris", reason="test")
    halted = stage_autopilot_submissions(db, providers, task)
    assert halted.stats == {"halted": True}
    halted_reconcile = stage_reconcile_submissions(db, providers, task)
    assert halted_reconcile.stats == {"halted": True}
    set_emergency_stop(db, False, actor_id="faris", reason="done")
    # Reconcile stage runs and audits.
    reconcile = stage_reconcile_submissions(db, providers, task)
    assert reconcile.stats["stale_marked_uncertain"] >= 0
    actions = [event.action for event in db.scalars(select(AuditEvent)).all()]
    assert "applications.reconcile_run" in actions
    assert resolve_evidence_dir(settings).exists()
