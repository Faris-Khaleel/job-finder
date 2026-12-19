from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.enums import ApplicationStatus, JobContactRole
from app.models import (
    ApplicationContact,
    ApplicationEvent,
    CandidateCV,
    CandidateProfile,
    Company,
    ContactMethod,
    JobApplication,
    JobContact,
    JobMatch,
    JobOpening,
    JobSource,
    Person,
    SuppressionEntry,
)
from app.services.applications import (
    ApplicationError,
    ApplicationStatusError,
    DuplicateApplicationError,
    DuplicateOutreachError,
    InvalidTransitionError,
    OutreachNotAllowedError,
    add_application_note,
    application_history,
    create_application,
    expire_applications_for_inactive_jobs,
    get_or_create_application,
    list_pending_followups,
    normalize_application_status,
    record_application_contact,
    shortlisted_export,
    transition_application,
    update_application,
    update_application_contact,
)

NOW = datetime(2026, 12, 17, 9, 0, tzinfo=UTC)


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
        workplace_type="hybrid",
        employment_type="full-time",
        posted_at=datetime(2026, 12, 15, tzinfo=UTC),
        is_active=True,
        raw={"jobspy": {"job_url_direct": "https://acme.ae/careers/123"}},
    )
    base.update(overrides)
    job = JobOpening(**base)
    db.add(job)
    db.flush()
    return job


def _profile(db: Session, name: str = "Faris Khaleel") -> CandidateProfile:
    profile = CandidateProfile(name=name, is_active=True)
    db.add(profile)
    db.flush()
    return profile


def _cv(db: Session, profile: CandidateProfile) -> CandidateCV:
    cv = CandidateCV(
        profile_id=profile.id,
        name="Faris QA CV",
        version="v3",
        file_path="cvs/faris-qa-v3.pdf",
        is_active=True,
    )
    db.add(cv)
    db.flush()
    return cv


def _person(
    db: Session,
    company: Company,
    *,
    name: str = "Aisha Khan",
    title: str = "QA Engineering Manager",
    department: str = "quality_assurance",
    review: str = "approved",
    outreach: str = "approved",
    suppressed: bool = False,
) -> Person:
    person = Person(
        full_name=name,
        normalized_name=name.lower(),
        current_title=title,
        current_company_id=company.id,
        department=department,
        seniority="manager",
        review_status=review,
        outreach_status=outreach,
        suppressed=suppressed,
        confidence=0.8,
        linkedin_url="https://www.linkedin.com/in/aisha",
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
) -> ContactMethod:
    method = ContactMethod(
        person_id=person.id,
        type="email",
        value=value,
        normalized_value=value.lower(),
        classification=classification,
        provider=provider,
        confidence=0.8,
        is_public=True,
    )
    db.add(method)
    db.flush()
    return method


def _job_contact(db: Session, job: JobOpening, person: Person, score: float = 90.0) -> JobContact:
    row = JobContact(
        job_id=job.id,
        person_id=person.id,
        role_type=JobContactRole.HIRING_MANAGER.value,
        relevance_score=score,
        confidence=0.8,
        reasons=["people manager in the posting's department"],
        status="suggested",
    )
    db.add(row)
    db.flush()
    return row


def test_status_normalization_and_enum_completeness() -> None:
    expected = {
        "discovered",
        "shortlisted",
        "not_relevant",
        "ready_to_apply",
        "applied",
        "contacted_recruiter",
        "follow_up_required",
        "interview_scheduled",
        "rejected",
        "offer_received",
        "closed",
        "expired",
    }
    assert {status.value for status in ApplicationStatus} == expected
    assert normalize_application_status("  APPLIED ") == ApplicationStatus.APPLIED
    assert normalize_application_status(ApplicationStatus.OFFER_RECEIVED) is (
        ApplicationStatus.OFFER_RECEIVED
    )
    with pytest.raises(ApplicationStatusError):
        normalize_application_status("ghosted")


def test_create_application_prevents_duplicates_and_records_initial_event(db: Session) -> None:
    company = _company(db)
    job = _job(db, company)
    profile = _profile(db)
    cv = _cv(db, profile)
    app = create_application(
        db,
        job=job,
        profile_id=profile.id,
        cv=cv.id,
        status="shortlisted",
        notes="Promising API automation role",
        follow_up_at=NOW + timedelta(days=3),
        created_by="tester",
        occurred_at=NOW,
    )
    assert app.status == "shortlisted"
    assert app.cv_id == cv.id
    assert app.profile_id == profile.id
    assert app.created_by == "tester"
    assert app.follow_up_at == NOW + timedelta(days=3)
    events = application_history(db, app.id)
    assert len(events) == 1
    assert events[0].kind == "created"
    assert events[0].to_status == "shortlisted"
    assert events[0].note == "Promising API automation role"
    occurred = events[0].occurred_at
    assert (occurred if occurred.tzinfo else occurred.replace(tzinfo=UTC)) == NOW
    assert events[0].payload["cv_name"] == "Faris QA CV"
    assert events[0].payload["cv_version"] == "v3"
    assert events[0].payload["job_id"] == str(job.id)

    with pytest.raises(DuplicateApplicationError):
        create_application(db, job=job, profile_id=profile.id)

    again, created = get_or_create_application(db, job=job, profile_id=profile.id)
    assert created is False
    assert again.id == app.id
    assert len(db.scalars(select(JobApplication)).all()) == 1


def test_create_application_can_resolve_recommended_cv(db: Session) -> None:
    company = _company(db)
    job = _job(db, company)
    profile = _profile(db)
    cv = _cv(db, profile)
    match = JobMatch(
        job_id=job.id,
        profile_id=profile.id,
        recommended_cv_id=cv.id,
        score=82.0,
        breakdown={"passed_threshold": True},
    )
    db.add(match)
    db.flush()
    app = create_application(
        db, job=job, profile_id=profile.id, status=ApplicationStatus.DISCOVERED
    )
    assert app.cv_id == cv.id
    assert app.status == "discovered"


def test_create_application_rejects_cv_from_another_profile(db: Session) -> None:
    company = _company(db)
    job = _job(db, company)
    profile = _profile(db)
    other_profile = _profile(db, name="Other Person")
    other_cv = _cv(db, other_profile)
    with pytest.raises(ApplicationError):
        create_application(db, job=job, profile_id=profile.id, cv=other_cv.id)
    assert db.scalars(select(JobApplication)).all() == []


def test_transitions_validate_append_events_and_track_timestamps(db: Session) -> None:
    company = _company(db)
    job = _job(db, company)
    app = create_application(db, job=job, status="discovered", created_by="tester", occurred_at=NOW)
    with pytest.raises(InvalidTransitionError):
        transition_application(db, app, "offer_received", occurred_at=NOW)
    assert app.status == "discovered"

    transition_application(
        db,
        app,
        ApplicationStatus.SHORTLISTED,
        note="good fit",
        occurred_at=NOW + timedelta(hours=1),
    )
    transition_application(
        db,
        app,
        "ready_to_apply",
        follow_up_at=NOW + timedelta(days=2),
        occurred_at=NOW + timedelta(hours=2),
    )
    assert app.status == "ready_to_apply"
    assert app.follow_up_at == NOW + timedelta(days=2)
    applied_at = NOW + timedelta(hours=3)
    transition_application(db, app, "applied", occurred_at=applied_at)
    assert app.applied_at == applied_at
    contacted_at = NOW + timedelta(days=1)
    transition_application(db, app, "contacted_recruiter", occurred_at=contacted_at)
    assert app.last_contact_at == contacted_at
    transition_application(
        db,
        app,
        "interview_scheduled",
        interview_at=NOW + timedelta(days=5),
        occurred_at=contacted_at,
    )
    assert app.interview_at == NOW + timedelta(days=5)
    transition_application(db, app, "rejected", note="position filled", occurred_at=contacted_at)
    assert app.closed_at == contacted_at
    transition_application(db, app, "closed", occurred_at=contacted_at + timedelta(days=1))
    assert app.closed_at == contacted_at

    events = application_history(db, app.id)
    assert [event.kind for event in events] == [
        "created",
        *["status_change"] * 7,
    ]
    assert [event.to_status for event in events] == [
        "discovered",
        "shortlisted",
        "ready_to_apply",
        "applied",
        "contacted_recruiter",
        "interview_scheduled",
        "rejected",
        "closed",
    ]
    applied_event = next(event for event in events if event.to_status == "applied")
    assert applied_event.from_status == "ready_to_apply"
    assert applied_event.payload["changes"]["applied_at"] == applied_at.isoformat()
    note_event = next(event for event in events if event.to_status == "shortlisted")
    assert note_event.note == "good fit"

    # Same-status repeats are idempotent no-ops with no event spam.
    count_before = len(application_history(db, app.id))
    transition_application(db, app, "closed", occurred_at=contacted_at + timedelta(days=2))
    assert len(application_history(db, app.id)) == count_before
    # Metadata-only repeat on same status records an update event.
    update_application(db, app, notes="updated note", occurred_at=contacted_at + timedelta(days=3))
    assert app.notes == "updated note"
    add_application_note(db, app, "call scheduled", occurred_at=contacted_at + timedelta(days=4))
    history = application_history(db, app.id)
    assert history[-2].kind == "update"
    assert history[-2].payload == {"changes": {"notes": "updated note"}}
    assert history[-1].kind == "note"
    assert history[-1].note == "call scheduled"

    # Re-opening a closed application clears closed_at.
    transition_application(db, app, "shortlisted", occurred_at=contacted_at + timedelta(days=5))
    assert app.closed_at is None


def test_transition_metadata_only_change_and_cv_switch(db: Session) -> None:
    company = _company(db)
    job = _job(db, company)
    profile = _profile(db)
    cv1 = _cv(db, profile)
    cv2 = CandidateCV(profile_id=profile.id, name="Faris SDET CV", version="v1", is_active=True)
    db.add(cv2)
    db.flush()
    app = create_application(
        db,
        job=job,
        profile_id=profile.id,
        cv=cv1.id,
        occurred_at=NOW - timedelta(hours=1),
    )
    new_follow = NOW + timedelta(days=7)
    transition_application(
        db, app, "discovered", follow_up_at=new_follow, cv=cv2.id, occurred_at=NOW
    )
    assert app.status == "discovered"
    assert app.follow_up_at == new_follow
    assert app.cv_id == cv2.id
    events = application_history(db, app.id)
    assert len(events) == 2
    assert events[-1].kind == "update"
    assert events[-1].payload["changes"]["cv_id"] == str(cv2.id)

    updated = update_application(
        db, app, follow_up_at=None, notes="", occurred_at=NOW + timedelta(hours=1)
    )
    assert updated.follow_up_at is None
    assert updated.notes == ""
    assert update_application(db, app, notes="") is app


def test_outreach_validation_duplicate_guard_and_status_updates(db: Session) -> None:
    company = _company(db)
    job = _job(db, company)
    app = create_application(db, job=job, status="ready_to_apply", occurred_at=NOW)
    manager = _person(db, company)
    email = _email(db, manager, "aisha@acme.ae")
    job_contact = _job_contact(db, job, manager)

    planned = record_application_contact(
        db,
        app,
        manager,
        channel="email",
        status="planned",
        notes="prepare intro",
        job_contact=job_contact,
        occurred_at=NOW,
    )
    assert planned.status == "planned"
    assert planned.contact_method_id is None
    assert planned.role_type == JobContactRole.HIRING_MANAGER.value
    assert planned.job_contact_id == job_contact.id
    with pytest.raises(DuplicateOutreachError):
        record_application_contact(db, app, manager, channel="email", occurred_at=NOW)
    # Different channel for the same person is distinct.
    linkedin = record_application_contact(
        db, app, manager, channel="linkedin", status="planned", occurred_at=NOW
    )
    assert linkedin.channel == "linkedin"

    # Planned -> contacted requires approval + an exportable email on file.
    contacted = update_application_contact(
        db, planned, "contacted", occurred_at=NOW + timedelta(hours=1)
    )
    assert contacted.status == "contacted"
    assert contacted.contacted_at == NOW + timedelta(hours=1)
    assert contacted.contact_method_id == email.id
    assert app.last_contact_at == NOW + timedelta(hours=1)

    responded = update_application_contact(
        db, planned, "responded", notes="replied", occurred_at=NOW + timedelta(hours=2)
    )
    assert responded.status == "responded"
    assert responded.notes == "replied"
    with pytest.raises(InvalidTransitionError):
        update_application_contact(db, planned, "planned")
    with pytest.raises(ApplicationError):
        update_application_contact(db, planned, "unknown")

    second_manager = _person(db, company, name="Second Manager")
    second_email = _email(db, second_manager, "second@acme.ae")
    direct = record_application_contact(
        db,
        app,
        second_manager,
        channel="email",
        contact_method=second_email.id,
        status="contacted",
        occurred_at=NOW + timedelta(hours=3),
    )
    assert direct.contact_method_id == second_email.id
    assert direct.status == "contacted"
    assert app.last_contact_at == NOW + timedelta(hours=3)
    kinds = [event.kind for event in application_history(db, app.id)]
    assert kinds == [
        "created",
        "contact_planned",
        "contact_planned",
        "contact_logged",
        "contact_updated",
        "contact_logged",
    ]


def test_outreach_refuses_inferred_unapproved_suppressed_and_bad_methods(db: Session) -> None:
    company = _company(db)
    job = _job(db, company)
    app = create_application(db, job=job, status="ready_to_apply", occurred_at=NOW)

    unapproved = _person(
        db,
        company,
        name="Unapproved Person",
        review="needs_review",
        outreach="not_eligible",
    )
    _email(db, unapproved, "unapproved@acme.ae")
    planned = record_application_contact(
        db, app, unapproved, channel="email", status="planned", occurred_at=NOW
    )
    with pytest.raises(OutreachNotAllowedError):
        record_application_contact(
            db, app, unapproved, channel="linkedin", status="contacted", occurred_at=NOW
        )
    with pytest.raises(OutreachNotAllowedError):
        update_application_contact(db, planned, "contacted", occurred_at=NOW)
    assert planned.status == "planned"

    inferred = _person(db, company, name="Inferred Person")
    inferred_email = _email(
        db,
        inferred,
        "inferred@acme.ae",
        classification="inferred",
        provider="pattern_inference",
    )
    with pytest.raises(OutreachNotAllowedError):
        record_application_contact(
            db,
            app,
            inferred,
            channel="email",
            contact_method=inferred_email.id,
            status="contacted",
            occurred_at=NOW,
        )
    assert db.scalars(select(ApplicationContact)).all() == [planned]

    suppressed = _person(db, company, name="Suppressed Person", suppressed=True)
    with pytest.raises(OutreachNotAllowedError):
        record_application_contact(
            db,
            app,
            suppressed,
            channel="email",
            status="contacted",
            occurred_at=NOW,
        )

    listed = _person(db, company, name="Listed Person")
    listed_email = _email(db, listed, "listed@acme.ae")
    db.add(
        SuppressionEntry(
            type="email",
            value=listed_email.value,
            normalized_value=listed_email.normalized_value,
            reason="removal request",
        )
    )
    db.flush()
    with pytest.raises(OutreachNotAllowedError):
        record_application_contact(
            db,
            app,
            listed,
            channel="email",
            contact_method=listed_email.id,
            status="contacted",
            occurred_at=NOW,
        )

    valid = _person(db, company, name="Valid Person")
    valid_email = _email(db, valid, "valid@acme.ae")
    other = _person(db, company, name="Other Person")
    other_email = _email(db, other, "other@acme.ae")
    with pytest.raises(ApplicationError):
        record_application_contact(
            db,
            app,
            valid,
            channel="email",
            contact_method=other_email.id,
            status="contacted",
            occurred_at=NOW,
        )
    with pytest.raises(ApplicationError):
        record_application_contact(
            db,
            app,
            valid,
            channel="phone",
            contact_method=valid_email.id,
            status="contacted",
            occurred_at=NOW,
        )
    no_email = _person(db, company, name="No Email Person")
    with pytest.raises(OutreachNotAllowedError):
        record_application_contact(
            db,
            app,
            no_email,
            channel="email",
            status="contacted",
            occurred_at=NOW,
        )
    with pytest.raises(ApplicationError):
        record_application_contact(db, app, valid, channel="email", status="weird", occurred_at=NOW)
    assert db.scalars(select(ApplicationContact)).all() == [planned]
    assert db.scalars(select(JobApplication)).all() == [app]


def test_pending_followups_filters_and_orders(db: Session) -> None:
    company = _company(db)
    jobs = []
    for index in range(6):
        jobs.append(
            _job(
                db,
                company,
                external_id=f"job-{index}",
                url=f"https://www.bayt.com/en/uae/jobs/job-{index}/",
            )
        )
    past_due = create_application(
        db,
        job=jobs[0],
        status="applied",
        follow_up_at=NOW - timedelta(days=1),
        occurred_at=NOW - timedelta(days=3),
    )
    soon = create_application(
        db,
        job=jobs[1],
        status="contacted_recruiter",
        follow_up_at=NOW - timedelta(hours=1),
        occurred_at=NOW - timedelta(days=2),
    )
    future = create_application(
        db,
        job=jobs[2],
        status="applied",
        follow_up_at=NOW + timedelta(days=2),
        occurred_at=NOW - timedelta(days=1),
    )
    no_date = create_application(
        db,
        job=jobs[3],
        status="follow_up_required",
        follow_up_at=None,
        occurred_at=NOW - timedelta(days=1),
    )
    excluded = create_application(
        db,
        job=jobs[4],
        status="rejected",
        follow_up_at=NOW - timedelta(days=5),
        occurred_at=NOW - timedelta(days=6),
    )
    closed = create_application(
        db,
        job=jobs[5],
        status="closed",
        follow_up_at=NOW - timedelta(days=4),
        occurred_at=NOW - timedelta(days=5),
    )
    assert excluded.status == "rejected"
    assert closed.status == "closed"
    pending = list_pending_followups(db, now=NOW)
    assert pending == [past_due, soon, no_date]
    assert future not in pending
    assert list_pending_followups(db, now=NOW, limit=1) == [past_due]
    assert list_pending_followups(db, now=NOW, limit=0) == []


def test_expire_applications_for_inactive_jobs(db: Session) -> None:
    company = _company(db)
    active_job = _job(db, company)
    inactive_job = _job(
        db,
        company,
        external_id="gone-1",
        url="https://www.bayt.com/en/uae/jobs/gone-1/",
        is_active=False,
    )
    active_app = create_application(
        db, job=active_job, status="applied", applied_at=NOW, occurred_at=NOW
    )
    before = create_application(
        db, job=inactive_job, status="shortlisted", occurred_at=NOW - timedelta(days=1)
    )
    applied_on_inactive = create_application(
        db,
        job=_job(
            db,
            company,
            external_id="gone-2",
            url="https://www.bayt.com/en/uae/jobs/gone-2/",
            is_active=False,
        ),
        status="applied",
        applied_at=NOW - timedelta(days=1),
        occurred_at=NOW - timedelta(days=1),
    )
    count = expire_applications_for_inactive_jobs(
        db, now=NOW, statuses={ApplicationStatus.SHORTLISTED}
    )
    assert count == 1
    assert before.status == "expired"
    assert before.closed_at == NOW
    assert applied_on_inactive.status == "applied"
    assert active_app.status == "applied"
    assert application_history(db, before.id)[-1].to_status == "expired"
    assert expire_applications_for_inactive_jobs(db, now=NOW) == 0


def test_shortlisted_export_is_approved_only_and_rechecks_suppression_at_read_time(
    db: Session,
) -> None:
    acme = _company(db)
    job = _job(db, acme)
    source = JobSource(
        job_id=job.id,
        provider="jobspy",
        board="bayt",
        external_id="qa-123",
        url="https://www.bayt.com/en/uae/jobs/qa-123/",
        apply_url="https://acme.ae/careers/apply/123",
        title=job.title,
    )
    db.add(source)
    db.flush()
    profile = _profile(db)
    cv = _cv(db, profile)
    match = JobMatch(
        job_id=job.id,
        profile_id=profile.id,
        recommended_cv_id=cv.id,
        score=84.0,
        matching_skills=["Python"],
        missing_skills=["Kubernetes"],
        disqualifiers=[],
        reasons=["title exactly matches target"],
        scoring_version="hybrid-v1",
    )
    db.add(match)
    db.flush()

    approved = _person(db, acme, name="Approved Manager")
    approved_email = _email(db, approved, "manager@acme.ae")
    _job_contact(db, job, approved, score=95.0)

    inferred_only = _person(db, acme, name="Inferred Person")
    _email(
        db,
        inferred_only,
        "inferred@acme.ae",
        classification="inferred",
        provider="pattern_inference",
    )
    _job_contact(db, job, inferred_only, score=90.0)

    unapproved = _person(
        db,
        acme,
        name="Unapproved Person",
        review="needs_review",
        outreach="not_eligible",
    )
    _email(db, unapproved, "review@acme.ae")
    _job_contact(db, job, unapproved, score=85.0)

    to_suppress = _person(db, acme, name="Suppressed Later")
    suppressed_method = _email(db, to_suppress, "later@acme.ae")
    _job_contact(db, job, to_suppress, score=80.0)

    app = create_application(
        db,
        job=job,
        profile_id=profile.id,
        cv=cv.id,
        status="shortlisted",
        notes="Ready for review",
        follow_up_at=NOW + timedelta(days=2),
        occurred_at=NOW,
    )
    record_application_contact(
        db,
        app,
        approved,
        channel="email",
        contact_method=approved_email.id,
        status="planned",
        occurred_at=NOW,
    )
    draft_job = _job(
        db,
        acme,
        external_id="draft-1",
        url="https://www.bayt.com/en/uae/jobs/draft-1/",
        title="SDET",
    )
    create_application(db, job=draft_job, status="discovered", occurred_at=NOW)
    not_relevant_job = _job(
        db,
        acme,
        external_id="nr-1",
        url="https://www.bayt.com/en/uae/jobs/nr-1/",
        title="Recruiter",
    )
    create_application(db, job=not_relevant_job, status="not_relevant", occurred_at=NOW)

    records = shortlisted_export(db, profile_id=profile.id)
    assert len(records) == 1
    record = records[0]
    assert record["application_id"] == str(app.id)
    assert record["status"] == "shortlisted"
    assert record["title"] == "QA Automation Engineer"
    assert record["company"] == "Acme Fintech"
    assert record["apply_url"] == "https://acme.ae/careers/apply/123"
    assert record["match"]["score"] == 84.0
    assert record["cv"]["version"] == "v3"
    assert record["notes"] == "Ready for review"
    assert record["follow_up_at"] == (NOW + timedelta(days=2)).isoformat()
    assert len(record["contacts"]) == 2
    contacts = {c["full_name"]: c for c in record["contacts"]}
    assert set(contacts) == {"Approved Manager", "Suppressed Later"}
    assert contacts["Approved Manager"]["role_type"] == JobContactRole.HIRING_MANAGER.value
    assert contacts["Approved Manager"]["emails"] == [
        {
            "email": "manager@acme.ae",
            "classification": "publicly_published",
            "is_public": True,
            "verified_at": None,
        }
    ]
    assert record["logged_contacts"][0]["status"] == "planned"
    assert record["logged_contacts"][0]["person_id"] == str(approved.id)

    # Adding a suppression after approval must hide the contact immediately.
    db.add(
        SuppressionEntry(
            type="email",
            value=suppressed_method.value,
            normalized_value=suppressed_method.normalized_value,
            reason="opt out",
        )
    )
    db.flush()
    after_suppression = shortlisted_export(db, profile_id=profile.id)
    assert [c["full_name"] for c in after_suppression[0]["contacts"]] == ["Approved Manager"]

    # Suppressing the domain (company) blocks export entirely.
    db.add(
        SuppressionEntry(
            type="domain",
            value="acme.ae",
            normalized_value="acme.ae",
            reason="company do not contact",
        )
    )
    db.flush()
    after_domain = shortlisted_export(db, profile_id=profile.id)
    assert after_domain[0]["contacts"] == []
    assert after_domain[0]["match"]["score"] == 84.0

    # Status filtering and defaults.
    assert shortlisted_export(db, statuses={"applied"}) == []
    assert [r["application_id"] for r in shortlisted_export(db)] == [str(app.id)]


def test_application_apply_url_falls_back_to_raw_jobspy_payload(db: Session) -> None:
    company = _company(db)
    job = _job(
        db,
        company,
        raw={"jobspy": {"job_url_direct": "https://acme.ae/direct-apply"}},
    )
    app = create_application(db, job=job, status="shortlisted", occurred_at=NOW)
    record = shortlisted_export(db)[0]
    assert record["application_id"] == str(app.id)
    assert record["apply_url"] == "https://acme.ae/direct-apply"
    assert application_history(db, app.id)[0].kind == "created"
    assert isinstance(db.scalars(select(ApplicationEvent)).all()[0], ApplicationEvent)


def test_application_event_table_indexes_match_migration() -> None:
    indexes = {index.name for index in ApplicationEvent.__table__.indexes}
    assert {
        "ix_application_events_application_id",
        "ix_application_events_kind",
        "ix_application_events_occurred_at",
        "ix_application_events_app_time",
    } <= indexes
