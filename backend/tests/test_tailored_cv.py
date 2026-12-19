from __future__ import annotations

import uuid
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import get_db
from app.config import Settings
from app.main import app
from app.models import (
    Campaign,
    CampaignCompany,
    CandidateCV,
    CandidateProfile,
    Company,
    JobCV,
    JobMatch,
    JobOpening,
)
from app.pipeline.context import ProviderBundle
from app.pipeline.stages import STAGES, stage_tailor_cvs
from app.services import cv_tailoring
from app.services.cv_tailoring import (
    fact_check,
    import_base_cv,
    llm_summary_rejection,
    markdown_to_html,
    resolve_base_cv,
    split_job_terms,
    tailor_batch,
    tailor_cv_for_job,
    tailor_markdown,
)

BASE_CV = """# Faris Khaleel

**Location:** Dubai, UAE

## Professional Summary

Senior QA engineer with 4+ years validating APIs and building Python test automation.

## Work Experience

### Acme Bank — Dubai, UAE

**QA Automation Engineer**
Jan 2023 – Dec 2024

- Ran manual regression cycles for legacy releases.
- Built Playwright end-to-end suites for web apps and APIs.
- Wrote SQL checks across reporting tables.

## Projects

- **Internal Tools** — Built a small Python FastAPI utility for test data.

## Skills

- **Testing:** Postman · Playwright · SQL · Python
"""


def _settings(tmp_path: Path, **overrides: Any) -> Settings:
    values: dict[str, Any] = {
        "_env_file": None,
        "cv_output_dir": str(tmp_path / "cvs"),
        "cv_tailoring_enabled": False,
        "ollama_enabled": False,
    }
    values.update(overrides)
    return Settings(**values)


def _fake_renderer(calls: list[tuple[str, Path]]):
    def render(markdown_text: str, output_path: Path, *, title: str = "CV") -> None:
        calls.append((title, output_path))
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_bytes(b"%PDF-1.4\n%fake\n")

    return render


def _company(db: Session, name: str = "Acme Fintech", domain: str = "acme.ae") -> Company:
    company = Company(
        name=name,
        normalized_name=name.lower(),
        domain=domain,
        website_url=f"https://{domain}",
        industry="Fintech",
        review_status="approved",
        confidence=0.9,
    )
    db.add(company)
    db.flush()
    return company


def _job(db: Session, company: Company, **overrides: Any) -> JobOpening:
    suffix = overrides.pop("suffix", uuid.uuid4().hex[:8])
    values: dict[str, Any] = {
        "company_id": company.id,
        "title": "QA Automation Engineer",
        "department": "quality_assurance",
        "location": "Dubai, United Arab Emirates",
        "location_city": "Dubai",
        "location_country": "United Arab Emirates",
        "url": f"https://www.bayt.com/en/uae/jobs/{suffix}/",
        "source": "jobspy:bayt",
        "provider": "jobspy",
        "board": "bayt",
        "external_id": suffix,
        "description": (
            "We are hiring a QA Automation Engineer with Python, Playwright, Postman, "
            "Kubernetes and Terraform experience. Build and maintain API test suites and "
            "CI/CD pipelines alongside senior engineers across the platform team."
        ),
        "workplace_type": "hybrid",
        "employment_type": "full-time",
        "skills": ["Python", "Playwright", "Postman", "Kubernetes"],
        "is_active": True,
        "posted_at": datetime(2026, 12, 15, tzinfo=UTC),
        "last_seen_at": datetime(2026, 12, 17, tzinfo=UTC),
    }
    values.update(overrides)
    job = JobOpening(**values)
    db.add(job)
    db.flush()
    return job


def _profile(
    db: Session, *, base_cv: str | None = BASE_CV
) -> tuple[CandidateProfile, CandidateCV | None]:
    profile = CandidateProfile(
        name=f"Faris Khaleel {uuid.uuid4().hex[:4]}",
        summary="QA automation engineer",
        current_title="QA Automation Engineer",
        years_experience=5,
        skills=["Python", "Playwright", "Postman", "SQL", "API Testing"],
        target_titles=["QA Automation Engineer", "SDET"],
        target_countries=["United Arab Emirates"],
        is_active=True,
    )
    db.add(profile)
    db.flush()
    cv: CandidateCV | None = None
    if base_cv is not None:
        cv = CandidateCV(
            profile_id=profile.id,
            name="Base CV",
            content_md=base_cv,
            is_default=True,
            is_active=True,
            skills=["Python", "Playwright", "Postman", "SQL"],
            keywords=["API Testing"],
        )
        db.add(cv)
        db.flush()
    return profile, cv


def _match(
    db: Session,
    job: JobOpening,
    profile: CandidateProfile,
    *,
    score: float = 80.0,
    disqualifiers: list[str] | None = None,
) -> JobMatch:
    match = JobMatch(
        job_id=job.id,
        profile_id=profile.id,
        score=score,
        disqualifiers=disqualifiers,
        matching_skills=["Python", "Playwright"],
        missing_skills=[],
        reasons=[],
        breakdown={},
        scoring_version="deterministic-v1",
        llm_used=False,
    )
    db.add(match)
    db.flush()
    return match


# ---------------------------------------------------------------------------
# Deterministic tailoring + fact gate
# ---------------------------------------------------------------------------


def test_tailor_markdown_reorders_bullets_and_never_inserts_missing_terms(db: Session) -> None:
    company = _company(db)
    job = _job(db, company)
    profile, cv = _profile(db)
    assert cv is not None
    matched, missing = split_job_terms(job, BASE_CV, profile, cv)
    assert {"Python", "Playwright", "Postman"} <= set(matched)
    assert {"Kubernetes", "Terraform"} <= set(missing)

    tailored = tailor_markdown(BASE_CV, job, company_name=company.name, matched=matched)

    assert "Kubernetes" not in tailored
    assert "Terraform" not in tailored
    assert "**Most relevant for this role:**" in tailored
    assert f"Directly relevant to {job.title} at {company.name}" in tailored
    # The Playwright bullet moved above the manual-regression bullet.
    lines = [line for line in tailored.splitlines() if line.startswith("- ")]
    work_bullets = [
        line for line in lines if "regression" in line or "Playwright end-to-end" in line
    ]
    assert "Playwright end-to-end" in work_bullets[0]
    assert any(
        "Playwright" in line and "**" in line for line in lines if "Most relevant" not in line
    )

    # Every original work-experience bullet still appears verbatim (only reordered).
    base_bullets = {
        line for line in BASE_CV.splitlines() if line.startswith("- ") and "Postman" not in line
    }
    tailored_bullets = {line for line in tailored.splitlines() if line.startswith("- ")}
    assert base_bullets <= tailored_bullets

    checks = fact_check(
        BASE_CV,
        tailored,
        profile=profile,
        base_cv=cv,
        job=job,
        company_name=company.name,
    )
    assert checks["passed"] is True
    assert checks["checks"] == {
        "numbers_ok": True,
        "bullets_verbatim": True,
        "skills_subset": True,
        "headings_unchanged": True,
    }
    assert checks["job_description_sha256"]


def test_fact_gate_rejects_new_numbers_bullets_and_skills(db: Session) -> None:
    _, cv = _profile(db)
    assert cv is not None
    profile = db.get(CandidateProfile, cv.profile_id)
    assert profile is not None
    base = BASE_CV
    fabricated = base.replace("4+ years", "9+ years").replace(
        "- Wrote SQL checks across reporting tables.",
        "- Wrote Kubernetes automation across 12 clusters.",
    )
    checks = fact_check(
        base,
        fabricated,
        profile=profile,
        base_cv=cv,
        job=None,
        company_name=None,
    )
    assert checks["passed"] is False
    assert "9+" in checks["new_numbers"]
    assert "12" in checks["new_numbers"]
    assert checks["checks"]["bullets_verbatim"] is False
    assert checks["checks"]["skills_subset"] is False
    assert checks["checks"]["headings_unchanged"] is True

    extra_heading = base.replace("## Skills", "## Skills\n\n## Extra")
    assert (
        fact_check(base, extra_heading, profile=profile, base_cv=cv)["checks"]["headings_unchanged"]
        is False
    )


def test_fact_gate_allows_numbers_from_job_title_but_not_invented_ones(db: Session) -> None:
    company = _company(db)
    job = _job(db, company, title="QA Engineer 2")
    profile, cv = _profile(db)
    assert cv is not None
    matched, _ = split_job_terms(job, BASE_CV, profile, cv)
    tailored = tailor_markdown(BASE_CV, job, company_name=company.name, matched=matched)
    checks = fact_check(
        BASE_CV,
        tailored,
        profile=profile,
        base_cv=cv,
        job=job,
        company_name=company.name,
    )
    assert checks["passed"] is True

    invented = tailored.replace("4+ years", "7+ years")
    bad = fact_check(
        BASE_CV,
        invented,
        profile=profile,
        base_cv=cv,
        job=job,
        company_name=company.name,
    )
    assert bad["checks"]["numbers_ok"] is False


def test_split_job_terms_does_not_match_skill_inside_compound_skill(db: Session) -> None:
    company = _company(db)
    job = _job(
        db,
        company,
        title="QA Automation Engineer",
        description="Hands-on Azure and Python test automation for API platforms.",
        skills=["Azure", "Python"],
    )
    profile, cv = _profile(db)
    assert cv is not None
    # The base CV mentions "Azure DevOps", not the Azure cloud platform.
    cv.content_md = BASE_CV.replace("SQL · Python", "SQL · Python · Azure DevOps")
    db.flush()
    matched, missing = split_job_terms(job, cv.content_md, profile, cv)
    assert "Python" in matched
    assert "Azure" not in matched
    assert "Azure" in missing

    tailored = tailor_markdown(cv.content_md, job, company_name=company.name, matched=matched)
    checks = fact_check(
        cv.content_md,
        tailored,
        profile=profile,
        base_cv=cv,
        job=job,
        company_name=company.name,
    )
    assert checks["passed"] is True
    assert "Azure" not in checks["unsupported_skills"]


def test_fact_gate_ignores_title_terms_only_quoted_in_focus_sentence(db: Session) -> None:
    company = _company(db)
    job = _job(
        db,
        company,
        title="Senior Quality Assurance Engineer – SDET (Angular)",
        description="QA automation role using Python and Playwright for web apps.",
        skills=["Python", "Playwright"],
    )
    profile, cv = _profile(db)
    assert cv is not None
    matched, missing = split_job_terms(job, BASE_CV, profile, cv)
    assert "Angular" not in matched and "Angular" in missing
    tailored = tailor_markdown(BASE_CV, job, company_name=company.name, matched=matched)
    assert "SDET (Angular)" in tailored  # quoted role title in the focus sentence
    checks = fact_check(
        BASE_CV,
        tailored,
        profile=profile,
        base_cv=cv,
        job=job,
        company_name=company.name,
    )
    assert checks["passed"] is True
    assert checks["unsupported_skills"] == []
    # An LLM summary claiming the title's technology is still rejected.
    assert (
        llm_summary_rejection(
            "Quality engineer experienced in Angular and Python test automation.",
            BASE_CV,
            profile,
            cv,
            job,
            company.name,
        )
        is not None
    )


def test_llm_summary_rejection_blocks_unsupported_claims(db: Session) -> None:
    company = _company(db)
    job = _job(db, company)
    profile, cv = _profile(db)
    assert cv is not None
    ok = llm_summary_rejection(
        "QA engineer with 4+ years building Python and Playwright automation.",
        BASE_CV,
        profile,
        cv,
        job,
        company.name,
    )
    assert ok is None

    assert (
        llm_summary_rejection(
            "QA engineer leading Kubernetes platform teams.",
            BASE_CV,
            profile,
            cv,
            job,
            company.name,
        )
        is not None
    )
    assert (
        llm_summary_rejection(
            "QA engineer with 9+ years of Python automation.",
            BASE_CV,
            profile,
            cv,
            job,
            company.name,
        )
        is not None
    )
    assert llm_summary_rejection("", BASE_CV, profile, cv, job, company.name) == "empty summary"


def test_markdown_to_html_escapes_content_and_renders_structure() -> None:
    html = markdown_to_html("# Title\n\n## Section\n\n- **Bold** <script>\n\n---\n")
    assert "<h1>Title</h1>" in html
    assert "<h2>Section</h2>" in html
    assert "<strong>Bold</strong>" in html
    assert "&lt;script&gt;" in html
    assert "<hr/>" in html


# ---------------------------------------------------------------------------
# Base CV import + per-job generation
# ---------------------------------------------------------------------------


def test_import_base_cv_is_idempotent_and_resolves_active_default(
    db: Session, tmp_path: Path
) -> None:
    profile, _ = _profile(db, base_cv=None)
    source = tmp_path / "faris-cv.md"
    source.write_text(BASE_CV, encoding="utf-8")

    imported = import_base_cv(db, profile, source)
    assert imported.content_md == BASE_CV
    assert imported.source_path == str(source)
    assert imported.is_default is True
    assert imported.summary and imported.summary.startswith("Senior QA engineer")
    assert resolve_base_cv(db, profile) is imported

    updated = tmp_path / "faris-cv-v2.md"
    updated.write_text(BASE_CV.replace("4+ years", "5+ years"), encoding="utf-8")
    again = import_base_cv(db, profile, updated, name="Renamed CV")
    assert again.id == imported.id
    assert again.name == "Renamed CV"
    assert "5+ years" in (again.content_md or "")
    assert db.scalar(select(CandidateCV).where(CandidateCV.profile_id == profile.id)) is again


def test_tailor_cv_fails_cleanly_without_base_cv(db: Session, tmp_path: Path) -> None:
    company = _company(db)
    job = _job(db, company)
    profile, _ = _profile(db, base_cv=None)
    row = tailor_cv_for_job(db, job, profile, settings=_settings(tmp_path))
    assert row.status == "failed"
    assert row.error and "No base CV Markdown" in row.error
    assert row.file_path is None


def test_tailor_cv_generates_pdf_and_regenerates_when_inputs_change(
    db: Session, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    company = _company(db)
    job = _job(db, company)
    profile, cv = _profile(db)
    assert cv is not None
    calls: list[tuple[str, Path]] = []
    monkeypatch.setattr(cv_tailoring, "render_markdown_pdf", _fake_renderer(calls))
    settings = _settings(tmp_path)

    row = tailor_cv_for_job(db, job, profile, settings=settings)
    assert row.status == "generated", row.error
    assert row.method == "deterministic"
    assert row.base_cv_id == cv.id
    assert row.description_source == "job_description"
    assert row.fact_check and row.fact_check["passed"] is True
    assert row.file_path and Path(row.file_path).is_file()
    assert Path(row.file_path).read_bytes().startswith(b"%PDF")
    assert len(calls) == 1
    assert "Kubernetes" not in (row.content_md or "")
    assert row.matched_keywords and "Playwright" in row.matched_keywords
    assert row.missing_keywords and "Kubernetes" in row.missing_keywords
    assert row.matched_skills == row.matched_keywords

    first_generated_at = row.generated_at
    same = tailor_cv_for_job(db, job, profile, settings=settings)
    assert same.id == row.id
    assert same.generated_at == first_generated_at
    assert len(calls) == 1  # not re-rendered when base + description are unchanged

    forced = tailor_cv_for_job(db, job, profile, force=True, settings=settings)
    assert forced.generated_at != first_generated_at
    assert len(calls) == 2

    # Changing the job description invalidates the existing tailored CV.
    job.description = (job.description or "") + " Also SQL and FastAPI."
    db.flush()
    previous = forced.generated_at
    refreshed = tailor_cv_for_job(db, job, profile, settings=settings)
    assert refreshed.generated_at != previous
    refreshed_generated_at = refreshed.generated_at
    assert len(calls) == 3

    # Changing the base CV also invalidates it.
    cv.content_md = (cv.content_md or "") + "\n"
    db.flush()
    again = tailor_cv_for_job(db, job, profile, settings=settings)
    assert again.generated_at != refreshed_generated_at
    assert len(calls) == 4


def test_tailor_cv_renders_even_when_description_is_missing(
    db: Session, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    company = _company(db)
    job = _job(db, company, description=None, skills=None)
    profile, _ = _profile(db)
    monkeypatch.setattr(cv_tailoring, "render_markdown_pdf", _fake_renderer([]))
    row = tailor_cv_for_job(db, job, profile, settings=_settings(tmp_path))
    assert row.status == "generated"
    assert row.description_source == "title_only"
    assert row.fact_check and row.fact_check["passed"] is True


def test_tailor_batch_only_processes_passing_active_jobs(
    db: Session, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    company = _company(db)
    profile, _ = _profile(db)
    passing = _job(db, company, title="QA Automation Engineer")
    disqualified = _job(db, company, title="QA Lead")
    low_score = _job(db, company, title="QA Intern")
    inactive = _job(db, company, title="QA Engineer", is_active=False)
    _match(db, passing, profile, score=85.0)
    _match(db, disqualified, profile, score=90.0, disqualifiers=["not relevant"])
    _match(db, low_score, profile, score=20.0)
    _match(db, inactive, profile, score=88.0)
    monkeypatch.setattr(cv_tailoring, "render_markdown_pdf", _fake_renderer([]))
    settings = _settings(tmp_path, cv_tailoring_min_score=50.0)

    outcome = tailor_batch(db, profile_id=profile.id, settings=settings)
    stats = outcome["stats"]
    assert stats["considered"] == 1
    assert stats["generated"] == 1
    assert stats["failed"] == 0
    assert [item["job_id"] for item in outcome["results"]] == [str(passing.id)]
    assert db.scalar(select(JobCV).where(JobCV.job_id == passing.id)) is not None
    assert db.scalar(select(JobCV).where(JobCV.job_id == low_score.id)) is None
    assert db.scalar(select(JobCV).where(JobCV.job_id == disqualified.id)) is None
    assert db.scalar(select(JobCV).where(JobCV.job_id == inactive.id)) is None

    second = tailor_batch(db, profile_id=profile.id, settings=settings)
    assert second["stats"]["skipped"] == 1
    assert second["stats"]["generated"] == 0

    forced = tailor_batch(db, profile_id=profile.id, force=True, settings=settings)
    assert forced["stats"]["regenerated"] == 1
    assert forced["stats"]["generated"] == 0


def test_tailor_batch_reports_missing_base_cv(db: Session, tmp_path: Path) -> None:
    company = _company(db)
    profile, _ = _profile(db, base_cv=None)
    job = _job(db, company)
    _match(db, job, profile, score=80.0)
    outcome = tailor_batch(
        db, profile_id=profile.id, settings=_settings(tmp_path, cv_tailoring_min_score=50.0)
    )
    assert outcome["stats"]["failed"] == 1
    assert outcome["stats"]["missing_base_cv"] == 1
    assert outcome["stats"]["errors"][0]["job_id"] == str(job.id)


# ---------------------------------------------------------------------------
# Pipeline stage
# ---------------------------------------------------------------------------


def test_tailor_stage_is_registered_and_config_gated(
    db: Session, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert "tailor_cvs" in STAGES
    company = _company(db)
    profile, _ = _profile(db)
    job = _job(db, company)
    _match(db, job, profile, score=80.0)
    monkeypatch.setattr(cv_tailoring, "render_markdown_pdf", _fake_renderer([]))

    task = SimpleNamespace(payload={"profile_id": str(profile.id)})
    disabled_bundle = ProviderBundle(
        search=None,  # type: ignore[arg-type]
        scraper=None,  # type: ignore[arg-type]
        settings=_settings(tmp_path),
    )
    disabled = stage_tailor_cvs(db, disabled_bundle, task)
    assert disabled.note == "cv tailoring disabled"
    assert db.scalar(select(JobCV)) is None

    enabled_bundle = ProviderBundle(
        search=None,  # type: ignore[arg-type]
        scraper=None,  # type: ignore[arg-type]
        settings=_settings(tmp_path, cv_tailoring_enabled=True, cv_tailoring_min_score=50.0),
    )
    enabled = stage_tailor_cvs(db, enabled_bundle, task)
    assert enabled.stats["generated"] == 1
    assert enabled.note is None


def test_tailor_cv_campaign_filter(
    db: Session, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    company = _company(db)
    campaign = Campaign(
        name="UAE QA",
        target_country="United Arab Emirates",
        target_cities=["Dubai"],
        status="active",
        discovery_frequency="manual",
    )
    db.add(campaign)
    db.flush()
    db.add(CampaignCompany(campaign_id=campaign.id, company_id=company.id, status="discovered"))
    profile, _ = _profile(db)
    job = _job(db, company)
    _match(db, job, profile, score=80.0)
    monkeypatch.setattr(cv_tailoring, "render_markdown_pdf", _fake_renderer([]))
    outcome = tailor_batch(
        db,
        campaign=campaign,
        profile_id=profile.id,
        settings=_settings(tmp_path, cv_tailoring_min_score=50.0),
    )
    assert outcome["stats"]["generated"] == 1


# ---------------------------------------------------------------------------
# API
# ---------------------------------------------------------------------------


@pytest.fixture()
def client(db: Session) -> Iterator[TestClient]:
    def override_get_db() -> Iterator[Session]:
        yield db

    app.dependency_overrides[get_db] = override_get_db
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()


def test_tailored_cv_api_generate_download_and_job_detail(
    client: TestClient, db: Session, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    company = _company(db)
    job = _job(db, company)
    profile, _ = _profile(db)
    _match(db, job, profile, score=82.0)
    db.commit()
    monkeypatch.setattr(cv_tailoring, "render_markdown_pdf", _fake_renderer([]))
    monkeypatch.setattr(
        "app.services.cv_tailoring.get_settings",
        lambda: _settings(tmp_path),
    )

    response = client.post(f"/api/jobs/{job.id}/tailored-cv", json={})
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["status"] == "generated"
    assert payload["download_url"] == f"/api/job-cvs/{payload['id']}/pdf"
    assert payload["fact_check"]["passed"] is True
    assert "Kubernetes" in payload["missing_keywords"]
    assert payload["filename"].endswith(".pdf")

    pdf = client.get(payload["download_url"])
    assert pdf.status_code == 200
    assert pdf.headers["content-type"] == "application/pdf"
    assert pdf.content.startswith(b"%PDF")

    detail = client.get(f"/api/jobs/{job.id}")
    assert detail.status_code == 200
    body = detail.json()
    assert len(body["tailored_cvs"]) == 1
    assert body["tailored_cvs"][0]["id"] == payload["id"]

    forced = client.post(
        f"/api/jobs/{job.id}/tailored-cv", json={"profile_id": str(profile.id), "force": True}
    )
    assert forced.status_code == 200
    assert forced.json()["id"] == payload["id"]


def test_tailored_cv_api_errors(client: TestClient, db: Session, tmp_path: Path) -> None:
    company = _company(db)
    job = _job(db, company)
    profile, _ = _profile(db, base_cv=None)
    db.commit()
    missing_job = client.post(f"/api/jobs/{uuid.uuid4()}/tailored-cv", json={})
    assert missing_job.status_code == 404
    missing_profile = client.post(
        f"/api/jobs/{job.id}/tailored-cv", json={"profile_id": str(uuid.uuid4())}
    )
    assert missing_profile.status_code == 404
    assert client.get(f"/api/job-cvs/{uuid.uuid4()}/pdf").status_code == 404

    failed = client.post(f"/api/jobs/{job.id}/tailored-cv", json={})
    assert failed.status_code == 200
    body = failed.json()
    assert body["status"] == "failed"
    assert "No base CV Markdown" in body["error"]
    assert body["download_url"] is None
    assert client.get(f"/api/job-cvs/{body['id']}/pdf").status_code == 404
    assert profile.is_active is True
