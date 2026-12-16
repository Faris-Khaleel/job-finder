from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import get_db
from app.main import app
from app.models import Company, ContactMethod, JobContact, JobOpening, Person


@pytest.fixture()
def client(db: Session) -> Iterator[TestClient]:
    def override_get_db() -> Iterator[Session]:
        yield db

    app.dependency_overrides[get_db] = override_get_db
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()


def _seed(db: Session) -> dict[str, str]:
    company = Company(
        name="Acme Fintech",
        normalized_name="acme fintech",
        domain="acme.ae",
        website_url="https://acme.ae",
        industry="Fintech",
        hq_city="Dubai",
        hq_country="United Arab Emirates",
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
        url="https://www.bayt.com/en/uae/jobs/qa-123/",
        source="jobspy:bayt",
        provider="jobspy",
        board="bayt",
        external_id="qa-123",
        description="Python Playwright API test automation with CI/CD.",
        workplace_type="hybrid",
        employment_type="full-time",
        seniority="Mid-Senior level",
        salary_min=25000.0,
        salary_max=30000.0,
        salary_currency="AED",
        salary_interval="monthly",
        skills=["Python", "Playwright", "REST API testing"],
        experience_range="3-5 years",
        posted_at=datetime(2026, 12, 16, tzinfo=UTC),
        last_seen_at=datetime.now(UTC),
        is_active=True,
    )
    db.add(job)
    db.flush()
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
    db.commit()
    return {
        "company_id": str(company.id),
        "job_id": str(job.id),
        "manager_id": str(manager.id),
        "inferred_id": str(inferred.id),
    }


def _profile(client: TestClient) -> dict:
    response = client.post(
        "/api/candidate-profiles",
        json={
            "name": "Faris Khaleel",
            "summary": "QA automation engineer working on Python, Playwright and API tests.",
            "current_title": "QA Automation Engineer",
            "years_experience": 5,
            "target_titles": ["QA Automation Engineer", "SDET"],
            "target_locations": ["Dubai", "Abu Dhabi"],
            "target_countries": ["United Arab Emirates"],
            "work_modes": ["hybrid", "remote", "onsite"],
            "skills": ["Python", "Playwright", "API Testing", "CI/CD"],
            "salary_min": 20000,
            "salary_currency": "AED",
            "salary_period": "monthly",
        },
    )
    assert response.status_code == 201, response.text
    profile = response.json()
    cv = client.post(
        f"/api/candidate-profiles/{profile['id']}/cvs",
        json={
            "name": "Faris QA CV",
            "version": "v3",
            "target_roles": ["QA Automation Engineer"],
            "keywords": ["Playwright", "Python"],
            "skills": ["Python", "Playwright"],
            "is_default": True,
        },
    )
    assert cv.status_code == 201, cv.text
    profile["cvs"] = [cv.json()]
    return profile


def test_job_listing_scoring_and_contacts_api(client: TestClient, db: Session) -> None:
    seeded = _seed(db)
    profile = _profile(client)

    assert (
        client.post(
            "/api/candidate-profiles",
            json={"name": "Faris Khaleel"},
        ).status_code
        == 409
    )
    listing = client.get("/api/candidate-profiles")
    assert listing.status_code == 200
    assert listing.json()[0]["name"] == "Faris Khaleel"
    assert listing.json()[0]["cvs"][0]["version"] == "v3"
    patched = client.patch(
        f"/api/candidate-profiles/{profile['id']}", json={"notes": "Primary QA profile"}
    )
    assert patched.status_code == 200
    assert patched.json()["notes"] == "Primary QA profile"
    assert (
        client.get("/api/candidate-profiles/00000000-0000-0000-0000-000000000000").status_code
        == 404
    )

    jobs = client.get("/api/jobs")
    assert jobs.status_code == 200
    body = jobs.json()
    assert body["total"] == 1
    assert body["items"][0]["title"] == "QA Automation Engineer"
    assert body["items"][0]["company_name"] == "Acme Fintech"
    assert body["items"][0]["provider"] == "jobspy"
    assert body["items"][0]["board"] == "bayt"
    assert body["items"][0]["skills"] == ["Python", "Playwright", "REST API testing"]
    assert client.get("/api/jobs", params={"q": "no-such-role"}).json()["total"] == 0
    assert client.get("/api/jobs", params={"q": "automation", "city": "Dubai"}).json()["total"] == 1
    assert (
        client.get("/api/jobs", params={"provider": "jobspy", "board": "bayt"}).json()["total"] == 1
    )
    assert client.get("/api/jobs", params={"active": "false"}).json()["total"] == 0
    assert client.get("/api/jobs", params={"min_score": 99}).json()["total"] == 0
    assert client.get("/api/jobs", params={"active": "all"}).json()["total"] == 1

    detail = client.get(f"/api/jobs/{seeded['job_id']}")
    assert detail.status_code == 200
    detail_body = detail.json()
    assert detail_body["description"].startswith("Python Playwright")
    assert detail_body["sources"] == []
    assert detail_body["matches"] == []
    assert detail_body["contacts"] == []
    assert detail_body["applications"] == []
    assert client.get("/api/jobs/00000000-0000-0000-0000-000000000000").status_code == 404

    scored = client.post(f"/api/jobs/{seeded['job_id']}/score", json={})
    assert scored.status_code == 200, scored.text
    matches = scored.json()
    assert len(matches) == 1
    assert matches[0]["profile_id"] == profile["id"]
    assert matches[0]["score"] >= 70
    assert matches[0]["passed_threshold"] is True
    assert matches[0]["disqualified"] is False
    assert "Python" in matches[0]["matching_skills"]
    assert matches[0]["recommended_cv"]["name"] == "Faris QA CV"
    assert matches[0]["breakdown"]["components"]["title"]["score"] == 1.0
    assert "title:" in " ".join(matches[0]["reasons"])
    matches_api = client.get(
        f"/api/jobs/{seeded['job_id']}/matches", params={"profile_id": profile["id"]}
    )
    assert matches_api.status_code == 200
    assert len(matches_api.json()) == 1
    filtered_jobs = client.get("/api/jobs", params={"profile_id": profile["id"], "min_score": 70})
    assert filtered_jobs.json()["total"] == 1

    contacts = client.post(f"/api/jobs/{seeded['job_id']}/contacts/score")
    assert contacts.status_code == 200, contacts.text
    contact_rows = contacts.json()
    by_name = {row["full_name"]: row for row in contact_rows}
    assert set(by_name) == {"Aisha Khan", "Inferred Person"}
    assert by_name["Aisha Khan"]["role_type"] == "hiring_manager"
    assert by_name["Aisha Khan"]["emails"][0]["email"] == "aisha@acme.ae"
    assert by_name["Aisha Khan"]["approved_for_outreach"] is True
    # Inferred-only addresses must never be returned as contact emails.
    assert by_name["Inferred Person"]["emails"] == []
    assert by_name["Inferred Person"]["has_exportable_email"] is False
    assert all(
        email["email"] != "inferred@acme.ae" for row in contact_rows for email in row["emails"]
    )
    only_managers = client.get(
        f"/api/jobs/{seeded['job_id']}/contacts", params={"role": "hiring_manager"}
    )
    assert [row["full_name"] for row in only_managers.json()] == ["Aisha Khan"]
    job_detail = client.get(f"/api/jobs/{seeded['job_id']}").json()
    assert len(job_detail["matches"]) == 1
    assert job_detail["relevance_score"] == matches[0]["score"]
    assert len(db.scalars(select(JobContact)).all()) == 2

    overview = client.get("/api/overview").json()
    assert overview["jobs"] == 1
    assert overview["jobs_total"] == 1
    assert overview["jobs_scored"] == 1
    assert overview["jobs_high_match"] == 1
    assert overview["jobs_by_provider"] == {"jobspy": 1}
    assert overview["candidate_profiles"] == 1
    assert overview["applications"] == 0
    assert overview["followups_due"] == 0


def test_application_lifecycle_contacts_followups_and_export_api(
    client: TestClient, db: Session
) -> None:
    seeded = _seed(db)
    profile = _profile(client)
    job_id = seeded["job_id"]
    assert client.post(f"/api/jobs/{job_id}/score", json={}).status_code == 200
    assert client.post(f"/api/jobs/{job_id}/contacts/score").status_code == 200

    created = client.post(
        "/api/applications",
        json={
            "job_id": job_id,
            "profile_id": profile["id"],
            "status": "shortlisted",
            "notes": "Strong API fit",
        },
    )
    assert created.status_code == 201, created.text
    app = created.json()
    app_id = app["id"]
    assert app["status"] == "shortlisted"
    assert app["job_title"] == "QA Automation Engineer"
    assert app["company_name"] == "Acme Fintech"
    assert app["cv"]["name"] == "Faris QA CV"
    assert app["match"]["score"] >= 70
    assert [event["kind"] for event in app["events"]] == ["created"]
    assert app["contacts"] == []

    duplicate = client.post("/api/applications", json={"job_id": job_id})
    assert duplicate.status_code == 409
    invalid_status = client.post("/api/applications", json={"job_id": job_id, "status": "unknown"})
    assert invalid_status.status_code in {409, 422}

    listed = client.get("/api/applications", params={"status": "shortlisted"}).json()
    assert [item["id"] for item in listed] == [app_id]
    bad_transition = client.patch(f"/api/applications/{app_id}", json={"status": "offer_received"})
    assert bad_transition.status_code == 409
    applied = client.patch(
        f"/api/applications/{app_id}",
        json={
            "status": "applied",
            "note": "submitted via careers page",
            "follow_up_at": (datetime.now(UTC) - timedelta(days=1)).isoformat(),
        },
    )
    assert applied.status_code == 200, applied.text
    applied_body = applied.json()
    assert applied_body["status"] == "applied"
    assert applied_body["applied_at"] is not None
    assert len(applied_body["events"]) == 2
    assert applied_body["events"][-1]["note"] == "submitted via careers page"
    noted = client.patch(f"/api/applications/{app_id}", json={"notes": "Recruiter replied"})
    assert noted.status_code == 200
    assert noted.json()["notes"] == "Recruiter replied"

    followups = client.get("/api/applications/followups").json()
    assert [item["id"] for item in followups] == [app_id]
    maintenance = client.post("/api/maintenance")
    assert maintenance.status_code == 200, maintenance.text
    summary = maintenance.json()
    assert summary["followups_marked"] == 1
    assert summary["pending_followups"] == 1
    detail = client.get(f"/api/applications/{app_id}").json()
    assert detail["status"] == "follow_up_required"

    planned = client.post(
        f"/api/applications/{app_id}/contacts",
        json={"person_id": seeded["manager_id"], "channel": "email", "status": "planned"},
    )
    assert planned.status_code == 201, planned.text
    contact = planned.json()
    assert contact["status"] == "planned"
    assert contact["person_name"] == "Aisha Khan"
    duplicate_contact = client.post(
        f"/api/applications/{app_id}/contacts",
        json={"person_id": seeded["manager_id"], "channel": "email", "status": "planned"},
    )
    assert duplicate_contact.status_code == 409
    contacted = client.patch(
        f"/api/applications/contacts/{contact['id']}",
        json={"status": "contacted", "notes": "intro sent manually"},
    )
    assert contacted.status_code == 200, contacted.text
    assert contacted.json()["status"] == "contacted"
    assert contacted.json()["contacted_at"] is not None
    assert (
        client.patch(
            f"/api/applications/contacts/{contact['id']}", json={"status": "planned"}
        ).status_code
        == 409
    )
    refused = client.post(
        f"/api/applications/{app_id}/contacts",
        json={
            "person_id": seeded["inferred_id"],
            "channel": "email",
            "status": "contacted",
        },
    )
    assert refused.status_code == 403
    # A different channel for the same person remains a distinct contact.
    linkedin = client.post(
        f"/api/applications/{app_id}/contacts",
        json={"person_id": seeded["manager_id"], "channel": "linkedin", "status": "planned"},
    )
    assert linkedin.status_code == 201

    export = client.get("/api/applications/export", params={"profile_id": profile["id"]})
    assert export.status_code == 200, export.text
    export_body = export.json()
    assert export_body["approved_only"] is True
    assert export_body["count"] == 1
    record = export_body["records"][0]
    assert record["application_id"] == app_id
    assert record["status"] == "follow_up_required"
    assert [c["full_name"] for c in record["contacts"]] == ["Aisha Khan"]
    assert record["contacts"][0]["emails"][0]["email"] == "aisha@acme.ae"
    assert all(
        "inferred" not in email["email"] for c in record["contacts"] for email in c["emails"]
    )
    assert [c["channel"] for c in record["logged_contacts"]] == ["email", "linkedin"]

    # Suppression is enforced at read time for exports.
    suppress = client.post(
        "/api/suppressions",
        json={"type": "email", "value": "aisha@acme.ae", "reason": "opt out"},
    )
    assert suppress.status_code == 201
    after = client.get("/api/applications/export").json()
    assert after["count"] == 1
    assert after["records"][0]["contacts"] == []
    contacts_after = client.get(f"/api/jobs/{job_id}/contacts").json()
    aisha_after = next(row for row in contacts_after if row["full_name"] == "Aisha Khan")
    assert aisha_after["emails"] == []
    assert aisha_after["has_exportable_email"] is False
    assert client.get("/api/applications/export", params={"statuses": "ghosted"}).status_code == 422

    overview = client.get("/api/overview").json()
    assert overview["applications"] == 1
    assert overview["applications_active"] == 1
    assert overview["followups_due"] == 1


def test_campaign_job_fields_and_discover_jobs_endpoint(client: TestClient) -> None:
    created = client.post(
        "/api/campaigns",
        json={
            "name": "UAE QA & Engineering",
            "target_country": "United Arab Emirates",
            "target_cities": [
                "Dubai",
                "Abu Dhabi",
                "Sharjah",
                "Ajman",
                "Ras Al Khaimah",
                "UAE",
                "Remote UAE-eligible",
            ],
            "target_titles": [
                "QA Engineer",
                "QA Automation Engineer",
                "Software Test Engineer",
                "Senior QA Engineer",
                "SDET",
                "Software Development Engineer in Test",
                "Test Automation Engineer",
                "Quality Assurance Engineer",
                "Automation Engineer",
                "Software Engineer",
                "AI Engineer",
                "Python Developer",
                "Backend Engineer",
                "Full Stack Engineer",
            ],
            "job_boards": ["bayt"],
            "job_search_terms": ["QA Automation Engineer"],
            "jobs_per_query": 10,
            "job_age_hours": 24,
            "min_job_score": 60,
            "job_enrichment_enabled": False,
            "contact_discovery_enabled": True,
        },
    )
    assert created.status_code == 201, created.text
    campaign = created.json()
    assert campaign["job_boards"] == ["bayt"]
    assert campaign["job_search_terms"] == ["QA Automation Engineer"]
    assert campaign["jobs_per_query"] == 10
    assert campaign["job_age_hours"] == 24
    assert campaign["min_job_score"] == 60
    assert campaign["job_enrichment_enabled"] is False
    assert campaign["contact_discovery_enabled"] is True

    updated = client.patch(
        f"/api/campaigns/{campaign['id']}",
        json={"job_search_terms": ["SDET", "Python Developer"], "jobs_per_query": 5},
    )
    assert updated.status_code == 200
    assert updated.json()["job_search_terms"] == ["SDET", "Python Developer"]
    assert updated.json()["jobs_per_query"] == 5

    run = client.post(f"/api/campaigns/{campaign['id']}/discover-jobs")
    assert run.status_code == 202, run.text
    run_body = run.json()
    assert run_body["status"] == "pending"
    assert run_body["stage"] == "discover_job_listings"
    assert run_body["campaign_id"] == campaign["id"]
    detail = client.get(f"/api/runs/{run_body['id']}").json()
    assert detail["tasks"][0]["stage"] == "discover_job_listings"
    assert detail["tasks"][0]["status"] == "pending"
    # No jobs were discovered because no worker executed the run.
    assert client.get("/api/jobs").json()["total"] == 0
    assert client.get("/api/campaigns").status_code == 200
