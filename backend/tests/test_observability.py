from __future__ import annotations

import json
import logging
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.api import metrics
from app.api.deps import get_db
from app.api.ratelimit import RateLimiter
from app.logging_config import JsonFormatter, log_context
from app.main import app
from app.models import Company, Person


@pytest.fixture()
def client(db: Session) -> Iterator[TestClient]:
    def override_get_db() -> Iterator[Session]:
        yield db

    app.dependency_overrides[get_db] = override_get_db
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()


@pytest.fixture()
def seeded(db: Session) -> None:
    company = Company(
        name="Tabby", normalized_name="tabby", domain="tabby.ai", review_status="approved"
    )
    db.add(company)
    db.flush()
    db.add(
        Person(
            full_name="Sara Amjad",
            normalized_name="sara amjad",
            current_company_id=company.id,
            current_title="Senior QA Engineer",
            review_status="approved",
            outreach_status="approved",
        )
    )
    db.commit()


def test_json_formatter_includes_run_and_task_context() -> None:
    formatter = JsonFormatter()
    with log_context(run_id="run-1", task_id="task-2", stage="discover_people"):
        record = logging.LogRecord("app.test", logging.INFO, __file__, 1, "hello", (), None)
        payload = json.loads(formatter.format(record))
    assert payload["message"] == "hello"
    assert payload["run_id"] == "run-1"
    assert payload["task_id"] == "task-2"
    assert payload["stage"] == "discover_people"
    # Outside the context there are no stale ids.
    record = logging.LogRecord("app.test", logging.WARNING, __file__, 1, "plain", (), None)
    assert "run_id" not in json.loads(formatter.format(record))


def test_rate_limiter_sliding_window() -> None:
    now = [100.0]
    limiter = RateLimiter(2, window_seconds=60, clock=lambda: now[0])
    assert limiter.allow("k") == (True, 0)
    assert limiter.allow("k") == (True, 0)
    allowed, retry = limiter.allow("k")
    assert not allowed and retry >= 1
    # Another caller is unaffected.
    assert limiter.allow("other") == (True, 0)
    now[0] += 61
    assert limiter.allow("k") == (True, 0)


def test_api_returns_429_when_rate_limit_exceeded(client: TestClient) -> None:
    original = app.state.rate_limiter
    app.state.rate_limiter = RateLimiter(2, window_seconds=60)
    try:
        assert client.get("/api/companies").status_code == 200
        assert client.get("/api/companies").status_code == 200
        blocked = client.get("/api/companies")
        assert blocked.status_code == 429
        assert int(blocked.headers["Retry-After"]) >= 1
        # Health checks are exempt.
        assert client.get("/api/health").status_code == 200
    finally:
        app.state.rate_limiter = original


def test_metrics_endpoint_exposes_gauges(client: TestClient, seeded) -> None:
    metrics.inc("leadforge_http_requests_total", method="GET")
    response = client.get("/metrics")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/plain")
    body = response.text
    assert "leadforge_companies_total 1" in body
    assert "leadforge_people_total 1" in body
    assert 'leadforge_http_requests_total{method="GET"}' in body
    # No personal data in the scrape output.
    assert "sara@tabby.ai" not in body
    assert "Sara Amjad" not in body


def test_caller_key_does_not_mint_a_bucket_for_an_invalid_api_key() -> None:
    from app.api.ratelimit import caller_key

    assert caller_key("made-up-key", "203.0.113.9", "the-real-key") == "ip:203.0.113.9"
    assert caller_key("the-real-key", "203.0.113.9", "the-real-key").startswith("key:")
    assert caller_key(None, "203.0.113.9", "the-real-key") == "ip:203.0.113.9"


def test_job_hunt_endpoint_serves_configured_report(
    client: TestClient, tmp_path, monkeypatch
) -> None:
    report = {
        "generated_at": "2026-01-01T00:00:00Z",
        "source": "test",
        "profile": {"name": "Test Operator"},
        "strong_fits": [{"rank": 1, "company": "Example Co"}],
        "companies": [{"name": "Example Co", "people": []}],
        "activity": [{"person": "Example Person"}],
        "drafts": [{"person": "Example Person"}],
        "salary_benchmark": {"confidence_grade": "Insufficient", "usable": False},
    }
    path = tmp_path / "report.json"
    path.write_text(json.dumps(report), encoding="utf-8")
    monkeypatch.setenv("JOB_HUNT_DATA_PATH", str(path))

    response = client.get("/api/job-hunt")
    assert response.status_code == 200
    payload = response.json()
    assert payload["profile"]["name"] == "Test Operator"
    assert payload["salary_benchmark"]["usable"] is False


def test_job_hunt_endpoint_404_when_report_missing(
    client: TestClient, tmp_path, monkeypatch
) -> None:
    monkeypatch.setenv("JOB_HUNT_DATA_PATH", str(tmp_path / "missing.json"))
    response = client.get("/api/job-hunt")
    assert response.status_code == 404
