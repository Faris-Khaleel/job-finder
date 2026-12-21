"""Application submission engine: gates, attempts, evidence, uncertainty, reconciliation.

The engine is deliberately conservative:

* nothing is sent unless a supported channel is chosen and every applicable
  gate passes;
* approval mode requires a human-approved application and approved package
  bound to the current content hash;
* autopilot mode requires the full truth table (CV approval, employer
  permission, answers, caps, circuit, no uncertainty, etc.);
* exactly one transmission is attempted per package/channel; ambiguous outcomes
  become ``submission_uncertain`` and are never retried blindly;
* evidence artifacts are append-only and every decision/outcome is audited.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.channels import (
    EmailChannel,
    EvidenceSpec,
    ManualChannel,
    PlaywrightFormChannel,
    SubmissionOutcome,
    SubmissionRequest,
    extract_application_email,
)
from app.config import Settings, get_settings
from app.enums import ApplicationStatus
from app.models import (
    ApplicationAttempt,
    ApplicationPackage,
    CandidateCV,
    CandidateProfile,
    Company,
    EmailAccount,
    EmailMessage,
    EmailThread,
    EvidenceArtifact,
    JobApplication,
    JobCV,
    JobMatch,
    JobOpening,
    JobSource,
    Secret,
)
from app.services.application_packages import (
    PackageError,
    create_package,
    latest_package,
    package_is_fresh,
    package_payload,
    resolve_package_answers,
)
from app.services.applications import _add_event, transition_application
from app.services.audit import record_audit
from app.services.automation_policy import (
    AutopilotInputs,
    evaluate_autopilot_gates,
    get_policy,
)
from app.services.provider_state import (
    is_circuit_open,
    record_provider_failure,
    record_provider_success,
)
from app.services.secrets import get_secret_value

COMPANY_DAILY_SUBMISSION_CAP = 3
AUTOPILOT_DAILY_FLOOR = 85.0
CONFIRMATION_EMAIL_SIGNALS = (
    "thank you for applying",
    "application received",
    "application submitted",
    "application has been received",
    "we have received your application",
    "received your application",
    "your application was submitted",
    "thanks for applying",
    "application confirmation",
)


class SubmissionError(ValueError):
    """Invalid submission request/state."""


@dataclass
class GateResult:
    mode: str
    allowed: bool
    failed_gates: list[str] = field(default_factory=list)
    blockers: list[str] = field(default_factory=list)
    snapshot: dict[str, Any] = field(default_factory=dict)
    inputs: AutopilotInputs | None = None


@dataclass
class SubmissionResult:
    state: str
    application: JobApplication
    package: ApplicationPackage | None = None
    attempt: ApplicationAttempt | None = None
    outcome: SubmissionOutcome | None = None
    gates: GateResult | None = None
    manual_handoff_instructions: str | None = None
    message: str | None = None


def _aware(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def _project_root() -> Path:
    return Path(__file__).resolve().parents[3]


def resolve_evidence_dir(settings: Settings | None = None) -> Path:
    settings = settings or get_settings()
    path = Path(settings.evidence_dir)
    if not path.is_absolute():
        path = _project_root() / path
    path.mkdir(parents=True, exist_ok=True)
    return path.resolve()


def _job_apply_url(db: Session, job: JobOpening) -> str:
    source = db.scalar(
        select(JobSource)
        .where(JobSource.job_id == job.id, JobSource.is_active.is_(True))
        .order_by(JobSource.last_seen_at.desc())
        .limit(1)
    )
    if source is not None and source.apply_url:
        return source.apply_url
    return job.url


def _profile_match(db: Session, application: JobApplication) -> JobMatch | None:
    if application.profile_id is None:
        return None
    return db.scalar(
        select(JobMatch).where(
            JobMatch.job_id == application.job_id,
            JobMatch.profile_id == application.profile_id,
        )
    )


def _profile_cv(db: Session, profile: CandidateProfile) -> CandidateCV | None:
    cvs = list(
        db.scalars(
            select(CandidateCV)
            .where(CandidateCV.profile_id == profile.id, CandidateCV.is_active.is_(True))
            .order_by(CandidateCV.is_default.desc(), CandidateCV.created_at.asc())
        ).all()
    )
    for cv in cvs:
        if cv.content_md:
            return cv
    return cvs[0] if cvs else None


def _cv_file_path(
    db: Session, package: ApplicationPackage, profile: CandidateProfile
) -> tuple[str | None, str | None]:
    if package.job_cv_id:
        job_cv = db.get(JobCV, package.job_cv_id)
        if job_cv is not None and job_cv.file_path and Path(job_cv.file_path).exists():
            return job_cv.file_path, Path(job_cv.file_path).name
    cv = db.get(CandidateCV, package.cv_id) if package.cv_id else _profile_cv(db, profile)
    if cv is not None and cv.file_path and Path(cv.file_path).exists():
        return cv.file_path, Path(cv.file_path).name
    return None, None


def load_email_account_config(db: Session, *, provider: str | None = None) -> dict[str, Any] | None:
    stmt = select(EmailAccount).where(EmailAccount.enabled.is_(True))
    if provider:
        stmt = stmt.where(EmailAccount.provider == provider)
    accounts = list(db.scalars(stmt.order_by(EmailAccount.created_at.asc())).all())
    for account in accounts:
        if account.secret_id is None:
            continue
        secret = db.get(Secret, account.secret_id)
        if secret is None:
            continue
        try:
            raw = get_secret_value(db, secret, actor_id="submission")
            config = json.loads(raw)
        except Exception:
            continue
        if not isinstance(config, dict):
            continue
        config.setdefault("from_address", account.email_address)
        config.setdefault("provider", account.provider)
        config["email_address"] = account.email_address
        return config
    return None


def _answer_map(resolved: list[dict[str, Any]]) -> dict[str, str]:
    return {str(item["field_key"]): str(item.get("value") or "") for item in resolved}


def _prior_fingerprint_application(
    db: Session,
    job: JobOpening,
    profile: CandidateProfile,
    application: JobApplication,
) -> bool:
    from app.services.job_lifecycle import job_fingerprint

    fp = job.fingerprint or job_fingerprint(job)
    if not fp:
        return False
    rows = db.execute(
        select(JobApplication, JobOpening)
        .join(JobOpening, JobOpening.id == JobApplication.job_id)
        .where(JobApplication.profile_id == profile.id)
        .where(JobApplication.id != application.id)
        .where(
            (
                JobApplication.submission_status.in_(
                    ["submitted", "submission_uncertain", "submitting"]
                )
            )
            | (JobApplication.status.in_(["applied", "interview_scheduled", "offer_received"]))
        )
    ).all()
    for _other, other_job in rows:
        other_fp = other_job.fingerprint or job_fingerprint(other_job)
        if other_job.id == job.id or (other_fp and other_fp == fp):
            return True
        if job.repost_of_id and other_job.id == job.repost_of_id:
            return True
    return False


def _recent_attempt_counts(
    db: Session, profile_id: Any, company_id: Any, now: datetime
) -> tuple[int, int, datetime | None]:
    since = now - timedelta(hours=24)
    rows = db.execute(
        select(ApplicationAttempt, JobOpening)
        .join(JobApplication, JobApplication.id == ApplicationAttempt.application_id)
        .join(JobOpening, JobOpening.id == JobApplication.job_id)
        .where(JobApplication.profile_id == profile_id)
        .where(ApplicationAttempt.state.in_(["succeeded", "uncertain", "started"]))
        .where(ApplicationAttempt.started_at >= since)
    ).all()
    total = 0
    company_count = 0
    last_started: datetime | None = None
    for attempt, job in rows:
        total += 1
        if job.company_id == company_id:
            company_count += 1
        started = _aware(attempt.started_at)
        if started and (last_started is None or started > last_started):
            last_started = started
    return total, company_count, last_started


def build_gate_inputs(
    db: Session,
    application: JobApplication,
    *,
    package: ApplicationPackage | None,
    channel_name: str,
    answers_blockers: list[str],
    policy: Any,
    settings: Settings,
    now: datetime,
) -> tuple[AutopilotInputs, list[str], dict[str, Any]]:
    job = db.get(JobOpening, application.job_id)
    profile = (
        db.get(CandidateProfile, application.profile_id)
        if application.profile_id is not None
        else None
    )
    if job is None or profile is None:
        inputs = AutopilotInputs(audit_written=False)
        return inputs, ["missing job or profile"], {}
    company = db.get(Company, job.company_id) if job.company_id else None
    match = _profile_match(db, application)
    resolution_blockers: list[str] = list(answers_blockers)
    cv_approved = False
    fact_check_passed = False
    if package is not None:
        fact_check_passed = bool((package.fact_check or {}).get("passed")) and package_is_fresh(
            package
        )
        if package.cv_id:
            cv = db.get(CandidateCV, package.cv_id)
            cv_approved = bool(cv is not None and cv.approved_for_autopilot)
        required_answers = [
            item
            for item in (package.answers or [])
            if item.get("required", True) and item.get("status") != "matched"
        ]
        if required_answers:
            resolution_blockers.extend(
                f"{item.get('field_key')}: {item.get('status') or 'needs_answer'}"
                for item in required_answers
            )
    sensitive_ok = not any("needs" in blocker for blocker in resolution_blockers)
    unresolved_review = False
    if match is not None:
        rules = (match.explanation or {}).get("eligibility", {}).get("rules") or []
        unresolved_review = match.eligibility_status == "needs_review" or any(
            rule.get("status") == "needs_review" for rule in rules
        )
    verified = _aware(job.last_verified_at or job.last_seen_at or job.created_at)
    fresh_cutoff = now - timedelta(days=max(1, int(settings.job_freshness_days)))
    expiry = _aware(job.expires_at)
    job_open_fresh = bool(
        job.is_active
        and job.status == "open"
        and (expiry is None or expiry > now)
        and (verified is not None and verified >= fresh_cutoff)
    )
    repost_applied = _prior_fingerprint_application(db, job, profile, application)
    uncertain_exists = bool(
        application.submission_status == "submission_uncertain"
        or db.scalar(
            select(func.count(ApplicationAttempt.id)).where(
                ApplicationAttempt.application_id == application.id,
                ApplicationAttempt.state.in_(["uncertain", "started"]),
            )
        )
    )
    succeeded_exists = bool(
        application.submission_status == "submitted"
        or db.scalar(
            select(func.count(ApplicationAttempt.id)).where(
                ApplicationAttempt.application_id == application.id,
                ApplicationAttempt.state == "succeeded",
            )
        )
    )
    rolling_24h, company_daily, last_attempt = _recent_attempt_counts(
        db, profile.id, job.company_id, now
    )
    daily_cap = min(
        int(policy.max_applications_per_day or 10),
        int(profile.max_applications_per_day or 10),
    )
    pacing_seconds = float(settings.submission_domain_pacing_seconds or 0)
    domain_pacing_ok = not (
        pacing_seconds > 0
        and last_attempt is not None
        and (now - last_attempt).total_seconds() < pacing_seconds
    )
    min_score = max(
        AUTOPILOT_DAILY_FLOOR,
        float(policy.min_autopilot_score or AUTOPILOT_DAILY_FLOOR),
        float(profile.autopilot_min_score or AUTOPILOT_DAILY_FLOOR),
    )
    provider_name = "email" if channel_name == "email" else "web_form"
    channel_supported = channel_name in {"email", "web_form"}
    inputs = AutopilotInputs(
        policy_autopilot_enabled=bool(policy.autopilot_enabled),
        emergency_stop=bool(policy.emergency_stop),
        profile_mode=profile.application_mode or "approval",
        score=float(match.score) if match is not None else 0.0,
        min_score=min_score,
        scoring_version=match.scoring_version if match is not None else "",
        eligibility_status=match.eligibility_status if match is not None else "needs_review",
        unresolved_needs_review=unresolved_review,
        job_open_and_fresh=job_open_fresh,
        not_repost_of_applied=not repost_applied,
        cv_variant_approved=cv_approved,
        fact_check_passed=fact_check_passed,
        required_questions_answered=not resolution_blockers,
        sensitive_answers_approved=sensitive_ok,
        no_active_application=not (succeeded_exists or uncertain_exists),
        no_uncertain_submission=not uncertain_exists,
        employer_permission=bool(
            company is not None
            and company.automation_allowed
            and not company.automation_block_reason
        ),
        channel_supported=channel_supported,
        rolling_24h_submissions=rolling_24h,
        daily_cap=max(1, daily_cap),
        company_daily_count=company_daily,
        company_daily_cap=COMPANY_DAILY_SUBMISSION_CAP,
        domain_pacing_ok=domain_pacing_ok,
        captcha_or_login_signal=False,
        provider_circuit_closed=not is_circuit_open(db, provider_name, now=now),
        audit_written=True,
    )
    snapshot = {
        "application_id": str(application.id),
        "job_id": str(job.id),
        "profile_id": str(profile.id),
        "company_id": str(job.company_id) if job.company_id else None,
        "package_id": str(package.id) if package else None,
        "package_status": package.status if package else None,
        "package_hash": package.content_hash if package else None,
        "channel": channel_name,
        "score": inputs.score,
        "min_score": min_score,
        "scoring_version": inputs.scoring_version,
        "eligibility_status": inputs.eligibility_status,
        "cv_approved_for_autopilot": cv_approved,
        "fact_check_passed": fact_check_passed,
        "required_questions_answered": inputs.required_questions_answered,
        "answer_blockers": resolution_blockers,
        "employer_permission": inputs.employer_permission,
        "rolling_24h_submissions": rolling_24h,
        "daily_cap": daily_cap,
        "company_daily_count": company_daily,
        "company_daily_cap": COMPANY_DAILY_SUBMISSION_CAP,
        "domain_pacing_ok": domain_pacing_ok,
        "provider_circuit_closed": inputs.provider_circuit_closed,
        "profile_mode": inputs.profile_mode,
        "autopilot_enabled": inputs.policy_autopilot_enabled,
        "emergency_stop": inputs.emergency_stop,
    }
    return inputs, resolution_blockers, snapshot


def evaluate_submission_gates(
    db: Session,
    application: JobApplication,
    *,
    package: ApplicationPackage | None,
    channel_name: str,
    answers_blockers: list[str],
    mode: str = "autopilot",
    settings: Settings | None = None,
    now: datetime | None = None,
) -> GateResult:
    settings = settings or get_settings()
    now = now or datetime.now(UTC)
    policy = get_policy(db)
    inputs, blockers, snapshot = build_gate_inputs(
        db,
        application,
        package=package,
        channel_name=channel_name,
        answers_blockers=answers_blockers,
        policy=policy,
        settings=settings,
        now=now,
    )
    if mode == "autopilot":
        decision = evaluate_autopilot_gates(inputs)
        failed = list(decision.failed_gates)
        if channel_name == "email" and not policy.email_send_enabled:
            failed.append("email_send_enabled")
        # Approval-mode prerequisite is not needed for autopilot; package
        # status may be draft if CV is approved and answers are approved.
        snapshot["failed_gates"] = failed
        return GateResult(
            mode=mode,
            allowed=decision.allowed,
            failed_gates=failed,
            blockers=blockers,
            snapshot=snapshot,
            inputs=inputs,
        )
    # Approval-mode automated submission: a human approved the package/application
    # and explicitly asked to submit. Still enforce safety invariants.
    failed = []
    if application.approval_status != "approved":
        failed.append("application_not_approved")
    if package is None:
        failed.append("package_missing")
    else:
        if package.status != "approved":
            failed.append("package_not_approved")
        if application.approved_package_id != package.id:
            failed.append("package_not_bound_to_application")
        if not package_is_fresh(package):
            failed.append("package_hash_stale")
        if not (package.fact_check or {}).get("passed"):
            failed.append("fact_check_failed")
    if not inputs.job_open_and_fresh:
        failed.append("job_open_and_fresh")
    if inputs.eligibility_status != "eligible" or inputs.unresolved_needs_review:
        failed.append("eligibility_eligible")
    if not inputs.not_repost_of_applied:
        failed.append("not_repost_of_applied")
    if not inputs.required_questions_answered:
        failed.append("required_questions_answered")
    if not inputs.sensitive_answers_approved:
        failed.append("sensitive_answers_approved")
    if not inputs.no_active_application:
        failed.append("no_active_application")
    if not inputs.no_uncertain_submission:
        failed.append("no_uncertain_submission")
    if not inputs.employer_permission:
        failed.append("employer_permission")
    if not inputs.channel_supported:
        failed.append("channel_supported")
    if inputs.rolling_24h_submissions >= inputs.daily_cap:
        failed.append("rolling_24h_cap")
    if inputs.company_daily_count >= inputs.company_daily_cap:
        failed.append("company_daily_cap")
    if not inputs.domain_pacing_ok:
        failed.append("domain_pacing_ok")
    if not inputs.provider_circuit_closed:
        failed.append("provider_circuit_closed")
    if inputs.emergency_stop:
        failed.append("not_emergency_stopped")
    if channel_name == "email" and not policy.email_send_enabled:
        failed.append("email_send_enabled")
    if channel_name == "web_form" and not settings.submission_playwright_enabled:
        failed.append("submission_playwright_enabled")
    snapshot["failed_gates"] = failed
    return GateResult(
        mode=mode,
        allowed=not failed,
        failed_gates=failed,
        blockers=blockers,
        snapshot=snapshot,
        inputs=inputs,
    )


def select_channel(
    db: Session,
    application: JobApplication,
    *,
    package: ApplicationPackage | None,
    channel_name: str | None = None,
    settings: Settings | None = None,
    mailer: Any | None = None,
    page_factory: Any | None = None,
    email_account_config: dict[str, Any] | None = None,
) -> tuple[Any, str]:
    settings = settings or get_settings()
    job = db.get(JobOpening, application.job_id)
    if job is None:
        return ManualChannel(), "manual"
    profile = (
        db.get(CandidateProfile, application.profile_id)
        if application.profile_id is not None
        else None
    )
    company = db.get(Company, job.company_id) if job.company_id else None
    apply_url = _job_apply_url(db, job)
    application_email = extract_application_email(job.description)
    account_config = (
        email_account_config
        if email_account_config is not None
        else load_email_account_config(db, provider="smtp")
    )

    def make_request() -> SubmissionRequest:
        answers: dict[str, str] = {}
        resolved, _blockers = resolve_package_answers(db, package) if package else ([], [])
        for item in resolved:
            answers[str(item["field_key"])] = str(item.get("value") or "")
        cv_path, cv_filename = (
            _cv_file_path(db, package, profile) if package and profile else (None, None)
        )
        return SubmissionRequest(
            application_id=str(application.id),
            package_id=str(package.id) if package else "",
            job_id=str(job.id),
            job_title=job.title,
            company_name=company.name if company else None,
            company_domain=company.domain if company else None,
            job_url=job.url,
            apply_url=apply_url,
            job_description=job.description,
            cover_letter_md=package.cover_letter_md if package else None,
            introduction=package.introduction if package else None,
            recruiter_message=package.recruiter_message if package else None,
            answers=answers,
            cv_path=cv_path,
            cv_filename=cv_filename,
            application_email=application_email,
            source_provider=job.provider,
            source_board=job.board,
            profile_name=profile.name if profile else None,
            profile_email=answers.get("email"),
        )

    request = make_request()
    if channel_name == "manual":
        return ManualChannel(), "manual"
    if channel_name == "email":
        if not application_email:
            return ManualChannel(), "manual"
        return EmailChannel(account_config=account_config, mailer=mailer), "email"
    if channel_name in {"web_form", "playwright"}:
        if not settings.submission_playwright_enabled:
            return ManualChannel(), "manual"
        channel = PlaywrightFormChannel(page_factory=page_factory)
        if channel.supports(request):
            return channel, "web_form"
        return ManualChannel(), "manual"
    if channel_name:
        raise SubmissionError(f"unknown submission channel '{channel_name}'")
    # Automatic channel selection: explicit email -> form -> manual handoff.
    policy = get_policy(db)
    if application_email and account_config and policy.email_send_enabled:
        return EmailChannel(account_config=account_config, mailer=mailer), "email"
    if settings.submission_playwright_enabled:
        form_channel = PlaywrightFormChannel(page_factory=page_factory)
        if form_channel.supports(request):
            return form_channel, "web_form"
    return ManualChannel(), "manual"


def _event(
    db: Session,
    application: JobApplication,
    kind: str,
    *,
    note: str | None = None,
    payload: dict[str, Any] | None = None,
    actor_id: str = "operator",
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


def _store_evidence(
    db: Session,
    application: JobApplication,
    attempt: ApplicationAttempt | None,
    specs: list[EvidenceSpec],
    *,
    settings: Settings | None = None,
    now: datetime | None = None,
) -> list[EvidenceArtifact]:
    now = now or datetime.now(UTC)
    settings = settings or get_settings()
    directory = resolve_evidence_dir(settings)
    out: list[EvidenceArtifact] = []
    for spec in specs:
        content = spec.content
        path_value = spec.path
        sha256: str | None = None
        size: int | None = None
        if content is not None:
            raw = content.encode() if isinstance(content, str) else bytes(content)
            sha256 = hashlib.sha256(raw).hexdigest()
            size = len(raw)
            safe_name = (
                f"{application.id}-{attempt.id if attempt else 'none'}-{spec.kind}-{sha256[:10]}"
            )
            if spec.mime == "image/png":
                safe_name += ".png"
            elif spec.mime == "text/plain":
                safe_name += ".txt"
            else:
                safe_name += ".bin"
            target = directory / safe_name
            target.write_bytes(raw)
            with contextlib.suppress(OSError):
                target.chmod(0o600)
            path_value = str(target)
        elif path_value and Path(path_value).exists():
            raw = Path(path_value).read_bytes()
            sha256 = hashlib.sha256(raw).hexdigest()
            size = len(raw)
        row = EvidenceArtifact(
            attempt_id=attempt.id if attempt else None,
            application_id=application.id,
            kind=spec.kind,
            path=path_value,
            sha256=sha256,
            mime=spec.mime,
            bytes=size,
            redacted=bool(spec.redacted),
            created_at=now,
        )
        db.add(row)
        db.flush()
        out.append(row)
    return out


def _set_legacy_applied(
    db: Session, application: JobApplication, at: datetime, actor_id: str
) -> None:
    with contextlib.suppress(Exception):
        transition_application(
            db,
            application,
            ApplicationStatus.APPLIED,
            note="application submitted",
            created_by=actor_id,
            occurred_at=at,
            actor_type="automation" if actor_id == "autopilot" else "human",
            actor_id=actor_id,
        )


def _prepare_manual_handoff(
    db: Session,
    application: JobApplication,
    *,
    package: ApplicationPackage | None,
    instructions: str,
    actor_id: str,
    actor_type: str,
    now: datetime,
) -> SubmissionResult:
    application.submission_status = "manual_handoff"
    application.submission_channel = "manual"
    application.submission_note = instructions
    application.updated_at = now
    db.flush()
    _event(
        db,
        application,
        "manual_handoff_prepared",
        note=instructions[:500],
        payload={
            "package_id": str(package.id) if package else None,
            "instructions": instructions,
        },
        actor_id=actor_id,
        actor_type=actor_type,
        occurred_at=now,
    )
    record_audit(
        db,
        action="application.manual_handoff_prepared",
        entity_type="job_application",
        entity_id=application.id,
        actor_type=actor_type,
        actor_id=actor_id,
        payload={"package_id": str(package.id) if package else None},
        created_at=now,
    )
    return SubmissionResult(
        state="manual_handoff",
        application=application,
        package=package,
        manual_handoff_instructions=instructions,
        message="Manual handoff prepared; LeadForge did not submit anything.",
    )


def submit_application(
    db: Session,
    application: JobApplication,
    *,
    actor_id: str = "operator",
    actor_type: str = "human",
    mode: str | None = None,
    channel_name: str | None = None,
    reason: str | None = None,
    settings: Settings | None = None,
    now: datetime | None = None,
    mailer: Any | None = None,
    page_factory: Any | None = None,
    email_account_config: dict[str, Any] | None = None,
    auto_generate_package: bool | None = None,
) -> SubmissionResult:
    settings = settings or get_settings()
    now = now or datetime.now(UTC)
    job = db.get(JobOpening, application.job_id)
    if job is None:
        raise SubmissionError("job not found")
    profile = (
        db.get(CandidateProfile, application.profile_id)
        if application.profile_id is not None
        else None
    )
    if profile is None:
        raise SubmissionError("application has no candidate profile")
    requested_mode = mode or (
        "autopilot" if (profile.application_mode or "approval") == "autopilot" else "approval"
    )
    if requested_mode not in {"autopilot", "approval"}:
        raise SubmissionError("mode must be approval or autopilot")
    if application.approval_status == "rejected":
        raise SubmissionError("application has been rejected")
    if application.submission_status == "submitted":
        return SubmissionResult(
            state="already_submitted",
            application=application,
            message="Application was already submitted; no new attempt created.",
        )
    if application.submission_status == "submission_uncertain":
        return SubmissionResult(
            state="blocked",
            application=application,
            gates=GateResult(
                mode=requested_mode,
                allowed=False,
                failed_gates=["no_uncertain_submission"],
                blockers=["previous submission is uncertain; reconcile before any retry"],
                snapshot={"failed_gates": ["no_uncertain_submission"]},
            ),
            message="Previous submission is uncertain; reconcile before retrying.",
        )
    package = latest_package(db, application)
    should_generate = (
        auto_generate_package
        if auto_generate_package is not None
        else requested_mode == "autopilot"
    )
    if package is None and should_generate:
        try:
            package = create_package(
                db,
                application,
                actor_id=actor_id,
                actor_type=actor_type if actor_type != "system" else "automation",
            )
        except PackageError as exc:
            raise SubmissionError(str(exc)) from exc
    if package is None:
        return SubmissionResult(
            state="blocked",
            application=application,
            gates=GateResult(
                mode=requested_mode,
                allowed=False,
                failed_gates=["package_missing"],
                blockers=["generate an application package first"],
                snapshot={"failed_gates": ["package_missing"]},
            ),
            message="Generate an application package first.",
        )
    resolved_answers, answer_blockers = resolve_package_answers(db, package)
    channel_obj, resolved_channel = select_channel(
        db,
        application,
        package=package,
        channel_name=channel_name,
        settings=settings,
        mailer=mailer,
        page_factory=page_factory,
        email_account_config=email_account_config,
    )
    if resolved_channel == "manual":
        if requested_mode != "autopilot" and application.approval_status != "approved":
            return SubmissionResult(
                state="blocked",
                application=application,
                package=package,
                gates=GateResult(
                    mode=requested_mode,
                    allowed=False,
                    failed_gates=["application_not_approved"],
                    blockers=["approve the application and package before preparing handoff"],
                    snapshot={"failed_gates": ["application_not_approved"]},
                ),
                message="Approve the application before manual handoff.",
            )
        instructions = (
            "Manual handoff: review the package and submit on the original posting yourself. "
            f"Apply URL: {_job_apply_url(db, job)}. "
            "LeadForge did not submit or contact the employer."
        )
        result = _prepare_manual_handoff(
            db,
            application,
            package=package,
            instructions=instructions,
            actor_id=actor_id,
            actor_type=actor_type,
            now=now,
        )
        return result

    gates = evaluate_submission_gates(
        db,
        application,
        package=package,
        channel_name=resolved_channel,
        answers_blockers=answer_blockers,
        mode=requested_mode,
        settings=settings,
        now=now,
    )
    record_audit(
        db,
        action="application.submission.gate",
        entity_type="job_application",
        entity_id=application.id,
        actor_type=actor_type,
        actor_id=actor_id,
        payload={"mode": requested_mode, "allowed": gates.allowed, **gates.snapshot},
        created_at=now,
    )
    if not gates.allowed:
        application.blocked_reason = "; ".join(gates.failed_gates) or "submission gate blocked"
        application.updated_at = now
        db.flush()
        _event(
            db,
            application,
            "submission_blocked",
            note=application.blocked_reason,
            payload={"gate": gates.snapshot, "blockers": gates.blockers},
            actor_id=actor_id,
            actor_type=actor_type,
            occurred_at=now,
        )
        record_audit(
            db,
            action="application.submission.blocked",
            entity_type="job_application",
            entity_id=application.id,
            actor_type=actor_type,
            actor_id=actor_id,
            payload={
                "mode": requested_mode,
                "failed_gates": gates.failed_gates,
                "blockers": gates.blockers,
                "package_id": str(package.id),
            },
            created_at=now,
        )
        return SubmissionResult(
            state="blocked",
            application=application,
            package=package,
            gates=gates,
            message="Submission blocked: " + ", ".join(gates.failed_gates),
        )

    # Reuse no prior active/succeeded attempt; definitive pre-send failures may retry.
    existing_attempts = list(
        db.scalars(
            select(ApplicationAttempt)
            .where(ApplicationAttempt.application_id == application.id)
            .order_by(ApplicationAttempt.attempt_no.desc())
        ).all()
    )
    for old in existing_attempts:
        if old.state in {"started", "succeeded", "uncertain"}:
            return SubmissionResult(
                state="blocked",
                application=application,
                package=package,
                gates=GateResult(
                    mode=requested_mode,
                    allowed=False,
                    failed_gates=["no_active_application"],
                    snapshot={"failed_gates": ["no_active_application"]},
                ),
                message=f"Existing attempt {old.id} is {old.state}; no duplicate submission.",
            )
    attempt_no = (existing_attempts[0].attempt_no if existing_attempts else 0) + 1
    idempotency_key = f"{application.id}:{package.content_hash}:{resolved_channel}:{attempt_no}"
    request_payload = {
        "application_id": str(application.id),
        "package_hash": package.content_hash,
        "channel": resolved_channel,
        "answers": [item["field_key"] for item in resolved_answers],
        "apply_url": _job_apply_url(db, job),
    }
    request_fingerprint = hashlib.sha256(
        json.dumps(request_payload, sort_keys=True).encode()
    ).hexdigest()
    adapter_name = getattr(channel_obj, "adapter", resolved_channel)
    attempt = ApplicationAttempt(
        application_id=application.id,
        package_id=package.id,
        attempt_no=attempt_no,
        channel=resolved_channel,
        adapter=adapter_name,
        idempotency_key=idempotency_key,
        state="started",
        request_fingerprint=request_fingerprint,
        started_at=now,
        worker_id=actor_id,
    )
    db.add(attempt)
    application.submission_status = "submitting"
    application.submission_channel = resolved_channel
    application.blocked_reason = None
    application.updated_at = now
    db.flush()
    _event(
        db,
        application,
        "submission_started",
        note=f"attempt {attempt_no} via {resolved_channel}",
        payload={
            "attempt_id": str(attempt.id),
            "package_id": str(package.id),
            "package_hash": package.content_hash,
            "channel": resolved_channel,
            "adapter": adapter_name,
            "idempotency_key": idempotency_key,
        },
        actor_id=actor_id,
        actor_type=actor_type,
        occurred_at=now,
    )
    # Commit the attempt record before any outbound call so a crash leaves a
    # durable started attempt that reconciliation converts to uncertain.
    db.commit()

    request = _build_submission_request(db, application, package, profile, job, resolved_answers)
    try:
        outcome = channel_obj.submit(request)
    except Exception as exc:
        outcome = SubmissionOutcome(
            state="uncertain",
            channel=resolved_channel,
            adapter=adapter_name,
            error_code="channel_exception",
            error_message=f"{type(exc).__name__}: {str(exc)[:300]}",
        )
    finished = datetime.now(UTC)
    attempt.finished_at = finished
    attempt.error_code = outcome.error_code
    attempt.error_message = outcome.error_message
    attempt.confirmation_ref = outcome.confirmation_ref
    artifacts = _store_evidence(
        db, application, attempt, outcome.evidence, settings=settings, now=finished
    )
    provider_key = "email" if resolved_channel == "email" else "web_form"
    if outcome.state == "succeeded":
        attempt.state = "succeeded"
        application.submission_status = "submitted"
        application.submission_channel = resolved_channel
        application.submission_confirmation_ref = outcome.confirmation_ref
        application.submitted_at = finished
        application.submission_note = None
        application.blocked_reason = None
        application.next_action_at = None
        _set_legacy_applied(db, application, finished, actor_id)
        record_provider_success(db, provider_key, now=finished)
        event_kind = "submitted"
        action = "application.submitted"
    elif outcome.state == "uncertain":
        attempt.state = "uncertain"
        application.submission_status = "submission_uncertain"
        application.submission_confirmation_ref = None
        application.submission_note = outcome.error_message
        application.blocked_reason = None
        application.next_action_at = finished + timedelta(minutes=15)
        record_provider_failure(
            db, provider_key, outcome.error_message or "submission uncertain", now=finished
        )
        event_kind = "submission_uncertain"
        action = "application.submission.uncertain"
    elif outcome.state == "manual_handoff":
        attempt.state = "blocked"
        application.submission_status = "manual_handoff"
        application.submission_note = outcome.manual_handoff_instructions or outcome.error_message
        record_provider_failure(
            db, provider_key, outcome.error_code or "manual handoff", now=finished
        )
        event_kind = "manual_handoff_prepared"
        action = "application.manual_handoff_prepared"
    else:
        attempt.state = "blocked" if outcome.state == "blocked" else "failed"
        application.submission_status = "ready"
        application.submission_note = outcome.error_message
        application.blocked_reason = outcome.error_code or "submission_failed"
        record_provider_failure(
            db, provider_key, outcome.error_message or outcome.error_code or "failed", now=finished
        )
        event_kind = "submission_blocked" if outcome.state == "blocked" else "submission_failed"
        action = (
            "application.submission.blocked"
            if outcome.state == "blocked"
            else "application.submission.failed"
        )
    application.updated_at = finished
    db.flush()
    _event(
        db,
        application,
        event_kind,
        note=outcome.error_message or outcome.confirmation_ref,
        payload={
            "attempt_id": str(attempt.id),
            "state": attempt.state,
            "channel": resolved_channel,
            "confirmation_ref": outcome.confirmation_ref,
            "error_code": outcome.error_code,
            "artifact_ids": [str(row.id) for row in artifacts],
        },
        actor_id=actor_id,
        actor_type=actor_type,
        occurred_at=finished,
    )
    record_audit(
        db,
        action=action,
        entity_type="job_application",
        entity_id=application.id,
        actor_type=actor_type,
        actor_id=actor_id,
        payload={
            "attempt_id": str(attempt.id),
            "attempt_no": attempt_no,
            "channel": resolved_channel,
            "adapter": adapter_name,
            "state": attempt.state,
            "confirmation_ref": outcome.confirmation_ref,
            "error_code": outcome.error_code,
            "confirmation": outcome.state == "succeeded",
            "mode": requested_mode,
            "gate_snapshot": gates.snapshot,
        },
        created_at=finished,
    )
    return SubmissionResult(
        state=attempt.state,
        application=application,
        package=package,
        attempt=attempt,
        outcome=outcome,
        gates=gates,
        manual_handoff_instructions=(
            outcome.manual_handoff_instructions
            if attempt.state == "blocked" and outcome.state == "manual_handoff"
            else None
        ),
        message=outcome.error_message
        or ("Submitted" if attempt.state == "succeeded" else attempt.state),
    )


def _build_submission_request(
    db: Session,
    application: JobApplication,
    package: ApplicationPackage,
    profile: CandidateProfile,
    job: JobOpening,
    resolved_answers: list[dict[str, Any]],
) -> SubmissionRequest:
    company = db.get(Company, job.company_id) if job.company_id else None
    answers = _answer_map(resolved_answers)
    cv_path, cv_filename = _cv_file_path(db, package, profile)
    return SubmissionRequest(
        application_id=str(application.id),
        package_id=str(package.id),
        job_id=str(job.id),
        job_title=job.title,
        company_name=company.name if company else None,
        company_domain=company.domain if company else None,
        job_url=job.url,
        apply_url=_job_apply_url(db, job),
        job_description=job.description,
        cover_letter_md=package.cover_letter_md,
        introduction=package.introduction,
        recruiter_message=package.recruiter_message,
        answers=answers,
        cv_path=cv_path,
        cv_filename=cv_filename,
        application_email=extract_application_email(job.description),
        source_provider=job.provider,
        source_board=job.board,
        profile_name=profile.name,
        profile_email=answers.get("email"),
    )


def confirm_manual_handoff(
    db: Session,
    application: JobApplication,
    *,
    actor_id: str = "operator",
    confirmation_ref: str | None = None,
    note: str | None = None,
    evidence_content: str | None = None,
    evidence_path: str | None = None,
    settings: Settings | None = None,
    now: datetime | None = None,
) -> SubmissionResult:
    now = now or datetime.now(UTC)
    if application.submission_status not in {"manual_handoff", "approved", "ready", "none"}:
        raise SubmissionError(
            "application submission status "
            f"'{application.submission_status}' cannot be manually confirmed"
        )
    if not confirmation_ref and not note and not evidence_content and not evidence_path:
        raise SubmissionError("manual confirmation requires a reference, note or evidence")
    package = latest_package(db, application)
    artifacts = _store_evidence(
        db,
        application,
        None,
        [
            EvidenceSpec(
                kind="manual_attestation",
                content=evidence_content
                or (
                    f"confirmed_by={actor_id}\n"
                    f"confirmation_ref={confirmation_ref or ''}\n"
                    f"note={note or ''}"
                ),
                mime="text/plain",
                redacted=True,
            )
        ]
        if evidence_path is None
        else [
            EvidenceSpec(
                kind="manual_attestation",
                path=evidence_path,
                mime="application/octet-stream",
                redacted=True,
            )
        ],
        settings=settings,
        now=now,
    )
    application.submission_status = "submitted"
    application.submission_channel = "manual"
    application.submission_confirmation_ref = confirmation_ref
    application.submission_note = note
    application.submitted_at = now
    application.blocked_reason = None
    application.next_action_at = None
    application.updated_at = now
    _set_legacy_applied(db, application, now, actor_id)
    db.flush()
    _event(
        db,
        application,
        "manual_handoff_confirmed",
        note=note or confirmation_ref,
        payload={
            "confirmation_ref": confirmation_ref,
            "package_id": str(package.id) if package else None,
            "artifact_ids": [str(row.id) for row in artifacts],
        },
        actor_id=actor_id,
        occurred_at=now,
    )
    record_audit(
        db,
        action="application.manual_handoff.confirmed",
        entity_type="job_application",
        entity_id=application.id,
        actor_id=actor_id,
        payload={
            "confirmation_ref": confirmation_ref,
            "package_id": str(package.id) if package else None,
        },
        created_at=now,
    )
    return SubmissionResult(
        state="succeeded",
        application=application,
        package=package,
        message="Manual handoff confirmed by operator attestation.",
    )


def reconcile_application(
    db: Session,
    application: JobApplication,
    *,
    decision: str,
    actor_id: str = "operator",
    confirmation_ref: str | None = None,
    note: str | None = None,
    settings: Settings | None = None,
    now: datetime | None = None,
) -> SubmissionResult:
    """Resolve a submission_uncertain application.

    ``submitted`` requires positive confirmation evidence; ``retry`` returns the
    application to approved/ready only when the operator attests nothing was
    received; ``keep`` leaves the uncertain state untouched.
    """
    now = now or datetime.now(UTC)
    if decision not in {"submitted", "retry", "keep"}:
        raise SubmissionError("decision must be submitted, retry or keep")
    attempts = list(
        db.scalars(
            select(ApplicationAttempt)
            .where(ApplicationAttempt.application_id == application.id)
            .order_by(ApplicationAttempt.attempt_no.desc())
        ).all()
    )
    uncertain = next((row for row in attempts if row.state == "uncertain"), None)
    if uncertain is None and application.submission_status != "submission_uncertain":
        raise SubmissionError("application has no uncertain submission to reconcile")
    if decision == "keep":
        return SubmissionResult(
            state="submission_uncertain",
            application=application,
            attempt=uncertain,
            message="Uncertain state kept; no retry performed.",
        )
    if decision == "submitted":
        if not confirmation_ref and not note:
            raise SubmissionError(
                "submitted reconciliation requires a confirmation reference or note"
            )
        if uncertain is not None:
            uncertain.state = "succeeded"
            uncertain.finished_at = now
            uncertain.confirmation_ref = confirmation_ref
            uncertain.error_code = None
            uncertain.error_message = None
        artifacts = _store_evidence(
            db,
            application,
            uncertain,
            [
                EvidenceSpec(
                    kind="reconciliation_confirmation",
                    content=f"decision=submitted\nref={confirmation_ref or ''}\nnote={note or ''}",
                    mime="text/plain",
                )
            ],
            settings=settings,
            now=now,
        )
        application.submission_status = "submitted"
        application.submission_confirmation_ref = confirmation_ref
        application.submitted_at = application.submitted_at or now
        application.next_action_at = None
        application.blocked_reason = None
        application.updated_at = now
        _set_legacy_applied(db, application, now, actor_id)
        db.flush()
        _event(
            db,
            application,
            "submission_reconciled_submitted",
            note=note or confirmation_ref,
            payload={
                "confirmation_ref": confirmation_ref,
                "artifact_ids": [str(row.id) for row in artifacts],
            },
            actor_id=actor_id,
            occurred_at=now,
        )
        record_audit(
            db,
            action="application.submission.reconciled_submitted",
            entity_type="job_application",
            entity_id=application.id,
            actor_id=actor_id,
            payload={"confirmation_ref": confirmation_ref, "note": note},
            created_at=now,
        )
        return SubmissionResult(
            state="succeeded",
            application=application,
            attempt=uncertain,
            message="Reconciled as submitted.",
        )
    # decision == retry: positive evidence nothing was received.
    if uncertain is not None:
        uncertain.state = "failed"
        uncertain.finished_at = now
        uncertain.error_code = "reconciled_not_received"
        uncertain.error_message = note or "operator confirmed nothing was received"
    application.submission_status = "ready"
    application.submission_confirmation_ref = None
    application.blocked_reason = None
    application.next_action_at = None
    application.updated_at = now
    db.flush()
    _event(
        db,
        application,
        "submission_reconciled_retry",
        note=note or "operator confirmed nothing was received",
        payload={"attempt_id": str(uncertain.id) if uncertain else None},
        actor_id=actor_id,
        occurred_at=now,
    )
    record_audit(
        db,
        action="application.submission.reconciled_retry",
        entity_type="job_application",
        entity_id=application.id,
        actor_id=actor_id,
        payload={"attempt_id": str(uncertain.id) if uncertain else None, "note": note},
        created_at=now,
    )
    return SubmissionResult(
        state="ready",
        application=application,
        attempt=uncertain,
        message="Reconciled as not received; retry is allowed.",
    )


def _email_confirms_application(db: Session, application: JobApplication) -> EmailMessage | None:
    job = db.get(JobOpening, application.job_id)
    if job is None:
        return None
    company = db.get(Company, job.company_id) if job.company_id else None
    rows = db.execute(
        select(EmailMessage, EmailThread)
        .join(EmailThread, EmailThread.id == EmailMessage.thread_id)
        .where(EmailMessage.direction == "inbound")
        .order_by(EmailMessage.received_at.desc(), EmailMessage.created_at.desc())
        .limit(300)
    ).all()
    domain = (company.domain or "").lower() if company else ""
    title_tokens = [token for token in job.title.lower().split() if len(token) > 3]
    for message, thread in rows:
        if thread.application_id not in {None, application.id}:
            continue
        blob = f"{message.subject or ''} {message.snippet or ''} {message.body_text or ''}".lower()
        if not any(signal in blob for signal in CONFIRMATION_EMAIL_SIGNALS):
            continue
        sender = (message.from_address or "").lower()
        domain_match = bool(domain and sender.endswith("@" + domain))
        title_match = bool(title_tokens) and any(token in blob for token in title_tokens)
        if thread.application_id == application.id or domain_match or title_match:
            return message
    return None


def reconcile_pending_submissions(
    db: Session,
    *,
    settings: Settings | None = None,
    now: datetime | None = None,
    actor_id: str = "system",
) -> dict[str, int]:
    """Stale started attempts -> uncertain; search emails for confirmations.

    Never automatically retries or re-enqueues a submission.
    """
    settings = settings or get_settings()
    now = now or datetime.now(UTC)
    stale_after = max(30.0, float(settings.submission_reconcile_after_seconds))
    stats = {
        "stale_marked_uncertain": 0,
        "confirmed_from_email": 0,
        "uncertain_remaining": 0,
    }
    started = list(
        db.scalars(select(ApplicationAttempt).where(ApplicationAttempt.state == "started")).all()
    )
    for attempt in started:
        started_at = _aware(attempt.started_at)
        if started_at is None or (now - started_at).total_seconds() < stale_after:
            continue
        attempt.state = "uncertain"
        attempt.finished_at = now
        attempt.error_code = "stale_started_attempt"
        attempt.error_message = "worker stopped mid-submission; outcome uncertain"
        application = db.get(JobApplication, attempt.application_id)
        if application is not None:
            application.submission_status = "submission_uncertain"
            application.submission_note = attempt.error_message
            application.next_action_at = now + timedelta(minutes=15)
            application.updated_at = now
            _event(
                db,
                application,
                "submission_uncertain",
                note=attempt.error_message,
                payload={"attempt_id": str(attempt.id), "reason": "stale_started_attempt"},
                actor_id=actor_id,
                actor_type="automation",
                occurred_at=now,
            )
            record_audit(
                db,
                action="application.submission.stale_marked_uncertain",
                entity_type="job_application",
                entity_id=application.id,
                actor_type="automation",
                actor_id=actor_id,
                payload={"attempt_id": str(attempt.id)},
                created_at=now,
            )
            stats["stale_marked_uncertain"] += 1
    db.flush()
    uncertain_apps = list(
        db.scalars(
            select(JobApplication).where(JobApplication.submission_status == "submission_uncertain")
        ).all()
    )
    for application in uncertain_apps:
        message = _email_confirms_application(db, application)
        if message is None:
            stats["uncertain_remaining"] += 1
            continue
        attempt = db.scalar(
            select(ApplicationAttempt)
            .where(
                ApplicationAttempt.application_id == application.id,
                ApplicationAttempt.state == "uncertain",
            )
            .order_by(ApplicationAttempt.attempt_no.desc())
            .limit(1)
        )
        if attempt is not None:
            attempt.state = "succeeded"
            attempt.finished_at = now
            attempt.confirmation_ref = message.provider_message_id
            attempt.error_code = None
            attempt.error_message = None
        application.submission_status = "submitted"
        application.submission_confirmation_ref = message.provider_message_id
        application.submitted_at = application.submitted_at or now
        application.next_action_at = None
        application.updated_at = now
        _set_legacy_applied(db, application, now, actor_id)
        _store_evidence(
            db,
            application,
            attempt,
            [
                EvidenceSpec(
                    kind="email_receipt",
                    content=f"provider_message_id={message.provider_message_id}\nfrom={message.from_address}",
                    mime="text/plain",
                )
            ],
            settings=settings,
            now=now,
        )
        db.flush()
        _event(
            db,
            application,
            "submission_reconciled_submitted",
            note="confirmation email found during reconciliation",
            payload={"provider_message_id": message.provider_message_id},
            actor_id=actor_id,
            actor_type="automation",
            occurred_at=now,
        )
        record_audit(
            db,
            action="application.submission.reconciled_from_email",
            entity_type="job_application",
            entity_id=application.id,
            actor_type="automation",
            actor_id=actor_id,
            payload={"provider_message_id": message.provider_message_id},
            created_at=now,
        )
        stats["confirmed_from_email"] += 1
    db.flush()
    return stats


def attempt_payload(attempt: ApplicationAttempt) -> dict[str, Any]:
    return {
        "id": str(attempt.id),
        "application_id": str(attempt.application_id),
        "package_id": str(attempt.package_id) if attempt.package_id else None,
        "attempt_no": attempt.attempt_no,
        "channel": attempt.channel,
        "adapter": attempt.adapter,
        "state": attempt.state,
        "idempotency_key": attempt.idempotency_key,
        "request_fingerprint": attempt.request_fingerprint,
        "started_at": attempt.started_at.isoformat() if attempt.started_at else None,
        "finished_at": attempt.finished_at.isoformat() if attempt.finished_at else None,
        "worker_id": attempt.worker_id,
        "error_code": attempt.error_code,
        "error_message": attempt.error_message,
        "confirmation_ref": attempt.confirmation_ref,
        "created_at": attempt.created_at.isoformat() if attempt.created_at else None,
        "updated_at": attempt.updated_at.isoformat() if attempt.updated_at else None,
    }


def evidence_payload(row: EvidenceArtifact) -> dict[str, Any]:
    return {
        "id": str(row.id),
        "attempt_id": str(row.attempt_id) if row.attempt_id else None,
        "application_id": str(row.application_id),
        "kind": row.kind,
        "path": row.path,
        "sha256": row.sha256,
        "mime": row.mime,
        "bytes": row.bytes,
        "redacted": bool(row.redacted),
        "created_at": row.created_at.isoformat() if row.created_at else None,
    }


def submission_payload(db: Session, application: JobApplication) -> dict[str, Any]:
    attempts = list(
        db.scalars(
            select(ApplicationAttempt)
            .where(ApplicationAttempt.application_id == application.id)
            .order_by(ApplicationAttempt.attempt_no.desc())
        ).all()
    )
    artifacts = list(
        db.scalars(
            select(EvidenceArtifact)
            .where(EvidenceArtifact.application_id == application.id)
            .order_by(EvidenceArtifact.created_at.desc())
        ).all()
    )
    policy = get_policy(db)
    package = latest_package(db, application)
    profile = (
        db.get(CandidateProfile, application.profile_id)
        if application.profile_id is not None
        else None
    )
    return {
        "application_id": str(application.id),
        "submission_status": application.submission_status,
        "submission_channel": application.submission_channel,
        "submission_confirmation_ref": application.submission_confirmation_ref,
        "submission_note": application.submission_note,
        "submitted_at": application.submitted_at.isoformat() if application.submitted_at else None,
        "approved_package_id": str(application.approved_package_id)
        if application.approved_package_id
        else None,
        "profile_mode": profile.application_mode if profile else None,
        "autopilot_enabled": bool(policy.autopilot_enabled),
        "emergency_stop": bool(policy.emergency_stop),
        "package": package_payload(db, package) if package else None,
        "attempts": [attempt_payload(row) for row in attempts],
        "evidence": [evidence_payload(row) for row in artifacts],
    }


def submission_result_payload(
    result: SubmissionResult, db: Session | None = None
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "state": result.state,
        "application_id": str(result.application.id),
        "submission_status": result.application.submission_status,
        "message": result.message,
        "manual_handoff_instructions": result.manual_handoff_instructions,
    }
    if result.attempt is not None:
        payload["attempt"] = attempt_payload(result.attempt)
        payload["attempt_id"] = str(result.attempt.id)
    if result.package is not None:
        payload["package_id"] = str(result.package.id)
        payload["package_version"] = result.package.version
    if result.gates is not None:
        payload["allowed"] = result.gates.allowed
        payload["failed_gates"] = result.gates.failed_gates
        payload["blockers"] = result.gates.blockers
        payload["gate_snapshot"] = result.gates.snapshot
    if result.outcome is not None:
        payload["confirmation_ref"] = result.outcome.confirmation_ref
        payload["error_code"] = result.outcome.error_code
        payload["error_message"] = result.outcome.error_message
    return payload


__all__ = [
    "GateResult",
    "SubmissionError",
    "SubmissionResult",
    "attempt_payload",
    "confirm_manual_handoff",
    "evaluate_submission_gates",
    "evidence_payload",
    "load_email_account_config",
    "reconcile_application",
    "reconcile_pending_submissions",
    "select_channel",
    "submission_payload",
    "submission_result_payload",
    "submit_application",
]
