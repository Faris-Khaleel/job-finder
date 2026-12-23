from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy.orm import Session

from app.config import Settings
from app.models import (
    CandidateProfile,
    Company,
    JobApplication,
    JobOpening,
)
from app.services.job_matching import score_job_for_profile
from app.services.qualification import (
    COMPONENT_WEIGHTS,
    ELIGIBILITY_RULES,
    QUALIFICATION_VERSION,
    evaluate_eligibility,
    qualify_job,
    score_components,
)

NOW = datetime(2026, 12, 21, 9, 0, tzinfo=UTC)


def _settings(**overrides: Any) -> Settings:
    values: dict[str, Any] = {
        "_env_file": None,
        "candidate_match_threshold": 60.0,
        "candidate_semantic_enabled": False,
        "candidate_llm_enabled": False,
        "candidate_llm_score_floor": 0.0,
        "candidate_llm_max_adjustment": 8.0,
    }
    values.update(overrides)
    return Settings(**values)


def _company(db: Session, **overrides: Any) -> Company:
    base = dict(
        name="Acme Fintech",
        normalized_name="acme fintech",
        domain="acme-finance.ae",
        website_url="https://acme-finance.ae",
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


def _profile(db: Session, **overrides: Any) -> CandidateProfile:
    base = dict(
        name=f"Faris {uuid.uuid4().hex[:6]}",
        current_title="Senior QA Automation Engineer",
        summary="QA automation engineer with API and UI test automation experience.",
        years_experience=6.0,
        target_titles=["QA Automation Engineer", "SDET", "Test Automation Engineer"],
        target_locations=["Dubai, United Arab Emirates"],
        target_countries=["United Arab Emirates"],
        work_modes=["hybrid", "onsite", "remote"],
        skills=["Python", "Playwright", "REST API testing", "CI/CD", "Selenium"],
        salary_min=25000.0,
        salary_currency="AED",
        salary_period="monthly",
        min_match_score=60.0,
        work_authorization_countries=["United Arab Emirates"],
        work_authorization_status="UAE residence visa",
        requires_sponsorship=False,
        languages=["English"],
        relocation_allowed=False,
        role_families=["qa"],
        seniority_target="senior",
        is_active=True,
    )
    base.update(overrides)
    profile = CandidateProfile(**base)
    db.add(profile)
    db.flush()
    return profile


def _job(db: Session, company: Company, **overrides: Any) -> JobOpening:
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
            "Build test frameworks and work closely with backend engineers. "
            "You will design regression suites, review test coverage and "
            "partner with product and platform teams to ship reliable software."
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
        posted_at=NOW - timedelta(days=2),
        last_seen_at=NOW,
        last_verified_at=NOW - timedelta(days=1),
        is_active=True,
        status="open",
    )
    base.update(overrides)
    job = JobOpening(**base)
    db.add(job)
    db.flush()
    return job


def _rule_status(eligibility: dict[str, Any], name: str) -> str:
    for rule in eligibility["rules"]:
        if rule["rule"] == name:
            return rule["status"]
    raise AssertionError(f"rule {name} missing")


def test_weighted_v2_weights_and_missing_data_renormalisation(db: Session) -> None:
    assert COMPONENT_WEIGHTS == {
        "skills": 30.0,
        "experience": 25.0,
        "seniority": 15.0,
        "role_relevance": 15.0,
        "location": 10.0,
        "compensation": 5.0,
    }
    company = _company(db)
    profile = _profile(db)
    job = _job(db, company, salary_min=None, salary_max=None, salary_currency=None)

    score, components = score_components(job, profile)
    assert set(components) == set(COMPONENT_WEIGHTS)
    compensation = components["compensation"]
    assert compensation["applicable"] is False
    assert compensation["score"] is None
    applicable = [c for c in components.values() if c["applicable"]]
    assert all(c["weight"] > 0 for c in applicable)
    # Renormalised contributions sum to the deterministic score.
    assert round(sum(c["contribution"] for c in applicable), 1) == score
    assert 0.0 <= score <= 100.0


def test_eligibility_gate_has_nine_rules_with_evidence(db: Session) -> None:
    company = _company(db)
    profile = _profile(db)
    job = _job(db, company)

    eligibility = evaluate_eligibility(db, job, profile, now=NOW)
    assert eligibility["status"] == "eligible"
    assert [rule["rule"] for rule in eligibility["rules"]] == list(ELIGIBILITY_RULES)
    for rule in eligibility["rules"]:
        assert rule["status"] in {"pass", "fail", "needs_review"}
        assert rule["profile_fact"]
        assert rule["evidence"]
        assert rule["status"] == "pass"


def test_no_sponsorship_blocks_profile_that_requires_sponsorship(db: Session) -> None:
    company = _company(db)
    profile = _profile(db, requires_sponsorship=True, work_authorization_countries=[])
    job = _job(
        db,
        company,
        description=(
            "QA Automation Engineer with Python and Playwright. "
            "We do not provide sponsorship for this role. "
            "This is a hybrid role based in Dubai."
        ),
    )
    eligibility = evaluate_eligibility(db, job, profile, now=NOW)
    assert eligibility["status"] == "ineligible"
    assert _rule_status(eligibility, "sponsorship") == "fail"
    outcome = qualify_job(db, job, profile, now=NOW)
    assert outcome.eligibility_status == "ineligible"
    assert outcome.passed_threshold is False
    assert (outcome.skip_reason or "").startswith("ineligible:")
    assert "sponsorship" in (outcome.skip_reason or "")


def test_sponsorship_offer_passes_for_sponsorship_requiring_profile(db: Session) -> None:
    company = _company(db)
    profile = _profile(db, requires_sponsorship=True)
    job = _job(
        db,
        company,
        description=(
            "QA Automation Engineer with Python and Playwright. "
            "Visa sponsorship is available for the right candidate. "
            "Hybrid role in Dubai."
        ),
    )
    eligibility = evaluate_eligibility(db, job, profile, now=NOW)
    assert _rule_status(eligibility, "sponsorship") == "pass"


def test_employment_visa_benefit_is_explicit_sponsorship_evidence(db: Session) -> None:
    company = _company(db)
    profile = _profile(db, requires_sponsorship=True)
    job = _job(
        db,
        company,
        description=(
            "QA Automation Engineer with Python and Playwright. "
            "The salary budget is 7,000-9,000 AED per month. "
            "Benefits include an employment visa, an annual flight ticket and medical insurance. "
            "This is an onsite role in Dubai."
        ),
    )
    eligibility = evaluate_eligibility(db, job, profile, now=NOW)
    assert _rule_status(eligibility, "sponsorship") == "pass"


def test_visa_requirement_is_not_mistaken_for_sponsorship_offer(db: Session) -> None:
    company = _company(db)
    profile = _profile(db, requires_sponsorship=True)
    job = _job(
        db,
        company,
        description=(
            "QA Automation Engineer with Python and Playwright. "
            "Applicants must hold a valid employment visa to be considered. "
            "Onsite role in Dubai."
        ),
    )
    eligibility = evaluate_eligibility(db, job, profile, now=NOW)
    assert _rule_status(eligibility, "sponsorship") == "needs_review"


def test_nationals_only_requires_recorded_nationality_not_residence_visa(db: Session) -> None:
    company = _company(db)
    # Base fixture records UAE work authorization with a residence visa, not citizenship.
    profile = _profile(db)
    uae_only = _job(
        db,
        company,
        title="Senior Officer - Quality Assurance (UAE Nationals Only)",
        description=(
            "QA Automation Engineer with Python and Playwright. "
            "UAE nationals only. Hybrid role in Dubai."
        ),
    )
    saudi_only = _job(
        db,
        company,
        description=(
            "QA Automation Engineer with Python and Playwright. "
            "Saudi nationals only. Hybrid role in Dubai."
        ),
        external_id="saudi-only",
    )
    uae_eligibility = evaluate_eligibility(db, uae_only, profile, now=NOW)
    assert _rule_status(uae_eligibility, "work_authorization") == "needs_review"
    assert uae_eligibility["status"] == "needs_review"
    saudi_eligibility = evaluate_eligibility(db, saudi_only, profile, now=NOW)
    assert _rule_status(saudi_eligibility, "work_authorization") == "needs_review"


def test_recorded_citizenship_satisfies_nationals_only_rule(db: Session) -> None:
    company = _company(db)
    profile = _profile(
        db,
        work_authorization_countries=["United Arab Emirates"],
        work_authorization_status="UAE citizen",
    )
    uae_only = _job(
        db,
        company,
        description=(
            "QA Automation Engineer with Python and Playwright. "
            "UAE nationals only. Hybrid role in Dubai."
        ),
    )
    saudi_only = _job(
        db,
        company,
        description=(
            "QA Automation Engineer with Python and Playwright. "
            "Saudi nationals only. Hybrid role in Dubai."
        ),
        external_id="saudi-only",
    )
    allowed = evaluate_eligibility(db, uae_only, profile, now=NOW)
    assert _rule_status(allowed, "work_authorization") == "pass"
    blocked = evaluate_eligibility(db, saudi_only, profile, now=NOW)
    assert _rule_status(blocked, "work_authorization") == "fail"
    assert blocked["status"] == "ineligible"


def test_mandatory_arabic_language_needs_review_when_not_recorded(db: Session) -> None:
    company = _company(db)
    profile = _profile(db, languages=["English"])
    job = _job(
        db,
        company,
        description=(
            "QA Automation Engineer with Python and Playwright. "
            "Fluency in Arabic is required to coordinate with local clients. "
            "Hybrid role in Dubai."
        ),
    )
    eligibility = evaluate_eligibility(db, job, profile, now=NOW)
    assert _rule_status(eligibility, "mandatory_language") == "needs_review"
    assert eligibility["status"] == "needs_review"
    # Needs review is not ineligible; a sufficiently strong score may still
    # pass the numeric threshold.
    outcome = qualify_job(db, job, profile, now=NOW)
    assert outcome.eligibility_status == "needs_review"


def test_onsite_outside_target_country_respects_relocation_flag(db: Session) -> None:
    company = _company(db)
    blocked_profile = _profile(db, relocation_allowed=False)
    allowed_profile = _profile(db, relocation_allowed=True)
    job = _job(
        db,
        company,
        location="London, United Kingdom",
        location_city="London",
        location_country="United Kingdom",
        workplace_type="onsite",
    )
    blocked = evaluate_eligibility(db, job, blocked_profile, now=NOW)
    assert _rule_status(blocked, "location_work_mode") == "fail"
    assert blocked["status"] == "ineligible"
    allowed = evaluate_eligibility(db, job, allowed_profile, now=NOW)
    assert _rule_status(allowed, "location_work_mode") == "pass"
    assert allowed["status"] == "eligible"


def test_already_applied_fails_eligibility(db: Session) -> None:
    company = _company(db)
    profile = _profile(db)
    job = _job(db, company)
    db.add(
        JobApplication(
            job_id=job.id,
            profile_id=profile.id,
            status="applied",
            approval_status="approved",
            applied_at=NOW - timedelta(days=3),
        )
    )
    db.flush()
    eligibility = evaluate_eligibility(db, job, profile, now=NOW)
    assert _rule_status(eligibility, "not_already_applied") == "fail"
    assert eligibility["status"] == "ineligible"


def test_repost_of_applied_role_fails_eligibility(db: Session) -> None:
    from app.services.job_lifecycle import refresh_job_hashes

    company = _company(db)
    profile = _profile(db)
    old_job = _job(
        db,
        company,
        url="https://www.bayt.com/en/uae/jobs/old-role/",
        external_id="old-role",
        status="closed",
        is_active=False,
        closed_at=NOW - timedelta(days=10),
    )
    refresh_job_hashes(old_job, now=NOW)
    db.add(
        JobApplication(
            job_id=old_job.id,
            profile_id=profile.id,
            status="applied",
            approval_status="approved",
            applied_at=NOW - timedelta(days=12),
        )
    )
    db.flush()
    new_job = _job(
        db,
        company,
        url="https://www.bayt.com/en/uae/jobs/new-role/",
        external_id="new-role",
    )
    refresh_job_hashes(new_job, now=NOW)
    assert new_job.fingerprint == old_job.fingerprint
    eligibility = evaluate_eligibility(db, new_job, profile, now=NOW)
    assert _rule_status(eligibility, "not_already_applied") == "fail"
    assert eligibility["status"] == "ineligible"


def test_policy_signals_and_posting_freshness(db: Session) -> None:
    company = _company(db)
    profile = _profile(db)
    suspicious = _job(
        db,
        company,
        description=(
            "QA Automation Engineer with Python and Playwright. "
            "Only males will be considered for this role. Hybrid in Dubai."
        ),
    )
    eligibility = evaluate_eligibility(db, suspicious, profile, now=NOW)
    assert _rule_status(eligibility, "policy_signals") == "needs_review"

    expired = _job(db, company, expires_at=NOW - timedelta(days=1), external_id="expired")
    expired_eligibility = evaluate_eligibility(db, expired, profile, now=NOW)
    assert _rule_status(expired_eligibility, "posting_open_and_fresh") == "fail"
    assert expired_eligibility["status"] == "ineligible"

    stale = _job(
        db,
        company,
        last_seen_at=NOW - timedelta(days=60),
        last_verified_at=NOW - timedelta(days=60),
        external_id="stale",
    )
    stale_eligibility = evaluate_eligibility(db, stale, profile, now=NOW)
    assert _rule_status(stale_eligibility, "posting_open_and_fresh") == "fail"


def test_unrecorded_authorization_needs_review(db: Session) -> None:
    company = _company(db)
    profile = _profile(
        db,
        work_authorization_countries=[],
        work_authorization=None,
        work_authorization_status=None,
        target_countries=[],
        target_locations=[],
    )
    job = _job(db, company)
    eligibility = evaluate_eligibility(db, job, profile, now=NOW)
    assert _rule_status(eligibility, "authorization_recorded") == "needs_review"
    assert eligibility["status"] == "needs_review"


def test_below_threshold_skip_reason_and_structured_explanation(db: Session) -> None:
    company = _company(db)
    profile = _profile(
        db,
        skills=["Rust", "Go", "Kubernetes", "Terraform"],
        current_title="Senior Rust Platform Engineer",
        target_titles=["Platform Engineer"],
        role_families=["devops"],
        years_experience=1.0,
    )
    job = _job(
        db,
        company,
        title="Marketing Manager",
        description=(
            "Own regional marketing campaigns, events and brand positioning. "
            "Coordinate with agencies and report on pipeline."
        ),
        workplace_type="onsite",
        skills=["Marketing", "Brand"],
        experience_range="8-10 years",
        seniority="Director",
    )
    outcome = qualify_job(db, job, profile, threshold=95.0, now=NOW)
    assert outcome.passed_threshold is False
    assert (outcome.skip_reason or "").startswith("below_threshold")
    assert outcome.explanation["version"] == QUALIFICATION_VERSION
    assert outcome.explanation["threshold"] == 95.0
    assert outcome.explanation["skip_reason"] == outcome.skip_reason
    assert set(outcome.explanation["components"]) == set(COMPONENT_WEIGHTS)
    assert outcome.explanation["eligibility"]["status"] == outcome.eligibility_status


def test_thin_description_is_flagged_and_discounted(db: Session) -> None:
    company = _company(db)
    profile = _profile(db)
    full = _job(db, company)
    thin = _job(
        db,
        company,
        description="QA Automation Engineer. Python Playwright.",
        external_id="thin",
    )
    full_outcome = qualify_job(db, full, profile, threshold=60.0, now=NOW)
    thin_outcome = qualify_job(db, thin, profile, threshold=60.0, now=NOW)
    assert full_outcome.explanation["description_quality"]["insufficient"] is False
    assert thin_outcome.explanation["description_quality"]["insufficient"] is True
    assert thin_outcome.description_insufficient is True
    assert thin_outcome.score < full_outcome.score
    assert thin_outcome.explanation["components"]["skills"]["detail"].lower().count("thin") >= 1


class _FakeLLM:
    model = "fake-llm"

    def __init__(self, adjustment: float) -> None:
        self.adjustment = adjustment
        self.calls = 0

    def enabled(self) -> bool:
        return True

    def complete_json(self, prompt: str, schema_hint: str) -> dict[str, Any]:
        self.calls += 1
        return {"adjustment": self.adjustment, "reason": "fake nudge"}


def test_llm_nudge_is_clamped_and_cannot_change_eligibility(db: Session) -> None:
    company = _company(db)
    profile = _profile(db, requires_sponsorship=True)
    job = _job(
        db,
        company,
        description=(
            "QA Automation Engineer with Python and Playwright. "
            "We do not provide sponsorship for this role. "
            "Hybrid role in Dubai with strong API testing focus."
        ),
    )
    llm = _FakeLLM(50.0)  # far above max adjustment of 8
    result = score_job_for_profile(
        db,
        job,
        profile,
        llm=llm,
        settings=_settings(candidate_llm_enabled=True, candidate_llm_max_adjustment=8.0),
        now=NOW,
    )
    assert llm.calls == 1
    assert result.eligibility_status == "ineligible"
    assert result.passed_threshold is False
    assert result.skip_reason and result.skip_reason.startswith("ineligible:")
    assert result.llm_used is True
    llm_info = result.explanation["llm"]
    assert llm_info["adjustment"] == 8.0
    assert llm_info["base_score"] == result.breakdown["llm"]["base_score"]
    assert result.score == round(min(100.0, llm_info["base_score"] + 8.0), 1)
    assert result.explanation["eligibility"]["status"] == "ineligible"
    # Eligibility rules are untouched by the LLM nudge.
    for rule in result.explanation["eligibility"]["rules"]:
        if rule["rule"] == "sponsorship":
            assert rule["status"] == "fail"


def test_llm_disabled_never_calls_provider(db: Session) -> None:
    company = _company(db)
    profile = _profile(db)
    job = _job(db, company)
    llm = _FakeLLM(4.0)
    result = score_job_for_profile(
        db,
        job,
        profile,
        llm=llm,
        settings=_settings(candidate_llm_enabled=False),
        now=NOW,
    )
    assert llm.calls == 0
    assert result.llm_used is False
    assert "llm" not in result.explanation
