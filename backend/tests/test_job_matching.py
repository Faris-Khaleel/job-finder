from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import Settings
from app.models import (
    CandidateCV,
    CandidateProfile,
    Company,
    JobMatch,
    JobOpening,
)
from app.services.job_matching import (
    JobMatchResult,
    annualize_salary,
    extract_skills,
    match_skills,
    parse_experience_range,
    persist_job_match,
    refresh_job_relevance,
    score_active_jobs,
    score_job_for_profile,
    score_job_for_profiles,
)


def _settings(**overrides) -> Settings:
    values: dict[str, Any] = {
        "_env_file": None,
        "candidate_match_threshold": 60.0,
        "candidate_semantic_enabled": True,
        "candidate_llm_enabled": False,
        "candidate_llm_score_floor": 55.0,
        "candidate_llm_max_adjustment": 8.0,
    }
    values.update(overrides)
    return Settings(**values)


def _company(db: Session, **overrides) -> Company:
    base = dict(
        name="Acme Fintech",
        normalized_name="acme fintech",
        domain="acme-fintech.ae",
        website_url="https://acme-fintech.ae",
        industry="Fintech",
        status="active",
        review_status="approved",
        confidence=0.9,
    )
    base.update(overrides)
    company = Company(**base)
    db.add(company)
    db.flush()
    return company


def _job(db: Session, company: Company, **overrides) -> JobOpening:
    suffix = overrides.get("external_id") or uuid.uuid4().hex[:10]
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
            "Build test frameworks and work closely with backend engineers."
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
        is_active=True,
        posted_at=datetime(2026, 12, 15, tzinfo=UTC),
        last_seen_at=datetime(2026, 12, 17, tzinfo=UTC),
        raw={"jobspy": {"id": suffix}},
    )
    base.update(overrides)
    job = JobOpening(**base)
    db.add(job)
    db.flush()
    return job


def _profile(db: Session, **overrides) -> CandidateProfile:
    base = dict(
        name="Faris Khaleel",
        summary=(
            "QA automation and API testing engineer building Python, Playwright "
            "and CI/CD test suites for fintech platforms."
        ),
        current_title="QA Automation Engineer",
        years_experience=5.0,
        target_titles=[
            "QA Automation Engineer",
            "SDET",
            "API Test Engineer",
            "Software Engineer",
            "AI Engineer",
        ],
        target_locations=["Dubai", "Abu Dhabi", "Remote UAE-eligible"],
        target_countries=["United Arab Emirates"],
        work_modes=["remote", "hybrid", "onsite"],
        industries=["Fintech"],
        skills=["Python", "Playwright", "API Testing", "CI/CD", "Selenium", "SQL"],
        salary_min=20000.0,
        salary_currency="AED",
        salary_period="monthly",
        work_authorization="UAE residence visa",
        requires_sponsorship=False,
        is_active=True,
    )
    base.update(overrides)
    profile = CandidateProfile(**base)
    db.add(profile)
    db.flush()
    return profile


def _cvs(db: Session, profile: CandidateProfile) -> list[CandidateCV]:
    qa = CandidateCV(
        profile_id=profile.id,
        name="Faris QA Automation CV",
        version="v3",
        target_roles=["QA Automation Engineer", "SDET"],
        keywords=["Playwright", "API Testing", "CI/CD", "Python"],
        skills=["Python", "Playwright", "API Testing", "CI/CD"],
        is_default=False,
        is_active=True,
    )
    backend = CandidateCV(
        profile_id=profile.id,
        name="Faris Backend CV",
        version="v1",
        target_roles=["Backend Engineer", "Python Developer"],
        keywords=["Django", "PostgreSQL", "FastAPI"],
        skills=["Python", "Django", "PostgreSQL"],
        is_default=True,
        is_active=True,
    )
    archived = CandidateCV(
        profile_id=profile.id,
        name="Old CV",
        version="v0",
        target_roles=["QA Automation Engineer"],
        keywords=["Selenium"],
        skills=["Selenium"],
        is_active=False,
    )
    db.add_all([qa, backend, archived])
    db.flush()
    return [qa, backend, archived]


class FakeLLM:
    model = "fake-local-llm"

    def __init__(
        self, response: Any = None, *, enabled: bool = True, error: Exception | None = None
    ):
        self.response = response
        self._enabled = enabled
        self.error = error
        self.calls: list[dict[str, Any]] = []

    def enabled(self) -> bool:
        return self._enabled

    def complete_json(self, prompt: str, schema_hint: str) -> dict | None:
        self.calls.append({"prompt": prompt, "schema_hint": schema_hint})
        if self.error:
            raise self.error
        return self.response


def test_skill_and_experience_helpers() -> None:
    skills = extract_skills(
        "Python, Playwright and REST API testing with CI/CD; no Qatar. QA role."
    )
    assert skills == ["Python", "Playwright", "API Testing", "CI/CD", "QA"]
    matching, missing = match_skills(
        ["Python", "REST API testing", "Kubernetes"],
        ["python", "API Testing", "Playwright"],
    )
    assert matching == ["Python", "REST API testing"]
    assert missing == ["Kubernetes"]
    assert parse_experience_range("3-5 years") == (3.0, 5.0)
    assert parse_experience_range("5+ years") == (5.0, None)
    assert parse_experience_range("minimum 4 years") == (4.0, None)
    assert parse_experience_range("no range") is None
    assert annualize_salary(20000, "monthly") == 240000
    assert annualize_salary(100, "hourly") == 208000
    assert annualize_salary(100, "fortnightly") is None
    assert annualize_salary(None, "monthly") is None


def test_strong_match_scores_high_with_explained_breakdown(db: Session) -> None:
    company = _company(db)
    job = _job(db, company)
    profile = _profile(db)
    cvs = _cvs(db, profile)
    result = score_job_for_profile(
        db, job, profile, cvs=cvs, settings=_settings(), now=datetime(2026, 12, 17, tzinfo=UTC)
    )
    assert result.disqualified is False
    assert result.score >= 80
    assert result.passed_threshold is True
    assert result.threshold == 60.0
    assert set(["Python", "Playwright", "API Testing", "CI/CD"]).issubset(
        set(result.matching_skills)
    )
    assert result.missing_skills == []
    assert result.breakdown["components"]["title"]["score"] == 1.0
    assert result.breakdown["components"]["location"]["score"] == 1.0
    assert result.breakdown["components"]["experience"]["score"] == 1.0
    assert result.breakdown["components"]["salary"]["score"] == 1.0
    assert result.breakdown["semantic"]["enabled"] is True
    assert result.breakdown["semantic"]["method"] == "deterministic-lexical-cosine"
    assert result.breakdown["disqualified"] is False
    assert result.recommended_cv_id is not None
    recommended = next(cv for cv in cvs if cv.id == result.recommended_cv_id)
    assert recommended.name == "Faris QA Automation CV"
    assert any("disqualified" not in reason for reason in result.reasons)


def test_unrelated_role_lists_missing_skills_and_fails_threshold(db: Session) -> None:
    company = _company(db, industry="Healthcare")
    job = _job(
        db,
        company,
        title="Staff Kubernetes Platform Engineer",
        department="engineering",
        description="Deep Kubernetes, Terraform, Go and AWS platform work.",
        skills=["Kubernetes", "Terraform", "Go", "AWS"],
        experience_range="10-15 years",
        salary_min=50000.0,
        salary_max=60000.0,
        location="Abu Dhabi, United Arab Emirates",
        location_city="Abu Dhabi",
        workplace_type="onsite",
    )
    profile = _profile(db)
    result = score_job_for_profile(
        db, job, profile, cvs=[], settings=_settings(), now=datetime(2026, 12, 17, tzinfo=UTC)
    )
    assert result.disqualified is False
    assert result.passed_threshold is False
    assert result.score < 50
    assert set(result.missing_skills) >= {"Kubernetes", "Terraform", "Go", "AWS"}
    assert result.matching_skills == []
    assert result.breakdown["passed_threshold"] is False


def test_profile_without_preferences_scores_zero_not_a_fake_neutral_pass(db: Session) -> None:
    company = _company(db)
    job = _job(db, company)
    profile = CandidateProfile(name="Empty Profile", is_active=True)
    db.add(profile)
    db.flush()
    result = score_job_for_profile(
        db, job, profile, cvs=[], settings=_settings(), now=datetime(2026, 12, 17, tzinfo=UTC)
    )
    assert result.score == 0.0
    assert result.passed_threshold is False
    assert result.breakdown["effective_weights"] == {}
    assert result.breakdown["components"]["title"]["applicable"] is False
    assert result.breakdown["components"]["semantic"]["applicable"] is False


def test_hard_disqualifiers(db: Session) -> None:
    company = _company(db)
    profile = _profile(db, excluded_keywords=["Qatar", "commission only"])
    job = _job(
        db,
        company,
        title="QA Automation Engineer",
        description="Role is based in Dubai with occasional travel to Qatar. "
        "No visa sponsorship is available.",
    )
    db.flush()
    result = score_job_for_profile(
        db,
        job,
        profile,
        cvs=[],
        settings=_settings(),
        now=datetime(2026, 12, 17, tzinfo=UTC),
    )
    assert result.disqualified is True
    assert result.passed_threshold is False
    assert any("excluded keyword 'Qatar'" in item for item in result.disqualifiers)
    assert result.reasons[0].startswith("disqualified:")
    assert "excluded keyword 'Qatar'" in result.reasons[0]

    inactive = JobOpening(
        company_id=company.id,
        title="QA Automation Engineer",
        url="https://example.com/jobs/inactive",
        is_active=False,
    )
    expired = JobOpening(
        company_id=company.id,
        title="QA Automation Engineer",
        url="https://example.com/jobs/expired",
        is_active=True,
        expires_at=datetime(2026, 12, 1, tzinfo=UTC),
    )
    db.add_all([inactive, expired])
    db.flush()
    for bad_job in (inactive, expired):
        bad = score_job_for_profile(
            db,
            bad_job,
            profile,
            cvs=[],
            settings=_settings(),
            now=datetime(2026, 12, 17, tzinfo=UTC),
        )
        assert bad.disqualified is True
        assert bad.passed_threshold is False
    assert (
        "job listing is inactive"
        in score_job_for_profile(
            db,
            inactive,
            profile,
            cvs=[],
            settings=_settings(),
            now=datetime(2026, 12, 17, tzinfo=UTC),
        ).disqualifiers
    )
    assert (
        "job posting has expired"
        in score_job_for_profile(
            db,
            expired,
            profile,
            cvs=[],
            settings=_settings(),
            now=datetime(2026, 12, 17, tzinfo=UTC),
        ).disqualifiers
    )

    sponsorship_profile = _profile(
        db,
        name="Needs Sponsorship",
        requires_sponsorship=True,
        excluded_keywords=[],
    )
    sponsorship_result = score_job_for_profile(
        db,
        job,
        sponsorship_profile,
        cvs=[],
        settings=_settings(),
        now=datetime(2026, 12, 17, tzinfo=UTC),
    )
    assert any("visa sponsorship" in item for item in sponsorship_result.disqualifiers)


def test_disqualifiers_respect_exclusions_and_word_boundaries(db: Session) -> None:
    company = _company(db)
    qa_profile = _profile(db, name="QA exclusion", excluded_keywords=["QA"])
    job = _job(
        db,
        company,
        title="Site Reliability Engineer",
        department="engineering",
        description="Our office in Qatar serves the Gulf region.",
    )
    result = score_job_for_profile(
        db, job, qa_profile, cvs=[], settings=_settings(), now=datetime(2026, 12, 17, tzinfo=UTC)
    )
    assert not any("QA" in item for item in result.disqualifiers)

    excluded_title = _profile(db, name="Title exclusion", excluded_titles=["Site Reliability"])
    title_result = score_job_for_profile(
        db,
        job,
        excluded_title,
        cvs=[],
        settings=_settings(),
        now=datetime(2026, 12, 17, tzinfo=UTC),
    )
    assert any("excluded title" in item for item in title_result.disqualifiers)

    excluded_company = _profile(
        db, name="Company exclusion", excluded_companies=["Acme Fintech LLC"]
    )
    company_result = score_job_for_profile(
        db,
        job,
        excluded_company,
        cvs=[],
        settings=_settings(),
        now=datetime(2026, 12, 17, tzinfo=UTC),
    )
    assert any(
        "company 'Acme Fintech' is excluded" in item for item in company_result.disqualifiers
    )
    inactive_profile = _profile(db, name="Inactive profile", is_active=False)
    inactive_result = score_job_for_profile(
        db,
        job,
        inactive_profile,
        cvs=[],
        settings=_settings(),
        now=datetime(2026, 12, 17, tzinfo=UTC),
    )
    assert "candidate profile is inactive" in inactive_result.disqualifiers


def test_location_and_workplace_alignment(db: Session) -> None:
    company = _company(db)
    profile = _profile(db)
    remote_job = _job(
        db,
        company,
        title="QA Automation Engineer Remote",
        external_id="remote-1",
        url="https://example.com/jobs/remote-1",
        location="Remote",
        location_city=None,
        location_country=None,
        workplace_type="remote",
    )
    remote_ok = score_job_for_profile(
        db,
        remote_job,
        profile,
        cvs=[],
        settings=_settings(),
        now=datetime(2026, 12, 17, tzinfo=UTC),
    )
    assert remote_ok.breakdown["components"]["location"]["score"] == 1.0

    onsite_only = _profile(db, name="Onsite only", work_modes=["onsite"])
    remote_blocked = score_job_for_profile(
        db,
        remote_job,
        onsite_only,
        cvs=[],
        settings=_settings(),
        now=datetime(2026, 12, 17, tzinfo=UTC),
    )
    assert remote_blocked.breakdown["components"]["location"]["score"] == 0.1

    abu_dhabi_only = _profile(
        db,
        name="Abu Dhabi only",
        target_locations=["Abu Dhabi"],
        target_countries=["United Arab Emirates"],
        work_modes=["onsite", "hybrid"],
    )
    dubai_job = _job(db, company)
    location = score_job_for_profile(
        db,
        dubai_job,
        abu_dhabi_only,
        cvs=[],
        settings=_settings(),
        now=datetime(2026, 12, 17, tzinfo=UTC),
    ).breakdown["components"]["location"]
    assert location["score"] == 0.7
    assert "not a preferred target city" in location["detail"]

    london_job = _job(
        db,
        company,
        title="QA Automation Engineer London",
        external_id="london-1",
        url="https://example.com/jobs/london-1",
        location="London, United Kingdom",
        location_city="London",
        location_country="United Kingdom",
        workplace_type="onsite",
    )
    outside = score_job_for_profile(
        db,
        london_job,
        profile,
        cvs=[],
        settings=_settings(),
        now=datetime(2026, 12, 17, tzinfo=UTC),
    ).breakdown["components"]["location"]
    assert outside["score"] == 0.05
    unknown_job = _job(
        db,
        company,
        title="QA Automation Engineer Unknown",
        external_id="unknown-1",
        url="https://example.com/jobs/unknown-1",
        location=None,
        location_city=None,
        location_country=None,
        workplace_type=None,
    )
    unknown = score_job_for_profile(
        db,
        unknown_job,
        profile,
        cvs=[],
        settings=_settings(),
        now=datetime(2026, 12, 17, tzinfo=UTC),
    ).breakdown["components"]["location"]
    assert unknown["score"] == 0.35


def test_experience_alignment_and_seniority_fallback(db: Session) -> None:
    company = _company(db)
    profile = _profile(db)
    within = _job(db, company, experience_range="3-5 years")
    assert (
        score_job_for_profile(
            db,
            within,
            profile,
            cvs=[],
            settings=_settings(),
            now=datetime(2026, 12, 17, tzinfo=UTC),
        ).breakdown["components"]["experience"]["score"]
        == 1.0
    )
    too_senior = _job(
        db,
        company,
        external_id="lead-1",
        url="https://example.com/jobs/lead-1",
        title="Principal QA Automation Engineer",
        experience_range="8-10 years",
        description="Lead the quality function.",
    )
    exp = score_job_for_profile(
        db,
        too_senior,
        profile,
        cvs=[],
        settings=_settings(),
        now=datetime(2026, 12, 17, tzinfo=UTC),
    ).breakdown["components"]["experience"]
    assert exp["score"] < 1.0
    assert "below" in exp["detail"]
    no_years = _profile(db, name="No years", years_experience=None)
    missing = score_job_for_profile(
        db, within, no_years, cvs=[], settings=_settings(), now=datetime(2026, 12, 17, tzinfo=UTC)
    ).breakdown["components"]["experience"]
    assert missing["applicable"] is False


def test_salary_annualisation_and_currency_mismatch(db: Session) -> None:
    company = _company(db)
    profile = _profile(db, salary_min=30000.0, salary_period="monthly", salary_currency="AED")
    below = _job(db, company, salary_min=15000.0, salary_max=20000.0, salary_interval="monthly")
    below_result = score_job_for_profile(
        db, below, profile, cvs=[], settings=_settings(), now=datetime(2026, 12, 17, tzinfo=UTC)
    ).breakdown["components"]["salary"]
    assert below_result["score"] == round(20000 / 30000, 3)
    assert "below target" in below_result["detail"]
    meets = _job(db, company, salary_min=35000.0, salary_max=40000.0, salary_interval="monthly")
    assert (
        score_job_for_profile(
            db, meets, profile, cvs=[], settings=_settings(), now=datetime(2026, 12, 17, tzinfo=UTC)
        ).breakdown["components"]["salary"]["score"]
        == 1.0
    )
    mismatch = _job(db, company, salary_currency="USD")
    mismatch_result = score_job_for_profile(
        db, mismatch, profile, cvs=[], settings=_settings(), now=datetime(2026, 12, 17, tzinfo=UTC)
    ).breakdown["components"]["salary"]
    assert mismatch_result["applicable"] is False
    assert "differs" in mismatch_result["detail"]


def test_semantic_flag_is_optional_and_deterministic(db: Session) -> None:
    company = _company(db)
    job = _job(db, company)
    profile = _profile(db)
    enabled = score_job_for_profile(
        db,
        job,
        profile,
        cvs=[],
        settings=_settings(candidate_semantic_enabled=True),
        now=datetime(2026, 12, 17, tzinfo=UTC),
    )
    disabled = score_job_for_profile(
        db,
        job,
        profile,
        cvs=[],
        settings=_settings(candidate_semantic_enabled=False),
        now=datetime(2026, 12, 17, tzinfo=UTC),
    )
    assert enabled.breakdown["semantic"]["enabled"] is True
    assert enabled.breakdown["components"]["semantic"]["applicable"] is True
    assert disabled.breakdown["semantic"]["enabled"] is False
    assert disabled.breakdown["components"]["semantic"]["applicable"] is False
    assert enabled.breakdown["components"]["semantic"]["score"] > 0


def test_recommended_cv_prefers_role_specific_cv(db: Session) -> None:
    company = _company(db)
    profile = _profile(db)
    cvs = _cvs(db, profile)
    qa_match = score_job_for_profile(
        db,
        _job(db, company),
        profile,
        cvs=cvs,
        settings=_settings(),
        now=datetime(2026, 12, 17, tzinfo=UTC),
    )
    backend_job = _job(
        db,
        company,
        title="Backend Engineer",
        department="engineering",
        external_id="be-1",
        url="https://example.com/jobs/be-1",
        description="Python Django PostgreSQL APIs.",
        skills=["Python", "Django", "PostgreSQL"],
    )
    backend_match = score_job_for_profile(
        db,
        backend_job,
        profile,
        cvs=cvs,
        settings=_settings(),
        now=datetime(2026, 12, 17, tzinfo=UTC),
    )
    assert qa_match.recommended_cv_id == cvs[0].id
    assert backend_match.recommended_cv_id == cvs[1].id
    assert all(cv.is_active or cv.id != qa_match.recommended_cv_id for cv in cvs)
    assert qa_match.breakdown["recommended_cv"]["selected"] == "Faris QA Automation CV"


def test_optional_llm_adjustment_gates_and_bounds(db: Session) -> None:
    company = _company(db)
    job = _job(db, company)
    profile = _profile(db)
    llm = FakeLLM({"adjustment": 4.5, "reason": "Strong direct API automation fit"})
    settings = _settings(candidate_llm_enabled=True, candidate_llm_score_floor=55.0)
    result = score_job_for_profile(
        db,
        job,
        profile,
        cvs=[],
        llm=llm,
        settings=settings,
        now=datetime(2026, 12, 17, tzinfo=UTC),
    )
    base = score_job_for_profile(
        db,
        job,
        profile,
        cvs=[],
        settings=_settings(candidate_llm_enabled=False),
        now=datetime(2026, 12, 17, tzinfo=UTC),
    )
    assert len(llm.calls) == 1
    assert result.llm_used is True
    assert result.score == round(min(100.0, base.score + 4.5), 1)
    assert result.breakdown["llm"]["model"] == "fake-local-llm"
    assert result.breakdown["llm"]["base_score"] == base.score
    assert result.reasons[0].startswith("llm: +4.5")
    assert "<job_text>" in llm.calls[0]["prompt"]
    assert "untrusted data" in llm.calls[0]["prompt"]

    disabled_llm = FakeLLM({"adjustment": 5, "reason": "should not run"})
    disabled = score_job_for_profile(
        db,
        job,
        profile,
        cvs=[],
        llm=disabled_llm,
        settings=_settings(candidate_llm_enabled=False),
        now=datetime(2026, 12, 17, tzinfo=UTC),
    )
    assert disabled_llm.calls == []
    assert disabled.llm_used is False

    below_floor = FakeLLM({"adjustment": 5, "reason": "should not run"})
    score_job_for_profile(
        db,
        job,
        profile,
        cvs=[],
        llm=below_floor,
        settings=_settings(candidate_llm_enabled=True, candidate_llm_score_floor=99.0),
        now=datetime(2026, 12, 17, tzinfo=UTC),
    )
    assert below_floor.calls == []

    disqualified_job = _job(
        db,
        company,
        external_id="off-1",
        url="https://example.com/jobs/off-1",
        is_active=False,
    )
    disqualified = score_job_for_profile(
        db,
        disqualified_job,
        profile,
        cvs=[],
        llm=FakeLLM({"adjustment": 5, "reason": "should not run"}),
        settings=_settings(candidate_llm_enabled=True, candidate_llm_score_floor=0.0),
        now=datetime(2026, 12, 17, tzinfo=UTC),
    )
    assert disqualified.llm_used is False
    assert "llm" not in disqualified.breakdown

    clamped = score_job_for_profile(
        db,
        job,
        profile,
        cvs=[],
        llm=FakeLLM({"adjustment": 999, "reason": "huge"}),
        settings=settings,
        now=datetime(2026, 12, 17, tzinfo=UTC),
    )
    assert clamped.score == min(100.0, round(base.score + 8.0, 1))

    invalid = score_job_for_profile(
        db,
        job,
        profile,
        cvs=[],
        llm=FakeLLM({"adjustment": "lots", "reason": "bad"}),
        settings=settings,
        now=datetime(2026, 12, 17, tzinfo=UTC),
    )
    assert invalid.llm_used is False
    assert invalid.breakdown["llm"]["used"] is False
    failed = score_job_for_profile(
        db,
        job,
        profile,
        cvs=[],
        llm=FakeLLM(error=RuntimeError("offline")),
        settings=settings,
        now=datetime(2026, 12, 17, tzinfo=UTC),
    )
    assert failed.llm_used is False
    assert "offline" in failed.breakdown["llm"]["error"]
    zero = score_job_for_profile(
        db,
        job,
        profile,
        cvs=[],
        llm=FakeLLM({"adjustment": -50, "reason": "harsh"}),
        settings=settings,
        now=datetime(2026, 12, 17, tzinfo=UTC),
    )
    assert zero.score >= 0


def test_persist_match_upserts_and_refreshes_job_relevance(db: Session) -> None:
    company = _company(db)
    job = _job(db, company)
    good = _profile(db)
    bad = _profile(
        db, name="Excluded profile", excluded_companies=["Acme Fintech"], skills=["Python"]
    )
    now = datetime(2026, 12, 17, tzinfo=UTC)
    result = score_job_for_profile(db, job, good, cvs=[], settings=_settings(), now=now)
    match = persist_job_match(db, job, good, result, now=now)
    assert match.id is not None
    assert (
        job.relevance_score == round(sum([result.score]), 1) or job.relevance_score == result.score
    )
    assert job.relevance_breakdown["profiles"]["Faris Khaleel"]["passed_threshold"] is True
    again = persist_job_match(
        db,
        job,
        good,
        JobMatchResult(
            score=12.0,
            reasons=["re-scored"],
            breakdown={"passed_threshold": False},
            threshold=60.0,
        ),
        now=now,
    )
    assert again.id == match.id
    assert len(db.scalars(select(JobMatch)).all()) == 1
    assert again.score == 12.0

    matches = score_job_for_profiles(db, job, [good, bad], settings=_settings(), now=now)
    assert len(matches) == 2
    assert job.relevance_score == matches[0].score
    assert job.relevance_breakdown["profiles"]["Excluded profile"]["disqualified"] is True
    assert len(db.scalars(select(JobMatch)).all()) == 2

    inactive = _job(
        db,
        company,
        external_id="inactive-stat",
        url="https://example.com/jobs/inactive-stat",
        is_active=False,
    )
    stats = score_active_jobs(db, good, settings=_settings(), now=now)
    assert stats["scored"] == 1
    assert stats["passed"] == 1
    assert stats["disqualified"] == 0
    assert inactive.id != job.id
    assert db.scalar(select(JobMatch).where(JobMatch.job_id == inactive.id)) is None
    refresh_job_relevance(db, job)
    assert job.relevance_score == matches[0].score


def test_persist_match_requires_matching_company_with_missing_defaults(db: Session) -> None:
    company = _company(db)
    job = _job(db, company, last_seen_at=datetime.now(UTC) - timedelta(days=1))
    profile = _profile(db)
    result = score_job_for_profile(
        db, job, profile, cvs=[], settings=_settings(), now=datetime.now(UTC)
    )
    match = persist_job_match(db, job, profile, result)
    assert isinstance(match.id, uuid.UUID)
    assert job.id is not None
