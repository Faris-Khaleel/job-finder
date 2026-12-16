from __future__ import annotations

from app.enums import Department, Seniority
from app.services.titles import classify_title, matches_target_title, normalize_title

DEFAULT_TITLES = [
    "Head of QA",
    "QA Manager",
    "QA Lead",
    "Engineering Manager",
    "Head of Engineering",
    "CTO",
]


def test_qa_department_wins_over_engineering_keyword() -> None:
    match = classify_title("Senior QA Engineer")
    assert match.department == Department.QUALITY_ASSURANCE
    assert match.seniority in {Seniority.SENIOR_IC, Seniority.IC}

    manager = classify_title("QA Manager")
    assert manager.department == Department.QUALITY_ASSURANCE
    assert manager.seniority == Seniority.MANAGER


def test_engineering_and_hr_classification() -> None:
    assert classify_title("Head of Engineering").department == Department.ENGINEERING
    assert classify_title("Engineering Manager").seniority == Seniority.MANAGER
    assert classify_title("Technical Recruiter").department == Department.HUMAN_RESOURCES
    assert classify_title("Head of Integration").department == Department.INTEGRATION


def test_seniority_defaults_are_sensible() -> None:
    assert classify_title("VP of Engineering").seniority == Seniority.VP
    assert classify_title("Director of Engineering").seniority == Seniority.DIRECTOR
    assert classify_title("CTO").seniority == Seniority.C_LEVEL


def test_target_title_matching_is_not_single_word_substring_matching() -> None:
    assert matches_target_title("QA Automation Lead at Tabby", DEFAULT_TITLES)
    assert matches_target_title("Head of Quality Assurance", DEFAULT_TITLES)
    assert matches_target_title("Senior Software Engineering Manager", DEFAULT_TITLES)
    assert not matches_target_title("Training Lead at Tabby", DEFAULT_TITLES)
    assert not matches_target_title("Head of Marketing", DEFAULT_TITLES)
    assert not matches_target_title("", DEFAULT_TITLES)


def test_qa_token_does_not_match_qatar_and_business_development_is_not_engineering() -> None:
    assert not matches_target_title("ISR/Account Manager @Property-Finder-Qatar", DEFAULT_TITLES)
    assert (
        classify_title("Senior Business Development Manager @ Bayut").department == Department.OTHER
    )
    assert not matches_target_title("Senior Business Development Manager", DEFAULT_TITLES)
    assert matches_target_title("Software Development Manager", DEFAULT_TITLES)


def test_target_matching_respects_campaign_titles() -> None:
    assert matches_target_title("Talent Acquisition Manager", ["Talent Acquisition"])
    assert not matches_target_title("Talent Acquisition Manager", ["Head of QA"])


def test_normalize_title_removes_accents_and_punctuation() -> None:
    assert normalize_title("Développeur / QA – Lead") == "developpeur qa lead"


def test_facilities_and_maintenance_engineering_is_not_software_engineering() -> None:
    facilities = classify_title("Engineering And Maintenance Manager at talabat")
    assert facilities.department == Department.OTHER
    assert facilities.seniority == Seniority.MANAGER
    assert not matches_target_title(
        "Engineering And Maintenance Manager at talabat", DEFAULT_TITLES
    )
    assert classify_title("Facilities Engineering Manager").department == Department.OTHER
    assert classify_title("Mechanical Engineer").department == Department.OTHER
    # Real software roles are untouched.
    assert classify_title("Site Reliability Engineer").department == Department.ENGINEERING
    assert classify_title("Software Engineering Manager").department == Department.ENGINEERING


def test_custom_targets_and_hr_synonyms_survive_the_department_gate() -> None:
    assert matches_target_title("Head of Product", ["Head of Product"])
    assert matches_target_title("Recruiting Manager", ["Recruitment Manager"])
    assert matches_target_title("HRBP", ["HR Business Partner"])
    # A software engineer whose title mentions maintenance is still engineering.
    assert classify_title("Senior Software Engineer - Maintenance").department == (
        Department.ENGINEERING
    )
    # A facilities title never matches an engineering target, even alongside a
    # custom non-engineering target in the same campaign.
    assert not matches_target_title(
        "Engineering And Maintenance Manager", ["Engineering Manager", "Head of Product"]
    )


def test_titles_from_faris_cv_match_a_cv_tuned_campaign() -> None:
    targets = [
        "Senior QA Engineer",
        "QA Automation Engineer",
        "SDET",
        "Integration Engineer",
        "API Integration Engineer",
        "AI QA Engineer",
        "Model Validation Engineer",
    ]
    for title in [
        "Senior QA Integration Engineer",
        "Senior API Integration Engineer",
        "Senior AI QA & Model Validation Engineer",
        "Senior Integration & QA Automation Engineer",
        "QA Automation Engineer",
        "SDET",
        "Software Development Engineer in Test",
        "Integration Engineer",
        "API Integration Engineer",
        "AI QA Engineer",
    ]:
        assert matches_target_title(title, targets), title
    assert not matches_target_title("Engineering And Maintenance Manager at talabat", targets)
