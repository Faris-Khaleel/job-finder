from __future__ import annotations

import re
from datetime import UTC, datetime

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.models import Company, CompanyDomain, CompanySource, Evidence, Person, ProfessionalProfile
from app.services.normalize import (
    clean_text,
    normalize_company_name,
    normalize_domain,
    normalize_name,
)


def get_company_by_domain(db: Session, domain: str | None) -> Company | None:
    d = normalize_domain(domain)
    if not d:
        return None
    domain_row = db.scalar(select(CompanyDomain).where(CompanyDomain.domain == d))
    if domain_row:
        return db.get(Company, domain_row.company_id)
    return db.scalar(select(Company).where(Company.domain == d))


def find_or_create_company(
    db: Session,
    *,
    name: str,
    domain: str | None,
    website_url: str | None = None,
    source_url: str | None = None,
    source_type: str = "web",
    confidence: float = 0.4,
) -> tuple[Company, bool]:
    """Deduplicate by normalised registrable domain, then by exact name.

    Returns (company, created). Name-only matching is deliberately strict: it
    only happens when no domain is known for either side, because merging two
    different companies is worse than keeping a duplicate.
    """
    d = normalize_domain(domain)
    existing = get_company_by_domain(db, d)
    if existing:
        if source_url:
            _add_source(db, existing, source_url, source_type)
        return existing, False

    normalized = normalize_company_name(name)
    if normalized:
        # Companies seen without a domain get a placeholder ``pending-*.invalid``
        # domain so the unique constraint holds. They are still "no domain" for
        # deduplication purposes, otherwise every retry would create a new row.
        # If a domain is later learned for the exact same normalised name, the
        # placeholder is promoted in place instead of creating a duplicate.
        existing = db.scalars(
            select(Company).where(
                Company.normalized_name == normalized,
                or_(Company.domain.is_(None), Company.domain.like("pending-%.invalid")),
            )
        ).first()
        if existing:
            if d:
                existing.domain = d
                if not existing.website_url and website_url:
                    existing.website_url = website_url
                if db.scalar(select(CompanyDomain).where(CompanyDomain.domain == d)) is None:
                    db.add(
                        CompanyDomain(
                            company_id=existing.id,
                            domain=d,
                            is_primary=True,
                            source_url=source_url,
                        )
                    )
            if source_url:
                _add_source(db, existing, source_url, source_type)
            return existing, False

    if not d and not normalized:
        raise ValueError("company requires a name or domain")

    company = Company(
        name=clean_text(name or d, 255) or (d or "unknown"),
        normalized_name=normalized or normalize_company_name(d or ""),
        domain=d or f"pending-{abs(hash((name, source_url))) % 10**12}.invalid",
        website_url=website_url,
        confidence=confidence,
    )
    db.add(company)
    db.flush()
    if d:
        db.add(
            CompanyDomain(company_id=company.id, domain=d, is_primary=True, source_url=source_url)
        )
    if source_url:
        _add_source(db, company, source_url, source_type)
    return company, True


def _add_source(db: Session, company: Company, url: str, source_type: str) -> None:
    exists = db.scalar(
        select(CompanySource).where(
            CompanySource.company_id == company.id, CompanySource.url == url
        )
    )
    if not exists:
        db.add(CompanySource(company_id=company.id, url=url, source_type=source_type))


def find_or_create_person(
    db: Session,
    *,
    full_name: str,
    company: Company | None,
    profile_url: str | None = None,
    linkedin_url: str | None = None,
    title: str | None = None,
    source_url: str | None = None,
) -> tuple[Person, bool]:
    """Deduplicate people by profile URL first, then name+company.

    Two people with the same name at the same company are rare enough that a
    merge is preferable to duplicate outreach, but the merge is recorded in
    evidence and can be undone manually.
    """
    normalized_profile = _normalize_profile_url(profile_url or linkedin_url)
    if normalized_profile:
        profile = db.scalar(
            select(ProfessionalProfile).where(
                ProfessionalProfile.normalized_url == normalized_profile
            )
        )
        if profile:
            person = db.get(Person, profile.person_id)
            if person:
                return person, False

    fname = normalize_name(full_name)
    if not fname:
        raise ValueError("person requires a name")

    existing = None
    if company is not None:
        existing = db.scalar(
            select(Person).where(
                Person.normalized_name == fname, Person.current_company_id == company.id
            )
        )
    if existing:
        return existing, False

    parts = full_name.strip().split(" ")
    person = Person(
        full_name=full_name.strip()[:255],
        normalized_name=fname,
        first_name=parts[0][:120] if parts else None,
        last_name=" ".join(parts[1:])[:120] if len(parts) > 1 else None,
        current_company_id=company.id if company else None,
        current_title=title,
        primary_profile_url=profile_url,
        linkedin_url=linkedin_url,
        confidence=0.4,
    )
    db.add(person)
    db.flush()

    if normalized_profile:
        db.add(
            ProfessionalProfile(
                person_id=person.id,
                provider=_profile_provider(normalized_profile),
                url=profile_url or linkedin_url or normalized_profile,
                normalized_url=normalized_profile,
                headline=title,
            )
        )
    return person, True


def _profile_provider(url: str) -> str:
    if "linkedin.com" in url:
        return "linkedin"
    if "github.com" in url:
        return "github"
    if "crunchbase.com" in url:
        return "crunchbase"
    return "web"


def _normalize_profile_url(url: str | None) -> str | None:
    if not url:
        return None
    u = url.strip().lower()
    if not u:
        return None
    u = re.sub(r"[?#].*$", "", u)
    u = u.rstrip("/")
    if u.startswith("linkedin.com") or u.startswith("www.linkedin.com"):
        u = "https://" + u.replace("www.", "")
    return u


def add_evidence(
    db: Session,
    *,
    entity_type: str,
    entity_id,
    field: str,
    value: str | None,
    source_url: str | None,
    source_type: str = "web",
    snippet: str | None = None,
    confidence: float = 0.5,
    run_id=None,
) -> Evidence:
    # Idempotent: re-running a stage must not grow the evidence log with the
    # exact same fact from the exact same source.
    existing = db.scalar(
        select(Evidence).where(
            Evidence.entity_type == entity_type,
            Evidence.entity_id == entity_id,
            Evidence.field == field,
            Evidence.value == ((value or "")[:8000] or None),
            Evidence.source_url == source_url,
        )
    )
    if existing:
        if confidence > existing.confidence:
            existing.confidence = confidence
            existing.snippet = (snippet or existing.snippet or "")[:4000] or None
        return existing
    evidence = Evidence(
        entity_type=entity_type,
        entity_id=entity_id,
        field=field,
        value=(value or "")[:8000] or None,
        source_url=source_url,
        source_type=source_type,
        snippet=(snippet or "")[:4000] or None,
        confidence=confidence,
        run_id=run_id,
        extracted_at=datetime.now(UTC),
    )
    db.add(evidence)
    return evidence
