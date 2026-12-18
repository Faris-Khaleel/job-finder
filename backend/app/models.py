from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    Uuid,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base


def utcnow() -> datetime:
    return datetime.now(UTC)


def new_uuid() -> uuid.UUID:
    return uuid.uuid4()


class TimestampMixin:
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )


class Company(TimestampMixin, Base):
    __tablename__ = "companies"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=new_uuid)
    name: Mapped[str] = mapped_column(String(255), index=True)
    normalized_name: Mapped[str] = mapped_column(String(255), index=True)
    legal_name: Mapped[str | None] = mapped_column(String(255))
    domain: Mapped[str] = mapped_column(String(255), unique=True, index=True)
    website_url: Mapped[str | None] = mapped_column(String(1024))
    description: Mapped[str | None] = mapped_column(Text)
    industry: Mapped[str | None] = mapped_column(String(120), index=True)
    company_type: Mapped[str | None] = mapped_column(String(80))
    hq_country: Mapped[str | None] = mapped_column(String(80), index=True)
    hq_city: Mapped[str | None] = mapped_column(String(120), index=True)
    employee_count: Mapped[int | None] = mapped_column(Integer)
    employee_count_range: Mapped[str | None] = mapped_column(String(40))
    linkedin_url: Mapped[str | None] = mapped_column(String(1024))
    careers_url: Mapped[str | None] = mapped_column(String(1024))
    github_url: Mapped[str | None] = mapped_column(String(1024))
    funding_stage: Mapped[str | None] = mapped_column(String(60))
    funding_total_usd: Mapped[float | None] = mapped_column(Float)
    last_funding_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    tech_stack: Mapped[list[Any] | None] = mapped_column(JSON)
    remote_hiring: Mapped[bool | None] = mapped_column(Boolean)
    confidence: Mapped[float] = mapped_column(Float, default=0.4)
    status: Mapped[str] = mapped_column(String(40), default="discovered", index=True)
    review_status: Mapped[str] = mapped_column(String(40), default="pending", index=True)
    notes: Mapped[str | None] = mapped_column(Text)
    hq_evidence_url: Mapped[str | None] = mapped_column(String(1024))
    discovered_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    last_enriched_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    freshness_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    locations: Mapped[list[CompanyLocation]] = relationship(
        back_populates="company", cascade="all, delete-orphan"
    )
    domains: Mapped[list[CompanyDomain]] = relationship(
        back_populates="company", cascade="all, delete-orphan"
    )
    sources: Mapped[list[CompanySource]] = relationship(
        back_populates="company", cascade="all, delete-orphan"
    )
    people: Mapped[list[Person]] = relationship(back_populates="company")
    jobs: Mapped[list[JobOpening]] = relationship(
        back_populates="company", cascade="all, delete-orphan"
    )
    signals: Mapped[list[HiringSignal]] = relationship(
        back_populates="company", cascade="all, delete-orphan"
    )


class CompanyDomain(TimestampMixin, Base):
    __tablename__ = "company_domains"
    __table_args__ = (UniqueConstraint("domain", name="uq_company_domains_domain"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=new_uuid)
    company_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("companies.id", ondelete="CASCADE"), index=True
    )
    domain: Mapped[str] = mapped_column(String(255), index=True)
    is_primary: Mapped[bool] = mapped_column(Boolean, default=False)
    source_url: Mapped[str | None] = mapped_column(String(1024))
    first_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    company: Mapped[Company] = relationship(back_populates="domains")


class CompanyLocation(TimestampMixin, Base):
    __tablename__ = "company_locations"
    __table_args__ = (
        UniqueConstraint("company_id", "city", "country", name="uq_company_location"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=new_uuid)
    company_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("companies.id", ondelete="CASCADE"), index=True
    )
    kind: Mapped[str] = mapped_column(String(40), default="office")
    label: Mapped[str | None] = mapped_column(String(255))
    city: Mapped[str | None] = mapped_column(String(120), index=True)
    country: Mapped[str | None] = mapped_column(String(80), index=True)
    is_uae: Mapped[bool] = mapped_column(Boolean, default=False)
    source_url: Mapped[str | None] = mapped_column(String(1024))

    company: Mapped[Company] = relationship(back_populates="locations")


class CompanySource(TimestampMixin, Base):
    __tablename__ = "company_sources"
    __table_args__ = (UniqueConstraint("company_id", "url", name="uq_company_source_url"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=new_uuid)
    company_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("companies.id", ondelete="CASCADE"), index=True
    )
    discovery_source_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("discovery_sources.id", ondelete="SET NULL")
    )
    url: Mapped[str] = mapped_column(String(1024))
    source_type: Mapped[str] = mapped_column(String(60), default="web")
    title: Mapped[str | None] = mapped_column(String(512))
    snippet: Mapped[str | None] = mapped_column(Text)
    first_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    company: Mapped[Company] = relationship(back_populates="sources")


class Person(TimestampMixin, Base):
    __tablename__ = "people"
    __table_args__ = (
        Index("ix_people_company_name", "current_company_id", "normalized_name"),
        Index("ix_people_scores", "relevance_score", "confidence"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=new_uuid)
    full_name: Mapped[str] = mapped_column(String(255))
    normalized_name: Mapped[str] = mapped_column(String(255), index=True)
    first_name: Mapped[str | None] = mapped_column(String(120))
    last_name: Mapped[str | None] = mapped_column(String(120))
    current_title: Mapped[str | None] = mapped_column(String(255))
    title_normalized: Mapped[str | None] = mapped_column(String(255))
    current_company_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("companies.id", ondelete="SET NULL"), index=True
    )
    department: Mapped[str] = mapped_column(String(40), default="other", index=True)
    seniority: Mapped[str] = mapped_column(String(40), default="unknown", index=True)
    location_city: Mapped[str | None] = mapped_column(String(120))
    location_country: Mapped[str | None] = mapped_column(String(80))
    primary_profile_url: Mapped[str | None] = mapped_column(String(1024))
    linkedin_url: Mapped[str | None] = mapped_column(String(1024))
    github_username: Mapped[str | None] = mapped_column(String(120))
    bio: Mapped[str | None] = mapped_column(Text)
    relevance_score: Mapped[float] = mapped_column(Float, default=0.0, index=True)
    confidence: Mapped[float] = mapped_column(Float, default=0.3)
    hiring_influence: Mapped[str] = mapped_column(String(40), default="inferred")
    review_status: Mapped[str] = mapped_column(String(40), default="needs_review", index=True)
    outreach_status: Mapped[str] = mapped_column(String(40), default="not_eligible", index=True)
    suppressed: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    headline: Mapped[str | None] = mapped_column(String(512))
    notes: Mapped[str | None] = mapped_column(Text)
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    discovered_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    last_verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    freshness_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    company: Mapped[Company | None] = relationship(back_populates="people")
    profiles: Mapped[list[ProfessionalProfile]] = relationship(
        back_populates="person", cascade="all, delete-orphan"
    )
    contact_methods: Mapped[list[ContactMethod]] = relationship(
        back_populates="person", cascade="all, delete-orphan"
    )
    employment: Mapped[list[EmploymentHistory]] = relationship(
        back_populates="person", cascade="all, delete-orphan"
    )


class ProfessionalProfile(TimestampMixin, Base):
    __tablename__ = "professional_profiles"
    __table_args__ = (UniqueConstraint("normalized_url", name="uq_professional_profiles_url"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=new_uuid)
    person_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("people.id", ondelete="CASCADE"), index=True
    )
    provider: Mapped[str] = mapped_column(String(60), default="web")
    url: Mapped[str] = mapped_column(String(1024))
    normalized_url: Mapped[str] = mapped_column(String(1024), index=True)
    headline: Mapped[str | None] = mapped_column(String(512))
    raw_payload: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    discovered_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    person: Mapped[Person] = relationship(back_populates="profiles")


class EmploymentHistory(TimestampMixin, Base):
    __tablename__ = "employment_history"
    __table_args__ = (
        UniqueConstraint(
            "person_id", "company_id", "title", name="uq_employment_person_company_title"
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=new_uuid)
    person_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("people.id", ondelete="CASCADE"), index=True
    )
    company_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("companies.id", ondelete="CASCADE"), index=True
    )
    title: Mapped[str] = mapped_column(String(255))
    department: Mapped[str | None] = mapped_column(String(40))
    seniority: Mapped[str | None] = mapped_column(String(40))
    is_current: Mapped[bool] = mapped_column(Boolean, default=True, index=True)
    start_date: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    end_date: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    source_url: Mapped[str | None] = mapped_column(String(1024))
    confidence: Mapped[float] = mapped_column(Float, default=0.5)

    person: Mapped[Person] = relationship(back_populates="employment")
    company: Mapped[Company] = relationship()


class ContactMethod(TimestampMixin, Base):
    __tablename__ = "contact_methods"
    __table_args__ = (
        UniqueConstraint("person_id", "type", "normalized_value", name="uq_contact_method"),
        Index("ix_contact_methods_value", "type", "normalized_value"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=new_uuid)
    person_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("people.id", ondelete="CASCADE"), index=True
    )
    type: Mapped[str] = mapped_column(String(40), default="email", index=True)
    value: Mapped[str] = mapped_column(String(512))
    normalized_value: Mapped[str] = mapped_column(String(512), index=True)
    classification: Mapped[str] = mapped_column(String(40), default="unverified", index=True)
    source_url: Mapped[str | None] = mapped_column(String(1024))
    provider: Mapped[str | None] = mapped_column(String(80))
    confidence: Mapped[float] = mapped_column(Float, default=0.2)
    is_public: Mapped[bool] = mapped_column(Boolean, default=False)
    verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    person: Mapped[Person] = relationship(back_populates="contact_methods")
    verifications: Mapped[list[ContactVerification]] = relationship(
        back_populates="contact_method", cascade="all, delete-orphan"
    )


class ContactVerification(Base):
    __tablename__ = "contact_verifications"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=new_uuid)
    contact_method_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("contact_methods.id", ondelete="CASCADE"), index=True
    )
    check: Mapped[str] = mapped_column(String(40))
    result: Mapped[str] = mapped_column(String(40))
    detail: Mapped[str | None] = mapped_column(Text)
    provider: Mapped[str] = mapped_column(String(80), default="local")
    cost_usd: Mapped[float] = mapped_column(Float, default=0.0)
    checked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    contact_method: Mapped[ContactMethod] = relationship(back_populates="verifications")


class JobOpening(TimestampMixin, Base):
    __tablename__ = "job_openings"
    __table_args__ = (
        UniqueConstraint("company_id", "url", name="uq_job_opening_url"),
        Index("ix_job_openings_company_active", "company_id", "is_active"),
        Index("ix_job_openings_company_city", "company_id", "location_city"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=new_uuid)
    company_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("companies.id", ondelete="CASCADE"), index=True
    )
    title: Mapped[str] = mapped_column(String(255))
    department: Mapped[str | None] = mapped_column(String(80), index=True)
    location: Mapped[str | None] = mapped_column(String(255))
    location_city: Mapped[str | None] = mapped_column(String(120), index=True)
    location_country: Mapped[str | None] = mapped_column(String(80), index=True)
    url: Mapped[str] = mapped_column(String(1024))
    source: Mapped[str | None] = mapped_column(String(120))
    provider: Mapped[str | None] = mapped_column(String(80), index=True)
    board: Mapped[str | None] = mapped_column(String(80), index=True)
    external_id: Mapped[str | None] = mapped_column(String(255))
    description: Mapped[str | None] = mapped_column(Text)
    workplace_type: Mapped[str | None] = mapped_column(String(40), index=True)
    employment_type: Mapped[str | None] = mapped_column(String(60))
    seniority: Mapped[str | None] = mapped_column(String(60))
    salary_min: Mapped[float | None] = mapped_column(Float)
    salary_max: Mapped[float | None] = mapped_column(Float)
    salary_currency: Mapped[str | None] = mapped_column(String(10))
    salary_interval: Mapped[str | None] = mapped_column(String(40))
    skills: Mapped[list[str] | None] = mapped_column(JSON)
    experience_range: Mapped[str | None] = mapped_column(String(80))
    posted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, index=True)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    relevance_score: Mapped[float] = mapped_column(Float, default=0.0, index=True)
    relevance_breakdown: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    raw: Mapped[dict[str, Any] | None] = mapped_column(JSON)

    company: Mapped[Company] = relationship(back_populates="jobs")
    sources: Mapped[list[JobSource]] = relationship(
        back_populates="job", cascade="all, delete-orphan"
    )
    matches: Mapped[list[JobMatch]] = relationship(
        back_populates="job", cascade="all, delete-orphan"
    )
    contacts: Mapped[list[JobContact]] = relationship(
        back_populates="job", cascade="all, delete-orphan"
    )
    applications: Mapped[list[JobApplication]] = relationship(
        back_populates="job", cascade="all, delete-orphan"
    )
    tailored_cvs: Mapped[list[JobCV]] = relationship(
        back_populates="job", cascade="all, delete-orphan"
    )


class JobSource(TimestampMixin, Base):
    """One provider's record of a posting, linked to the canonical job."""

    __tablename__ = "job_sources"
    __table_args__ = (
        UniqueConstraint(
            "provider", "board", "external_id", name="uq_job_source_provider_board_external"
        ),
        UniqueConstraint("provider", "url", name="uq_job_source_provider_url"),
        Index("ix_job_sources_job_provider", "job_id", "provider"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=new_uuid)
    job_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("job_openings.id", ondelete="CASCADE"), index=True
    )
    provider: Mapped[str] = mapped_column(String(80), index=True)
    board: Mapped[str | None] = mapped_column(String(80), index=True)
    external_id: Mapped[str | None] = mapped_column(String(255))
    url: Mapped[str] = mapped_column(String(1024))
    apply_url: Mapped[str | None] = mapped_column(String(1024))
    title: Mapped[str] = mapped_column(String(255))
    company_name: Mapped[str | None] = mapped_column(String(255))
    location: Mapped[str | None] = mapped_column(String(255))
    posted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, index=True)
    first_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    raw: Mapped[dict[str, Any] | None] = mapped_column(JSON)

    job: Mapped[JobOpening] = relationship(back_populates="sources")


class CandidateProfile(TimestampMixin, Base):
    """Configurable job-seeker preferences used for deterministic matching."""

    __tablename__ = "candidate_profiles"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=new_uuid)
    name: Mapped[str] = mapped_column(String(255), unique=True)
    summary: Mapped[str | None] = mapped_column(Text)
    current_title: Mapped[str | None] = mapped_column(String(255))
    positions: Mapped[list[Any] | None] = mapped_column(JSON)
    years_experience: Mapped[float | None] = mapped_column(Float)
    target_titles: Mapped[list[str] | None] = mapped_column(JSON)
    target_locations: Mapped[list[str] | None] = mapped_column(JSON)
    target_countries: Mapped[list[str] | None] = mapped_column(JSON)
    work_modes: Mapped[list[str] | None] = mapped_column(JSON)
    employment_types: Mapped[list[str] | None] = mapped_column(JSON)
    industries: Mapped[list[str] | None] = mapped_column(JSON)
    skills: Mapped[list[str] | None] = mapped_column(JSON)
    salary_min: Mapped[float | None] = mapped_column(Float)
    salary_currency: Mapped[str | None] = mapped_column(String(10))
    salary_period: Mapped[str] = mapped_column(String(20), default="yearly")
    work_authorization: Mapped[str | None] = mapped_column(String(255))
    requires_sponsorship: Mapped[bool | None] = mapped_column(Boolean)
    excluded_titles: Mapped[list[str] | None] = mapped_column(JSON)
    excluded_keywords: Mapped[list[str] | None] = mapped_column(JSON)
    excluded_companies: Mapped[list[str] | None] = mapped_column(JSON)
    min_match_score: Mapped[float | None] = mapped_column(Float)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, index=True)
    notes: Mapped[str | None] = mapped_column(Text)

    cvs: Mapped[list[CandidateCV]] = relationship(
        back_populates="profile", cascade="all, delete-orphan"
    )
    matches: Mapped[list[JobMatch]] = relationship(
        back_populates="profile", cascade="all, delete-orphan"
    )


class CandidateCV(TimestampMixin, Base):
    __tablename__ = "candidate_cvs"
    __table_args__ = (UniqueConstraint("profile_id", "name", name="uq_candidate_cv_name"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=new_uuid)
    profile_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("candidate_profiles.id", ondelete="CASCADE"), index=True
    )
    name: Mapped[str] = mapped_column(String(255))
    version: Mapped[str | None] = mapped_column(String(80))
    file_path: Mapped[str | None] = mapped_column(String(1024))
    content_md: Mapped[str | None] = mapped_column(Text)
    source_path: Mapped[str | None] = mapped_column(String(1024))
    summary: Mapped[str | None] = mapped_column(Text)
    target_roles: Mapped[list[str] | None] = mapped_column(JSON)
    keywords: Mapped[list[str] | None] = mapped_column(JSON)
    skills: Mapped[list[str] | None] = mapped_column(JSON)
    is_default: Mapped[bool] = mapped_column(Boolean, default=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, index=True)
    notes: Mapped[str | None] = mapped_column(Text)

    profile: Mapped[CandidateProfile] = relationship(back_populates="cvs")


class JobMatch(TimestampMixin, Base):
    __tablename__ = "job_matches"
    __table_args__ = (
        UniqueConstraint("job_id", "profile_id", name="uq_job_match_job_profile"),
        Index("ix_job_matches_profile_score", "profile_id", "score"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=new_uuid)
    job_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("job_openings.id", ondelete="CASCADE"), index=True
    )
    profile_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("candidate_profiles.id", ondelete="CASCADE"), index=True
    )
    recommended_cv_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("candidate_cvs.id", ondelete="SET NULL")
    )
    score: Mapped[float] = mapped_column(Float, default=0.0, index=True)
    matching_skills: Mapped[list[str] | None] = mapped_column(JSON)
    missing_skills: Mapped[list[str] | None] = mapped_column(JSON)
    disqualifiers: Mapped[list[str] | None] = mapped_column(JSON)
    reasons: Mapped[list[str] | None] = mapped_column(JSON)
    breakdown: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    scoring_version: Mapped[str] = mapped_column(String(40), default="deterministic-v1")
    llm_used: Mapped[bool] = mapped_column(Boolean, default=False)
    scored_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    job: Mapped[JobOpening] = relationship(back_populates="matches")
    profile: Mapped[CandidateProfile] = relationship(back_populates="matches")
    recommended_cv: Mapped[CandidateCV | None] = relationship()


class JobCV(TimestampMixin, Base):
    """Per-job tailored CV generated from a candidate's base CV.

    The tailored document only reorders/reframes existing CV content against
    the job description; it never introduces new facts. ``fact_check`` stores
    the deterministic verification result, and ``missing_keywords`` lists job
    terms the base CV does not support (never inserted into the document).
    """

    __tablename__ = "job_cvs"
    __table_args__ = (
        UniqueConstraint("job_id", "profile_id", name="uq_job_cv_job_profile"),
        Index("ix_job_cvs_profile_generated", "profile_id", "generated_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=new_uuid)
    job_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("job_openings.id", ondelete="CASCADE"), index=True
    )
    profile_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("candidate_profiles.id", ondelete="CASCADE"), index=True
    )
    base_cv_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("candidate_cvs.id", ondelete="SET NULL")
    )
    status: Mapped[str] = mapped_column(String(40), default="generated", index=True)
    method: Mapped[str] = mapped_column(String(40), default="deterministic")
    model: Mapped[str | None] = mapped_column(String(120))
    content_md: Mapped[str | None] = mapped_column(Text)
    file_path: Mapped[str | None] = mapped_column(String(1024))
    matched_keywords: Mapped[list[str] | None] = mapped_column(JSON)
    missing_keywords: Mapped[list[str] | None] = mapped_column(JSON)
    matched_skills: Mapped[list[str] | None] = mapped_column(JSON)
    fact_check: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    description_source: Mapped[str | None] = mapped_column(String(40))
    error: Mapped[str | None] = mapped_column(Text)
    generated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    job: Mapped[JobOpening] = relationship(back_populates="tailored_cvs")
    profile: Mapped[CandidateProfile] = relationship()
    base_cv: Mapped[CandidateCV | None] = relationship()


class JobContact(TimestampMixin, Base):
    __tablename__ = "job_contacts"
    __table_args__ = (
        UniqueConstraint("job_id", "person_id", name="uq_job_contact_job_person"),
        Index("ix_job_contacts_job_score", "job_id", "relevance_score"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=new_uuid)
    job_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("job_openings.id", ondelete="CASCADE"), index=True
    )
    person_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("people.id", ondelete="CASCADE"), index=True
    )
    role_type: Mapped[str] = mapped_column(String(40), default="other", index=True)
    relevance_score: Mapped[float] = mapped_column(Float, default=0.0, index=True)
    confidence: Mapped[float] = mapped_column(Float, default=0.0)
    reasons: Mapped[list[str] | None] = mapped_column(JSON)
    breakdown: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    status: Mapped[str] = mapped_column(String(40), default="suggested", index=True)
    scored_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    job: Mapped[JobOpening] = relationship(back_populates="contacts")
    person: Mapped[Person] = relationship()


class JobApplication(TimestampMixin, Base):
    __tablename__ = "job_applications"
    __table_args__ = (
        UniqueConstraint("job_id", name="uq_job_application_job"),
        Index("ix_job_applications_status_followup", "status", "follow_up_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=new_uuid)
    job_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("job_openings.id", ondelete="CASCADE"), index=True
    )
    profile_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("candidate_profiles.id", ondelete="SET NULL"), index=True
    )
    cv_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("candidate_cvs.id", ondelete="SET NULL")
    )
    status: Mapped[str] = mapped_column(String(40), default="discovered", index=True)
    notes: Mapped[str | None] = mapped_column(Text)
    follow_up_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    applied_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    interview_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_contact_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by: Mapped[str] = mapped_column(String(120), default="operator")

    job: Mapped[JobOpening] = relationship(back_populates="applications")
    profile: Mapped[CandidateProfile | None] = relationship()
    cv: Mapped[CandidateCV | None] = relationship()
    events: Mapped[list[ApplicationEvent]] = relationship(
        back_populates="application", cascade="all, delete-orphan"
    )
    contacts: Mapped[list[ApplicationContact]] = relationship(
        back_populates="application", cascade="all, delete-orphan"
    )


class ApplicationEvent(TimestampMixin, Base):
    __tablename__ = "application_events"
    __table_args__ = (Index("ix_application_events_app_time", "application_id", "occurred_at"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=new_uuid)
    application_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("job_applications.id", ondelete="CASCADE"), index=True
    )
    kind: Mapped[str] = mapped_column(String(40), default="note", index=True)
    from_status: Mapped[str | None] = mapped_column(String(40))
    to_status: Mapped[str | None] = mapped_column(String(40))
    note: Mapped[str | None] = mapped_column(Text)
    payload: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    occurred_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, index=True
    )
    created_by: Mapped[str] = mapped_column(String(120), default="operator")

    application: Mapped[JobApplication] = relationship(back_populates="events")


class ApplicationContact(TimestampMixin, Base):
    __tablename__ = "application_contacts"
    __table_args__ = (
        UniqueConstraint("application_id", "person_id", "channel", name="uq_application_contact"),
        Index("ix_application_contacts_app_status", "application_id", "status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=new_uuid)
    application_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("job_applications.id", ondelete="CASCADE"), index=True
    )
    person_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("people.id", ondelete="CASCADE"), index=True
    )
    contact_method_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("contact_methods.id", ondelete="SET NULL")
    )
    job_contact_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("job_contacts.id", ondelete="SET NULL")
    )
    role_type: Mapped[str | None] = mapped_column(String(40))
    channel: Mapped[str] = mapped_column(String(40), default="email")
    status: Mapped[str] = mapped_column(String(40), default="planned", index=True)
    draft_text: Mapped[str | None] = mapped_column(Text)
    notes: Mapped[str | None] = mapped_column(Text)
    contacted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    follow_up_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    application: Mapped[JobApplication] = relationship(back_populates="contacts")
    person: Mapped[Person] = relationship()
    contact_method: Mapped[ContactMethod | None] = relationship()
    job_contact: Mapped[JobContact | None] = relationship()


class HiringSignal(TimestampMixin, Base):
    __tablename__ = "hiring_signals"
    __table_args__ = (UniqueConstraint("company_id", "kind", "url", name="uq_hiring_signal"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=new_uuid)
    company_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("companies.id", ondelete="CASCADE"), index=True
    )
    kind: Mapped[str] = mapped_column(String(60), index=True)
    title: Mapped[str | None] = mapped_column(String(512))
    detail: Mapped[str | None] = mapped_column(Text)
    url: Mapped[str | None] = mapped_column(String(1024))
    strength: Mapped[float] = mapped_column(Float, default=0.5)
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    company: Mapped[Company] = relationship(back_populates="signals")


class DiscoverySource(TimestampMixin, Base):
    __tablename__ = "discovery_sources"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=new_uuid)
    name: Mapped[str] = mapped_column(String(120), unique=True)
    provider: Mapped[str] = mapped_column(String(80))
    kind: Mapped[str] = mapped_column(String(60))
    base_url: Mapped[str | None] = mapped_column(String(1024))
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    config: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    health_status: Mapped[str] = mapped_column(String(40), default="unknown")
    last_health_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Campaign(TimestampMixin, Base):
    __tablename__ = "campaigns"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=new_uuid)
    name: Mapped[str] = mapped_column(String(255), unique=True)
    description: Mapped[str | None] = mapped_column(Text)
    target_country: Mapped[str] = mapped_column(String(80), default="United Arab Emirates")
    target_cities: Mapped[list[str] | None] = mapped_column(JSON)
    industries: Mapped[list[str] | None] = mapped_column(JSON)
    keywords: Mapped[list[str] | None] = mapped_column(JSON)
    target_titles: Mapped[list[str] | None] = mapped_column(JSON)
    company_filters: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    contacts_per_company: Mapped[int] = mapped_column(Integer, default=4)
    max_companies: Mapped[int] = mapped_column(Integer, default=50)
    enabled_providers: Mapped[list[str] | None] = mapped_column(JSON)
    discovery_frequency: Mapped[str] = mapped_column(String(40), default="manual")
    min_confidence: Mapped[float] = mapped_column(Float, default=0.55)
    budget_usd: Mapped[float | None] = mapped_column(Float)
    scoring_config: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    job_boards: Mapped[list[str] | None] = mapped_column(JSON)
    job_search_terms: Mapped[list[str] | None] = mapped_column(JSON)
    jobs_per_query: Mapped[int] = mapped_column(Integer, default=15)
    job_age_hours: Mapped[int | None] = mapped_column(Integer)
    min_job_score: Mapped[float | None] = mapped_column(Float)
    job_enrichment_enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    contact_discovery_enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    status: Mapped[str] = mapped_column(String(40), default="active", index=True)
    last_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    next_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    companies: Mapped[list[CampaignCompany]] = relationship(
        back_populates="campaign", cascade="all, delete-orphan"
    )


class CampaignCompany(TimestampMixin, Base):
    __tablename__ = "campaign_companies"
    __table_args__ = (UniqueConstraint("campaign_id", "company_id", name="uq_campaign_company"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=new_uuid)
    campaign_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("campaigns.id", ondelete="CASCADE"), index=True
    )
    company_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("companies.id", ondelete="CASCADE"), index=True
    )
    status: Mapped[str] = mapped_column(String(40), default="discovered")
    score: Mapped[float | None] = mapped_column(Float)
    added_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    campaign: Mapped[Campaign] = relationship(back_populates="companies")


class CampaignContact(TimestampMixin, Base):
    __tablename__ = "campaign_contacts"
    __table_args__ = (UniqueConstraint("campaign_id", "person_id", name="uq_campaign_contact"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=new_uuid)
    campaign_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("campaigns.id", ondelete="CASCADE"), index=True
    )
    person_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("people.id", ondelete="CASCADE"), index=True
    )
    company_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("companies.id", ondelete="CASCADE"), index=True
    )
    relevance_score: Mapped[float] = mapped_column(Float, default=0.0)
    confidence: Mapped[float] = mapped_column(Float, default=0.0)
    rank: Mapped[int | None] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(40), default="candidate", index=True)
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class DiscoveryRun(TimestampMixin, Base):
    __tablename__ = "discovery_runs"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=new_uuid)
    campaign_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("campaigns.id", ondelete="SET NULL"), index=True
    )
    status: Mapped[str] = mapped_column(String(40), default="pending", index=True)
    stage: Mapped[str] = mapped_column(String(60), default="queued")
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    cancel_requested: Mapped[bool] = mapped_column(Boolean, default=False)
    stats: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    error: Mapped[str | None] = mapped_column(Text)
    triggered_by: Mapped[str] = mapped_column(String(80), default="manual")


class DiscoveryTask(TimestampMixin, Base):
    __tablename__ = "discovery_tasks"
    __table_args__ = (
        Index("ix_tasks_pickup", "status", "available_at"),
        Index("ix_tasks_run_stage", "run_id", "stage"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=new_uuid)
    run_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("discovery_runs.id", ondelete="CASCADE"), index=True
    )
    company_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("companies.id", ondelete="CASCADE"), index=True
    )
    stage: Mapped[str] = mapped_column(String(60), index=True)
    task_type: Mapped[str] = mapped_column(String(80))
    payload: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    idempotency_key: Mapped[str | None] = mapped_column(String(255), unique=True, index=True)
    status: Mapped[str] = mapped_column(String(40), default="pending", index=True)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    max_attempts: Mapped[int] = mapped_column(Integer, default=3)
    available_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    locked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    locked_by: Mapped[str | None] = mapped_column(String(120))
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    error: Mapped[str | None] = mapped_column(Text)
    result: Mapped[dict[str, Any] | None] = mapped_column(JSON)


class Evidence(Base):
    __tablename__ = "evidence"
    __table_args__ = (
        Index("ix_evidence_entity", "entity_type", "entity_id"),
        Index("ix_evidence_field", "entity_type", "field"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=new_uuid)
    entity_type: Mapped[str] = mapped_column(String(60))
    entity_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    field: Mapped[str] = mapped_column(String(120))
    value: Mapped[str | None] = mapped_column(Text)
    source_url: Mapped[str | None] = mapped_column(String(1024))
    source_type: Mapped[str] = mapped_column(String(60), default="web")
    snippet: Mapped[str | None] = mapped_column(Text)
    confidence: Mapped[float] = mapped_column(Float, default=0.5)
    run_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("discovery_runs.id", ondelete="SET NULL")
    )
    extracted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class ProviderUsage(Base):
    __tablename__ = "provider_usage"
    __table_args__ = (Index("ix_provider_usage_provider_time", "provider", "created_at"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=new_uuid)
    provider: Mapped[str] = mapped_column(String(80), index=True)
    operation: Mapped[str] = mapped_column(String(80))
    run_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("discovery_runs.id", ondelete="SET NULL")
    )
    requests: Mapped[int] = mapped_column(Integer, default=1)
    cost_usd: Mapped[float] = mapped_column(Float, default=0.0)
    latency_ms: Mapped[int | None] = mapped_column(Integer)
    success: Mapped[bool] = mapped_column(Boolean, default=True)
    error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class SuppressionEntry(Base):
    __tablename__ = "suppression_list"
    __table_args__ = (UniqueConstraint("type", "normalized_value", name="uq_suppression"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=new_uuid)
    type: Mapped[str] = mapped_column(String(40))
    value: Mapped[str] = mapped_column(String(512))
    normalized_value: Mapped[str] = mapped_column(String(512), index=True)
    reason: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    created_by: Mapped[str] = mapped_column(String(120), default="operator")


class AppSetting(Base):
    __tablename__ = "app_settings"

    key: Mapped[str] = mapped_column(String(120), primary_key=True)
    value: Mapped[dict[str, Any]] = mapped_column(JSON)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )
