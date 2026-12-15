from __future__ import annotations

from app.services.normalize import (
    find_uae_city,
    normalize_company_name,
    normalize_domain,
    normalize_email,
    normalize_name,
    normalize_url,
)


def test_domain_normalisation_strips_scheme_www_and_path() -> None:
    assert normalize_domain("https://www.Example.COM/about?x=1") == "example.com"
    assert normalize_domain("careers.tabby.ai") == "tabby.ai"
    assert normalize_domain("tabby.ai") == "tabby.ai"
    assert normalize_domain("") is None
    assert normalize_domain(None) is None


def test_domain_normalisation_keeps_known_multi_level_suffixes() -> None:
    assert normalize_domain("https://careers.propertyfinder.ae/jobs") == "propertyfinder.ae"
    assert normalize_domain("https://www.bbc.co.uk/news") == "bbc.co.uk"


def test_email_normalisation() -> None:
    assert normalize_email("  John.Doe@Example.COM ") == "john.doe@example.com"
    assert normalize_email("not-an-email") is None
    assert normalize_email("") is None


def test_company_name_normalisation_removes_legal_suffixes() -> None:
    assert normalize_company_name("Tabby FZ LLC") == "tabby"
    assert normalize_company_name("The Property Finder") == "property finder"
    assert normalize_company_name("Astra Tech") == "astra tech"


def test_person_name_normalisation() -> None:
    assert normalize_name("  José   Álvarez ") == "jose alvarez"
    assert normalize_name(None) == ""


def test_url_normalisation() -> None:
    assert (
        normalize_url("https://Example.com/path/?utm_source=x#frag") == "https://example.com/path"
    )
    assert normalize_url("") is None


def test_uae_city_detection() -> None:
    assert find_uae_city("Engineering Manager at Tabby · Dubai, United Arab Emirates") == "Dubai"
    assert find_uae_city("Based in Abu Dhabi") == "Abu Dhabi"
    assert find_uae_city("London, United Kingdom") is None


def test_clean_description_rejects_markdown_badges_and_navigation() -> None:
    from app.services.normalize import clean_description

    # Observed verbatim in the POC run: image-only meta descriptions.
    nymcard = "![](https://www.nymcard.com/handoff/product-hero-bg-light.svg)"
    wio = "[![App store download](https://wio.io/app.svg)](https://wio.io/app)"
    bayut = "![about us cover](https://static.bayut.com/assets/truCheck.png)"
    assert clean_description(nymcard) is None
    assert clean_description(wio) is None
    assert clean_description(bayut) is None
    # Footer/hero copy scraped from justlife.com.
    assert (
        clean_description(
            "## #1 Super app for all home services Where would you like to receive your service? "
            "Set my location ![LocationPin](https://cdn.justlife.com/a.svg) "
            "We couldn't find anything for. Try a different search."
        )
        is None
    )


def test_clean_description_keeps_real_prose_and_strips_syntax() -> None:
    from app.services.normalize import clean_description

    careem = clean_description(
        "Careem is building \u2018the everything app\u2019 for the greater Middle East. "
        "Its services include ride-hailing, food delivery and payments."
    )
    assert careem and careem.startswith("Careem is building")
    linked = clean_description(
        "Tabby helps over 25 million people [shop](https://tabby.ai/shop) now and pay later."
    )
    assert linked == "Tabby helps over 25 million people shop now and pay later."
    assert clean_description("Hi") is None


def test_headquarters_city_prefers_explicit_hq_evidence_over_office_mentions() -> None:
    from app.providers.enrichment import find_headquarters_city, jsonld_address

    assert (
        find_headquarters_city(
            "Careem is headquartered in Dubai, UAE. Offices in Cairo and Lahore. "
            "Sharjah Sharjah Sharjah"
        )
        == "Dubai"
    )
    assert find_headquarters_city("We are based in Dubai and have teams in Riyadh.") == "Dubai"
    html = (
        '<script type="application/ld+json">'
        '{"@context":"https://schema.org","@type":"Organization","description":'
        '"Tabby helps people shop now and pay later with no interest.",'
        '"address":{"@type":"PostalAddress","addressLocality":"Dubai","addressCountry":"AE"}}'
        "</script>"
    )
    assert jsonld_address(html) == ("Dubai", "United Arab Emirates")


def test_clean_description_uses_word_boundaries_for_ui_markers() -> None:
    from app.services.normalize import clean_description

    # "catalog in" contains "log in" as a substring but is legitimate prose.
    text = (
        "The product catalog in our app helps millions of people shop every day across the region."
    )
    assert clean_description(text) == text
    assert clean_description("Log in to manage your account and see your saved searches.") is None


def test_headquarters_city_does_not_turn_a_foreign_hq_into_a_uae_office() -> None:
    from app.providers.enrichment import find_headquarters_city

    assert find_headquarters_city("Our headquarters is in London, with offices in Dubai.") is None
    assert find_headquarters_city("We are based in London and have teams in Dubai.") is None
    assert find_headquarters_city("Headquartered in Dubai, UAE. Offices in Riyadh.") == "Dubai"
