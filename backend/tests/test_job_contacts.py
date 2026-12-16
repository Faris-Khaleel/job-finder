from __future__ import annotations

from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.enums import JobContactRole
from app.models import (
    Company,
    ContactMethod,
    EmploymentHistory,
    JobContact,
    JobOpening,
    Person,
    SuppressionEntry,
)
from app.services.job_contacts import (
    eligible_email_methods,
    is_exportable_contact,
    score_contacts_for_jobs,
    score_job_contact,
    score_job_contacts,
)


def _company(db: Session, name: str = "Acme Fintech", domain: str = "acme.ae") -> Company:
    company = Company(
        name=name,
        normalized_name=name.lower(),
        domain=domain,
        website_url=f"https://{domain}",
        industry="Fintech",
        status="active",
        review_status="approved",
        confidence=0.9,
    )
    db.add(company)
    db.flush()
    return company


def _job(db: Session, company: Company, **overrides) -> JobOpening:
    base = dict(
        company_id=company.id,
        title="QA Automation Engineer",
        department="quality_assurance",
        location="Dubai, United Arab Emirates",
        location_city="Dubai",
        location_country="United Arab Emirates",
        url="https://www.bayt.com/en/uae/jobs/qa-123/",
        provider="jobspy",
        board="bayt",
        external_id="qa-123",
        description="API and UI test automation with Python and Playwright.",
        is_active=True,
    )
    base.update(overrides)
    job = JobOpening(**base)
    db.add(job)
    db.flush()
    return job


def _person(
    db: Session,
    company: Company,
    *,
    name: str,
    title: str,
    department: str,
    seniority: str = "ic",
    review: str = "approved",
    outreach: str = "approved",
    suppressed: bool = False,
    confidence: float = 0.8,
    freshness_expires_at: datetime | None = None,
    current_company_id: object = ...,
    linkedin_url: str | None = None,
) -> Person:
    person = Person(
        full_name=name,
        normalized_name=name.lower(),
        current_title=title,
        current_company_id=(company.id if current_company_id is ... else current_company_id),
        department=department,
        seniority=seniority,
        review_status=review,
        outreach_status=outreach,
        suppressed=suppressed,
        confidence=confidence,
        freshness_expires_at=freshness_expires_at,
        linkedin_url=linkedin_url,
        primary_profile_url=linkedin_url,
    )
    db.add(person)
    db.flush()
    return person


def _email(
    db: Session,
    person: Person,
    value: str,
    *,
    classification: str = "publicly_published",
    provider: str | None = "careers_page",
    confidence: float = 0.8,
    is_public: bool = True,
) -> ContactMethod:
    method = ContactMethod(
        person_id=person.id,
        type="email",
        value=value,
        normalized_value=value.lower(),
        classification=classification,
        provider=provider,
        confidence=confidence,
        is_public=is_public,
    )
    db.add(method)
    db.flush()
    return method


def test_contact_roles_ranking_and_suppression_filtering(db: Session) -> None:
    acme = _company(db)
    rival = _company(db, name="Rival Corp", domain="rival.ae")
    job = _job(db, acme)
    now = datetime(2026, 12, 17, tzinfo=UTC)

    qa_manager = _person(
        db,
        acme,
        name="Aisha Khan",
        title="QA Engineering Manager",
        department="quality_assurance",
        seniority="manager",
    )
    qa_manager_email = _email(db, qa_manager, "aisha@acme.ae")

    qa_engineer = _person(
        db,
        acme,
        name="Omar Ali",
        title="QA Automation Engineer",
        department="quality_assurance",
        seniority="ic",
        freshness_expires_at=now - timedelta(days=2),
    )
    _email(
        db,
        qa_engineer,
        "omar@acme.ae",
        classification="provider_verified",
        provider="smtp",
    )

    recruiter = _person(
        db,
        acme,
        name="Sara Noor",
        title="Technical Recruiter",
        department="human_resources",
    )
    _email(db, recruiter, "sara@acme.ae")

    eng_manager = _person(
        db,
        acme,
        name="Rami Haddad",
        title="Engineering Manager",
        department="engineering",
        seniority="manager",
    )
    _email(db, eng_manager, "rami@acme.ae")

    sales = _person(
        db,
        acme,
        name="Nadia Saeed",
        title="Account Executive",
        department="sales",
    )
    _email(db, sales, "nadia@acme.ae")

    inferred = _person(
        db,
        acme,
        name="Yousef Salem",
        title="Automation Engineer",
        department="quality_assurance",
    )
    inferred_method = _email(
        db,
        inferred,
        "yousef@acme.ae",
        classification="inferred",
        provider="pattern_inference",
        confidence=0.3,
        is_public=False,
    )

    suppressed = _person(
        db,
        acme,
        name="Hidden Person",
        title="QA Manager",
        department="quality_assurance",
        seniority="manager",
        suppressed=True,
    )
    _email(db, suppressed, "hidden@acme.ae")

    suppressed_by_list = _person(
        db,
        acme,
        name="Listed Person",
        title="QA Lead",
        department="quality_assurance",
        seniority="lead",
    )
    listed_email = _email(db, suppressed_by_list, "listed@acme.ae")
    db.add(
        SuppressionEntry(
            type="email",
            value=listed_email.value,
            normalized_value=listed_email.normalized_value,
            reason="requested removal",
        )
    )
    db.flush()

    rejected = _person(
        db,
        acme,
        name="Rejected Person",
        title="QA Manager",
        department="quality_assurance",
        seniority="manager",
        review="rejected",
        outreach="not_eligible",
    )
    _email(db, rejected, "rejected@acme.ae")

    unapproved = _person(
        db,
        acme,
        name="New Contact",
        title="QA Engineer",
        department="quality_assurance",
        review="needs_review",
        outreach="not_eligible",
    )
    _email(db, unapproved, "new@acme.ae")

    linkedin_only = _person(
        db,
        acme,
        name="Profile Only",
        title="SDET",
        department="quality_assurance",
        linkedin_url="https://www.linkedin.com/in/profile-only",
    )

    agency = _person(
        db,
        acme,
        name="Agency Recruiter",
        title="Talent Partner",
        department="human_resources",
        current_company_id=rival.id,
    )
    db.add(EmploymentHistory(person_id=agency.id, company_id=acme.id, title="Talent Partner"))
    db.flush()

    rows = score_job_contacts(db, job, limit=25, now=now, settings=None)
    by_person = {row.person_id: row for row in rows}
    assert by_person[qa_manager.id].role_type == JobContactRole.HIRING_MANAGER.value
    assert by_person[qa_engineer.id].role_type == JobContactRole.EMPLOYEE.value
    assert by_person[recruiter.id].role_type == JobContactRole.INTERNAL_RECRUITER.value
    assert by_person[eng_manager.id].role_type == JobContactRole.HIRING_MANAGER.value
    assert by_person[sales.id].role_type == JobContactRole.OTHER.value
    assert by_person[inferred.id].role_type == JobContactRole.EMPLOYEE.value
    assert by_person[agency.id].role_type == JobContactRole.AGENCY_RECRUITER.value
    assert suppressed.id not in by_person
    assert suppressed_by_list.id not in by_person
    assert rejected.id not in by_person

    scores = [row.relevance_score for row in rows]
    assert scores == sorted(scores, reverse=True)
    assert rows[0].person_id == qa_manager.id
    assert by_person[qa_manager.id].relevance_score == 100.0
    assert by_person[qa_manager.id].confidence == 0.8
    assert any("people manager" in reason for reason in by_person[qa_manager.id].reasons)
    assert any(
        "freshness window has expired" in reason for reason in by_person[qa_engineer.id].reasons
    )
    assert by_person[unapproved.id].breakdown["contactability"] == 0.65
    assert by_person[inferred.id].breakdown["contactability"] == 0.25
    assert by_person[linkedin_only.id].breakdown["contactability"] == 0.30
    assert by_person[agency.id].reasons[0] == ("recruiter at another company linked to the posting")

    assert is_exportable_contact(qa_manager_email) is True
    assert is_exportable_contact(inferred_method) is False
    assert eligible_email_methods(db, qa_manager, company=acme) == [qa_manager_email]
    # Unapproved people cannot be exported, but policy check without approval is explicit.
    assert eligible_email_methods(db, unapproved, company=acme) == []
    assert len(eligible_email_methods(db, unapproved, company=acme, require_approved=False)) == 1
    # Inferred-only and suppressed people are never exportable.
    assert eligible_email_methods(db, inferred, company=acme) == []
    assert eligible_email_methods(db, suppressed_by_list, company=acme) == []
    assert eligible_email_methods(db, linkedin_only, company=acme) == []
    assert eligible_email_methods(db, suppressed, company=acme) == []

    assert {
        row.id for row in db.scalars(select(JobContact).where(JobContact.job_id == job.id))
    } == {row.id for row in rows}


def test_email_method_sorting_excludes_inferred_and_suppressed(db: Session) -> None:
    acme = _company(db)
    person = _person(
        db,
        acme,
        name="Multi Email",
        title="QA Manager",
        department="quality_assurance",
        seniority="manager",
    )
    low = _email(
        db,
        person,
        "low@acme.ae",
        classification="domain_validated",
        provider="smtp",
        confidence=0.6,
    )
    high = _email(
        db,
        person,
        "high@acme.ae",
        classification="provider_verified",
        provider="smtp",
        confidence=0.9,
    )
    _email(
        db,
        person,
        "inferred@acme.ae",
        classification="inferred",
        provider="pattern_inference",
    )
    db.flush()
    assert eligible_email_methods(db, person, company=acme) == [high, low]

    db.add(
        SuppressionEntry(
            type="email",
            value=high.value,
            normalized_value=high.normalized_value,
            reason="bounce",
        )
    )
    db.flush()
    # Any suppressed address on a person is a do-not-contact promise for that person.
    assert eligible_email_methods(db, person, company=acme) == []


def test_score_job_contact_can_be_called_without_scoring(db: Session) -> None:
    acme = _company(db)
    job = _job(db, acme)
    person = _person(
        db,
        acme,
        name="Solo Manager",
        title="Head of Quality",
        department="quality_assurance",
        seniority="head",
    )
    _email(db, person, "head@acme.ae")
    result = score_job_contact(db, job, person)
    role_type, score, confidence, reasons, breakdown = result
    assert role_type == JobContactRole.HIRING_MANAGER.value
    assert 0 < score <= 100
    assert 0 <= confidence <= 1
    assert reasons
    assert breakdown["role_type"] == JobContactRole.HIRING_MANAGER.value
    assert breakdown["computed_with"] == "deterministic-contact-v1"


def test_rescoring_limits_and_preserves_manual_contact_status(db: Session) -> None:
    acme = _company(db)
    job = _job(db, acme)
    people = []
    for index, seniority in enumerate(["manager", "lead", "senior_ic", "ic"]):
        person = _person(
            db,
            acme,
            name=f"Person {index}",
            title="QA Automation Engineer",
            department="quality_assurance",
            seniority=seniority,
        )
        _email(db, person, f"person{index}@acme.ae")
        people.append(person)
    rows = score_job_contacts(db, job, limit=2, now=datetime(2026, 12, 17, tzinfo=UTC))
    assert len(rows) == 2
    lowest_kept = rows[-1]
    lowest_kept.status = "reviewed"
    db.flush()

    rescored = score_job_contacts(db, job, limit=1, now=datetime(2026, 12, 17, tzinfo=UTC))
    assert len(rescored) == 1
    all_rows = db.scalars(select(JobContact).where(JobContact.job_id == job.id)).all()
    assert {row.id for row in all_rows} == {rescored[0].id, lowest_kept.id}
    assert lowest_kept.status == "reviewed"

    inactive = _job(
        db,
        acme,
        external_id="inactive-1",
        url="https://www.bayt.com/en/uae/jobs/inactive-1/",
        is_active=False,
    )
    stats = score_contacts_for_jobs(db, company_id=acme.id, now=datetime(2026, 12, 17, tzinfo=UTC))
    assert stats["jobs"] == 1
    assert db.scalars(select(JobContact).where(JobContact.job_id == inactive.id)).all() == []
    assert score_contacts_for_jobs(db, job_ids=[]) == {"jobs": 0, "contacts": 0}
