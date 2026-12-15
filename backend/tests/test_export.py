from __future__ import annotations

import uuid

from sqlalchemy.orm import Session

from app.api.routes import approved_records
from app.enums import ContactClassification, OutreachStatus, ReviewStatus
from app.models import CampaignContact, Company, ContactMethod, Person


def _company(db: Session) -> Company:
    company = Company(name="Tabby", normalized_name="tabby", domain="tabby.ai", industry="Fintech")
    db.add(company)
    db.flush()
    return company


def _person(
    db: Session,
    company: Company,
    *,
    name: str,
    review: ReviewStatus,
    outreach: OutreachStatus,
    classification: ContactClassification,
    email: str,
    suppressed: bool = False,
    score: float = 80.0,
) -> Person:
    person = Person(
        full_name=name,
        normalized_name=name.lower(),
        current_company_id=company.id,
        current_title="QA Manager",
        relevance_score=score,
        review_status=review.value,
        outreach_status=outreach.value,
        suppressed=suppressed,
    )
    db.add(person)
    db.flush()
    db.add(
        ContactMethod(
            person_id=person.id,
            type="email",
            value=email,
            normalized_value=email,
            classification=classification.value,
            is_public=classification == ContactClassification.PUBLICLY_PUBLISHED,
        )
    )
    db.flush()
    return person


def test_export_contains_only_approved_non_suppressed_people(db: Session) -> None:
    company = _company(db)
    _person(
        db,
        company,
        name="Sara Amjad",
        review=ReviewStatus.APPROVED,
        outreach=OutreachStatus.APPROVED,
        classification=ContactClassification.PUBLICLY_PUBLISHED,
        email="sara@tabby.ai",
        score=92,
    )
    _person(
        db,
        company,
        name="Omar Pending",
        review=ReviewStatus.NEEDS_REVIEW,
        outreach=OutreachStatus.NEEDS_REVIEW,
        classification=ContactClassification.PUBLICLY_PUBLISHED,
        email="omar@tabby.ai",
        score=95,
    )
    _person(
        db,
        company,
        name="Rejected Person",
        review=ReviewStatus.REJECTED,
        outreach=OutreachStatus.NOT_ELIGIBLE,
        classification=ContactClassification.PUBLICLY_PUBLISHED,
        email="rejected@tabby.ai",
    )
    _person(
        db,
        company,
        name="Suppressed Person",
        review=ReviewStatus.APPROVED,
        outreach=OutreachStatus.APPROVED,
        classification=ContactClassification.PUBLICLY_PUBLISHED,
        email="suppressed@tabby.ai",
        suppressed=True,
    )
    db.commit()

    records = approved_records(db)
    assert [r.person for r in records] == ["Sara Amjad"]
    assert records[0].contacts[0].email == "sara@tabby.ai"
    assert records[0].relevance_score == 92


def test_inferred_and_unverified_addresses_are_never_exported(db: Session) -> None:
    company = _company(db)
    for name, classification, email in [
        ("Inferred Person", ContactClassification.INFERRED, "inferred@tabby.ai"),
        ("Unverified Person", ContactClassification.UNVERIFIED, "unverified@tabby.ai"),
        ("Invalid Person", ContactClassification.INVALID, "invalid@tabby.ai"),
        ("Catch All Person", ContactClassification.CATCH_ALL, "catchall@tabby.ai"),
    ]:
        _person(
            db,
            company,
            name=name,
            review=ReviewStatus.APPROVED,
            outreach=OutreachStatus.APPROVED,
            classification=classification,
            email=email,
        )
    db.commit()
    assert approved_records(db) == []


def test_domain_validated_and_provider_verified_are_exportable(db: Session) -> None:
    company = _company(db)
    for name, classification, email in [
        ("Domain Person", ContactClassification.DOMAIN_VALIDATED, "domain@tabby.ai"),
        ("Provider Person", ContactClassification.PROVIDER_VERIFIED, "provider@tabby.ai"),
    ]:
        _person(
            db,
            company,
            name=name,
            review=ReviewStatus.APPROVED,
            outreach=OutreachStatus.APPROVED,
            classification=classification,
            email=email,
        )
    db.commit()
    records = approved_records(db)
    assert {r.person for r in records} == {"Domain Person", "Provider Person"}
    by_name = {r.person: r for r in records}
    assert by_name["Domain Person"].contacts[0].classification == "domain_validated"


def test_campaign_filter_only_returns_approved_campaign_members(db: Session) -> None:
    company = _company(db)
    campaign_id = uuid.uuid4()
    member = _person(
        db,
        company,
        name="Campaign Member",
        review=ReviewStatus.APPROVED,
        outreach=OutreachStatus.APPROVED,
        classification=ContactClassification.DOMAIN_VALIDATED,
        email="member@tabby.ai",
    )
    outsider = _person(
        db,
        company,
        name="Other Approved",
        review=ReviewStatus.APPROVED,
        outreach=OutreachStatus.APPROVED,
        classification=ContactClassification.DOMAIN_VALIDATED,
        email="other@tabby.ai",
    )
    db.add(
        CampaignContact(
            campaign_id=campaign_id,
            person_id=member.id,
            company_id=company.id,
            relevance_score=80,
            confidence=0.8,
        )
    )
    db.commit()
    records = approved_records(db, campaign_id)
    assert [r.person for r in records] == ["Campaign Member"]
    assert outsider.full_name == "Other Approved"
