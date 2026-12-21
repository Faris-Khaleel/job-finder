from __future__ import annotations

import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import get_db
from app.config import Settings
from app.main import app
from app.models import (
    AnswerBankEntry,
    CandidateCV,
    CandidateProfile,
    Company,
    ContactMethod,
    EmailAccount,
    EmailClassification,
    EmailMessage,
    EmailThread,
    Interview,
    JobApplication,
    JobContact,
    JobMatch,
    JobOpening,
    Person,
    Secret,
)
from app.services.answer_bank import upsert_answer
from app.services.api_keys import create_api_key

NOW = datetime.now(UTC)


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
    import socket

    def fake_getaddrinfo(host, port, *args, **kwargs):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", port or 0))]

    monkeypatch.setattr("app.services.safety.socket.getaddrinfo", fake_getaddrinfo)


def _letters() -> str:
    return "".join(chr(97 + int(c, 16)) for c in uuid.uuid4().hex[:5])


def _seed(db: Session) -> dict:
    suffix = _letters()
    company = Company(
        name=f"Acme Fintech {suffix}",
        normalized_name=f"acme fintech {suffix}",
        domain=f"acme-{suffix}.ae",
        website_url=f"https://acme-{suffix}.ae",
        review_status="approved",
        automation_allowed=False,
    )
    db.add(company)
    db.flush()
    profile = CandidateProfile(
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
        is_active=True,
    )
    db.add(profile)
    db.flush()
    cv = CandidateCV(
        profile_id=profile.id,
        name="Faris Khaleel — Base CV",
        is_default=True,
        is_active=True,
        content_md=(
            "# Faris Khaleel\n\n## Summary\n\nQA automation engineer with 6 years using "
            "Python and Playwright.\n\n## Work Experience\n\n- Built API tests with Python.\n"
        ),
        skills=["Python", "Playwright", "REST API testing", "CI/CD"],
    )
    db.add(cv)
    db.flush()
    job = JobOpening(
        company_id=company.id,
        title="QA Automation Engineer",
        location="Dubai, United Arab Emirates",
        location_city="Dubai",
        location_country="United Arab Emirates",
        url=f"https://boards.greenhouse.io/acme/jobs/{suffix}",
        provider="greenhouse",
        board="acme",
        external_id=f"qa-{suffix}",
        description=(
            "Own API and UI automation using Python, Playwright and CI/CD. "
            "Send your CV to jobs@acme.ae. Hybrid role in Dubai. Fluency in English is required."
        ),
        workplace_type="hybrid",
        employment_type="full-time",
        skills=["Python", "Playwright", "REST API testing"],
        is_active=True,
        status="open",
        last_seen_at=NOW,
        last_verified_at=NOW,
    )
    db.add(job)
    db.flush()
    db.add(
        JobMatch(
            job_id=job.id,
            profile_id=profile.id,
            score=92.0,
            threshold=60.0,
            passed_threshold=True,
            scoring_version="weighted-v2",
            eligibility_status="eligible",
            eligibility_reasons=[],
            explanation={
                "version": "weighted-v2",
                "eligibility": {"status": "eligible", "rules": []},
            },
            disqualifiers=[],
            reasons=[],
            scored_at=NOW,
            qualified_at=NOW,
        )
    )
    db.flush()
    application = JobApplication(
        job_id=job.id,
        profile_id=profile.id,
        approval_status="awaiting_approval",
        status="discovered",
        submission_status="none",
    )
    db.add(application)
    db.flush()
    values = {
        "full_name": profile.name,
        "email": "faris@example.com",
        "phone": "+971500000000",
        "work_authorization": "Authorized to work in the UAE.",
        "requires_sponsorship": "No",
        "notice_period": "30 days",
        "languages": "English",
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
    db.commit()
    return {
        "company": company,
        "profile": profile,
        "cv": cv,
        "job": job,
        "application": application,
    }


def test_answer_bank_cv_company_permission_and_package_flow(
    client: TestClient, db: Session
) -> None:
    seed = _seed(db)
    profile = seed["profile"]
    company = seed["company"]
    application = seed["application"]

    created = client.post(
        "/api/answer-bank",
        json={
            "profile_id": str(profile.id),
            "key": "salary_expectation",
            "question": "Expected salary?",
            "answer_text": "25000 AED monthly",
            "is_sensitive": True,
            "approve": True,
            "actor_id": "faris",
        },
    )
    assert created.status_code == 201, created.text
    entry = created.json()
    assert entry["is_sensitive"] is True
    assert entry["answer_text"] is None
    assert "25000" not in str(entry)
    assert entry["approved"] is True
    assert db.get(AnswerBankEntry, uuid.UUID(entry["id"])) is not None

    listed = client.get(f"/api/answer-bank?profile_id={profile.id}")
    assert listed.status_code == 200
    assert all(item["key"] for item in listed.json())
    assert not any(item.get("answer_text") and "25000" in str(item) for item in listed.json())

    patched = client.patch(
        f"/api/answer-bank/{entry['id']}",
        json={"notes": "operator verified", "actor_id": "faris"},
    )
    assert patched.status_code == 200
    assert patched.json()["notes"] == "operator verified"
    approved = client.post(f"/api/answer-bank/{entry['id']}/approve", json={"actor_id": "faris"})
    assert approved.status_code == 200 and approved.json()["approved"] is True
    removed = client.delete(f"/api/answer-bank/{entry['id']}")
    assert removed.status_code == 204
    db.expire_all()
    assert db.get(AnswerBankEntry, uuid.UUID(entry["id"])).active is False

    cv_id = str(seed["cv"].id)
    approved_cv = client.post(
        f"/api/candidate-cvs/{cv_id}/approve",
        json={"approved": True, "role_family": "qa", "variant_key": "qa-v1", "actor_id": "faris"},
    )
    assert approved_cv.status_code == 200, approved_cv.text
    assert approved_cv.json()["approved_for_autopilot"] is True
    preview = client.get(f"/api/candidate-cvs/{cv_id}/preview")
    assert preview.status_code == 200 and preview.json()["content_md"]

    permission = client.post(
        f"/api/companies/{company.id}/automation-permission",
        json={"allowed": True, "actor_id": "faris"},
    )
    assert permission.status_code == 200
    assert permission.json()["automation_allowed"] is True
    assert permission.json()["automation_allowed_by"] == "faris"
    denied = client.post(
        f"/api/companies/{company.id}/automation-permission",
        json={"allowed": False, "reason": "no permission", "actor_id": "faris"},
    )
    assert denied.status_code == 200
    assert denied.json()["automation_allowed"] is False
    assert denied.json()["automation_block_reason"] == "no permission"
    client.post(
        f"/api/companies/{company.id}/automation-permission",
        json={"allowed": True, "actor_id": "faris"},
    )

    app_id = str(application.id)
    package_resp = client.post(
        f"/api/applications/{app_id}/package",
        json={"actor_id": "faris"},
    )
    assert package_resp.status_code == 201, package_resp.text
    package = package_resp.json()
    assert package["version"] == 1
    assert package["fact_check"]["passed"] is True
    assert package["status"] == "draft"
    package_id = package["id"]

    fetched = client.get(f"/api/applications/{app_id}/package")
    assert fetched.status_code == 200 and fetched.json()["id"] == package_id

    edited = client.patch(
        f"/api/applications/{app_id}/package",
        json={
            "cover_letter_md": (
                "Dear Hiring Team,\n\nI am applying for the QA Automation Engineer role at "
                "Acme Fintech. I have 6 years of experience with Python and Playwright.\n\n"
                f"Sincerely,\n{profile.name}"
            ),
            "actor_id": "faris",
        },
    )
    assert edited.status_code == 200, edited.text
    assert edited.json()["version"] == 2
    assert edited.json()["content_hash"] != package["content_hash"]

    approved_pkg = client.post(
        f"/api/applications/{app_id}/approve",
        json={"package_id": edited.json()["id"], "actor_id": "faris"},
    )
    assert approved_pkg.status_code == 200, approved_pkg.text
    assert approved_pkg.json()["status"] == "approved"
    detail = client.get(f"/api/applications/{app_id}").json()
    assert detail["approval_status"] == "approved"
    assert detail["decision_locked"] is True
    assert detail["approved_package_id"] == edited.json()["id"]

    submission = client.get(f"/api/applications/{app_id}/submission")
    assert submission.status_code == 200
    sub = submission.json()
    assert sub["submission_status"] == "ready"
    assert sub["package"]["id"] == edited.json()["id"]
    assert sub["approved_package_id"] == edited.json()["id"]

    # Manual channel -> manual handoff, then operator confirmation.
    manual = client.post(
        f"/api/applications/{app_id}/submit",
        json={"channel": "manual", "mode": "approval", "actor_id": "faris"},
    )
    assert manual.status_code == 200, manual.text
    assert manual.json()["state"] == "manual_handoff"
    assert manual.json()["manual_handoff_instructions"]
    confirmed = client.post(
        f"/api/applications/{app_id}/manual-handoff/confirm",
        json={
            "confirmation_ref": "manual-ref-1",
            "note": "submitted manually",
            "actor_id": "faris",
        },
    )
    assert confirmed.status_code == 200, confirmed.text
    assert confirmed.json()["state"] == "succeeded"
    assert confirmed.json()["submission_status"] == "submitted"
    audit = client.get("/api/audit-events?entity_id=" + app_id).json()
    actions = {event["action"] for event in audit}
    assert "application.package.generated" in actions
    assert "application.package.approved" in actions
    assert "application.manual_handoff.confirmed" in actions

    # Withdraw on another application.
    job = seed["job"]
    other_job = JobOpening(
        company_id=company.id,
        title="SDET",
        location="Dubai, United Arab Emirates",
        location_city="Dubai",
        location_country="United Arab Emirates",
        url=f"https://boards.greenhouse.io/acme/jobs/other-{_letters()}",
        provider="greenhouse",
        external_id=f"other-{_letters()}",
        description="SDET role with Python.",
        is_active=True,
        status="open",
        last_seen_at=NOW,
        last_verified_at=NOW,
    )
    db.add(other_job)
    db.flush()
    other_app = JobApplication(
        job_id=other_job.id,
        profile_id=profile.id,
        approval_status="approved",
        status="ready_to_apply",
        submission_status="ready",
    )
    db.add(other_app)
    db.commit()
    withdrawn = client.post(
        f"/api/applications/{other_app.id}/withdraw",
        json={"reason": "no longer interested", "actor_id": "faris"},
    )
    assert withdrawn.status_code == 200
    assert withdrawn.json()["state"] == "withdrawn"
    assert job.id


def test_secrets_api_keys_and_scopes(client: TestClient, db: Session) -> None:
    created_secret = client.post(
        "/api/secrets",
        json={
            "name": "smtp:test",
            "kind": "email_smtp",
            "value": {"host": "smtp.x", "password": "pw"},
        },
    )
    assert created_secret.status_code == 201, created_secret.text
    secret_payload = created_secret.json()
    assert "pw" not in str(secret_payload)
    assert "value" not in secret_payload and "ciphertext" not in secret_payload
    listed = client.get("/api/secrets")
    assert listed.status_code == 200 and len(listed.json()) == 1
    deleted = client.delete(f"/api/secrets/{secret_payload['id']}")
    assert deleted.status_code == 204

    # Local-dev mode (no env ADMIN_API_KEY) allows key management.
    key_resp = client.post(
        "/api/api-keys",
        json={
            "name": "autopilot-key",
            "scopes": ["applications:submit", "email:send"],
            "actor_id": "faris",
        },
    )
    assert key_resp.status_code == 201, key_resp.text
    key_data = key_resp.json()
    assert key_data["key"].startswith("lf_")
    assert key_data["scopes"] == ["applications:submit", "email:send"]
    # Listing later never returns plaintext.
    keys = client.get("/api/api-keys").json()
    assert all("key" not in item for item in keys)
    revoke = client.delete(f"/api/api-keys/{key_data['id']}")
    assert revoke.status_code == 200 and revoke.json()["revoked_at"]

    # With an env bootstrap key, scoped DB keys are enforced.
    from app.api import deps

    def override_settings():
        return Settings(_env_file=None, admin_api_key="bootstrap-secret")

    original = deps.get_settings
    deps.get_settings = override_settings
    try:
        row, token = create_api_key(db, name="limited", scopes=["secrets:manage"], actor_id="faris")
        db.commit()
        assert client.get("/api/secrets").status_code == 401
        assert client.get("/api/secrets", headers={"X-API-Key": "wrong-key"}).status_code == 401
        # Limited key can list secrets but cannot manage API keys.
        allowed = client.get("/api/secrets", headers={"X-API-Key": token})
        assert allowed.status_code == 200
        forbidden = client.get("/api/api-keys", headers={"X-API-Key": token})
        assert forbidden.status_code == 403
        # Bootstrap key has full access.
        bootstrap = client.get("/api/api-keys", headers={"X-API-Key": "bootstrap-secret"})
        assert bootstrap.status_code == 200
        assert any(item["id"] == str(row.id) for item in bootstrap.json())
    finally:
        deps.get_settings = original
        db.expire_all()


def test_email_account_thread_reply_and_outreach_routes(client: TestClient, db: Session) -> None:
    seed = _seed(db)
    company = seed["company"]
    application = seed["application"]

    connected = client.post(
        "/api/email/accounts/connect",
        json={
            "provider": "imap",
            "email_address": f"me-{_letters()}@example.com",
            "config": {
                "host": "imap.example.com",
                "port": 993,
                "username": "me@example.com",
                "password": "imap-secret",
                "smtp_host": "smtp.example.com",
                "smtp_port": 587,
            },
            "actor_id": "faris",
        },
    )
    assert connected.status_code == 201, connected.text
    account = connected.json()
    assert account["provider"] == "imap"
    assert "imap-secret" not in str(account)
    accounts = client.get("/api/email/accounts")
    assert accounts.status_code == 200 and len(accounts.json()) >= 1

    account_row = db.get(EmailAccount, uuid.UUID(account["id"]))
    assert account_row is not None
    # Manually seed a thread/message linked to the application.
    thread = EmailThread(
        account_id=account_row.id,
        provider_thread_id="route-thread",
        subject="Following up on your application",
        participants=["recruiter@acme.ae"],
        application_id=application.id,
        classification="recruiter_reply",
        classification_status="suggested",
        link_status="linked",
        needs_reply=True,
        last_message_at=NOW,
    )
    db.add(thread)
    db.flush()
    message = EmailMessage(
        thread_id=thread.id,
        provider_message_id=f"msg-{_letters()}",
        direction="inbound",
        from_address="recruiter@acme.ae",
        to_addresses=[account_row.email_address],
        subject="Following up on your application",
        snippet="A recruiter is reaching out.",
        body_text="A recruiter is reaching out about your profile.",
        received_at=NOW,
        content_hash="abc",
    )
    db.add(message)
    db.flush()
    db.add(
        EmailClassification(
            message_id=message.id,
            category="recruiter_reply",
            confidence=0.8,
            evidence={"matches": []},
            method="rules",
            status="suggested",
        )
    )
    db.commit()

    listed = client.get("/api/emails?needs_reply=true")
    assert listed.status_code == 200
    assert any(item["id"] == str(thread.id) for item in listed.json())
    detail = client.get(f"/api/emails/{thread.id}")
    assert detail.status_code == 200
    assert detail.json()["messages"][0]["classification"]["category"] == "recruiter_reply"

    classified = client.post(
        f"/api/emails/{thread.id}/classify",
        json={"category": "information_request", "actor_id": "faris"},
    )
    assert classified.status_code == 200
    assert classified.json()["classification_status"] == "overridden"
    assert classified.json()["classification"] == "information_request"

    draft = client.post(
        f"/api/emails/{thread.id}/draft-reply",
        json={"actor_id": "faris"},
    )
    assert draft.status_code == 201, draft.text
    draft_body = draft.json()
    assert draft_body["status"] == "draft"
    assert draft_body["fact_check"]["passed"] is True
    approved = client.post(
        f"/api/email-drafts/{draft_body['id']}/approve", json={"actor_id": "faris"}
    )
    assert approved.status_code == 200 and approved.json()["status"] == "approved"
    # Sending is disabled by policy -> 409, and never calls the network.
    sent = client.post(f"/api/email-drafts/{draft_body['id']}/send", json={"actor_id": "faris"})
    assert sent.status_code == 409
    assert "disabled by policy" in sent.json()["detail"]
    discarded = client.post(
        f"/api/email-drafts/{draft_body['id']}/discard", json={"actor_id": "faris"}
    )
    assert discarded.status_code == 200 and discarded.json()["status"] == "discarded"

    linked = client.post(
        f"/api/emails/{thread.id}/link",
        json={"application_id": str(application.id), "actor_id": "faris"},
    )
    assert linked.status_code == 200 and linked.json()["link_status"] == "confirmed"

    # Outreach draft creation/approval; sending disabled by policy blocks.
    manager = Person(
        full_name="Aisha Khan",
        normalized_name="aisha khan",
        current_title="QA Engineering Manager",
        current_company_id=company.id,
        department="quality_assurance",
        seniority="manager",
        review_status="approved",
        outreach_status="approved",
        confidence=0.9,
    )
    db.add(manager)
    db.flush()
    db.add(
        ContactMethod(
            person_id=manager.id,
            type="email",
            value=f"aisha@{company.domain}",
            normalized_value=f"aisha@{company.domain}",
            classification="publicly_published",
            provider="careers_page",
            confidence=0.9,
            is_public=True,
        )
    )
    db.add(
        JobContact(
            job_id=seed["job"].id,
            person_id=manager.id,
            role_type="hiring_manager",
            relevance_score=91.0,
            confidence=0.9,
            reasons=["hiring manager"],
            status="ranked",
            scored_at=NOW,
        )
    )
    db.commit()
    outreach = client.post(f"/api/applications/{application.id}/outreach-drafts", json={})
    assert outreach.status_code == 201, outreach.text
    contact = outreach.json()[0]
    assert contact["status"] == "planned"
    approved_outreach = client.post(
        f"/api/outreach/{contact['id']}/approve", json={"actor_id": "faris"}
    )
    assert approved_outreach.status_code == 200
    assert approved_outreach.json()["approved_by"] == "faris"
    send_outreach = client.post(f"/api/outreach/{contact['id']}/send", json={"actor_id": "faris"})
    assert send_outreach.status_code == 409
    assert "disabled by policy" in send_outreach.json()["detail"]
    listed_outreach = client.get(f"/api/applications/{application.id}/outreach")
    assert listed_outreach.status_code == 200
    assert len(listed_outreach.json()) == 1

    deleted = client.delete(f"/api/email/accounts/{account['id']}")
    assert deleted.status_code == 204
    assert client.get("/api/email/accounts").json() == []
    assert db.get(EmailAccount, uuid.UUID(account["id"])) is None
    assert db.scalar(select(Secret).where(Secret.name.like("email:%"))) is None


def test_interviews_and_daily_summary_routes(client: TestClient, db: Session) -> None:
    seed = _seed(db)
    application = seed["application"]
    start = datetime(2026, 12, 22, 11, 0, tzinfo=UTC)
    created = client.post(
        "/api/interviews",
        json={
            "application_id": str(application.id),
            "round_name": "Technical interview",
            "kind": "video",
            "starts_at": start.isoformat(),
            "ends_at": (start + timedelta(hours=1)).isoformat(),
            "timezone": "Asia/Dubai",
            "location": "Zoom",
            "meeting_url": "https://zoom.example/job",
            "actor_id": "faris",
        },
    )
    assert created.status_code == 201, created.text
    interview = created.json()
    assert interview["confirmed_by_human"] is True
    assert interview["timezone"] == "Asia/Dubai"
    listed = client.get("/api/interviews?month=2026-12")
    assert listed.status_code == 200 and any(
        item["id"] == interview["id"] for item in listed.json()
    )
    assert client.get("/api/interviews?month=2026-13").status_code == 422
    ics = client.get(f"/api/interviews/{interview['id']}.ics")
    assert ics.status_code == 200
    assert "BEGIN:VEVENT" in ics.text and "Technical interview" in ics.text
    assert ics.headers["content-type"].startswith("text/calendar")
    patched = client.patch(
        f"/api/interviews/{interview['id']}",
        json={"status": "completed", "notes": "Went well", "actor_id": "faris"},
    )
    assert patched.status_code == 200 and patched.json()["status"] == "completed"
    assert db.get(Interview, uuid.UUID(interview["id"])).status == "completed"

    generated = client.post("/api/daily-summaries/generate?summary_date=2026-12-21")
    assert generated.status_code == 201, generated.text
    assert generated.json()["summary_date"] == "2026-12-21"
    summaries = client.get("/api/daily-summaries")
    assert summaries.status_code == 200
    assert any(item["summary_date"] == "2026-12-21" for item in summaries.json())
