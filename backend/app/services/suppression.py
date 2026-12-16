"""Suppression policy shared by discovery, review and export.

A suppression entry is a promise not to contact someone again. The promise is
checked wherever a contact could re-enter or leave the system:

* export read time (even if a person row was previously approved);
* review / outreach eligibility;
* discovery and contact upsert (so rediscovery after retention does not
  resurrect a suppressed person).

The ``suppression_list`` table is the source of truth for the four entry types:
``email``, ``domain``, ``person`` and ``company``.
"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.enums import OutreachStatus, ReviewStatus
from app.models import Company, ContactMethod, Person, SuppressionEntry
from app.services.normalize import (
    normalize_company_name,
    normalize_domain,
    normalize_email,
    normalize_name,
)


def normalize_suppression_value(entry_type: str, value: str | None) -> str:
    raw = (value or "").strip()
    if not raw:
        return ""
    if entry_type == "email":
        return normalize_email(raw) or raw.lower()
    if entry_type == "domain":
        return normalize_domain(raw) or raw.lower()
    if entry_type == "person":
        return normalize_name(raw)
    if entry_type == "company":
        return normalize_company_name(raw) or raw.lower()
    return raw.lower()


def _entries(db: Session) -> list[SuppressionEntry]:
    return list(db.scalars(select(SuppressionEntry)).all())


def _email_domain(email: str | None) -> str | None:
    if not email or "@" not in email:
        return None
    return normalize_domain(email.rsplit("@", 1)[1])


def person_suppression_reason(
    db: Session,
    person: Person | None = None,
    *,
    full_name: str | None = None,
    company: Company | None = None,
    emails: list[str] | None = None,
) -> str | None:
    """Return the matching suppression type/reason, or None when allowed."""
    entries = _entries(db)
    if not entries:
        return None
    name = normalize_name(full_name or (person.full_name if person else None))
    company_obj = company
    if company_obj is None and person is not None and person.current_company_id:
        company_obj = db.get(Company, person.current_company_id)
    company_name = normalize_company_name(company_obj.name if company_obj else None)
    company_domain = normalize_domain(company_obj.domain if company_obj else None)
    email_values: list[str] = []
    if emails:
        email_values.extend(e for e in (normalize_email(v) for v in emails) if e)
    if person is not None:
        rows = db.scalars(select(ContactMethod).where(ContactMethod.person_id == person.id)).all()
        email_values.extend(
            m.normalized_value for m in rows if m.type == "email" and m.normalized_value
        )
    email_set = set(email_values)
    email_domains = {d for d in (_email_domain(e) for e in email_values) if d}

    for entry in entries:
        kind = entry.type
        value = entry.normalized_value
        if kind == "person" and name and value == name:
            return f"suppressed person ({value})"
        if kind == "email" and value in email_set:
            return f"suppressed email ({value})"
        if kind == "domain" and value in {company_domain, *email_domains}:
            return f"suppressed domain ({value})"
        if kind == "company" and value in {company_name, company_domain}:
            return f"suppressed company ({value})"
    return None


def is_person_suppressed(db: Session, person: Person) -> bool:
    return person_suppression_reason(db, person) is not None


def email_suppressed(db: Session, email: str, *, company: Company | None = None) -> bool:
    normalized = normalize_email(email)
    if not normalized:
        return False
    domain = _email_domain(normalized)
    company_name = normalize_company_name(company.name if company else None)
    company_domain = normalize_domain(company.domain if company else None)
    for entry in _entries(db):
        if entry.type == "email" and entry.normalized_value == normalized:
            return True
        if entry.type == "domain" and entry.normalized_value in {domain, company_domain}:
            return True
        if entry.type == "company" and entry.normalized_value in {company_name, company_domain}:
            return True
    return False


def reconcile_person_suppression(db: Session, person: Person) -> None:
    """Apply the suppression list to a person row (idempotent)."""
    reason = person_suppression_reason(db, person)
    if reason:
        person.suppressed = True
        person.review_status = ReviewStatus.REJECTED.value
        person.outreach_status = OutreachStatus.SUPPRESSED.value
    elif person.suppressed:
        # The matching entry was removed; return the person to human review.
        person.suppressed = False
        if person.review_status == ReviewStatus.REJECTED.value:
            person.review_status = ReviewStatus.NEEDS_REVIEW.value
        if person.outreach_status == OutreachStatus.SUPPRESSED.value:
            person.outreach_status = OutreachStatus.NEEDS_REVIEW.value


def reconcile_all_people(db: Session) -> int:
    changed = 0
    for person in db.scalars(select(Person)).all():
        before = (person.suppressed, person.review_status, person.outreach_status)
        reconcile_person_suppression(db, person)
        if before != (person.suppressed, person.review_status, person.outreach_status):
            changed += 1
    return changed
