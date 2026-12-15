from __future__ import annotations

from sqlalchemy.orm import Session

from app.models import Company, CompanySource, Person
from app.services.dedupe import find_or_create_company, find_or_create_person


def test_company_is_deduplicated_by_registrable_domain(db: Session) -> None:
    first, created_first = find_or_create_company(
        db,
        name="Tabby",
        domain="https://www.tabby.ai/en",
        source_url="https://tabby.ai/about",
        source_type="seed",
        confidence=0.9,
    )
    second, created_second = find_or_create_company(
        db,
        name="Tabby FZ LLC",
        domain="careers.tabby.ai",
        source_url="https://careers.tabby.ai/jobs",
        source_type="careers",
    )
    db.commit()

    assert created_first is True
    assert created_second is False
    assert first.id == second.id
    assert first.domain == "tabby.ai"
    assert db.query(Company).count() == 1

    sources = db.query(CompanySource).filter(CompanySource.company_id == first.id).all()
    assert {s.url for s in sources} == {"https://tabby.ai/about", "https://careers.tabby.ai/jobs"}


def test_same_url_is_recorded_once_as_source(db: Session) -> None:
    company, _ = find_or_create_company(
        db,
        name="Wio",
        domain="wio.io",
        source_url="https://wio.io/about",
        source_type="about",
    )
    find_or_create_company(
        db,
        name="Wio Bank",
        domain="wio.io",
        source_url="https://wio.io/about",
        source_type="about",
    )
    db.commit()
    assert db.query(CompanySource).filter(CompanySource.company_id == company.id).count() == 1


def test_company_without_domain_is_deduplicated_by_normalized_name(db: Session) -> None:
    first, created = find_or_create_company(
        db, name="Careem LLC", domain=None, source_url="https://a.example/careem"
    )
    second, created_again = find_or_create_company(
        db, name="The Careem", domain=None, source_url="https://b.example/careem"
    )
    db.commit()
    assert created is True
    assert created_again is False
    assert first.id == second.id


def test_company_with_different_domains_stays_separate(db: Session) -> None:
    a, _ = find_or_create_company(db, name="Tabby", domain="tabby.ai")
    b, _ = find_or_create_company(db, name="Tabby", domain="tabby.com")
    db.commit()
    assert a.id != b.id


def test_person_is_deduplicated_by_profile_url(db: Session) -> None:
    company, _ = find_or_create_company(db, name="Tabby", domain="tabby.ai")
    first, created_first = find_or_create_person(
        db,
        full_name="Sara Amjad",
        company=company,
        profile_url="https://www.linkedin.com/in/sara-amjad-123/",
    )
    second, created_second = find_or_create_person(
        db,
        full_name="Sara Amjad",
        company=company,
        profile_url="https://ae.linkedin.com/in/sara-amjad-123",
    )
    db.commit()
    assert created_first is True
    assert created_second is False
    assert first.id == second.id
    assert db.query(Person).count() == 1


def test_person_same_name_at_same_company_is_merged(db: Session) -> None:
    company, _ = find_or_create_company(db, name="Tabby", domain="tabby.ai")
    first, _ = find_or_create_person(db, full_name="Sara Amjad", company=company)
    second, created = find_or_create_person(db, full_name="  sara   amjad ", company=company)
    db.commit()
    assert created is False
    assert first.id == second.id


def test_person_same_name_at_different_company_stays_separate(db: Session) -> None:
    tabby, _ = find_or_create_company(db, name="Tabby", domain="tabby.ai")
    tamara, _ = find_or_create_company(db, name="Tamara", domain="tamara.co")
    first, _ = find_or_create_person(db, full_name="Sara Amjad", company=tabby)
    second, created = find_or_create_person(db, full_name="Sara Amjad", company=tamara)
    db.commit()
    assert created is True
    assert first.id != second.id
