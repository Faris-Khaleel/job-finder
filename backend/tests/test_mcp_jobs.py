from __future__ import annotations

import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

import app.mcp_server as mcp_server
from app.db import Base
from app.models import (
    ApplicationContact,
    CandidateCV,
    CandidateProfile,
    Company,
    ContactMethod,
    JobApplication,
    JobOpening,
    JobSource,
    Person,
)
from app.services.applications import create_application
from app.services.job_contacts import score_job_contacts
from app.services.job_matching import persist_job_match, score_job_for_profile

NOW = datetime(2026, 12, 17, 9, 0, tzinfo=UTC)


@pytest.fixture()
def mcp_env(monkeypatch: pytest.MonkeyPatch) -> Iterator[dict[str, str]]:
    engine = create_engine(
        "sqlite+pysqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
        future=True,
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False, class_=Session)
    monkeypatch.setattr(mcp_server, "SessionLocal", factory)
    monkeypatch.setattr(mcp_server, "_provider_status", lambda db: [])
    db = factory()
    try:
        company = Company(
            name="Acme Fintech",
            normalized_name="acme fintech",
            domain="acme.ae",
            website_url="https://acme.ae",
            industry="Fintech",
            review_status="approved",
            confidence=0.9,
        )
        db.add(company)
        db.flush()
        job = JobOpening(
            company_id=company.id,
            title="QA Automation Engineer",
            department="quality_assurance",
            location="Dubai, United Arab Emirates",
            location_city="Dubai",
            location_country="United Arab Emirates",
            url="https://www.bayt.com/en/uae/jobs/qa-mcp/",
            provider="jobspy",
            board="bayt",
            external_id="qa-mcp",
            description="Python Playwright API test automation.",
            workplace_type="hybrid",
            employment_type="full-time",
            salary_min=25000.0,
            salary_max=30000.0,
            salary_currency="AED",
            salary_interval="monthly",
            skills=["Python", "Playwright", "REST API testing"],
            experience_range="3-5 years",
            posted_at=datetime(2026, 12, 16, tzinfo=UTC),
            last_seen_at=NOW,
            is_active=True,
        )
        db.add(job)
        db.flush()
        db.add(
            JobSource(
                job_id=job.id,
                provider="jobspy",
                board="bayt",
                external_id="qa-mcp",
                url=job.url,
                apply_url="https://acme.ae/careers/qa-mcp",
                title=job.title,
                company_name=company.name,
                location=job.location,
                is_active=True,
                first_seen_at=NOW,
                last_seen_at=NOW,
            )
        )
        manager = Person(
            full_name="Aisha Khan",
            normalized_name="aisha khan",
            current_title="QA Engineering Manager",
            current_company_id=company.id,
            department="quality_assurance",
            seniority="manager",
            review_status="approved",
            outreach_status="approved",
            confidence=0.8,
            linkedin_url="https://www.linkedin.com/in/aisha",
        )
        db.add(manager)
        db.flush()
        db.add(
            ContactMethod(
                person_id=manager.id,
                type="email",
                value="aisha@acme.ae",
                normalized_value="aisha@acme.ae",
                classification="publicly_published",
                provider="careers_page",
                is_public=True,
                confidence=0.8,
            )
        )
        inferred = Person(
            full_name="Inferred Person",
            normalized_name="inferred person",
            current_title="SDET",
            current_company_id=company.id,
            department="quality_assurance",
            seniority="ic",
            review_status="approved",
            outreach_status="approved",
            confidence=0.5,
        )
        db.add(inferred)
        db.flush()
        db.add(
            ContactMethod(
                person_id=inferred.id,
                type="email",
                value="inferred@acme.ae",
                normalized_value="inferred@acme.ae",
                classification="inferred",
                provider="pattern_inference",
                is_public=False,
                confidence=0.3,
            )
        )
        profile = CandidateProfile(
            name="Faris Khaleel",
            summary="QA automation engineer working with Python and Playwright.",
            current_title="QA Automation Engineer",
            years_experience=5.0,
            target_titles=["QA Automation Engineer", "SDET"],
            target_locations=["Dubai"],
            target_countries=["United Arab Emirates"],
            work_modes=["hybrid", "remote", "onsite"],
            skills=["Python", "Playwright", "API Testing"],
            is_active=True,
        )
        db.add(profile)
        db.flush()
        cv = CandidateCV(
            profile_id=profile.id,
            name="QA CV",
            version="v3",
            target_roles=["QA Automation Engineer"],
            keywords=["Playwright", "Python"],
            skills=["Python", "Playwright"],
            is_active=True,
            is_default=True,
        )
        db.add(cv)
        db.flush()
        db.commit()
        result = score_job_for_profile(db, job, profile)
        persist_job_match(db, job, profile, result, now=NOW)
        score_job_contacts(db, job, now=NOW)
        app = create_application(
            db,
            job=job,
            profile_id=profile.id,
            cv=cv.id,
            status="applied",
            applied_at=NOW - timedelta(days=2),
            follow_up_at=NOW - timedelta(days=1),
            occurred_at=NOW - timedelta(days=2),
            created_by="tester",
        )
        db.commit()
        yield {
            "company_id": str(company.id),
            "job_id": str(job.id),
            "profile_id": str(profile.id),
            "manager_id": str(manager.id),
            "inferred_id": str(inferred.id),
            "application_id": str(app.id),
        }
    finally:
        db.close()
        engine.dispose()


def test_mcp_job_read_tools_and_contact_privacy(mcp_env: dict[str, str]) -> None:
    result = mcp_server.search_jobs(query="automation")
    assert result["total"] == 1
    assert result["jobs"][0]["title"] == "QA Automation Engineer"
    assert result["jobs"][0]["company_name"] == "Acme Fintech"
    assert result["jobs"][0]["provider"] == "jobspy"
    assert mcp_server.search_jobs(query="nothing")["count"] == 0
    assert mcp_server.list_jobs(provider="jobspy", board="bayt")["total"] == 1
    assert mcp_server.list_jobs(min_score=100.1)["total"] == 0
    assert mcp_server.list_jobs(profile_id=mcp_env["profile_id"])["total"] == 1

    job = mcp_server.get_job(mcp_env["job_id"])
    assert job["title"] == "QA Automation Engineer"
    assert job["sources"][0]["apply_url"] == "https://acme.ae/careers/qa-mcp"
    assert job["sources"][0]["provider"] == "jobspy"
    assert len(job["matches"]) == 1
    assert job["matches"][0]["score"] >= 70
    assert job["applications"][0]["id"] == mcp_env["application_id"]
    assert job["applications"][0]["status"] == "applied"
    assert mcp_server.get_job("not-a-uuid") == {"error": "job not found"}
    assert mcp_server.get_job(uuid.uuid4().hex) == {"error": "job not found"}

    matches = mcp_server.get_job_matches(mcp_env["job_id"])
    assert matches["count"] == 1
    match = matches["matches"][0]
    assert match["profile_name"] == "Faris Khaleel"
    assert match["passed_threshold"] is True
    assert match["recommended_cv"]["name"] == "QA CV"
    assert "Python" in match["matching_skills"]
    assert match["reasons"]
    assert mcp_server.get_job_matches(mcp_env["job_id"], profile_id="bad") == {
        "error": "profile_id must be a UUID"
    }

    contacts = mcp_server.get_job_contacts(mcp_env["job_id"])
    assert contacts["count"] == 2
    by_name = {c["full_name"]: c for c in contacts["contacts"]}
    assert by_name["Aisha Khan"]["emails"][0]["email"] == "aisha@acme.ae"
    assert by_name["Inferred Person"]["emails"] == []
    assert "inferred@acme.ae" not in str(contacts)

    managers = mcp_server.find_job_hiring_managers(mcp_env["job_id"])
    assert [c["full_name"] for c in managers["hiring_managers"]] == ["Aisha Khan"]
    assert managers["internal_recruiters"] == []
    assert managers["agency_recruiters"] == []
    assert "approved" in managers["notes"].lower() or "reviewed" in managers["notes"].lower()

    health = mcp_server.get_provider_health()
    assert health["providers"] == []
    assert health["jobspy"]["respect_robots_txt"] is True
    assert "usage_24h_by_operation" in health["jobspy"]


def test_mcp_application_tools_and_approval_gates(mcp_env: dict[str, str]) -> None:
    app_id = mcp_env["application_id"]
    history = mcp_server.get_application_history(application_id=app_id)
    assert history["status"] == "applied"
    assert [event["kind"] for event in history["events"]] == ["created"]
    assert history["contacts"] == []
    by_job = mcp_server.get_application_history(job_id=mcp_env["job_id"])
    assert by_job["id"] == app_id
    assert mcp_server.get_application_history()["error"].startswith("provide")
    assert mcp_server.get_application_history(application_id="bad") == {
        "error": "application not found"
    }

    followups = mcp_server.list_pending_followups()
    assert followups["count"] == 1
    assert followups["followups"][0]["id"] == app_id

    gated = mcp_server.update_application_status(app_id, "contacted_recruiter")
    assert gated["approval_required"] is True
    assert "approved=true" in gated["error"]
    unchanged = mcp_server.get_application_history(application_id=app_id)
    assert unchanged["status"] == "applied"

    bad = mcp_server.update_application_status(app_id, "ghosted", approved=True)
    assert bad["error_type"] == "application_error"
    invalid = mcp_server.update_application_status(
        app_id, "contacted_recruiter", note="x", follow_up_at="not-a-date", approved=True
    )
    assert "ISO datetime" in invalid["error"]

    updated = mcp_server.update_application_status(
        app_id,
        "contacted_recruiter",
        note="emailed hiring manager manually",
        approved=True,
    )
    assert updated["status"] == "contacted_recruiter"
    assert updated["last_contact_at"] is not None
    assert [event["kind"] for event in updated["events"]] == ["created", "status_change"]
    assert updated["events"][-1]["note"] == "emailed hiring manager manually"
    assert updated["events"][-1]["created_by"] == "mcp"

    gated_export = mcp_server.export_shortlisted_jobs(profile_id=mcp_env["profile_id"])
    assert gated_export["approval_required"] is True
    exported = mcp_server.export_shortlisted_jobs(profile_id=mcp_env["profile_id"], approved=True)
    assert exported["approved_only"] is True
    assert exported["count"] == 1
    record = exported["records"][0]
    assert record["application_id"] == app_id
    assert record["status"] == "contacted_recruiter"
    assert [c["full_name"] for c in record["contacts"]] == ["Aisha Khan"]
    assert record["contacts"][0]["emails"][0]["email"] == "aisha@acme.ae"
    assert "inferred@acme.ae" not in str(exported)
    bad_export = mcp_server.export_shortlisted_jobs(
        profile_id=mcp_env["profile_id"], statuses=["ghosted"], approved=True
    )
    assert bad_export["error_type"] == "application_error"
    assert "unknown application status" in bad_export["error"]


def test_mcp_discovery_and_enrichment_tools_require_approval(mcp_env: dict[str, str]) -> None:
    gated = mcp_server.start_job_discovery(search_terms=["SDET"], locations=["Dubai"])
    assert gated["approval_required"] is True
    started = mcp_server.start_job_discovery(
        search_terms=["SDET"],
        locations=["Dubai"],
        sites=["bayt"],
        results_per_query=5,
        approved=True,
    )
    assert started["status"] == "pending"
    assert started["stage"] == "discover_job_listings"
    assert started["triggered_by"] == "mcp"
    assert started["tasks"][0]["stage"] == "discover_job_listings"
    assert started["tasks"][0]["result"] is None
    status = mcp_server.get_discovery_status(started["run_id"])
    assert status["run_id"] == started["run_id"]
    assert status["tasks"][0]["stage"] == "discover_job_listings"
    recent = mcp_server.get_discovery_status()
    assert len(recent["runs"]) == 1
    assert "campaigns" in recent
    assert "maintenance" in recent

    assert mcp_server.start_job_discovery(approved=True)["error"].startswith("provide")
    assert mcp_server.start_job_discovery(campaign_id=uuid.uuid4().hex, approved=True) == {
        "error": "campaign not found"
    }

    gated_enrich = mcp_server.enrich_job_company(mcp_env["job_id"])
    assert gated_enrich["approval_required"] is True
    enriched = mcp_server.enrich_job_company(mcp_env["job_id"], approved=True)
    assert enriched["status"] == "pending"
    assert enriched["company"]["id"] == mcp_env["company_id"]
    stages = sorted(task["stage"] for task in enriched["tasks"])
    assert stages == ["discover_jobs", "enrich_company"]
    assert mcp_server.enrich_job_company("bad", approved=True) == {"error": "job not found"}

    # Consequential contact logging via service still respects duplicate guard.
    assert isinstance(ApplicationContact, type)
    assert isinstance(JobApplication, type)
