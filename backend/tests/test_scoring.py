from __future__ import annotations

from app.enums import Department, Seniority
from app.services.scoring import (
    DEFAULT_WEIGHTS,
    ScoringContext,
    parse_score_breakdown,
    score_person,
)


def ctx(**overrides) -> ScoringContext:
    values = dict(
        target_cities=["Dubai"],
        target_country="United Arab Emirates",
        company_country="United Arab Emirates",
        company_city="Dubai",
        open_jobs_total=4,
        open_jobs_by_department={"quality_assurance": 2, "engineering": 2},
        hiring_signal_strength=0.8,
    )
    values.update(overrides)
    return ScoringContext(**values)


def test_default_weights_are_the_documented_30_25_20_15_10() -> None:
    assert DEFAULT_WEIGHTS == {
        "department": 30.0,
        "seniority": 25.0,
        "employment": 20.0,
        "geography": 15.0,
        "hiring": 10.0,
    }


def test_qa_manager_in_dubai_scores_higher_than_marketing() -> None:
    qa = score_person(
        department=Department.QUALITY_ASSURANCE,
        seniority=Seniority.MANAGER,
        employment_confidence=0.9,
        city="Dubai",
        country="United Arab Emirates",
        is_people_manager=True,
        ctx=ctx(),
    )
    marketing = score_person(
        department=Department.OTHER,
        seniority=Seniority.MANAGER,
        employment_confidence=0.9,
        city="Dubai",
        country="United Arab Emirates",
        is_people_manager=True,
        ctx=ctx(),
    )
    assert qa.total > marketing.total
    assert qa.total > 70
    assert qa.hiring_influence == "confirmed"
    assert marketing.hiring_influence == "inferred"


def test_open_role_in_same_department_is_required_for_confirmed_influence() -> None:
    no_jobs = score_person(
        department=Department.ENGINEERING,
        seniority=Seniority.HEAD,
        employment_confidence=0.8,
        city="Dubai",
        country="United Arab Emirates",
        is_people_manager=True,
        ctx=ctx(open_jobs_total=0, open_jobs_by_department={}),
    )
    assert no_jobs.hiring_influence == "inferred"


def test_geography_penalty_for_non_uae_location() -> None:
    uae = score_person(
        department=Department.ENGINEERING,
        seniority=Seniority.HEAD,
        employment_confidence=0.8,
        city="Dubai",
        country="United Arab Emirates",
        is_people_manager=True,
        ctx=ctx(),
    )
    abroad = score_person(
        department=Department.ENGINEERING,
        seniority=Seniority.HEAD,
        employment_confidence=0.8,
        city="London",
        country="United Kingdom",
        is_people_manager=True,
        ctx=ctx(),
    )
    assert uae.total > abroad.total


def test_custom_weights_are_normalised_to_one_hundred() -> None:
    result = score_person(
        department=Department.QUALITY_ASSURANCE,
        seniority=Seniority.MANAGER,
        employment_confidence=0.5,
        city=None,
        country=None,
        is_people_manager=False,
        ctx=ctx(),
        weights={"department": 1, "seniority": 1, "employment": 1, "geography": 1, "hiring": 1},
    )
    assert round(sum(result.weights.values()), 6) == 100.0
    assert 0 <= result.total <= 100


def test_parse_score_breakdown_accepts_json_and_legacy_python_repr() -> None:
    modern = (
        '{"total": 84.4, "components": {"department": 30.0, "seniority": 20.0,'
        ' "employment": 9.4, "geography": 15.0, "hiring": 10.0},'
        ' "weights": {"department": 30}, "hiring_influence": "inferred", "notes": ["x"]}'
    )
    legacy = str(
        {
            "total": 84.4,
            "components": {
                "department": 30.0,
                "seniority": 20.0,
                "employment": 9.4,
                "geography": 15.0,
                "hiring": 10.0,
            },
            "weights": {"department": 30},
            "hiring_influence": "inferred",
            "notes": None,
        }
    )
    for raw in (modern, legacy):
        parsed = parse_score_breakdown(raw)
        assert parsed is not None
        assert parsed["total"] == 84.4
        assert parsed["department"] == 30.0
        assert parsed["hiring"] == 10.0
        assert parsed["weights"]["department"] == 30
    assert parse_score_breakdown("not a breakdown") is None
    assert parse_score_breakdown("") is None


def test_select_contacts_applies_relevance_floor_and_hr_exception() -> None:
    from app.models import Campaign, Person
    from app.pipeline.stages import _min_relevance_score, _select_contacts

    eng = Person(full_name="Eng One", department=Department.ENGINEERING.value)
    low = Person(full_name="Low Fit", department=Department.ENGINEERING.value)
    hr = Person(full_name="Recruiter", department=Department.HUMAN_RESOURCES.value)
    scored = [(80.0, eng, None), (20.0, low, None), (40.0, hr, None)]

    selected = _select_contacts(scored, 5, min_score=35.0)
    assert [p.full_name for _, p, _ in selected] == ["Eng One", "Recruiter"]
    assert _select_contacts(scored, 5, min_score=90.0) == []

    campaign = Campaign(name="Floor", scoring_config={"min_relevance_score": 55})
    assert _min_relevance_score(campaign, {}, type("S", (), {"min_relevance_score": 35.0})()) == 55
