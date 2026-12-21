"""Read-only analytics for the POC dashboard summary.

Definitions follow ``docs/JOB_PLATFORM_AUDIT.md`` §12: qualified jobs require
``passed_threshold`` with ``eligibility_status == eligible``; needs-review
matches are reported separately and never counted as qualified.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import case, func, select
from sqlalchemy.orm import Session

from app.models import (
    ApplicationEvent,
    AuditEvent,
    DiscoveryRun,
    JobApplication,
    JobMatch,
    JobOpening,
    JobSource,
    ProviderState,
    ProviderUsage,
)
from app.services.approval_queue import APPROVAL_STATUSES
from app.services.provider_state import provider_state_payload


def _aware(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


def spend_summary(db: Session, *, now: datetime | None = None, hours: int = 24) -> dict[str, Any]:
    now = now or datetime.now(UTC)
    since = now - timedelta(hours=hours)
    rows = db.execute(
        select(
            ProviderUsage.provider,
            func.count(ProviderUsage.id),
            func.coalesce(func.sum(ProviderUsage.requests), 0),
            func.coalesce(func.sum(ProviderUsage.cost_usd), 0.0),
            func.coalesce(func.sum(case((ProviderUsage.success.is_(False), 1), else_=0)), 0),
        )
        .where(ProviderUsage.created_at >= since)
        .group_by(ProviderUsage.provider)
        .order_by(ProviderUsage.provider.asc())
    ).all()
    by_provider = [
        {
            "provider": provider,
            "calls": int(calls or 0),
            "requests": int(requests or 0),
            "failures": int(failures or 0),
            "cost_usd": round(float(cost or 0.0), 6),
        }
        for provider, calls, requests, cost, failures in rows
    ]
    total_24h = round(sum(item["cost_usd"] for item in by_provider), 6)
    all_time = db.scalar(select(func.coalesce(func.sum(ProviderUsage.cost_usd), 0.0))) or 0.0
    return {
        "window_hours": hours,
        "by_provider": by_provider,
        "total_window_usd": total_24h,
        "total_all_time_usd": round(float(all_time), 6),
    }


def _run_totals(run: DiscoveryRun) -> dict[str, int]:
    stats = run.stats or {}
    duplicates = int(stats.get("duplicates_prevented") or 0)
    if isinstance(stats.get("duplicate_prevented"), bool | int):
        duplicates += int(bool(stats.get("duplicate_prevented")))
    discovered = int(stats.get("jobs_new") or 0)
    closed = int(stats.get("jobs_closed") or 0)
    feeds_ok = int(stats.get("feeds_ok") or 0)
    feeds_failed = int(stats.get("feeds_failed") or 0)
    backfill_updated = 0
    for stage_stats in (stats.get("by_stage") or {}).values():
        if not isinstance(stage_stats, dict):
            continue
        duplicates += int(stage_stats.get("duplicates_prevented") or 0)
        discovered += int(stage_stats.get("jobs_new") or 0) + int(stage_stats.get("new") or 0)
        closed += (
            int(stage_stats.get("jobs_closed") or 0)
            + int(stage_stats.get("deactivated") or 0)
            + int(stage_stats.get("expired_jobs") or 0)
        )
        feeds_ok += int(stage_stats.get("feeds_ok") or 0)
        feeds_failed += int(stage_stats.get("feeds_failed") or 0)
        backfill_updated += int(stage_stats.get("backfill_updated") or 0)
    return {
        "duplicates_prevented": duplicates,
        "jobs_discovered_events": discovered,
        "jobs_closed_events": closed,
        "feeds_ok": feeds_ok,
        "feeds_failed": feeds_failed,
        "backfill_updated": backfill_updated,
    }


def poc_summary(db: Session, *, now: datetime | None = None) -> dict[str, Any]:
    now = now or datetime.now(UTC)
    since_24h = now - timedelta(hours=24)
    since_7d = now - timedelta(days=7)

    # --- jobs & sources ---------------------------------------------------
    jobs_total = int(db.scalar(select(func.count(JobOpening.id))) or 0)
    jobs_active = int(
        db.scalar(select(func.count(JobOpening.id)).where(JobOpening.is_active.is_(True))) or 0
    )
    jobs_new_7d = int(
        db.scalar(select(func.count(JobOpening.id)).where(JobOpening.created_at >= since_7d)) or 0
    )
    jobs_by_status = {"open": 0, "closed": 0, "expired": 0, "unverified": 0}
    for status_value, count in db.execute(
        select(JobOpening.status, func.count(JobOpening.id)).group_by(JobOpening.status)
    ).all():
        jobs_by_status[str(status_value or "open")] = int(count or 0)
    sources_total = int(db.scalar(select(func.count(JobSource.id))) or 0)
    sources_new_7d = int(
        db.scalar(select(func.count(JobSource.id)).where(JobSource.created_at >= since_7d)) or 0
    )
    insufficient_active = int(
        db.scalar(
            select(func.count(JobOpening.id)).where(
                JobOpening.is_active.is_(True),
                JobOpening.description_insufficient.is_(True),
            )
        )
        or 0
    )
    described_active = int(
        db.scalar(
            select(func.count(JobOpening.id)).where(
                JobOpening.is_active.is_(True),
                func.coalesce(func.length(JobOpening.description), 0) >= 200,
            )
        )
        or 0
    )
    description_coverage = round(described_active * 100.0 / jobs_active, 1) if jobs_active else 0.0

    # --- qualification ----------------------------------------------------
    matches_total = int(db.scalar(select(func.count(JobMatch.id))) or 0)
    eligibility_counts = {"eligible": 0, "needs_review": 0, "ineligible": 0}
    for status_value, count in db.execute(
        select(JobMatch.eligibility_status, func.count(JobMatch.id)).group_by(
            JobMatch.eligibility_status
        )
    ).all():
        key = str(status_value or "needs_review")
        eligibility_counts[key] = eligibility_counts.get(key, 0) + int(count or 0)
    passed_threshold = int(
        db.scalar(select(func.count(JobMatch.id)).where(JobMatch.passed_threshold.is_(True))) or 0
    )
    qualified_jobs = int(
        db.scalar(
            select(func.count(JobMatch.id)).where(
                JobMatch.passed_threshold.is_(True),
                JobMatch.eligibility_status == "eligible",
            )
        )
        or 0
    )
    avg_score = float(db.scalar(select(func.coalesce(func.avg(JobMatch.score), 0.0))) or 0.0)
    scoring_versions = {
        str(version or "unknown"): int(count or 0)
        for version, count in db.execute(
            select(JobMatch.scoring_version, func.count(JobMatch.id)).group_by(
                JobMatch.scoring_version
            )
        ).all()
    }
    skip_rows = db.execute(
        select(JobMatch.skip_reason, func.count(JobMatch.id))
        .where(JobMatch.skip_reason.is_not(None))
        .group_by(JobMatch.skip_reason)
        .order_by(func.count(JobMatch.id).desc())
        .limit(25)
    ).all()
    skip_reasons = [
        {"reason": str(reason), "count": int(count or 0)} for reason, count in skip_rows
    ]
    skip_categories = {"below_threshold": 0, "ineligible": 0, "hard_blocker": 0, "other": 0}
    for item in skip_reasons:
        reason = item["reason"]
        if reason.startswith("below_threshold"):
            skip_categories["below_threshold"] += item["count"]
        elif reason.startswith("ineligible"):
            skip_categories["ineligible"] += item["count"]
        elif reason.startswith("hard_blocker"):
            skip_categories["hard_blocker"] += item["count"]
        else:
            skip_categories["other"] += item["count"]
    needs_review_rules: dict[str, int] = {}
    review_rows = db.scalars(
        select(JobMatch.explanation).where(JobMatch.eligibility_status == "needs_review")
    ).all()
    for explanation in review_rows:
        eligibility = (explanation or {}).get("eligibility") or {}
        for rule in eligibility.get("rules") or []:
            if rule.get("status") == "needs_review":
                rule_name = str(rule.get("rule") or "unknown")
                needs_review_rules[rule_name] = needs_review_rules.get(rule_name, 0) + 1

    # --- approval queue ---------------------------------------------------
    approval_counts = {status: 0 for status in APPROVAL_STATUSES}
    for status_value, count in db.execute(
        select(JobApplication.approval_status, func.count(JobApplication.id)).group_by(
            JobApplication.approval_status
        )
    ).all():
        key = str(status_value or "qualified")
        approval_counts[key] = approval_counts.get(key, 0) + int(count or 0)
    decision_counts = {"approved": 0, "rejected": 0, "needs_info": 0}
    for status_value, count in db.execute(
        select(ApplicationEvent.to_status, func.count(ApplicationEvent.id))
        .where(
            ApplicationEvent.kind == "approval_decision",
            ApplicationEvent.to_status.is_not(None),
        )
        .group_by(ApplicationEvent.to_status)
    ).all():
        key = str(status_value)
        if key in decision_counts:
            decision_counts[key] = int(count or 0)
    audit_events = int(db.scalar(select(func.count(AuditEvent.id))) or 0)

    # --- discovery runs ---------------------------------------------------
    runs = list(db.scalars(select(DiscoveryRun)).all())
    discovery = {
        "runs_total": len(runs),
        "runs_scheduled": 0,
        "runs_completed": 0,
        "runs_failed": 0,
        "runs_active": 0,
        "runs_last_24h": 0,
        "duplicates_prevented": 0,
        "jobs_discovered_events": 0,
        "jobs_closed_events": 0,
        "feeds_ok": 0,
        "feeds_failed": 0,
        "backfill_updated": 0,
        "last_run_at": None,
    }
    latest_run: datetime | None = None
    for run in runs:
        if run.schedule_id is not None:
            discovery["runs_scheduled"] += 1
        if run.status == "completed":
            discovery["runs_completed"] += 1
        elif run.status == "failed":
            discovery["runs_failed"] += 1
        elif run.status in {"pending", "running"}:
            discovery["runs_active"] += 1
        created = _aware(run.created_at)
        if created is not None:
            if created >= since_24h:
                discovery["runs_last_24h"] += 1
            if latest_run is None or created > latest_run:
                latest_run = created
        totals = _run_totals(run)
        for key, value in totals.items():
            discovery[key] += value
    discovery["last_run_at"] = _iso(latest_run)

    # --- timing -----------------------------------------------------------
    qualify_samples: list[float] = []
    rows = db.execute(
        select(JobMatch.qualified_at, JobOpening.created_at)
        .join(JobOpening, JobOpening.id == JobMatch.job_id)
        .where(JobMatch.qualified_at.is_not(None))
    ).all()
    for qualified_at, created_at in rows:
        q = _aware(qualified_at)
        c = _aware(created_at)
        if q is None or c is None:
            continue
        qualify_samples.append(max(0.0, (q - c).total_seconds() / 3600.0))
    decision_samples: list[float] = []
    for decided_at, created_at in db.execute(
        select(JobApplication.decided_at, JobApplication.created_at).where(
            JobApplication.decided_at.is_not(None)
        )
    ).all():
        d = _aware(decided_at)
        c = _aware(created_at)
        if d is None or c is None:
            continue
        decision_samples.append(max(0.0, (d - c).total_seconds() / 3600.0))

    def _avg(values: list[float]) -> float | None:
        return round(sum(values) / len(values), 2) if values else None

    # --- providers --------------------------------------------------------
    states = list(db.scalars(select(ProviderState).order_by(ProviderState.provider.asc())).all())
    provider_states = []
    for state in states:
        payload = provider_state_payload(state)
        until = _aware(state.circuit_open_until)
        payload["circuit_open"] = bool(until and until > now)
        provider_states.append(payload)

    # --- autopilot / application engine / email ---------------------------
    from app.models import (
        ApplicationAttempt,
        ApplicationContact,
        ApplicationPackage,
        DailySummary,
        EmailMessage,
        EmailThread,
        Interview,
    )

    package_counts: dict[str, int] = {}
    for package_status, count in db.execute(
        select(ApplicationPackage.status, func.count(ApplicationPackage.id)).group_by(
            ApplicationPackage.status
        )
    ).all():
        package_counts[str(package_status or "draft")] = int(count or 0)
    attempt_counts: dict[str, int] = {}
    for attempt_state, count in db.execute(
        select(ApplicationAttempt.state, func.count(ApplicationAttempt.id)).group_by(
            ApplicationAttempt.state
        )
    ).all():
        attempt_counts[str(attempt_state or "started")] = int(count or 0)
    submission_counts: dict[str, int] = {}
    for submission_status, count in db.execute(
        select(JobApplication.submission_status, func.count(JobApplication.id)).group_by(
            JobApplication.submission_status
        )
    ).all():
        submission_counts[str(submission_status or "none")] = int(count or 0)
    interview_counts: dict[str, int] = {}
    for interview_status, count in db.execute(
        select(Interview.status, func.count(Interview.id)).group_by(Interview.status)
    ).all():
        interview_counts[str(interview_status or "scheduled")] = int(count or 0)
    upcoming_interviews = int(
        db.scalar(
            select(func.count(Interview.id)).where(
                Interview.starts_at >= now, Interview.status != "cancelled"
            )
        )
        or 0
    )
    outreach_counts: dict[str, int] = {}
    for contact_status, count in db.execute(
        select(ApplicationContact.status, func.count(ApplicationContact.id)).group_by(
            ApplicationContact.status
        )
    ).all():
        outreach_counts[str(contact_status or "planned")] = int(count or 0)
    email_threads = int(db.scalar(select(func.count(EmailThread.id))) or 0)
    emails_needing_reply = int(
        db.scalar(select(func.count(EmailThread.id)).where(EmailThread.needs_reply.is_(True))) or 0
    )
    email_messages = int(db.scalar(select(func.count(EmailMessage.id))) or 0)
    daily_summaries = int(db.scalar(select(func.count(DailySummary.id))) or 0)
    automation = {
        "packages": package_counts,
        "attempts": attempt_counts,
        "submission_states": submission_counts,
        "submitted": submission_counts.get("submitted", 0),
        "submission_uncertain": submission_counts.get("submission_uncertain", 0),
        "manual_handoff": submission_counts.get("manual_handoff", 0),
        "interviews": interview_counts,
        "upcoming_interviews": upcoming_interviews,
        "outreach": outreach_counts,
        "email_threads": email_threads,
        "emails_needing_reply": emails_needing_reply,
        "email_messages": email_messages,
        "daily_summaries": daily_summaries,
    }

    return {
        "generated_at": now.isoformat(),
        "automation": automation,
        "jobs": {
            "total": jobs_total,
            "active": jobs_active,
            "new_7d": jobs_new_7d,
            "by_status": jobs_by_status,
            "sources_total": sources_total,
            "sources_new_7d": sources_new_7d,
            "description_coverage_pct": description_coverage,
            "described_active": described_active,
            "description_insufficient_active": insufficient_active,
        },
        "qualification": {
            "matches_total": matches_total,
            "eligible": eligibility_counts.get("eligible", 0),
            "needs_review": eligibility_counts.get("needs_review", 0),
            "ineligible": eligibility_counts.get("ineligible", 0),
            "passed_threshold": passed_threshold,
            "qualified": qualified_jobs,
            "avg_score": round(avg_score, 1),
            "scoring_versions": scoring_versions,
            "skip_reasons": skip_reasons,
            "skip_reason_categories": skip_categories,
            "needs_review_rules": needs_review_rules,
        },
        "approvals": {
            "states": approval_counts,
            "awaiting_approval": approval_counts.get("awaiting_approval", 0),
            "approved": approval_counts.get("approved", 0),
            "rejected": approval_counts.get("rejected", 0),
            "needs_info": approval_counts.get("needs_info", 0),
            "qualified": approval_counts.get("qualified", 0),
            "decisions": decision_counts,
            "audit_events": audit_events,
            "total": sum(approval_counts.values()),
        },
        "discovery": discovery,
        "timing": {
            "avg_time_to_qualify_hours": _avg(qualify_samples),
            "time_to_qualify_samples": len(qualify_samples),
            "avg_time_to_decision_hours": _avg(decision_samples),
            "time_to_decision_samples": len(decision_samples),
        },
        "providers": {
            "states": provider_states,
            "spend": spend_summary(db, now=now, hours=24),
        },
    }


__all__ = ["poc_summary", "spend_summary"]
