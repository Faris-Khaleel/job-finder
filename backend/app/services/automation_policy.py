"""Automation policy, emergency stop, and the autopilot gate truth table.

The POC ships with no outbound submission or sending path at all. This module
still centralises the policy gates so Phase 2 can reuse one tested decision
function instead of re-implementing checks in route handlers.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from sqlalchemy.orm import Session

from app.models import AutomationPolicy
from app.services.audit import record_audit

DEFAULT_POLICY_ID = 1
POLICY_FIELDS = (
    "autopilot_enabled",
    "emergency_stop",
    "max_applications_per_day",
    "min_autopilot_score",
    "require_employer_permission",
    "email_send_enabled",
    "scheduler_timezone",
)


def get_policy(db: Session) -> AutomationPolicy:
    policy = db.get(AutomationPolicy, DEFAULT_POLICY_ID)
    if policy is None:
        policy = AutomationPolicy(id=DEFAULT_POLICY_ID)
        db.add(policy)
        db.flush()
    return policy


def policy_payload(policy: AutomationPolicy) -> dict[str, Any]:
    return {
        "id": policy.id,
        "autopilot_enabled": policy.autopilot_enabled,
        "emergency_stop": policy.emergency_stop,
        "max_applications_per_day": policy.max_applications_per_day,
        "min_autopilot_score": policy.min_autopilot_score,
        "require_employer_permission": policy.require_employer_permission,
        "email_send_enabled": policy.email_send_enabled,
        "scheduler_timezone": policy.scheduler_timezone,
        "updated_by": policy.updated_by,
        "updated_at": policy.updated_at.isoformat() if policy.updated_at else None,
    }


def update_policy(
    db: Session,
    changes: dict[str, Any],
    *,
    actor_id: str = "api",
    actor_type: str = "human",
) -> AutomationPolicy:
    policy = get_policy(db)
    applied: dict[str, Any] = {}
    for field_name in POLICY_FIELDS:
        if field_name not in changes or changes[field_name] is None:
            continue
        value = changes[field_name]
        if field_name == "min_autopilot_score":
            value = float(value)
            if value < 85.0:
                raise ValueError("min_autopilot_score cannot be lower than 85")
        if field_name == "max_applications_per_day":
            value = int(value)
            if value < 1 or value > 50:
                raise ValueError("max_applications_per_day must be between 1 and 50")
        if field_name == "scheduler_timezone":
            value = str(value)
            if value != "Asia/Dubai":
                raise ValueError("POC scheduler timezone must be Asia/Dubai")
        if getattr(policy, field_name) != value:
            applied[field_name] = {"from": getattr(policy, field_name), "to": value}
            setattr(policy, field_name, value)
    if applied:
        policy.updated_by = actor_id
        policy.updated_at = datetime.now(UTC)
        record_audit(
            db,
            action="automation_policy.updated",
            entity_type="automation_policy",
            entity_id=policy.id,
            actor_type=actor_type,
            actor_id=actor_id,
            payload={"changes": applied},
        )
    db.flush()
    return policy


def set_emergency_stop(
    db: Session,
    enabled: bool,
    *,
    actor_id: str = "api",
    reason: str | None = None,
) -> AutomationPolicy:
    policy = get_policy(db)
    if policy.emergency_stop != bool(enabled):
        policy.emergency_stop = bool(enabled)
        policy.updated_by = actor_id
        policy.updated_at = datetime.now(UTC)
        record_audit(
            db,
            action="automation.emergency_stop" if enabled else "automation.resume",
            entity_type="automation_policy",
            entity_id=policy.id,
            actor_type="human",
            actor_id=actor_id,
            payload={"emergency_stop": bool(enabled), "reason": reason},
        )
    db.flush()
    return policy


def automation_halted(db: Session) -> bool:
    policy = db.get(AutomationPolicy, DEFAULT_POLICY_ID)
    return bool(policy and policy.emergency_stop)


# ---------------------------------------------------------------------------
# Autopilot gate truth table (pure inputs -> decision, unit tested)
# ---------------------------------------------------------------------------


@dataclass
class AutopilotInputs:
    policy_autopilot_enabled: bool = False
    emergency_stop: bool = False
    profile_mode: str = "approval"
    score: float = 0.0
    min_score: float = 85.0
    scoring_version: str = "weighted-v2"
    eligibility_status: str = "needs_review"
    unresolved_needs_review: bool = True
    job_open_and_fresh: bool = False
    not_repost_of_applied: bool = False
    cv_variant_approved: bool = False
    fact_check_passed: bool = False
    required_questions_answered: bool = False
    sensitive_answers_approved: bool = False
    no_active_application: bool = False
    no_uncertain_submission: bool = False
    employer_permission: bool = False
    channel_supported: bool = False
    rolling_24h_submissions: int = 0
    daily_cap: int = 10
    company_daily_count: int = 0
    company_daily_cap: int = 3
    domain_pacing_ok: bool = True
    captcha_or_login_signal: bool = False
    provider_circuit_closed: bool = True
    audit_written: bool = False


@dataclass
class AutopilotDecision:
    allowed: bool
    failed_gates: list[str] = field(default_factory=list)
    snapshot: dict[str, Any] = field(default_factory=dict)


def evaluate_autopilot_gates(inputs: AutopilotInputs) -> AutopilotDecision:
    failed: list[str] = []

    def gate(name: str, condition: bool) -> None:
        if not condition:
            failed.append(name)

    gate("policy_autopilot_enabled", inputs.policy_autopilot_enabled)
    gate("not_emergency_stopped", not inputs.emergency_stop)
    gate("profile_mode_autopilot", inputs.profile_mode == "autopilot")
    gate(
        "score_gate",
        inputs.scoring_version == "weighted-v2"
        and max(85.0, float(inputs.min_score)) <= float(inputs.score),
    )
    gate("eligibility_eligible", inputs.eligibility_status == "eligible")
    gate("no_unresolved_needs_review", not inputs.unresolved_needs_review)
    gate("job_open_and_fresh", inputs.job_open_and_fresh)
    gate("not_repost_of_applied", inputs.not_repost_of_applied)
    gate("cv_variant_approved", inputs.cv_variant_approved)
    gate("fact_check_passed", inputs.fact_check_passed)
    gate("required_questions_answered", inputs.required_questions_answered)
    gate("sensitive_answers_approved", inputs.sensitive_answers_approved)
    gate("no_active_application", inputs.no_active_application)
    gate("no_uncertain_submission", inputs.no_uncertain_submission)
    gate("employer_permission", inputs.employer_permission)
    gate("channel_supported", inputs.channel_supported)
    gate("rolling_24h_cap", inputs.rolling_24h_submissions < inputs.daily_cap)
    gate("company_daily_cap", inputs.company_daily_count < inputs.company_daily_cap)
    gate("domain_pacing_ok", inputs.domain_pacing_ok)
    gate("no_captcha_or_login_signal", not inputs.captcha_or_login_signal)
    gate("provider_circuit_closed", inputs.provider_circuit_closed)
    gate("audit_written", inputs.audit_written)

    return AutopilotDecision(
        allowed=not failed,
        failed_gates=failed,
        snapshot={
            "score": inputs.score,
            "min_score": max(85.0, float(inputs.min_score)),
            "scoring_version": inputs.scoring_version,
            "eligibility_status": inputs.eligibility_status,
            "failed_gates": failed,
        },
    )
