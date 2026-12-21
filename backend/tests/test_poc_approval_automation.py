from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import (
    AuditEvent,
    CandidateProfile,
    Company,
    JobApplication,
    JobMatch,
    JobOpening,
)
from app.services.applications import create_application
from app.services.approval_queue import (
    ApprovalBlockedError,
    DecisionLockedError,
    InvalidApprovalTransition,
    approval_blocks_reason,
    approval_history,
    decide_application,
    queue_for_approval,
    sync_approval_for_match,
    update_approval_state,
)
from app.services.audit import redact_payload
from app.services.automation_policy import (
    AutopilotInputs,
    evaluate_autopilot_gates,
    get_policy,
    policy_payload,
    set_emergency_stop,
    update_policy,
)
from app.services.job_matching import persist_job_match, score_job_for_profile
from app.services.provider_state import (
    get_provider_state,
    is_circuit_open,
    provider_state_payload,
    record_provider_failure,
    record_provider_success,
)

NOW = datetime(2026, 12, 21, 9, 0, tzinfo=UTC)


def _company(db: Session) -> Company:
    company = Company(
        name="Acme Fintech",
        normalized_name="acme fintech",
        domain="acme-fintech.ae",
        industry="Fintech",
        review_status="approved",
        confidence=0.9,
    )
    db.add(company)
    db.flush()
    return company


def _profile(db: Session) -> CandidateProfile:
    profile = CandidateProfile(
        name=f"Faris {uuid.uuid4().hex[:6]}",
        current_title="Senior QA Automation Engineer",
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
        role_families=["qa"],
        seniority_target="senior",
        is_active=True,
    )
    db.add(profile)
    db.flush()
    return profile


def _job(db: Session, company: Company, **overrides) -> JobOpening:
    suffix = uuid.uuid4().hex[:10]
    base = dict(
        company_id=company.id,
        title="QA Automation Engineer",
        department="quality_assurance",
        location="Dubai, United Arab Emirates",
        location_city="Dubai",
        location_country="United Arab Emirates",
        url=f"https://www.bayt.com/en/uae/jobs/{suffix}/",
        source="jobspy:bayt",
        provider="jobspy",
        board="bayt",
        external_id=suffix,
        description=(
            "Own API and UI automation using Python, Playwright and CI/CD. "
            "Build test frameworks and work closely with backend engineers. "
            "You will design regression suites, review test coverage and "
            "partner with product and platform teams to ship reliable software."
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
        posted_at=NOW - timedelta(days=2),
        last_seen_at=NOW,
        last_verified_at=NOW - timedelta(days=1),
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
        score=82.0,
        threshold=60.0,
        passed_threshold=True,
        scoring_version="weighted-v2",
        eligibility_status="eligible",
        eligibility_reasons=[],
        explanation={"version": "weighted-v2", "eligibility": {"rules": []}},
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


def test_sync_approval_creates_awaiting_row_and_never_duplicates(db: Session) -> None:
    company = _company(db)
    profile = _profile(db)
    job = _job(db, company)
    match = _match(db, job, profile)

    application = sync_approval_for_match(db, match, job, profile, actor="system", now=NOW)
    assert application is not None
    assert application.approval_status == "awaiting_approval"
    assert application.profile_id == profile.id
    assert application.status == "discovered"
    assert application.mode_at_submission == "approval"
    events = approval_history(db, application.id)
    assert [event.kind for event in events] == ["created", "approval_queued"]
    queued = events[1]
    assert queued.from_status == "qualified"
    assert queued.to_status == "awaiting_approval"

    # Calling sync again does not duplicate or reset state.
    again = sync_approval_for_match(db, match, job, profile, actor="system", now=NOW)
    assert again is not None and again.id == application.id
    assert len(db.scalars(select(JobApplication)).all()) == 1
    assert len(approval_history(db, application.id)) == 2


def test_sync_approval_skips_ineligible_and_below_threshold(db: Session) -> None:
    company = _company(db)
    profile = _profile(db)
    job = _job(db, company)
    ineligible = _match(
        db, job, profile, eligibility_status="ineligible", passed_threshold=False
    )
    assert sync_approval_for_match(db, ineligible, job, profile, now=NOW) is None

    other_job = _job(db, company, external_id="below")
    below = _match(db, other_job, profile, score=30.0, passed_threshold=False)
    assert sync_approval_for_match(db, below, other_job, profile, now=NOW) is None
    assert db.scalars(select(JobApplication)).all() == []


def test_approval_decision_locks_manual_handoff_and_audit(db: Session) -> None:
    company = _company(db)
    profile = _profile(db)
    job = _job(db, company)
    match = _match(db, job, profile)
    application = sync_approval_for_match(db, match, job, profile, now=NOW)
    assert application is not None

    approved = decide_application(
        db,
        application,
        "approved",
        reason="Apply manually with tailored CV",
        actor_id="faris",
        occurred_at=NOW + timedelta(minutes=5),
    )
    assert approved.approval_status == "approved"
    assert approved.decision_locked is True
    assert approved.approved_by == "faris"
    assert approved.decision_by == "faris"
    assert approved.decision_reason == "Apply manually with tailored CV"
    assert approved.manual_handoff_reason
    assert "manual" in approved.manual_handoff_reason.lower()
    assert approved.status == "ready_to_apply"
    assert approved.submission_fingerprint == job.fingerprint
    assert approved.mode_at_submission == "approval"

    # Approval is manual handoff readiness only: nothing was submitted/sent.
    events = approval_history(db, application.id)
    kinds = [event.kind for event in events]
    assert kinds[0] == "created"
    assert kinds[1] == "approval_queued"
    assert "status_change" in kinds
    assert kinds[-1] == "approval_decision"
    status_event = next(event for event in events if event.kind == "status_change")
    assert status_event.to_status == "ready_to_apply"
    decision_event = events[-1]
    assert decision_event.actor_type == "human"
    assert decision_event.actor_id == "faris"
    assert decision_event.payload["manual_handoff"] is True
    assert decision_event.payload["eligibility_status"] == "eligible"

    audit = db.scalars(
        select(AuditEvent).where(AuditEvent.action == "application.approval.approved")
    ).all()
    assert len(audit) == 1
    assert audit[0].actor_id == "faris"

    # Locked: another decision or automated re-score cannot overwrite it.
    with pytest.raises(DecisionLockedError):
        decide_application(db, application, "rejected", actor_id="faris", occurred_at=NOW)
    with pytest.raises(DecisionLockedError):
        update_approval_state(
            db, application, approval_status="needs_info", actor_id="faris"
        )
    resynced = sync_approval_for_match(db, match, job, profile, now=NOW + timedelta(hours=1))
    assert resynced is not None
    assert resynced.approval_status == "approved"
    assert resynced.decision_locked is True


def test_approval_blocks_ineligible_inactive_or_disqualified(db: Session) -> None:
    company = _company(db)
    profile = _profile(db)
    job = _job(db, company)
    match = _match(db, job, profile)
    application = sync_approval_for_match(db, match, job, profile, now=NOW)
    assert application is not None

    # Ineligible match blocks approval and persists the reason.
    match.eligibility_status = "ineligible"
    db.flush()
    with pytest.raises(ApprovalBlockedError, match="eligibility gate"):
        decide_application(db, application, "approved", actor_id="faris")
    assert application.approval_status == "awaiting_approval"
    assert application.decision_locked is False
    assert "eligibility gate" in (application.blocked_reason or "")

    # Below threshold blocks.
    match.eligibility_status = "eligible"
    match.passed_threshold = False
    match.skip_reason = "below_threshold: score 30.0 < threshold 60.0"
    db.flush()
    assert approval_blocks_reason(db, application) == match.skip_reason
    with pytest.raises(ApprovalBlockedError):
        decide_application(db, application, "approved", actor_id="faris")
    match.passed_threshold = True
    match.skip_reason = None
    db.flush()

    # Inactive job blocks.
    job.is_active = False
    job.status = "closed"
    db.flush()
    assert "closed" in (approval_blocks_reason(db, application) or "")
    with pytest.raises(ApprovalBlockedError):
        decide_application(db, application, "approved", actor_id="faris")
    job.is_active = True
    job.status = "open"
    db.flush()

    # Hard disqualifier blocks.
    match.disqualifiers = ["work authorization mismatch"]
    db.flush()
    with pytest.raises(ApprovalBlockedError, match="work authorization mismatch"):
        decide_application(db, application, "approved", actor_id="faris")
    match.disqualifiers = []
    db.flush()

    # Now approval succeeds and clears blocked_reason.
    approved = decide_application(db, application, "approved", actor_id="faris")
    assert approved.approval_status == "approved"
    assert approved.blocked_reason is None


def test_needs_info_can_return_to_queue_or_be_decided(db: Session) -> None:
    company = _company(db)
    profile = _profile(db)
    job = _job(db, company)
    match = _match(db, job, profile)
    application = sync_approval_for_match(db, match, job, profile, now=NOW)
    assert application is not None

    decide_application(db, application, "needs_info", reason="confirm salary", actor_id="faris")
    assert application.approval_status == "needs_info"
    assert application.decision_locked is False
    with pytest.raises(InvalidApprovalTransition):
        decide_application(db, application, "needs_info", actor_id="faris")

    update_approval_state(
        db, application, approval_status="awaiting_approval", actor_id="faris"
    )
    assert application.approval_status == "awaiting_approval"

    decided = decide_application(db, application, "rejected", reason="not a fit", actor_id="faris")
    assert decided.approval_status == "rejected"
    assert decided.decision_locked is True
    with pytest.raises(DecisionLockedError):
        decide_application(db, decided, "approved", actor_id="faris")


def test_decision_requires_human_style_transition_from_qualified(db: Session) -> None:
    company = _company(db)
    profile = _profile(db)
    job = _job(db, company)
    application = create_application(
        db,
        job=job,
        profile_id=profile.id,
        approval_status="qualified",
        created_by="system",
        occurred_at=NOW,
        actor_type="automation",
    )
    with pytest.raises(InvalidApprovalTransition):
        decide_application(db, application, "approved", actor_id="faris")
    queue_for_approval(db, application, occurred_at=NOW)
    queue_for_approval(db, application, occurred_at=NOW)  # idempotent
    assert application.approval_status == "awaiting_approval"
    queued = [
        event for event in approval_history(db, application.id) if event.kind == "approval_queued"
    ]
    assert len(queued) == 1


def test_plain_persist_does_not_queue_but_explicit_queue_flag_does(db: Session) -> None:
    company = _company(db)
    profile = _profile(db)
    job = _job(db, company)
    result = score_job_for_profile(db, job, profile, now=NOW)
    assert result.passed_threshold is True
    assert result.eligibility_status == "eligible"
    assert result.scoring_version == "weighted-v2"

    persist_job_match(db, job, profile, result, now=NOW)
    assert db.scalars(select(JobApplication)).all() == []

    persist_job_match(db, job, profile, result, now=NOW, queue_approval=True)
    rows = db.scalars(select(JobApplication)).all()
    assert len(rows) == 1
    assert rows[0].approval_status == "awaiting_approval"
    assert rows[0].cv_id == (result.recommended_cv_id)
    assert rows[0].profile_id == profile.id


def test_autopilot_truth_table_requires_every_gate() -> None:
    base = dict(
        policy_autopilot_enabled=True,
        emergency_stop=False,
        profile_mode="autopilot",
        score=90.0,
        min_score=85.0,
        scoring_version="weighted-v2",
        eligibility_status="eligible",
        unresolved_needs_review=False,
        job_open_and_fresh=True,
        not_repost_of_applied=True,
        cv_variant_approved=True,
        fact_check_passed=True,
        required_questions_answered=True,
        sensitive_answers_approved=True,
        no_active_application=True,
        no_uncertain_submission=True,
        employer_permission=True,
        channel_supported=True,
        rolling_24h_submissions=0,
        daily_cap=10,
        company_daily_count=0,
        company_daily_cap=3,
        domain_pacing_ok=True,
        captcha_or_login_signal=False,
        provider_circuit_closed=True,
        audit_written=True,
    )
    allowed = evaluate_autopilot_gates(AutopilotInputs(**base))
    assert allowed.allowed is True
    assert allowed.failed_gates == []

    defaults = evaluate_autopilot_gates(AutopilotInputs(score=99.0))
    assert defaults.allowed is False
    assert "policy_autopilot_enabled" in defaults.failed_gates
    assert "profile_mode_autopilot" in defaults.failed_gates
    assert "cv_variant_approved" in defaults.failed_gates

    cases = {
        "policy_autopilot_enabled": {"policy_autopilot_enabled": False},
        "not_emergency_stopped": {"emergency_stop": True},
        "profile_mode_autopilot": {"profile_mode": "approval"},
        "score_gate": {"score": 84.9},
        "eligibility_eligible": {"eligibility_status": "needs_review"},
        "no_unresolved_needs_review": {"unresolved_needs_review": True},
        "job_open_and_fresh": {"job_open_and_fresh": False},
        "not_repost_of_applied": {"not_repost_of_applied": False},
        "cv_variant_approved": {"cv_variant_approved": False},
        "fact_check_passed": {"fact_check_passed": False},
        "required_questions_answered": {"required_questions_answered": False},
        "sensitive_answers_approved": {"sensitive_answers_approved": False},
        "no_active_application": {"no_active_application": False},
        "no_uncertain_submission": {"no_uncertain_submission": False},
        "employer_permission": {"employer_permission": False},
        "channel_supported": {"channel_supported": False},
        "rolling_24h_cap": {"rolling_24h_submissions": 10},
        "company_daily_cap": {"company_daily_count": 3},
        "domain_pacing_ok": {"domain_pacing_ok": False},
        "no_captcha_or_login_signal": {"captcha_or_login_signal": True},
        "provider_circuit_closed": {"provider_circuit_closed": False},
        "audit_written": {"audit_written": False},
    }
    for gate_name, overrides in cases.items():
        decision = evaluate_autopilot_gates(AutopilotInputs(**{**base, **overrides}))
        assert decision.allowed is False, gate_name
        assert gate_name in decision.failed_gates, gate_name

    legacy = evaluate_autopilot_gates(AutopilotInputs(**{**base, "scoring_version": "hybrid-v1"}))
    assert legacy.allowed is False
    assert "score_gate" in legacy.failed_gates
    # The 85-point floor cannot be lowered by configuration.
    lowered = evaluate_autopilot_gates(
        AutopilotInputs(**{**base, "min_score": 50.0, "score": 84.0})
    )
    assert lowered.allowed is False
    assert "score_gate" in lowered.failed_gates


def test_automation_policy_defaults_validation_stop_and_audit(db: Session) -> None:
    policy = get_policy(db)
    payload = policy_payload(policy)
    assert payload["autopilot_enabled"] is False
    assert payload["emergency_stop"] is False
    assert payload["scheduler_timezone"] == "Asia/Dubai"
    assert payload["min_autopilot_score"] == 85.0
    assert payload["email_send_enabled"] is False

    with pytest.raises(ValueError):
        update_policy(db, {"min_autopilot_score": 70.0})
    with pytest.raises(ValueError):
        update_policy(db, {"scheduler_timezone": "UTC"})
    with pytest.raises(ValueError):
        update_policy(db, {"max_applications_per_day": 0})

    updated = update_policy(
        db, {"max_applications_per_day": 5, "min_autopilot_score": 88}, actor_id="faris"
    )
    assert updated.max_applications_per_day == 5
    assert updated.min_autopilot_score == 88.0
    assert updated.updated_by == "faris"

    set_emergency_stop(db, True, actor_id="faris", reason="investigating anomaly")
    assert get_policy(db).emergency_stop is True
    set_emergency_stop(db, True, actor_id="faris", reason="duplicate")  # no-op, no extra event
    set_emergency_stop(db, False, actor_id="faris", reason="resolved")
    assert get_policy(db).emergency_stop is False

    actions = [
        row.action
        for row in db.scalars(select(AuditEvent).order_by(AuditEvent.created_at.asc())).all()
    ]
    assert "automation_policy.updated" in actions
    assert actions.count("automation.emergency_stop") == 1
    assert actions.count("automation.resume") == 1


def test_provider_circuit_breaker_opens_after_threshold_and_recovers(db: Session) -> None:
    assert is_circuit_open(db, "jobspy", now=NOW) is False
    state = get_provider_state(db, "jobspy")
    assert state.status == "unknown"

    record_provider_failure(db, "jobspy", "timeout", now=NOW)
    record_provider_failure(db, "jobspy", "timeout", now=NOW + timedelta(minutes=1))
    assert is_circuit_open(db, "jobspy", now=NOW + timedelta(minutes=1)) is False
    state = record_provider_failure(db, "jobspy", "timeout", now=NOW + timedelta(minutes=2))
    assert state.status == "circuit_open"
    assert state.consecutive_failures == 3
    assert is_circuit_open(db, "jobspy", now=NOW + timedelta(minutes=2)) is True
    # Cooldown is 15 minutes by default; half-open trial after it expires.
    assert is_circuit_open(db, "jobspy", now=NOW + timedelta(minutes=17)) is False

    payload = provider_state_payload(state)
    assert payload["provider"] == "jobspy"
    assert payload["status"] == "circuit_open"
    assert payload["consecutive_failures"] == 3
    assert payload["last_error"] == "timeout"

    healthy = record_provider_success(db, "jobspy", now=NOW + timedelta(minutes=20))
    assert healthy.status == "healthy"
    assert healthy.consecutive_failures == 0
    assert healthy.circuit_open_until is None
    assert is_circuit_open(db, "jobspy", now=NOW + timedelta(minutes=20)) is False


def test_audit_payload_redaction() -> None:
    redacted = redact_payload(
        {
            "api_key": "secret-value",
            "nested": {"Authorization": "Bearer abc.def", "note": "contact me"},
            "message": "token Bearer xyz123",
            "count": 3,
        }
    )
    assert redacted["api_key"] == "[redacted]"
    assert redacted["nested"]["Authorization"] == "[redacted]"
    assert redacted["nested"]["note"] == "contact me"
    assert redacted["message"] == "token Bearer [redacted]"
    assert redacted["count"] == 3
