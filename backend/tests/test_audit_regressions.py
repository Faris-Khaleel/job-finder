from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.api.deps import get_db
from app.main import app
from app.models import (
    AppSetting,
    Company,
    ContactMethod,
    JobOpening,
    Person,
    SuppressionEntry,
)
from app.pipeline.stages import merge_verification_classification
from app.services.retention import purge_expired
from app.services.suppression import person_suppression_reason


@pytest.fixture()
def client(db: Session) -> Iterator[TestClient]:
    def override_get_db() -> Iterator[Session]:
        yield db

    app.dependency_overrides[get_db] = override_get_db
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()


def _company(db, name="Acme", domain="acme.example") -> Company:
    company = Company(
        name=name, normalized_name=name.lower(), domain=domain, review_status="approved"
    )
    db.add(company)
    db.flush()
    return company


def _person(db, company, **kwargs) -> Person:
    defaults = dict(
        full_name="Sara Amjad",
        normalized_name="sara amjad",
        current_company_id=company.id,
        current_title="Senior QA Engineer",
        department="quality_assurance",
        seniority="senior_ic",
        relevance_score=80.0,
        confidence=0.8,
        review_status="approved",
        outreach_status="approved",
    )
    defaults.update(kwargs)
    person = Person(**defaults)
    db.add(person)
    db.flush()
    return person


def _email(db, person, value="sara@acme.example", **kwargs) -> ContactMethod:
    defaults = dict(
        person_id=person.id,
        type="email",
        value=value,
        normalized_value=value,
        classification="publicly_published",
        provider="public_site",
        is_public=True,
        confidence=0.8,
    )
    defaults.update(kwargs)
    method = ContactMethod(**defaults)
    db.add(method)
    db.flush()
    return method


def test_mx_only_never_upgrades_pattern_inferred_contacts() -> None:
    assert (
        merge_verification_classification("inferred", "domain_validated", inferred=True)
        == "inferred"
    )
    assert (
        merge_verification_classification("inferred", "provider_verified", inferred=True)
        == "inferred"
    )
    assert merge_verification_classification("inferred", "catch_all", inferred=True) == "catch_all"
    assert merge_verification_classification("inferred", "invalid", inferred=True) == "invalid"
    # Published evidence is stronger and is never downgraded; an unverified
    # contact can still become domain-validated on an MX check.
    assert (
        merge_verification_classification("publicly_published", "domain_validated", inferred=False)
        == "publicly_published"
    )
    assert (
        merge_verification_classification("unverified", "domain_validated", inferred=False)
        == "domain_validated"
    )


def test_pattern_inferred_contact_is_excluded_from_export_even_if_marked_domain_validated(
    client: TestClient, db: Session
) -> None:
    company = _company(db)
    person = _person(db, company)
    _email(
        db,
        person,
        classification="domain_validated",
        provider="pattern_inference",
        is_public=False,
    )
    db.commit()
    body = client.get("/api/export/approved?format=json").json()
    assert body["count"] == 0


def test_suppression_entry_blocks_export_at_read_time_and_blocks_approval(
    client: TestClient, db: Session
) -> None:
    company = _company(db)
    person = _person(db, company, review_status="needs_review", outreach_status="needs_review")
    method = _email(db, person)
    db.add(
        SuppressionEntry(
            type="email", value=method.value, normalized_value=method.value, reason="opted out"
        )
    )
    db.commit()

    assert person_suppression_reason(db, person)
    # Even if statuses are already approved (legacy data), export must skip it.
    person.review_status = "approved"
    person.outreach_status = "approved"
    db.commit()
    assert client.get("/api/export/approved?format=json").json()["count"] == 0

    # Review approval refuses a suppressed person.
    person.review_status = "needs_review"
    person.outreach_status = "needs_review"
    db.commit()
    response = client.post(f"/api/people/{person.id}/review", json={"decision": "approve"})
    assert response.status_code == 409


def test_adding_suppression_reconciles_matching_people_and_delete_restores(
    client: TestClient, db: Session
) -> None:
    company = _company(db)
    person = _person(db, company)
    method = _email(db, person)
    db.commit()

    created = client.post(
        "/api/suppressions", json={"type": "email", "value": method.value, "reason": "bounced"}
    )
    assert created.status_code == 201
    db.refresh(person)
    assert person.suppressed is True
    assert person.outreach_status == "suppressed"

    entry_id = created.json()["id"]
    assert client.delete(f"/api/suppressions/{entry_id}").status_code == 204
    db.refresh(person)
    assert person.suppressed is False
    assert person.outreach_status != "suppressed"


def test_company_jobs_endpoint_works(client: TestClient, db: Session) -> None:
    company = _company(db)
    db.add(
        JobOpening(
            company_id=company.id,
            title="QA Automation Engineer",
            url="https://acme.example/jobs/1",
            location="Dubai",
            last_seen_at=datetime.now(UTC),
        )
    )
    db.commit()
    response = client.get(f"/api/companies/{company.id}/jobs")
    assert response.status_code == 200
    assert [job["title"] for job in response.json()] == ["QA Automation Engineer"]


def test_retention_override_from_settings_is_applied(db: Session) -> None:
    now = datetime.now(UTC)
    company = _company(db)
    stale = _person(
        db,
        company,
        full_name="Old Person",
        normalized_name="old person",
        discovered_at=now - timedelta(days=60),
        freshness_expires_at=now - timedelta(days=1),
        review_status="needs_review",
        outreach_status="not_eligible",
    )
    db.add(AppSetting(key="overrides", value={"retention_days": 30}))
    db.commit()
    report = purge_expired(db, now=now)  # no explicit days -> DB override 30
    db.commit()
    assert report.people_deleted == 1
    assert db.get(Person, stale.id) is None


def test_partial_scoring_weight_update_normalizes_to_100(client: TestClient, db: Session) -> None:
    response = client.put("/api/settings", json={"scoring_weights": {"department": 50}})
    assert response.status_code == 200
    weights = response.json()["weights"]
    assert abs(sum(weights.values()) - 100.0) < 0.01
    assert weights["department"] > weights["seniority"]


def test_people_patch_notes_and_review_approval_timestamp(client: TestClient, db: Session) -> None:
    company = _company(db)
    person = _person(db, company, review_status="needs_review", outreach_status="needs_review")
    _email(db, person)
    db.commit()

    patched = client.patch(f"/api/people/{person.id}", json={"notes": "met at GITEX"})
    assert patched.status_code == 200
    assert patched.json()["notes"] == "met at GITEX"
    assert patched.json()["approved_at"] is None

    reviewed = client.post(f"/api/people/{person.id}/review", json={"decision": "approve"})
    assert reviewed.status_code == 200
    assert reviewed.json()["review_status"] == "approved"
    assert reviewed.json()["approved_at"] is not None


def test_csv_export_neutralizes_formula_cells(client: TestClient, db: Session) -> None:
    company = _company(db, name="=Evil Co", domain="evil.example")
    person = _person(db, company, full_name="=SUM(1,2)")
    _email(db, person)
    db.commit()
    response = client.get("/api/export/approved?format=csv")
    assert response.status_code == 200
    assert "'=Evil Co" in response.text
    assert "'=SUM(1,2)" in response.text


def test_start_run_validates_company_and_stage(client: TestClient, db: Session) -> None:
    response = client.post("/api/runs", json={"company_id": "00000000-0000-4000-8000-000000000000"})
    assert response.status_code == 404
    company = _company(db)
    db.commit()
    response = client.post(
        "/api/runs", json={"company_id": str(company.id), "start_stage": "not_a_stage"}
    )
    assert response.status_code == 422


def test_cancel_run_marks_pending_tasks_skipped(client: TestClient, db: Session) -> None:
    from app.models import DiscoveryRun, DiscoveryTask

    run = DiscoveryRun(status="pending", stage="enrich_company", triggered_by="test")
    db.add(run)
    db.flush()
    task = DiscoveryTask(
        run_id=run.id,
        stage="enrich_company",
        task_type="enrich_company",
        idempotency_key=f"{run.id}:enrich_company:root",
        status="pending",
    )
    db.add(task)
    db.commit()
    response = client.post(f"/api/runs/{run.id}/cancel")
    assert response.status_code == 200
    db.refresh(task)
    assert task.status == "skipped"


def test_blocked_provider_does_not_fall_back_to_another_scraper() -> None:
    from app.pipeline.context import ProviderBundle
    from app.providers.base import (
        ProviderBlocked,
        ProviderHealth,
        ScrapedPage,
        ScrapingProvider,
    )

    class Blocking(ScrapingProvider):
        name = "blocking"

        def health_check(self) -> ProviderHealth:
            return ProviderHealth(self.name, True, "test")

        def scrape(self, url: str, *, render: bool | None = None) -> ScrapedPage:
            raise ProviderBlocked("robots.txt disallows")

    class Fallback(ScrapingProvider):
        name = "fallback"
        called = False

        def health_check(self) -> ProviderHealth:
            return ProviderHealth(self.name, True, "test")

        def scrape(self, url: str, *, render: bool | None = None) -> ScrapedPage:
            Fallback.called = True
            return ScrapedPage(url=url, status_code=200, provider=self.name)

    bundle = ProviderBundle(search=None, scraper=Blocking(), fallbacks=[Fallback()])  # type: ignore[arg-type]
    with pytest.raises(ProviderBlocked):
        bundle.fetch("https://example.com")
    assert Fallback.called is False
