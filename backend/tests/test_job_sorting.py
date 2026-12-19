from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.api.deps import get_db
from app.main import app
from app.models import Company, JobOpening


@pytest.fixture()
def client(db: Session) -> Iterator[TestClient]:
    def override_get_db() -> Iterator[Session]:
        yield db

    app.dependency_overrides[get_db] = override_get_db
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()


def _seed(db: Session) -> None:
    acme = Company(
        name="Acme Labs",
        normalized_name="acme labs",
        domain="acme.ae",
        website_url="https://acme.ae",
    )
    zeta = Company(
        name="Zeta Labs",
        normalized_name="zeta labs",
        domain="zeta.ae",
        website_url="https://zeta.ae",
    )
    db.add_all([acme, zeta])
    db.flush()
    now = datetime(2026, 12, 18, 12, tzinfo=UTC)

    def job(**overrides) -> JobOpening:
        base = dict(
            company_id=acme.id,
            location="Dubai, UAE",
            location_city="Dubai",
            location_country="United Arab Emirates",
            source="jobspy:linkedin",
            provider="jobspy",
            board="linkedin",
            skills=["API Testing", "Playwright"],
            salary_min=20000.0,
            salary_max=25000.0,
            salary_currency="AED",
            salary_interval="monthly",
            posted_at=now,
            relevance_score=90.0,
            last_seen_at=now,
            is_active=True,
        )
        base.update(overrides)
        return JobOpening(**base)

    db.add_all(
        [
            job(
                title="Alpha QA Engineer",
                url="https://example.test/alpha",
            ),
            job(
                company_id=zeta.id,
                title="Beta QA Engineer",
                url="https://example.test/beta",
                location="Abu Dhabi, UAE",
                location_city="Abu Dhabi",
                source="jobspy:bayt",
                board="bayt",
                skills=["Zebra", "Python"],
                salary_min=10000.0,
                salary_max=12000.0,
                posted_at=now - timedelta(days=2),
                relevance_score=60.0,
                last_seen_at=now - timedelta(hours=2),
            ),
            job(
                company_id=zeta.id,
                title="Gamma SDET",
                url="https://example.test/gamma",
                location="Remote",
                location_city=None,
                location_country=None,
                source=None,
                provider=None,
                board=None,
                skills=None,
                salary_min=None,
                salary_max=None,
                posted_at=None,
                relevance_score=75.0,
                last_seen_at=now - timedelta(hours=1),
            ),
            job(
                title="Delta QA",
                url="https://example.test/delta",
                location=None,
                location_city=None,
                location_country=None,
                source="ats:careers",
                provider="ats",
                board=None,
                skills=["Selenium"],
                salary_min=None,
                salary_max=18000.0,
                posted_at=now - timedelta(days=3),
                relevance_score=0.0,
                last_seen_at=now - timedelta(hours=3),
            ),
        ]
    )
    db.commit()


def _titles(client: TestClient, **params: object) -> list[str]:
    response = client.get("/api/jobs", params=params)
    assert response.status_code == 200, response.text
    return [item["title"] for item in response.json()["items"]]


def test_jobs_sort_supports_every_display_column(client: TestClient, db: Session) -> None:
    _seed(db)

    # Default order remains relevance score descending.
    assert _titles(client) == [
        "Alpha QA Engineer",
        "Gamma SDET",
        "Beta QA Engineer",
        "Delta QA",
    ]
    assert _titles(client, sort="score") == _titles(client)
    assert _titles(client, sort="score", order="asc") == [
        "Delta QA",
        "Beta QA Engineer",
        "Gamma SDET",
        "Alpha QA Engineer",
    ]

    assert _titles(client, sort="role") == [
        "Alpha QA Engineer",
        "Beta QA Engineer",
        "Delta QA",
        "Gamma SDET",
    ]
    assert _titles(client, sort="role", order="desc") == [
        "Gamma SDET",
        "Delta QA",
        "Beta QA Engineer",
        "Alpha QA Engineer",
    ]

    # Missing locations stay last in both directions.
    assert _titles(client, sort="location") == [
        "Beta QA Engineer",
        "Alpha QA Engineer",
        "Gamma SDET",
        "Delta QA",
    ]
    assert _titles(client, sort="location", order="desc") == [
        "Gamma SDET",
        "Alpha QA Engineer",
        "Beta QA Engineer",
        "Delta QA",
    ]

    # Board falls back to provider, source, then "direct".
    assert _titles(client, sort="board") == [
        "Delta QA",
        "Beta QA Engineer",
        "Gamma SDET",
        "Alpha QA Engineer",
    ]
    assert _titles(client, sort="board", order="desc") == [
        "Alpha QA Engineer",
        "Gamma SDET",
        "Beta QA Engineer",
        "Delta QA",
    ]

    # Skills sorts by first listed skill; jobs with no skills stay last.
    assert _titles(client, sort="skills") == [
        "Alpha QA Engineer",
        "Delta QA",
        "Beta QA Engineer",
        "Gamma SDET",
    ]
    assert _titles(client, sort="skills", order="desc") == [
        "Beta QA Engineer",
        "Delta QA",
        "Alpha QA Engineer",
        "Gamma SDET",
    ]

    # Salary uses max when present, otherwise min; missing salaries stay last.
    assert _titles(client, sort="salary") == [
        "Alpha QA Engineer",
        "Delta QA",
        "Beta QA Engineer",
        "Gamma SDET",
    ]
    assert _titles(client, sort="salary", order="asc") == [
        "Beta QA Engineer",
        "Delta QA",
        "Alpha QA Engineer",
        "Gamma SDET",
    ]

    assert _titles(client, sort="posted") == [
        "Alpha QA Engineer",
        "Beta QA Engineer",
        "Delta QA",
        "Gamma SDET",
    ]
    assert _titles(client, sort="posted", order="asc") == [
        "Delta QA",
        "Beta QA Engineer",
        "Alpha QA Engineer",
        "Gamma SDET",
    ]


def test_jobs_sort_applies_before_pagination_and_with_filters(
    client: TestClient, db: Session
) -> None:
    _seed(db)
    first = client.get(
        "/api/jobs", params={"sort": "role", "order": "asc", "limit": 2, "offset": 0}
    ).json()
    second = client.get(
        "/api/jobs", params={"sort": "role", "order": "asc", "limit": 2, "offset": 2}
    ).json()
    assert first["total"] == 4
    assert [item["title"] for item in first["items"]] == ["Alpha QA Engineer", "Beta QA Engineer"]
    assert [item["title"] for item in second["items"]] == ["Delta QA", "Gamma SDET"]

    filtered = _titles(client, provider="jobspy", sort="role", order="desc")
    assert filtered == ["Beta QA Engineer", "Alpha QA Engineer"]


def test_jobs_sort_rejects_unknown_fields_and_directions(client: TestClient) -> None:
    assert client.get("/api/jobs", params={"sort": "bogus"}).status_code == 422
    assert client.get("/api/jobs", params={"order": "sideways"}).status_code == 422
