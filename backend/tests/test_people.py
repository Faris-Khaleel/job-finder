from __future__ import annotations

from app.providers.base import DiscoveredPerson
from app.providers.people import parse_profile_result, profile_mentions_company


def person(name: str, title: str, snippet: str = "") -> DiscoveredPerson:
    return DiscoveredPerson(
        full_name=name,
        title=title,
        snippet=snippet,
        profile_url="https://www.linkedin.com/in/test",
        source_url="https://www.linkedin.com/in/test",
    )


def test_profile_must_name_the_whole_company() -> None:
    astra = person("Amir Ahmetovic", "Engineering Manager at Astra Tech (Botim)")
    assert profile_mentions_company(astra, "Astra Tech")

    zeneca = person("Anders Vindevall", "Quality Assurance Manager at AstraZeneca")
    assert not profile_mentions_company(zeneca, "Astra Tech")

    polymers = person("Abdulmohsen Alamer", "QA/QC Manager at Astra Polymers")
    assert not profile_mentions_company(polymers, "Astra Tech")


def test_a_person_named_like_the_company_is_not_an_employee() -> None:
    tamara = person("Tamara V.", "QA Manager", "View Tamara V.'s profile on LinkedIn")
    assert not profile_mentions_company(tamara, "Tamara")

    actual = person("Sara Amjad", "Senior QA at Tamara", "Riyadh")
    assert profile_mentions_company(actual, "Tamara")


def test_affinity_works_for_property_finder_and_tabby() -> None:
    assert profile_mentions_company(
        person("Jane Doe", "Head of Engineering at Property Finder", "Dubai"),
        "Property Finder",
    )
    assert not profile_mentions_company(
        person("Jane Doe", "Head of Engineering at PropertyGuru", "Dubai"),
        "Property Finder",
    )
    assert profile_mentions_company(
        person("Alena Nikitina", "QA Automation Lead at Tabby", "Dubai"),
        "Tabby",
    )


def test_parse_profile_strips_unicode_bidi_marks() -> None:
    parsed = parse_profile_result(
        "\u200fDaniil Shipilov\u200f - \u200fEngineering Manager at Tabby\u200f | LinkedIn",
        "Dubai, United Arab Emirates",
        "https://ae.linkedin.com/in/daniil-s-shipilov",
    )
    assert parsed is not None
    assert parsed.full_name == "Daniil Shipilov"
    assert "Engineering Manager" in (parsed.title or "")
    assert profile_mentions_company(parsed, "Tabby")


def test_job_and_company_pages_are_not_people() -> None:
    assert (
        parse_profile_result(
            "Engineering Manager at Tabby",
            "job posting",
            "https://www.linkedin.com/jobs/view/123",
        )
        is None
    )


def test_truncated_search_titles_lose_the_trailing_ellipsis() -> None:
    from app.providers.people import _clean

    assert _clean("Test Engineering Manager @ Careem ...") == "Test Engineering Manager @ Careem"
    assert _clean("Head of QA \u2026") == "Head of QA"
    assert _clean("QA  Manager") == "QA Manager"


def test_truncated_role_before_a_location_segment_loses_the_ellipsis() -> None:
    from app.providers.people import parse_profile_result

    result = parse_profile_result(
        "Nikolai Titov - Hands-on QA Lead at Wio ... - Dubai",
        "Dubai, United Arab Emirates",
        "https://www.linkedin.com/in/nikolai-titov",
    )
    assert result is not None
    assert result.title == "Hands-on QA Lead at Wio"
