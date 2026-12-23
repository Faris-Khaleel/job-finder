from __future__ import annotations

import uuid
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import get_db
from app.main import app
from app.models import AnswerBankEntry, CandidateProfile
from app.services.answer_bank import entry_value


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


def _profile(db: Session) -> CandidateProfile:
    profile = CandidateProfile(name="Faris Khaleel", application_mode="approval")
    db.add(profile)
    db.commit()
    db.refresh(profile)
    return profile


def _field(payload: dict, key: str) -> dict:
    for section in payload["sections"]:
        for field in section["fields"]:
            if field["key"] == key:
                return field
    raise AssertionError(f"field {key} missing from application profile payload")


def test_application_profile_catalog_and_encrypted_save(
    client: TestClient, db: Session
) -> None:
    profile = _profile(db)

    listed = client.get(f"/api/application-profile?profile_id={profile.id}")
    assert listed.status_code == 200, listed.text
    payload = listed.json()
    assert payload["profile_id"] == str(profile.id)
    assert payload["total_count"] >= 20
    assert payload["answered_count"] == 0
    sections = {section["id"] for section in payload["sections"]}
    assert {"personal", "contact", "eligibility", "compensation", "experience"} <= sections

    java = _field(payload, "java_automation_years")
    assert java["input"] == "select"
    assert java["options"] == ["0-3", "3-5", "5+"]
    assert java["has_answer"] is False
    assert java["asked_in"]
    assert any(
        item["key"] == "java_automation_years"
        for item in payload["pending_catalog_questions"]
    )

    saved = client.patch(
        "/api/application-profile",
        json={
            "profile_id": str(profile.id),
            "actor_id": "operator",
            "answers": {
                "title": "Mr.",
                "nationality": "Jordan",
                "date_of_birth": "1999-07-09",
                "ai_qa_task_breakdown": [
                    "Test case and test data generation",
                    "Defect analysis, log parsing, or root-cause triage",
                ],
                "playwright_automation_years": "",
            },
        },
    )
    assert saved.status_code == 200, saved.text
    updated = saved.json()
    assert set(updated["saved_keys"]) == {
        "title",
        "nationality",
        "date_of_birth",
        "ai_qa_task_breakdown",
    }
    assert _field(updated, "title")["answer_text"] == "Mr."
    nationality = _field(updated, "nationality")
    assert nationality["has_answer"] is True
    assert nationality["approved"] is True
    assert nationality["sensitive"] is True
    assert nationality["answer_text"] is None
    assert '"answer_text": "Jordan"' not in saved.text
    assert "1999-07-09" not in saved.text
    assert _field(updated, "playwright_automation_years")["has_answer"] is False
    multi = _field(updated, "ai_qa_task_breakdown")
    assert multi["answer_text"] == (
        "Test case and test data generation; Defect analysis, log parsing, or root-cause triage"
    )

    entries = {
        entry.key: entry
        for entry in db.scalars(
            select(AnswerBankEntry).where(AnswerBankEntry.profile_id == profile.id)
        ).all()
    }
    assert entries["nationality"].is_sensitive is True
    assert entries["nationality"].answer_text is None
    assert entries["nationality"].encrypted_answer
    assert entry_value(entries["nationality"]) == "Jordan"
    assert entries["date_of_birth"].is_sensitive is True
    assert entry_value(entries["date_of_birth"]) == "1999-07-09"
    assert entries["title"].is_sensitive is False
    assert entries["title"].approved_at is not None
    assert "playwright_automation_years" not in entries

    version_before = entries["nationality"].version
    unchanged = client.patch(
        "/api/application-profile",
        json={
            "profile_id": str(profile.id),
            "answers": {"nationality": "Jordan", "title": "Mr."},
        },
    )
    assert unchanged.status_code == 200, unchanged.text
    assert unchanged.json()["saved_keys"] == []
    db.expire_all()
    entry = db.scalar(
        select(AnswerBankEntry).where(
            AnswerBankEntry.profile_id == profile.id,
            AnswerBankEntry.key == "nationality",
        )
    )
    assert entry.version == version_before

    unknown = client.patch(
        "/api/application-profile",
        json={"profile_id": str(profile.id), "answers": {"not_a_catalog_field": "x"}},
    )
    assert unknown.status_code == 422
    assert "unknown application profile field" in unknown.text


def test_application_profile_defaults_to_first_profile(client: TestClient, db: Session) -> None:
    profile = _profile(db)
    result = client.get("/api/application-profile")
    assert result.status_code == 200
    assert result.json()["profile_id"] == str(profile.id)
    missing = client.get(f"/api/application-profile?profile_id={uuid.uuid4()}")
    assert missing.status_code == 404
