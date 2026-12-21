from __future__ import annotations

import json
import socket
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import get_db
from app.main import app
from app.models import (
    AuditEvent,
    CandidateProfile,
    Company,
    DiscoveryRun,
    DiscoveryTask,
    JobApplication,
    JobOpening,
    Schedule,
)
from app.services.provider_state import record_provider_failure

NOW = datetime(2026, 12, 21, 9, 0, tzinfo=UTC)


@pytest.fixture()
def client(db: Session) -> Iterator[TestClient]:
    def override_get_db() -> Iterator[Session]:
        yield db

    app.dependency_overrides[get_db] = override_get_db
    app.state.rate_limiter.reset()
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()
    app.state.rate_limiter.reset()


@pytest.fixture(autouse=True)
def _public_dns(monkeypatch: pytest.MonkeyPatch) -> None:
    def fake_getaddrinfo(host, port, *args, **kwargs):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", port or 0))]

    monkeypatch.setattr("app.services.safety.socket.getaddrinfo", fake_getaddrinfo)


def _company(db: Session, name: str = "Acme Fintech") -> Company:
    company = Company(
        name=name,
        normalized_name=name.lower(),
        domain=f"{name.lower().replace(' ', '')}.ae",
        website_url=f"https://{name.lower().replace(' ', '')}.ae",
        industry="Fintech",
        hq_city="Dubai",
        hq_country="United Arab Emirates",
        review_status="approved",
        confidence=0.9,
    )
    db.add(company)
    db.flush()
    return company


def _profile(db: Session, **overrides) -> CandidateProfile:
    base = dict(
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
    base.update(overrides)
    profile = CandidateProfile(**base)
    db.add(profile)
    db.flush()
    return profile


def _job(db: Session, company: Company, **overrides) -> JobOpening:
    now = datetime.now(UTC)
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


def _rescore(client: TestClient, profile: CandidateProfile, job_ids: list[str]) -> dict:
    response = client.post(
        f"/api/candidate-profiles/{profile.id}/rescore",
        json={"job_ids": job_ids, "actor_id": "tester"},
    )
    assert response.status_code == 200, response.text
    return response.json()


def test_rescore_queues_approvals_and_approvals_api_filters_and_sort(
    client: TestClient, db: Session
) -> None:
    company = _company(db)
    profile = _profile(db)
    strong = _job(db, company, title="QA Automation Engineer")
    weaker = _job(
        db,
        company,
        title="QA Automation Engineer",
        description=(
            "QA role focused on manual regression testing and test case "
            "documentation with occasional automation using Selenium."
        ),
        skills=["Selenium"],
        external_id="weaker",
    )
    out = _rescore(client, profile, [str(strong.id), str(weaker.id)])
    assert out["scored"] == 2
    assert out["scoring_version"] == "weighted-v2"
    assert out["queued_approvals"] >= 1
    assert db.scalar(select(AuditEvent).where(AuditEvent.action == "candidate_profile.rescored"))

    response = client.get("/api/approvals")
    assert response.status_code == 200
    body = response.json()
    assert body["total"] == 2
    assert body["sort"] == "score"
    assert body["order"] == "desc"
    assert body["counts"]["awaiting_approval"] == 2
    scores = [item["score"] for item in body["items"]]
    assert scores == sorted(scores, reverse=True)
    first = body["items"][0]
    assert first["approval_status"] == "awaiting_approval"
    assert first["job_title"] == "QA Automation Engineer"
    assert first["company_name"] == "Acme Fintech"
    assert first["profile_name"] == profile.name
    assert first["eligibility_status"] == "eligible"
    assert first["passed_threshold"] is True
    assert first["job_status"] == "open"
    assert first["eligibility_reasons"]

    # Filters: state, eligibility, text, company, score range, dates.
    assert client.get("/api/approvals?state=approved").json()["total"] == 0
    assert client.get("/api/approvals?state=awaiting_approval").json()["total"] == 2
    assert client.get("/api/approvals?eligibility=eligible").json()["total"] == 2
    assert client.get("/api/approvals?eligibility=ineligible").json()["total"] == 0
    assert client.get("/api/approvals?q=acme").json()["total"] == 2
    assert client.get("/api/approvals?company=acme").json()["total"] == 2
    assert client.get("/api/approvals?location=dubai").json()["total"] == 2
    assert client.get("/api/approvals?source=jobspy").json()["total"] == 2
    assert client.get(f"/api/approvals?profile_id={profile.id}").json()["total"] == 2
    assert client.get("/api/approvals?min_score=99").json()["total"] == 0
    assert client.get("/api/approvals?date_from=2020-01-01&date_to=2099-01-01").json()["total"] == 2
    asc = client.get("/api/approvals?sort=score&order=asc").json()
    assert [item["score"] for item in asc["items"]] == sorted(scores)
    assert client.get("/api/approvals?limit=1&offset=1").json()["items"][0]["id"] != first["id"]

    # Invalid filters are rejected honestly.
    assert client.get("/api/approvals?state=bogus").status_code == 422
    assert client.get("/api/approvals?eligibility=bogus").status_code == 422
    assert client.get("/api/approvals?min_score=80&max_score=10").status_code == 422


def test_approval_decision_api_locks_and_records_audit(
    client: TestClient, db: Session
) -> None:
    company = _company(db)
    profile = _profile(db)
    job = _job(db, company)
    _rescore(client, profile, [str(job.id)])
    application = db.scalar(select(JobApplication))
    assert application is not None
    assert application.approval_status == "awaiting_approval"

    response = client.patch(
        f"/api/applications/{application.id}",
        json={
            "decision": "approved",
            "decision_reason": "Ready to apply manually",
            "actor_id": "faris",
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["approval_status"] == "approved"
    assert body["decision_locked"] is True
    assert body["manual_handoff_reason"]
    assert body["approved_by"] == "faris"
    assert body["decision_reason"] == "Ready to apply manually"
    assert body["status"] == "ready_to_apply"
    assert body["match"]["explanation"] is not None
    assert body["events"]

    # Locked row cannot be changed again.
    locked = client.patch(
        f"/api/applications/{application.id}",
        json={"decision": "rejected", "actor_id": "faris"},
    )
    assert locked.status_code == 409

    events = client.get("/api/audit-events?action=application.approval.approved")
    assert events.status_code == 200
    rows = events.json()
    assert len(rows) == 1
    assert rows[0]["entity_id"] == str(application.id)
    assert rows[0]["payload"]["manual_handoff"] is True

    # Detail payload exposes the immutable history.
    detail = client.get(f"/api/applications/{application.id}")
    assert detail.status_code == 200
    detail_body = detail.json()
    assert [e["kind"] for e in detail_body["events"] if e["kind"] == "approval_decision"]
    history = client.get(f"/api/applications/{application.id}")
    assert history.status_code == 200


def test_approval_api_blocks_unsafe_approval_and_persists_reason(
    client: TestClient, db: Session
) -> None:
    company = _company(db)
    profile = _profile(db)
    job = _job(db, company)
    _rescore(client, profile, [str(job.id)])
    application = db.scalar(select(JobApplication))
    assert application is not None
    job.status = "closed"
    job.is_active = False
    db.commit()

    response = client.patch(
        f"/api/applications/{application.id}",
        json={"decision": "approved", "actor_id": "faris"},
    )
    assert response.status_code == 409
    db.expire_all()
    refreshed = db.get(JobApplication, application.id)
    assert refreshed is not None
    assert refreshed.approval_status == "awaiting_approval"
    assert refreshed.decision_locked is False
    assert "closed" in (refreshed.blocked_reason or "")

    detail = client.get(f"/api/applications/{application.id}")
    assert detail.status_code == 200
    assert "closed" in (detail.json()["blocked_reason"] or "")

    # Invalid decision payloads get 422.
    bad = client.patch(
        f"/api/applications/{application.id}",
        json={"decision": "maybe", "actor_id": "faris"},
    )
    assert bad.status_code == 422


def test_profile_update_validates_application_mode_and_audits(
    client: TestClient, db: Session
) -> None:
    profile = _profile(db)
    response = client.patch(
        f"/api/candidate-profiles/{profile.id}",
        json={
            "application_mode": "autopilot",
            "work_authorization_countries": ["United Arab Emirates", "United Kingdom"],
            "autopilot_min_score": 90,
            "max_applications_per_day": 3,
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["application_mode"] == "autopilot"
    assert body["work_authorization_countries"] == ["United Arab Emirates", "United Kingdom"]
    assert body["autopilot_min_score"] == 90
    assert body["max_applications_per_day"] == 3

    bad = client.patch(
        f"/api/candidate-profiles/{profile.id}",
        json={"application_mode": "fully_auto"},
    )
    assert bad.status_code == 422

    audit = client.get(f"/api/audit-events?entity_type=candidate_profile&entity_id={profile.id}")
    assert audit.status_code == 200
    assert audit.json()[0]["action"] == "candidate_profile.updated"

    created = client.post(
        "/api/candidate-profiles",
        json={"name": "Second Profile", "application_mode": "approval"},
    )
    assert created.status_code == 201
    assert created.json()["application_mode"] == "approval"
    duplicate = client.post(
        "/api/candidate-profiles",
        json={"name": "Second Profile", "application_mode": "approval"},
    )
    assert duplicate.status_code == 409


def test_schedules_api_crud_pause_resume_run_now_and_runs(
    client: TestClient, db: Session
) -> None:
    response = client.get("/api/schedules")
    assert response.status_code == 200
    defaults = response.json()
    assert len(defaults) == 7
    assert {
        "discovery",
        "watchlist",
        "expiry",
        "autopilot",
        "reconcile",
        "email_sync",
        "daily_summary",
    } <= {row["kind"] for row in defaults}
    assert all(row["timezone"] == "Asia/Dubai" for row in defaults)

    created = client.post(
        "/api/schedules",
        json={
            "name": "Daily QA discovery",
            "kind": "discovery",
            "recurrence": {"kind": "daily", "time": "03:15"},
            "config": {"job_search": True},
        },
    )
    assert created.status_code == 201, created.text
    schedule = created.json()
    assert schedule["name"] == "Daily QA discovery"
    assert schedule["recurrence"]["time"] == "03:15"
    assert schedule["next_run_at"] is not None

    duplicate = client.post(
        "/api/schedules",
        json={
            "name": "Daily QA discovery",
            "kind": "discovery",
            "recurrence": {"kind": "interval", "minutes": 60},
        },
    )
    assert duplicate.status_code == 422

    invalid_tz = client.post(
        "/api/schedules",
        json={
            "name": "UTC schedule",
            "kind": "discovery",
            "recurrence": {"kind": "interval", "minutes": 60},
            "timezone": "UTC",
        },
    )
    assert invalid_tz.status_code == 422

    invalid_kind = client.post(
        "/api/schedules",
        json={
            "name": "Outreach",
            "kind": "outreach",
            "recurrence": {"kind": "interval", "minutes": 60},
        },
    )
    assert invalid_kind.status_code == 422

    paused = client.patch(
        f"/api/schedules/{schedule['id']}",
        json={"enabled": False, "actor_id": "faris"},
    )
    assert paused.status_code == 200
    assert paused.json()["enabled"] is False
    assert paused.json()["paused_at"] is not None
    assert paused.json()["next_run_at"] is None

    resumed = client.patch(
        f"/api/schedules/{schedule['id']}",
        json={"enabled": True, "actor_id": "faris"},
    )
    assert resumed.status_code == 200
    assert resumed.json()["enabled"] is True
    assert resumed.json()["paused_at"] is None
    assert resumed.json()["next_run_at"] is not None

    updated = client.patch(
        f"/api/schedules/{schedule['id']}",
        json={"recurrence": {"kind": "interval", "minutes": 120}, "config": {"ats": True}},
    )
    assert updated.status_code == 200
    assert updated.json()["recurrence"]["minutes"] == 120
    assert updated.json()["config"] == {"ats": True}

    invalid_update = client.patch(
        f"/api/schedules/{schedule['id']}",
        json={"timezone": "UTC"},
    )
    assert invalid_update.status_code == 422

    assert client.get(f"/api/schedules/{uuid.uuid4()}").status_code in {404, 405}
    missing_run = client.post(f"/api/schedules/{uuid.uuid4()}/run-now")
    assert missing_run.status_code == 404
    missing_patch = client.patch(
        f"/api/schedules/{uuid.uuid4()}", json={"enabled": False}
    )
    assert missing_patch.status_code == 404

    run = client.post(f"/api/schedules/{schedule['id']}/run-now")
    assert run.status_code == 202, run.text
    run_body = run.json()
    assert run_body["triggered_by"] == "manual"
    assert run_body["schedule_id"] == schedule["id"]
    assert run_body["run_kind"] == "discovery"
    assert run_body["stage"] == "scheduled_discovery"

    # No overlap: a second manual run while the first is pending is rejected.
    again = client.post(f"/api/schedules/{schedule['id']}/run-now")
    assert again.status_code == 409

    runs = client.get(f"/api/schedules/{schedule['id']}/runs")
    assert runs.status_code == 200
    assert len(runs.json()) == 1
    assert runs.json()[0]["id"] == run_body["id"]
    assert client.get(f"/api/schedules/{uuid.uuid4()}/runs").status_code == 404

    # Execution logs expose the queued scheduled task with run metadata.
    logs = client.get(f"/api/execution-logs?run_id={run_body['id']}")
    assert logs.status_code == 200
    log_rows = logs.json()
    assert len(log_rows) == 1
    assert log_rows[0]["stage"] == "scheduled_discovery"
    assert log_rows[0]["run_kind"] == "discovery"
    assert log_rows[0]["status"] == "pending"
    assert client.get("/api/execution-logs?stage=scheduled_discovery").json()
    assert client.get("/api/execution-logs?stage=nope").json() == []

    # Jobs list filter by run kind and schedule id is wired.
    filtered = client.get("/api/runs?run_kind=discovery")
    assert filtered.status_code == 200
    assert any(item["id"] == run_body["id"] for item in filtered.json())


def test_watchlist_api_crud_and_validation(client: TestClient, db: Session) -> None:
    company = _company(db, "Tabby")
    other = _company(db, "Careem")
    missing = client.post("/api/watchlist", json={"company_id": str(uuid.uuid4())})
    assert missing.status_code == 404

    created = client.post(
        "/api/watchlist",
        json={"company_id": str(company.id), "priority": "high", "check_interval_minutes": 30},
    )
    assert created.status_code == 201, created.text
    row = created.json()
    assert row["company_id"] == str(company.id)
    assert row["company_name"] == "Tabby"
    assert row["priority"] == "high"
    assert row["check_interval_minutes"] == 30
    assert row["active_jobs"] == 0

    duplicate = client.post("/api/watchlist", json={"company_id": str(company.id)})
    assert duplicate.status_code == 409
    bad_priority = client.post(
        "/api/watchlist",
        json={"company_id": str(other.id), "priority": "critical"},
    )
    assert bad_priority.status_code == 422

    second = client.post(
        "/api/watchlist", json={"company_id": str(other.id), "priority": "urgent"}
    )
    assert second.status_code == 201
    listing = client.get("/api/watchlist")
    assert listing.status_code == 200
    assert [item["priority"] for item in listing.json()] == ["urgent", "high"]

    updated = client.patch(
        f"/api/watchlist/{row['id']}",
        json={"priority": "low", "enabled": False, "check_interval_minutes": 120},
    )
    assert updated.status_code == 200
    assert updated.json()["priority"] == "low"
    assert updated.json()["enabled"] is False
    assert updated.json()["check_interval_minutes"] == 120
    bad_update = client.patch(f"/api/watchlist/{row['id']}", json={"priority": "bogus"})
    assert bad_update.status_code == 422
    missing_update = client.patch(f"/api/watchlist/{uuid.uuid4()}", json={"enabled": False})
    assert missing_update.status_code == 404

    deleted = client.delete(f"/api/watchlist/{row['id']}")
    assert deleted.status_code == 204
    assert client.delete(f"/api/watchlist/{row['id']}").status_code == 404
    remaining = client.get("/api/watchlist").json()
    assert [item["company_id"] for item in remaining] == [str(other.id)]

    audit_actions = [
        event["action"]
        for event in client.get("/api/audit-events?entity_type=company_watchlist").json()
    ]
    assert "watchlist.added" in audit_actions
    assert "watchlist.updated" in audit_actions
    assert "watchlist.removed" in audit_actions


def test_automation_policy_api_and_emergency_stop_blocks_scheduling(
    client: TestClient, db: Session
) -> None:
    policy = client.get("/api/automation-policy")
    assert policy.status_code == 200
    body = policy.json()
    assert body["autopilot_enabled"] is False
    assert body["emergency_stop"] is False
    assert body["scheduler_timezone"] == "Asia/Dubai"

    bad = client.patch("/api/automation-policy", json={"min_autopilot_score": 60})
    assert bad.status_code == 422
    bad_tz = client.patch("/api/automation-policy", json={"scheduler_timezone": "UTC"})
    assert bad_tz.status_code == 422
    bad_cap = client.patch("/api/automation-policy", json={"max_applications_per_day": 0})
    assert bad_cap.status_code == 422
    # POC default mode stays approval; the API does not offer an enable-autopilot switch.
    attempt = client.patch("/api/automation-policy", json={"autopilot_enabled": True})
    assert attempt.status_code == 200
    assert attempt.json()["autopilot_enabled"] is True  # policy flag only; no submission path

    updated = client.patch(
        "/api/automation-policy",
        json={"max_applications_per_day": 4, "min_autopilot_score": 90, "actor_id": "faris"},
    )
    assert updated.status_code == 200
    assert updated.json()["max_applications_per_day"] == 4
    assert updated.json()["min_autopilot_score"] == 90
    assert updated.json()["updated_by"] == "faris"

    stopped = client.post(
        "/api/automation/emergency-stop",
        json={"reason": "investigating", "actor_id": "faris"},
    )
    assert stopped.status_code == 200
    assert stopped.json()["emergency_stop"] is True
    assert stopped.json()["halted"] is True

    # Schedules refuse to create runs while stopped.
    schedules = client.get("/api/schedules").json()
    discovery = next(row for row in schedules if row["kind"] == "discovery")
    blocked = client.post(f"/api/schedules/{discovery['id']}/run-now")
    assert blocked.status_code == 422
    assert "emergency stop" in blocked.json()["detail"]

    # Scheduled discovery never fires while stopped either.
    schedule = db.get(Schedule, uuid.UUID(discovery["id"]))
    assert schedule is not None
    schedule.next_run_at = datetime.now(UTC) - timedelta(minutes=1)
    db.commit()
    from app.services.schedules import schedule_due_runs

    assert schedule_due_runs(db) == []

    resumed = client.post(
        "/api/automation/resume",
        json={"reason": "resolved", "actor_id": "faris"},
    )
    assert resumed.status_code == 200
    assert resumed.json()["emergency_stop"] is False
    assert resumed.json()["halted"] is False

    audit_actions = [
        event["action"]
        for event in client.get("/api/audit-events?entity_type=automation_policy").json()
    ]
    assert "automation.emergency_stop" in audit_actions
    assert "automation.resume" in audit_actions
    assert "automation_policy.updated" in audit_actions


def test_providers_health_reports_states_boards_and_spend(
    client: TestClient, db: Session
) -> None:
    now = datetime.now(UTC)
    record_provider_failure(db, "jobspy", "timeout 1", now=now)
    record_provider_failure(db, "jobspy", "timeout 2", now=now)
    record_provider_failure(db, "jobspy", "timeout 3", now=now)
    db.commit()

    response = client.get("/api/providers/health")
    assert response.status_code == 200
    body = response.json()
    assert body["halted"] is False
    assert body["generated_at"]
    providers = {item["name"]: item for item in body["providers"]}
    assert "jobspy" in providers
    jobspy = providers["jobspy"]
    assert jobspy["circuit_open"] is True
    assert jobspy["state"]["status"] == "circuit_open"
    assert jobspy["state"]["consecutive_failures"] == 3
    assert jobspy["state"]["last_error"] == "timeout 3"

    boards = body["boards"]
    assert boards["robots_gated"] is True
    assert "workday" in boards["manual_intake_only"]
    assert "oracle" in boards["manual_intake_only"]
    assert "greenhouse" in boards["supported_ats"]
    assert "bamboohr" in boards["supported_ats"]
    assert "bayt" in boards["jobspy_sites_supported"]
    assert isinstance(boards["jobspy_sites_configured"], list)
    assert boards["last_blocked_boards"] == []
    assert "spend" in body
    assert "total_window_usd" in body["spend"]

    # Last blocked boards are surfaced from the latest scheduled discovery task.
    run = DiscoveryRun(status="completed", stage="done", run_kind="discovery")
    db.add(run)
    db.flush()
    task = DiscoveryTask(
        run_id=run.id,
        stage="scheduled_discovery",
        task_type="discover",
        status="completed",
        result={"stats": {"blocked_boards": ["linkedin", "indeed"]}},
    )
    db.add(task)
    db.commit()
    body = client.get("/api/providers/health").json()
    assert body["boards"]["last_blocked_boards"] == ["indeed", "linkedin"]


def test_poc_summary_analytics_definitions(client: TestClient, db: Session) -> None:
    company = _company(db)
    profile = _profile(db)
    job = _job(db, company)
    _rescore(client, profile, [str(job.id)])
    application = db.scalar(select(JobApplication))
    assert application is not None
    client.patch(
        f"/api/applications/{application.id}",
        json={"decision": "approved", "actor_id": "faris"},
    )

    # Add a needs_review match that passes threshold: it must not count as qualified.
    review_job = _job(
        db,
        company,
        external_id="review",
        description=(
            "QA Automation Engineer with Python, Playwright and CI/CD. "
            "Fluency in Arabic is required for client coordination. "
            "Hybrid role in Dubai."
        ),
    )
    from app.services.job_matching import persist_job_match, score_job_for_profile

    review_profile = _profile(db, name="Review Profile", languages=["English"])
    result = score_job_for_profile(db, review_job, review_profile)
    assert result.eligibility_status == "needs_review"
    persist_job_match(db, review_job, review_profile, result)
    db.commit()

    response = client.get("/api/analytics/poc-summary")
    assert response.status_code == 200
    summary = response.json()
    assert summary["generated_at"]
    assert summary["jobs"]["total"] == 2
    assert summary["jobs"]["active"] == 2
    assert summary["jobs"]["by_status"]["open"] == 2
    assert summary["qualification"]["matches_total"] == 2
    assert summary["qualification"]["eligible"] == 1
    assert summary["qualification"]["needs_review"] == 1
    assert summary["qualification"]["qualified"] == 1
    assert summary["qualification"]["scoring_versions"]["weighted-v2"] == 2
    assert summary["qualification"]["needs_review_rules"].get("mandatory_language") == 1
    assert summary["approvals"]["total"] == 1
    assert summary["approvals"]["approved"] == 1
    assert summary["approvals"]["awaiting_approval"] == 0
    assert summary["approvals"]["decisions"]["approved"] == 1
    assert summary["approvals"]["audit_events"] >= 1
    assert summary["discovery"]["runs_total"] == 0
    assert summary["timing"]["time_to_qualify_samples"] == 1
    assert summary["timing"]["avg_time_to_qualify_hours"] is not None
    assert "providers" in summary and "spend" in summary["providers"]


def test_manual_intake_api_creates_and_dedupes_job(
    client: TestClient, db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    payload = {
        "@context": "https://schema.org/",
        "@type": "JobPosting",
        "title": "Senior QA Automation Engineer",
        "description": (
            "<p>Build API and UI automation with Python and Playwright. "
            "This is a hybrid role in Dubai with a strong focus on test "
            "framework design, CI/CD pipelines and reliable regression suites.</p>"
        ),
        "hiringOrganization": {"name": "Careem"},
        "jobLocation": {
            "address": {"addressLocality": "Dubai", "addressCountry": "AE"}
        },
        "datePosted": "2026-12-18",
    }
    html = (
        "<!doctype html><html><head>"
        f'<script type="application/ld+json">{json.dumps(payload)}</script>'
        "</head><body><h1>QA</h1></body></html>"
    )

    def fake_fetch(url, **kwargs):
        return 200, html, url, None

    monkeypatch.setattr("app.services.job_intake.fetch_public_html", fake_fetch)

    first = client.post("/api/jobs/intake", json={"url": "https://careers.careem.com/jobs/qa-1"})
    assert first.status_code == 201, first.text
    body = first.json()
    assert body["created_job"] is True
    assert body["title"] == "Senior QA Automation Engineer"
    assert body["company_name"] == "Careem"
    assert body["extractor"] == "manual:jsonld"
    assert body["description_insufficient"] is True  # short-ish description below 200 chars
    assert body["run_status"] == "completed"

    second = client.post("/api/jobs/intake", json={"url": "https://careers.careem.com/jobs/qa-1"})
    assert second.status_code == 200
    assert second.json()["job_id"] == body["job_id"]
    assert second.json()["created_job"] is False

    job = db.get(JobOpening, uuid.UUID(body["job_id"]))
    assert job is not None and job.provider == "manual"
    assert db.scalar(select(DiscoveryRun).where(DiscoveryRun.run_kind == "manual_intake"))
    audit = client.get("/api/audit-events?action=job.manual_intake").json()
    assert len(audit) == 2

    unsafe = client.post("/api/jobs/intake", json={"url": "http://127.0.0.1/jobs/qa"})
    assert unsafe.status_code == 422

    def gone_fetch(url, **kwargs):
        return 404, "", url, None

    monkeypatch.setattr("app.services.job_intake.fetch_public_html", gone_fetch)
    gone = client.post("/api/jobs/intake", json={"url": "https://acme.ae/jobs/gone"})
    assert gone.status_code == 422
    assert "X-Run-Id" in gone.headers


def test_audit_and_execution_log_endpoints(client: TestClient, db: Session) -> None:
    profile = _profile(db)
    client.patch(f"/api/candidate-profiles/{profile.id}", json={"notice_period_days": 30})
    events = client.get(f"/api/audit-events?entity_type=candidate_profile&entity_id={profile.id}")
    assert events.status_code == 200
    row = events.json()[0]
    assert row["action"] == "candidate_profile.updated"
    assert row["payload"]["changes"]["notice_period_days"]["to"] == 30
    assert client.get("/api/audit-events?action=does_not_exist").json() == []
    assert client.get("/api/audit-events?limit=1").json().__len__() == 1
    assert client.get("/api/audit-events?limit=0").status_code == 422
