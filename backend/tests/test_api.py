from __future__ import annotations

from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.api.deps import get_db
from app.main import app
from app.models import Company, ContactMethod, Person


@pytest.fixture()
def client(db: Session) -> Iterator[TestClient]:
    def override_get_db() -> Iterator[Session]:
        yield db

    app.dependency_overrides[get_db] = override_get_db
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()


@pytest.fixture()
def seeded(db: Session) -> dict[str, str]:
    company = Company(
        name="Tabby",
        normalized_name="tabby",
        domain="tabby.ai",
        industry="Fintech",
        hq_city="Dubai",
        hq_country="United Arab Emirates",
        confidence=0.9,
        review_status="approved",
    )
    db.add(company)
    db.flush()
    person = Person(
        full_name="Sara Amjad",
        normalized_name="sara amjad",
        current_company_id=company.id,
        current_title="Senior QA Engineer",
        department="quality_assurance",
        seniority="senior_ic",
        relevance_score=78.5,
        confidence=0.8,
        review_status="approved",
        outreach_status="approved",
    )
    db.add(person)
    db.flush()
    db.add(
        ContactMethod(
            person_id=person.id,
            type="email",
            value="sara@tabby.ai",
            normalized_value="sara@tabby.ai",
            classification="domain_validated",
            is_public=True,
        )
    )
    db.commit()
    return {"company_id": str(company.id), "person_id": str(person.id)}


def test_health(client: TestClient) -> None:
    response = client.get("/api/health")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert "database" in body


def test_overview_returns_counts(client: TestClient, seeded: dict[str, str]) -> None:
    response = client.get("/api/overview")
    assert response.status_code == 200
    body = response.json()
    assert body["companies"] == 1
    assert body["people"] == 1
    assert body["contacts"] == 1
    # domain_validated is not verified: only a provider or SMTP acceptance counts.
    assert body["contacts_verified"] == 0
    assert body["email_classifications"] == {"domain_validated": 1}


def test_companies_list_supports_query(client: TestClient, seeded: dict[str, str]) -> None:
    response = client.get("/api/companies", params={"query": "tabby"})
    assert response.status_code == 200
    body = response.json()
    assert body["total"] == 1
    assert body["items"][0]["domain"] == "tabby.ai"


def test_company_detail_includes_people_and_sources(
    client: TestClient, seeded: dict[str, str]
) -> None:
    response = client.get(f"/api/companies/{seeded['company_id']}")
    assert response.status_code == 200
    body = response.json()
    assert body["name"] == "Tabby"
    assert body["people_count"] == 1
    assert body["top_people"][0]["full_name"] == "Sara Amjad"


def test_person_detail_and_review_flow(client: TestClient, seeded: dict[str, str]) -> None:
    response = client.get(f"/api/people/{seeded['person_id']}")
    assert response.status_code == 200
    person = response.json()
    assert person["email"] == "sara@tabby.ai"
    assert person["best_contact_classification"] == "domain_validated"
    assert len(person["contact_methods"]) == 1

    response = client.post(
        f"/api/people/{seeded['person_id']}/review",
        json={"decision": "approve", "reason": "verified by hand"},
    )
    assert response.status_code == 200
    assert response.json()["review_status"] == "approved"

    response = client.post(f"/api/people/{seeded['person_id']}/suppress")
    assert response.status_code == 200
    body = response.json()
    assert body["suppressed"] is True
    assert body["outreach_status"] == "suppressed"


def test_suppression_list_and_export(client: TestClient, seeded: dict[str, str]) -> None:
    client.post(f"/api/people/{seeded['person_id']}/suppress")
    assert client.get("/api/suppressions").status_code == 200
    response = client.get("/api/export/approved", params={"format": "json"})
    assert response.status_code == 200
    body = response.json()
    assert body["approved_only"] is True
    assert body["count"] == 0
    assert body["records"] == []


def test_export_csv_has_header_even_when_empty(client: TestClient) -> None:
    response = client.get("/api/export/approved", params={"format": "csv"})
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/csv")
    assert "email" in response.text.splitlines()[0]


def test_unknown_company_returns_404(client: TestClient) -> None:
    response = client.get("/api/companies/00000000-0000-0000-0000-000000000000")
    assert response.status_code == 404


def test_settings_and_providers_are_readable(client: TestClient) -> None:
    response = client.get("/api/settings")
    assert response.status_code == 200
    settings = response.json()
    assert settings["app_name"] == "LeadForge"
    assert settings["min_publish_confidence"] > 0

    response = client.get("/api/providers")
    assert response.status_code == 200
    providers = response.json()
    names = {p["name"] for p in providers}
    assert "searxng" in names


def test_paid_providers_are_disabled_by_default(client: TestClient) -> None:
    providers = client.get("/api/providers").json()
    assert all(not p["enabled"] for p in providers if p["paid"])

    flags = client.get("/api/settings").json()["provider_flags"]
    assert flags["hunter"] is False
    assert flags["prospeo"] is False
    assert flags["firecrawl_cloud"] is False


def test_settings_update_validates_weights(client: TestClient) -> None:
    response = client.put(
        "/api/settings",
        json={
            "scoring_weights": {
                "department": 40,
                "seniority": 20,
                "employment": 20,
                "geography": 10,
                "hiring": 10,
            }
        },
    )
    assert response.status_code == 200
    assert client.get("/api/settings").json()["weights"]["department"] == 40


def test_bad_company_payload_is_rejected(client: TestClient) -> None:
    response = client.post("/api/companies", json={"name": "", "domain": "not a domain"})
    assert response.status_code == 422
