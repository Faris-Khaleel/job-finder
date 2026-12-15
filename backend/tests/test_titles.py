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
