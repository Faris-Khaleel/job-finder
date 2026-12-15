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


def test_title_truncation_cleans_dangling_connectors_and_unclosed_parens() -> None:
    from app.providers.people import parse_profile_result

    petra = parse_profile_result(
        "Petra Grapengiesser – Head of Quality Assurance Urology at ...",
        "Head of Quality Assurance Urology at Astra Tech · Erfarenhet: Astra Tech · "
        "Plats: Greater Gothenburg Metropolitan Area · 1 kontakt på LinkedIn.",
        "https://se.linkedin.com/in/petra-grapengiesser-61242733",
    )
    assert petra is not None
    assert petra.title == "Head of Quality Assurance Urology"
    assert petra.location_country == "Sweden"
    assert petra.location_is_uae is False

    amir = parse_profile_result(
        "Amir Ahmetovic - Engineering Manager at Astra Tech (Botim ... | LinkedIn",
        "Dubai, United Arab Emirates",
        "https://ae.linkedin.com/in/amir-ahmetovic",
    )
    assert amir is not None
    assert amir.title == "Engineering Manager at Astra Tech"
    assert amir.location == "Dubai"


def test_uae_label_and_arabic_city_are_extracted_from_snippets() -> None:
    from app.services.normalize import is_outside_uae_location, parse_profile_location

    dubai = parse_profile_location("CTO at Nymcard · الموقع: ‏دبي‏ · أكثر من ٥٠٠ زميل على LinkedIn")
    assert dubai is not None
    assert dubai.city == "Dubai"
    assert dubai.country == "United Arab Emirates"
    assert dubai.is_uae

    doha = parse_profile_location("Engineering Manager at talabat · الموقع: ‏الدوحة‏.")
    assert doha is not None and doha.city == "Doha" and doha.country == "Qatar"
    assert is_outside_uae_location("Engineering Manager at talabat · الموقع: ‏الدوحة‏.")
    # Free-text bios that mention other cities are not location labels.
    assert not is_outside_uae_location(
        "Our Engineering, Data, Product and Security teams are located in Berlin and New York"
    )
    assert not is_outside_uae_location("Location: Remote")


def test_uae_country_label_is_not_treated_as_foreign() -> None:
    from app.services.normalize import is_outside_uae_location, parse_profile_location

    for raw in ("United Arab Emirates", "UAE", "Dubai, United Arab Emirates"):
        parsed = parse_profile_location(f"Location: {raw}")
        assert parsed is not None and parsed.is_uae
        assert not is_outside_uae_location(f"Location: {raw}")


def test_same_name_company_profile_outside_uae_is_rejected() -> None:
    from types import SimpleNamespace

    from app.providers.base import ProviderHealth, SearchProvider, SearchResult
    from app.providers.people import SearchProfilePeopleDiscovery

    class FakeSearch(SearchProvider):
        name = "fake"

        def health_check(self) -> ProviderHealth:
            return ProviderHealth(self.name, True, "test")

        def search(self, query, *, limit=10, language="en", engines=None):
            return [
                SearchResult(
                    title="Petra Grapengiesser – Head of Quality Assurance Urology at ...",
                    url="https://se.linkedin.com/in/petra-grapengiesser-61242733",
                    snippet=(
                        "Head of Quality Assurance Urology at Astra Tech · "
                        "Erfarenhet: Astra Tech · "
                        "Plats: Greater Gothenburg Metropolitan Area"
                    ),
                    engine="yahoo",
                    rank=1,
                ),
                SearchResult(
                    title="Amir Ahmetovic - Engineering Manager at Astra Tech | LinkedIn",
                    url="https://ae.linkedin.com/in/amir-ahmetovic",
                    snippet="Engineering Manager at Astra Tech · الموقع: ‏دبي‏",
                    engine="yahoo",
                    rank=2,
                ),
            ]

    provider = SearchProfilePeopleDiscovery(FakeSearch())
    company = SimpleNamespace(name="Astra Tech", hq_country="United Arab Emirates")
    found = provider.discover(company, ["Engineering Manager", "QA Manager"])
    assert [p.full_name for p in found] == ["Amir Ahmetovic"]


def test_location_filter_allows_remote_and_profiles_that_mention_the_uae() -> None:
    from app.services.normalize import is_outside_uae_location

    assert not is_outside_uae_location("Location: Remote - EMEA")
    assert not is_outside_uae_location("Location: Remote, Worldwide")
    assert not is_outside_uae_location("Location: Greater Gothenburg · We also hire in Dubai")
    assert is_outside_uae_location("Location: Greater Gothenburg Metropolitan Area")
