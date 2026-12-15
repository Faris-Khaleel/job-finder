from __future__ import annotations

from app.enums import ContactClassification
from app.providers.base import VerificationOutcome
from app.providers.email import (
    best_classification,
    contact_domain_matches,
    detect_pattern,
    generate_local_part,
    infer_pattern,
    name_parts,
)


def test_name_parts_handles_single_names_and_accents() -> None:
    assert name_parts("Sara Amjad") == ("sara", "amjad")
    assert name_parts("Madonna") == ("madonna", "")
    assert name_parts("") == ("", "")
    assert name_parts("José Álvarez") == ("jose", "alvarez")


def test_pattern_generation_and_detection_round_trip() -> None:
    for pattern in [
        "first.last",
        "firstlast",
        "first_last",
        "f.last",
        "first.l",
        "flast",
        "last.first",
    ]:
        local = generate_local_part(pattern, "sara", "amjad")
        assert local
        assert detect_pattern(local, "sara", "amjad") == pattern


def test_infer_pattern_prefers_exact_name_mapping() -> None:
    # Two published addresses that both follow first.last.
    pattern = infer_pattern(["sara.amjad@example.com", "omar.khan@example.com"])
    assert pattern == "first.last"

    mapped = infer_pattern(
        ["info@example.com"],
        people=[("Sara Amjad", "samjad@example.com")],
    )
    assert mapped == "flast"


def test_best_classification_never_upgrades_to_mailbox_verified() -> None:
    outcomes = [
        VerificationOutcome(value="a@b.com", classification="invalid"),
        VerificationOutcome(value="a@b.com", classification="domain_validated"),
        VerificationOutcome(value="a@b.com", classification="catch_all"),
    ]
    assert best_classification(outcomes) == ContactClassification.DOMAIN_VALIDATED
    assert ContactClassification.DOMAIN_VALIDATED.value != "provider_verified"


def test_empty_outcomes_are_unverified() -> None:
    assert best_classification([]) == ContactClassification.UNVERIFIED


def test_contact_domain_matching() -> None:
    assert contact_domain_matches("sara@tabby.ai", ["tabby.ai"])
    assert contact_domain_matches("sara@mail.tabby.ai", ["tabby.ai"])
    assert not contact_domain_matches("sara@gmail.com", ["tabby.ai"])
