from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class ORMModel(BaseModel):
    model_config = ConfigDict(from_attributes=True)


# --- companies -------------------------------------------------------------


class CompanyLocationOut(ORMModel):
    id: uuid.UUID
    kind: str
    label: str | None = None
    city: str | None = None
    country: str | None = None
    is_uae: bool
    source_url: str | None = None


class CompanySourceOut(ORMModel):
    url: str
    source_type: str
    title: str | None = None
    snippet: str | None = None
    first_seen_at: datetime


class CompanyOut(ORMModel):
    id: uuid.UUID
    name: str
    domain: str
    website_url: str | None = None
    description: str | None = None
    industry: str | None = None
    hq_country: str | None = None
    hq_city: str | None = None
    employee_count: int | None = None
    employee_count_range: str | None = None
    linkedin_url: str | None = None
    careers_url: str | None = None
    funding_stage: str | None = None
    tech_stack: list[Any] | None = None
    remote_hiring: bool | None = None
    confidence: float
    status: str
    review_status: str
    notes: str | None = None
    discovered_at: datetime
    last_enriched_at: datetime | None = None
    freshness_expires_at: datetime | None = None
    automation_allowed: bool = False
    automation_allowed_by: str | None = None
    automation_allowed_at: datetime | None = None
    automation_block_reason: str | None = None


class CompanyDetail(CompanyOut):
    locations: list[CompanyLocationOut] = Field(default_factory=list)
    sources: list[CompanySourceOut] = Field(default_factory=list)
    people_count: int = 0
    open_jobs: int = 0
    top_people: list[PersonOut] = Field(default_factory=list)


class CompanyCreate(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    domain: str | None = Field(default=None, max_length=255)
    website_url: str | None = Field(default=None, max_length=1024)
    industry: str | None = None
    hq_city: str | None = None


class CompanyUpdate(BaseModel):
    review_status: Literal["pending", "approved", "rejected", "needs_review"] | None = None
    status: str | None = None
    notes: str | None = None
    industry: str | None = None
    hq_city: str | None = None
    hq_country: str | None = None
    automation_allowed: bool | None = None
    automation_block_reason: str | None = None
    actor_id: str | None = None


# --- people ----------------------------------------------------------------


class ContactMethodOut(ORMModel):
    id: uuid.UUID
    type: str
    value: str
    classification: str
    source_url: str | None = None
    provider: str | None = None
    confidence: float
    is_public: bool
    verified_at: datetime | None = None
    last_checked_at: datetime | None = None
    checks: list[dict[str, Any]] = Field(default_factory=list)


class EmploymentOut(ORMModel):
    id: uuid.UUID
    company_id: uuid.UUID
    title: str
    department: str | None = None
    seniority: str | None = None
    is_current: bool
    start_date: datetime | None = None
    end_date: datetime | None = None
    source_url: str | None = None
    confidence: float


class ProfileOut(ORMModel):
    id: uuid.UUID
    provider: str
    url: str
    headline: str | None = None


class PersonOut(ORMModel):
    id: uuid.UUID
    full_name: str
    current_title: str | None = None
    current_company_id: uuid.UUID | None = None
    company_name: str | None = None
    department: str
    seniority: str
    location_city: str | None = None
    location_country: str | None = None
    primary_profile_url: str | None = None
    linkedin_url: str | None = None
    relevance_score: float
    confidence: float
    hiring_influence: str
    review_status: str
    outreach_status: str
    suppressed: bool
    headline: str | None = None
    notes: str | None = None
    approved_at: datetime | None = None
    discovered_at: datetime
    best_contact_classification: str | None = None
    email: str | None = None


class PersonDetail(PersonOut):
    contact_methods: list[ContactMethodOut] = Field(default_factory=list)
    employment: list[EmploymentOut] = Field(default_factory=list)
    profiles: list[ProfileOut] = Field(default_factory=list)
    score_breakdown: dict[str, Any] | None = None
    evidence: list[EvidenceOut] = Field(default_factory=list)


class PersonUpdate(BaseModel):
    review_status: Literal["pending", "approved", "rejected", "needs_review"] | None = None
    outreach_status: Literal["not_eligible", "needs_review", "approved", "suppressed"] | None = None
    notes: str | None = None


class ReviewRequest(BaseModel):
    decision: Literal["approve", "reject"]
    reason: str | None = None


class SuppressionCreate(BaseModel):
    type: Literal["email", "domain", "person", "company"] = "email"
    value: str
    reason: str | None = None


class SuppressionOut(ORMModel):
    id: uuid.UUID
    type: str
    value: str
    normalized_value: str
    reason: str | None = None
    created_at: datetime
    created_by: str


# --- jobs / evidence -------------------------------------------------------


class JobOut(ORMModel):
    id: uuid.UUID
    company_id: uuid.UUID | None = None
    company_name: str | None = None
    company_domain: str | None = None
    title: str
    department: str | None = None
    location: str | None = None
    location_city: str | None = None
    location_country: str | None = None
    url: str
    source: str | None = None
    provider: str | None = None
    board: str | None = None
    external_id: str | None = None
    workplace_type: str | None = None
    employment_type: str | None = None
    seniority: str | None = None
    salary_min: float | None = None
    salary_max: float | None = None
    salary_currency: str | None = None
    salary_interval: str | None = None
    skills: list[str] | None = None
    experience_range: str | None = None
    description: str | None = None
    posted_at: datetime | None = None
    expires_at: datetime | None = None
    is_active: bool
    status: str | None = None
    fingerprint: str | None = None
    content_hash: str | None = None
    description_hash: str | None = None
    description_fetched_at: datetime | None = None
    description_insufficient: bool = False
    last_verified_at: datetime | None = None
    closed_at: datetime | None = None
    close_reason: str | None = None
    repost_of_id: str | None = None
    relevance_score: float = 0.0
    relevance_breakdown: dict[str, Any] | None = None
    first_seen_at: datetime | None = None
    last_seen_at: datetime | None = None


class JobSourceOut(ORMModel):
    id: uuid.UUID
    provider: str
    board: str | None = None
    external_id: str | None = None
    url: str
    apply_url: str | None = None
    title: str
    company_name: str | None = None
    location: str | None = None
    posted_at: datetime | None = None
    expires_at: datetime | None = None
    is_active: bool
    first_seen_at: datetime
    last_seen_at: datetime


class JobMatchOut(BaseModel):
    id: uuid.UUID
    job_id: uuid.UUID
    profile_id: uuid.UUID
    profile_name: str | None = None
    score: float
    matching_skills: list[str] = Field(default_factory=list)
    missing_skills: list[str] = Field(default_factory=list)
    disqualifiers: list[str] = Field(default_factory=list)
    reasons: list[str] = Field(default_factory=list)
    breakdown: dict[str, Any] | None = None
    scoring_version: str
    llm_used: bool
    passed_threshold: bool = False
    threshold: float | None = None
    disqualified: bool = False
    recommended_cv_id: str | None = None
    recommended_cv: dict[str, Any] | None = None
    scored_at: datetime | None = None
    eligibility_status: str | None = None
    eligibility_reasons: list[dict[str, Any]] = Field(default_factory=list)
    explanation: dict[str, Any] = Field(default_factory=dict)
    skip_reason: str | None = None
    hard_blockers: list[str] = Field(default_factory=list)
    qualified_at: datetime | None = None


class JobContactOut(BaseModel):
    id: uuid.UUID
    job_id: uuid.UUID
    person_id: uuid.UUID
    full_name: str | None = None
    title: str | None = None
    department: str | None = None
    seniority: str | None = None
    role_type: str
    relevance_score: float
    confidence: float
    reasons: list[str] = Field(default_factory=list)
    breakdown: dict[str, Any] | None = None
    status: str
    review_status: str | None = None
    outreach_status: str | None = None
    suppressed: bool = False
    has_exportable_email: bool = False
    approved_for_outreach: bool = False
    emails: list[dict[str, Any]] = Field(default_factory=list)
    scored_at: datetime | None = None


class JobListOut(BaseModel):
    items: list[dict[str, Any]]
    total: int
    limit: int
    offset: int


class TailorCVRequest(BaseModel):
    profile_id: uuid.UUID | None = None
    force: bool = False


class JobCVOut(BaseModel):
    id: uuid.UUID
    job_id: uuid.UUID
    profile_id: uuid.UUID
    base_cv_id: uuid.UUID | None = None
    status: str
    method: str | None = None
    model: str | None = None
    description_source: str | None = None
    matched_keywords: list[str] = Field(default_factory=list)
    missing_keywords: list[str] = Field(default_factory=list)
    fact_check: dict[str, Any] | None = None
    error: str | None = None
    generated_at: datetime | None = None
    download_url: str | None = None
    filename: str | None = None


class JobDetailOut(JobOut):
    sources: list[dict[str, Any]] = Field(default_factory=list)
    matches: list[JobMatchOut] = Field(default_factory=list)
    tailored_cvs: list[JobCVOut] = Field(default_factory=list)
    contacts: list[JobContactOut] = Field(default_factory=list)
    applications: list[dict[str, Any]] = Field(default_factory=list)
    qualification: dict[str, Any] | None = None
    provenance: list[dict[str, Any]] = Field(default_factory=list)
    lifecycle: list[dict[str, Any]] = Field(default_factory=list)
    repost_of: dict[str, Any] | None = None


class CandidateCVOut(ORMModel):
    id: uuid.UUID
    profile_id: uuid.UUID
    name: str
    version: str | None = None
    file_path: str | None = None
    summary: str | None = None
    target_roles: list[str] | None = None
    keywords: list[str] | None = None
    skills: list[str] | None = None
    is_default: bool
    is_active: bool
    notes: str | None = None
    variant_key: str | None = None
    role_family: str | None = None
    content_hash: str | None = None
    approved_for_autopilot: bool = False
    approved_by: str | None = None
    approved_at: datetime | None = None


class CandidateProfileOut(ORMModel):
    id: uuid.UUID
    name: str
    summary: str | None = None
    current_title: str | None = None
    positions: list[Any] | None = None
    years_experience: float | None = None
    target_titles: list[str] | None = None
    target_locations: list[str] | None = None
    target_countries: list[str] | None = None
    work_modes: list[str] | None = None
    employment_types: list[str] | None = None
    industries: list[str] | None = None
    skills: list[str] | None = None
    salary_min: float | None = None
    salary_currency: str | None = None
    salary_period: str = "yearly"
    work_authorization: str | None = None
    requires_sponsorship: bool | None = None
    excluded_titles: list[str] | None = None
    excluded_keywords: list[str] | None = None
    excluded_companies: list[str] | None = None
    min_match_score: float | None = None
    application_mode: str = "approval"
    work_authorization_countries: list[str] | None = None
    work_authorization_status: str | None = None
    notice_period_days: int | None = None
    languages: list[str] | None = None
    relocation_allowed: bool | None = None
    autopilot_min_score: float = 85.0
    max_applications_per_day: int = 10
    seniority_target: str | None = None
    role_families: list[str] | None = None
    is_active: bool
    notes: str | None = None
    cvs: list[CandidateCVOut] = Field(default_factory=list)


class CandidateProfileCreate(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    summary: str | None = None
    current_title: str | None = None
    positions: list[Any] | None = None
    years_experience: float | None = Field(default=None, ge=0, le=70)
    target_titles: list[str] | None = None
    target_locations: list[str] | None = None
    target_countries: list[str] | None = None
    work_modes: list[str] | None = None
    employment_types: list[str] | None = None
    industries: list[str] | None = None
    skills: list[str] | None = None
    salary_min: float | None = None
    salary_currency: str | None = None
    salary_period: str = "yearly"
    work_authorization: str | None = None
    requires_sponsorship: bool | None = None
    excluded_titles: list[str] | None = None
    excluded_keywords: list[str] | None = None
    excluded_companies: list[str] | None = None
    min_match_score: float | None = Field(default=None, ge=0, le=100)
    application_mode: str = "approval"
    work_authorization_countries: list[str] | None = None
    work_authorization_status: str | None = None
    notice_period_days: int | None = Field(default=None, ge=0, le=365)
    languages: list[str] | None = None
    relocation_allowed: bool | None = None
    autopilot_min_score: float = Field(default=85.0, ge=85, le=100)
    max_applications_per_day: int = Field(default=10, ge=1, le=50)
    seniority_target: str | None = None
    role_families: list[str] | None = None
    is_active: bool = True
    notes: str | None = None


class CandidateProfileUpdate(BaseModel):
    summary: str | None = None
    current_title: str | None = None
    positions: list[Any] | None = None
    years_experience: float | None = Field(default=None, ge=0, le=70)
    target_titles: list[str] | None = None
    target_locations: list[str] | None = None
    target_countries: list[str] | None = None
    work_modes: list[str] | None = None
    employment_types: list[str] | None = None
    industries: list[str] | None = None
    skills: list[str] | None = None
    salary_min: float | None = None
    salary_currency: str | None = None
    salary_period: str | None = None
    work_authorization: str | None = None
    requires_sponsorship: bool | None = None
    excluded_titles: list[str] | None = None
    excluded_keywords: list[str] | None = None
    excluded_companies: list[str] | None = None
    min_match_score: float | None = Field(default=None, ge=0, le=100)
    application_mode: str | None = None
    work_authorization_countries: list[str] | None = None
    work_authorization_status: str | None = None
    notice_period_days: int | None = Field(default=None, ge=0, le=365)
    languages: list[str] | None = None
    relocation_allowed: bool | None = None
    autopilot_min_score: float | None = Field(default=None, ge=85, le=100)
    max_applications_per_day: int | None = Field(default=None, ge=1, le=50)
    seniority_target: str | None = None
    role_families: list[str] | None = None
    is_active: bool | None = None
    notes: str | None = None


class CandidateCVCreate(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    version: str | None = None
    file_path: str | None = None
    summary: str | None = None
    target_roles: list[str] | None = None
    keywords: list[str] | None = None
    skills: list[str] | None = None
    is_default: bool = False
    is_active: bool = True
    notes: str | None = None


class CandidateCVUpdate(BaseModel):
    name: str | None = None
    version: str | None = None
    file_path: str | None = None
    summary: str | None = None
    target_roles: list[str] | None = None
    keywords: list[str] | None = None
    skills: list[str] | None = None
    is_default: bool | None = None
    is_active: bool | None = None
    notes: str | None = None


class JobScoreRequest(BaseModel):
    profile_id: uuid.UUID | None = None


class JobListQuery(BaseModel):
    query: str = ""
    company: str = ""
    city: str = ""
    provider: str = ""
    board: str = ""
    workplace_type: str = ""
    min_score: float | None = None
    active: bool | None = True
    profile_id: uuid.UUID | None = None
    limit: int = 50
    offset: int = 0


class ApplicationCreate(BaseModel):
    job_id: uuid.UUID
    profile_id: uuid.UUID | None = None
    cv_id: uuid.UUID | None = None
    status: str = "discovered"
    notes: str | None = None
    follow_up_at: datetime | None = None
    applied_at: datetime | None = None
    interview_at: datetime | None = None
    approval_status: str | None = None
    actor_id: str | None = None
    mode: str | None = None


class ApplicationUpdate(BaseModel):
    status: str | None = None
    notes: str | None = None
    follow_up_at: datetime | None = None
    interview_at: datetime | None = None
    cv_id: uuid.UUID | None = None
    note: str | None = None
    approval_status: str | None = None
    decision: str | None = None
    decision_reason: str | None = None
    actor_id: str | None = None


class ApplicationOut(BaseModel):
    id: uuid.UUID
    job_id: uuid.UUID
    job_title: str | None = None
    company_id: uuid.UUID | None = None
    company_name: str | None = None
    company_domain: str | None = None
    location: str | None = None
    workplace_type: str | None = None
    job_url: str | None = None
    job_is_active: bool | None = None
    job_status: str | None = None
    provider: str | None = None
    board: str | None = None
    profile_id: uuid.UUID | None = None
    cv_id: uuid.UUID | None = None
    cv: dict[str, Any] | None = None
    status: str
    notes: str | None = None
    follow_up_at: datetime | None = None
    applied_at: datetime | None = None
    interview_at: datetime | None = None
    last_contact_at: datetime | None = None
    closed_at: datetime | None = None
    created_by: str
    created_at: datetime | None = None
    updated_at: datetime | None = None
    match: dict[str, Any] | None = None
    score: float | None = None
    eligibility_status: str | None = None
    passed_threshold: bool | None = None
    skip_reason: str | None = None
    qualified_at: datetime | None = None
    recommended_cv: dict[str, Any] | None = None
    approval_status: str | None = None
    decision_reason: str | None = None
    blocked_reason: str | None = None
    manual_handoff_reason: str | None = None
    approved_by: str | None = None
    approved_at: datetime | None = None
    decision_by: str | None = None
    decided_at: datetime | None = None
    decision_locked: bool = False
    mode_at_submission: str | None = None
    submission_fingerprint: str | None = None
    next_action_at: datetime | None = None
    submission_status: str | None = None
    submission_channel: str | None = None
    submission_confirmation_ref: str | None = None
    submission_note: str | None = None
    submitted_at: datetime | None = None
    approved_package_id: str | None = None


class ApplicationEventOut(ORMModel):
    id: uuid.UUID
    application_id: uuid.UUID
    kind: str
    from_status: str | None = None
    to_status: str | None = None
    note: str | None = None
    payload: dict[str, Any] | None = None
    occurred_at: datetime
    created_by: str
    actor_type: str | None = None
    actor_id: str | None = None
    created_at: datetime


class ApplicationContactOut(ORMModel):
    id: uuid.UUID
    application_id: uuid.UUID
    person_id: uuid.UUID
    person_name: str | None = None
    job_contact_id: uuid.UUID | None = None
    role_type: str | None = None
    channel: str
    status: str
    draft_text: str | None = None
    notes: str | None = None
    contacted_at: datetime | None = None
    follow_up_at: datetime | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None


class ApplicationDetailOut(ApplicationOut):
    events: list[ApplicationEventOut] = Field(default_factory=list)
    contacts: list[ApplicationContactOut] = Field(default_factory=list)


class ApplicationContactCreate(BaseModel):
    person_id: uuid.UUID
    channel: str = "email"
    contact_method_id: uuid.UUID | None = None
    status: str = "planned"
    notes: str | None = None
    draft_text: str | None = None
    job_contact_id: uuid.UUID | None = None
    follow_up_at: datetime | None = None


class ApplicationContactUpdate(BaseModel):
    status: str
    notes: str | None = None
    follow_up_at: datetime | None = None


class MaintenanceOut(BaseModel):
    ran_at: str
    expired_jobs: int
    expired_sources: int
    expired_applications: int
    followups_marked: int
    pending_followups: int
    pending_followup_ids: list[str] = Field(default_factory=list)


class EvidenceOut(ORMModel):
    id: uuid.UUID
    entity_type: str
    field: str
    value: str | None = None
    source_url: str | None = None
    source_type: str
    snippet: str | None = None
    confidence: float
    extracted_at: datetime


# --- campaigns -------------------------------------------------------------


DiscoveryFrequency = Literal["manual", "hourly", "daily", "weekly", "monthly"]


class CampaignCreate(BaseModel):
    name: str
    description: str | None = None
    target_country: str = "United Arab Emirates"
    target_cities: list[str] | None = None
    industries: list[str] | None = None
    keywords: list[str] | None = None
    target_titles: list[str] | None = None
    contacts_per_company: int = Field(default=4, ge=1, le=50)
    max_companies: int = Field(default=25, ge=1, le=500)
    min_confidence: float = Field(default=0.55, ge=0, le=1)
    scoring_config: dict[str, Any] | None = None
    discovery_frequency: DiscoveryFrequency = "manual"
    job_boards: list[str] | None = None
    job_search_terms: list[str] | None = None
    jobs_per_query: int = Field(default=15, ge=1, le=100)
    job_age_hours: int | None = Field(default=None, ge=1, le=24 * 90)
    min_job_score: float | None = Field(default=None, ge=0, le=100)
    job_enrichment_enabled: bool = True
    contact_discovery_enabled: bool = True


class CampaignUpdate(BaseModel):
    description: str | None = None
    target_country: str | None = None
    target_cities: list[str] | None = None
    industries: list[str] | None = None
    keywords: list[str] | None = None
    target_titles: list[str] | None = None
    contacts_per_company: int | None = Field(default=None, ge=1, le=50)
    max_companies: int | None = Field(default=None, ge=1, le=500)
    min_confidence: float | None = Field(default=None, ge=0, le=1)
    scoring_config: dict[str, Any] | None = None
    discovery_frequency: DiscoveryFrequency | None = None
    status: Literal["active", "paused", "archived"] | None = None
    job_boards: list[str] | None = None
    job_search_terms: list[str] | None = None
    jobs_per_query: int | None = Field(default=None, ge=1, le=100)
    job_age_hours: int | None = Field(default=None, ge=1, le=24 * 90)
    min_job_score: float | None = Field(default=None, ge=0, le=100)
    job_enrichment_enabled: bool | None = None
    contact_discovery_enabled: bool | None = None


class CampaignOut(ORMModel):
    id: uuid.UUID
    name: str
    description: str | None = None
    target_country: str
    target_cities: list[str] | None = None
    industries: list[str] | None = None
    keywords: list[str] | None = None
    target_titles: list[str] | None = None
    contacts_per_company: int
    max_companies: int
    min_confidence: float
    scoring_config: dict[str, Any] | None = None
    discovery_frequency: str
    status: str
    job_boards: list[str] | None = None
    job_search_terms: list[str] | None = None
    jobs_per_query: int = 15
    job_age_hours: int | None = None
    min_job_score: float | None = None
    job_enrichment_enabled: bool = True
    contact_discovery_enabled: bool = True
    last_run_at: datetime | None = None
    next_run_at: datetime | None = None
    created_at: datetime


class CampaignCompanyOut(ORMModel):
    id: uuid.UUID
    company_id: uuid.UUID
    status: str
    score: float | None = None
    added_at: datetime


class CampaignContactOut(BaseModel):
    person: PersonOut
    company_name: str
    relevance_score: float
    rank: int | None = None
    status: str


# --- runs ------------------------------------------------------------------


class RunOut(ORMModel):
    id: uuid.UUID
    campaign_id: uuid.UUID | None = None
    status: str
    stage: str
    started_at: datetime | None = None
    finished_at: datetime | None = None
    cancel_requested: bool
    stats: dict[str, Any] | None = None
    error: str | None = None
    triggered_by: str
    schedule_id: uuid.UUID | None = None
    scheduled_for: datetime | None = None
    run_kind: str | None = None
    created_at: datetime


class TaskOut(ORMModel):
    id: uuid.UUID
    company_id: uuid.UUID | None = None
    stage: str
    task_type: str
    status: str
    attempts: int
    max_attempts: int
    error: str | None = None
    result: dict[str, Any] | None = None
    available_at: datetime
    finished_at: datetime | None = None


class RunDetail(RunOut):
    tasks: list[TaskOut] = Field(default_factory=list)


class RunCreate(BaseModel):
    campaign_id: uuid.UUID | None = None
    company_id: uuid.UUID | None = None
    start_stage: str | None = None


# --- overview / settings ---------------------------------------------------


class ProviderStatus(BaseModel):
    name: str
    capabilities: list[str]
    enabled: bool
    paid: bool
    healthy: bool
    detail: str = ""
    latency_ms: int | None = None
    requests_24h: int = 0
    cost_24h_usd: float = 0.0


class OverviewOut(BaseModel):
    companies: int
    companies_uae: int
    people: int
    people_needs_review: int
    people_approved: int
    contacts: int
    contacts_verified: int
    jobs: int
    jobs_total: int = 0
    jobs_scored: int = 0
    jobs_high_match: int = 0
    jobs_by_provider: dict[str, int] = Field(default_factory=dict)
    candidate_profiles: int = 0
    applications: int = 0
    applications_active: int = 0
    followups_due: int = 0
    shortlisted_jobs: int = 0
    active_runs: int
    campaigns: int
    email_classifications: dict[str, int]
    recent_runs: list[RunOut]
    top_companies: list[dict[str, Any]]
    providers: list[ProviderStatus]
    generated_at: datetime


class SettingsOut(BaseModel):
    app_name: str
    environment: str
    weights: dict[str, float]
    weighted_defaults: dict[str, float]
    default_contacts_per_company: int
    min_publish_confidence: float
    min_relevance_score: float
    retention_days: int
    provider_flags: dict[str, Any]
    smtp_probe_enabled: bool
    email_pattern_inference_enabled: bool
    respect_robots_txt: bool


class SettingsUpdate(BaseModel):
    scoring_weights: dict[str, float] | None = None
    default_contacts_per_company: int | None = Field(default=None, ge=1, le=50)
    min_publish_confidence: float | None = Field(default=None, ge=0, le=1)
    min_relevance_score: float | None = Field(default=None, ge=0, le=100)
    retention_days: int | None = Field(default=None, ge=1, le=3650)


class Page(BaseModel):
    items: list[Any]
    total: int
    page: int
    page_size: int


class HealthOut(BaseModel):
    status: str
    database: bool
    providers: list[ProviderStatus]


class ExportContact(BaseModel):
    email: str
    classification: str
    is_public: bool
    verified_at: datetime | None = None


class ExportRecord(BaseModel):
    company: str
    domain: str
    company_industry: str | None = None
    person: str
    title: str | None = None
    department: str
    seniority: str
    linkedin_url: str | None = None
    location: str | None = None
    relevance_score: float
    confidence: float
    contacts: list[ExportContact]
    evidence: list[dict[str, Any]]
    approved_at: datetime | None = None


CompanyDetail.model_rebuild()
PersonDetail.model_rebuild()


# --- POC platform: intake, approvals, schedules, policy, analytics ---------


class JobIntakeRequest(BaseModel):
    url: str = Field(min_length=8, max_length=2048)
    company_name: str | None = Field(default=None, max_length=255)


class RescoreRequest(BaseModel):
    job_ids: list[uuid.UUID] | None = None
    limit: int | None = Field(default=None, ge=1, le=5000)
    actor_id: str | None = None


class ApprovalQueueOut(BaseModel):
    items: list[dict[str, Any]] = Field(default_factory=list)
    total: int
    counts: dict[str, int] = Field(default_factory=dict)
    limit: int = 50
    offset: int = 0
    sort: str = "score"
    order: str = "desc"


class ScheduleCreate(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    kind: str
    recurrence: dict[str, Any]
    timezone: str = "Asia/Dubai"
    enabled: bool = True
    config: dict[str, Any] | None = None
    actor_id: str | None = None


class ScheduleUpdate(BaseModel):
    recurrence: dict[str, Any] | None = None
    config: dict[str, Any] | None = None
    timezone: str | None = None
    enabled: bool | None = None
    actor_id: str | None = None


class AutomationPolicyUpdate(BaseModel):
    autopilot_enabled: bool | None = None
    emergency_stop: bool | None = None
    max_applications_per_day: int | None = None
    min_autopilot_score: float | None = None
    require_employer_permission: bool | None = None
    email_send_enabled: bool | None = None
    scheduler_timezone: str | None = None
    actor_id: str | None = None


class EmergencyStopRequest(BaseModel):
    reason: str | None = None
    actor_id: str | None = None


class WatchlistCreate(BaseModel):
    company_id: uuid.UUID
    priority: str = "normal"
    enabled: bool = True
    check_interval_minutes: int = Field(default=60, ge=5, le=1440)
    actor_id: str | None = None


class WatchlistUpdate(BaseModel):
    priority: str | None = None
    enabled: bool | None = None
    check_interval_minutes: int | None = Field(default=None, ge=5, le=1440)
    actor_id: str | None = None


# --- Phase 2/3/4 autopilot schemas ----------------------------------------


class AnswerBankCreate(BaseModel):
    profile_id: uuid.UUID
    key: str = Field(min_length=1, max_length=120)
    category: str = "general"
    question: str | None = None
    answer_text: str | None = None
    structured_value: dict[str, Any] | None = None
    is_sensitive: bool | None = None
    requires_explicit_approval: bool | None = None
    active: bool = True
    notes: str | None = None
    approve: bool = False
    actor_id: str | None = None


class AnswerBankUpdate(BaseModel):
    category: str | None = None
    question: str | None = None
    answer_text: str | None = None
    structured_value: dict[str, Any] | None = None
    is_sensitive: bool | None = None
    requires_explicit_approval: bool | None = None
    active: bool | None = None
    notes: str | None = None
    approve: bool | None = None
    actor_id: str | None = None


class ApplicationProfileUpdate(BaseModel):
    profile_id: uuid.UUID
    answers: dict[str, Any] = Field(default_factory=dict)
    actor_id: str | None = None


class CandidateCVApproveRequest(BaseModel):
    approved: bool = True
    role_family: str | None = None
    variant_key: str | None = None
    actor_id: str | None = None


class PackageRequest(BaseModel):
    cover_letter_md: str | None = None
    introduction: str | None = None
    recruiter_message: str | None = None
    source_html: str | None = None
    extra_questions: list[dict[str, Any]] | None = None
    actor_id: str | None = None


class PackageApproveRequest(BaseModel):
    package_id: uuid.UUID | None = None
    require_autopilot_cv: bool = False
    actor_id: str | None = None


class PackageRejectRequest(BaseModel):
    package_id: uuid.UUID | None = None
    reason: str | None = None
    actor_id: str | None = None


class SubmitApplicationRequest(BaseModel):
    channel: str | None = None
    mode: Literal["approval", "autopilot"] | None = None
    reason: str | None = None
    actor_id: str | None = None


class ManualHandoffConfirmRequest(BaseModel):
    confirmation_ref: str | None = None
    note: str | None = None
    evidence_content: str | None = None
    actor_id: str | None = None


class SubmissionReconcileRequest(BaseModel):
    decision: Literal["submitted", "retry", "keep"]
    confirmation_ref: str | None = None
    note: str | None = None
    actor_id: str | None = None


class WithdrawApplicationRequest(BaseModel):
    reason: str | None = None
    actor_id: str | None = None


class SecretCreateRequest(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    value: str | dict[str, Any]
    kind: str = "generic"
    scopes: list[str] | None = None
    actor_id: str | None = None


class ApiKeyCreateRequest(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    scopes: list[str] | None = None
    expires_at: datetime | None = None
    actor_id: str | None = None


class CompanyAutomationRequest(BaseModel):
    allowed: bool
    reason: str | None = None
    actor_id: str | None = None


class EmailAccountConnectRequest(BaseModel):
    provider: Literal["gmail", "microsoft", "microsoft365", "graph", "imap", "smtp"]
    email_address: str = Field(min_length=3, max_length=255)
    config: dict[str, Any] | None = None
    actor_id: str | None = None


class EmailClassifyRequest(BaseModel):
    category: Literal[
        "application_confirmation",
        "recruiter_reply",
        "interview_invitation",
        "assessment_request",
        "rejection",
        "offer",
        "information_request",
        "other",
    ]
    actor_id: str | None = None


class EmailLinkRequest(BaseModel):
    application_id: uuid.UUID
    actor_id: str | None = None


class ReplyDraftCreateRequest(BaseModel):
    body_md: str | None = None
    actor_id: str | None = None


class EmailDraftActionRequest(BaseModel):
    actor_id: str | None = None


class OutreachApproveRequest(BaseModel):
    actor_id: str | None = None


class InterviewCreateRequest(BaseModel):
    application_id: uuid.UUID | None = None
    thread_id: uuid.UUID | None = None
    round_name: str | None = None
    kind: str = "video"
    starts_at: datetime | None = None
    ends_at: datetime | None = None
    timezone: str = "Asia/Dubai"
    location: str | None = None
    meeting_url: str | None = None
    interviewers: list[Any] | None = None
    status: str = "scheduled"
    source: str = "manual"
    confirmed_by_human: bool = True
    notes: str | None = None
    actor_id: str | None = None


class InterviewUpdateRequest(BaseModel):
    round_name: str | None = None
    kind: str | None = None
    starts_at: datetime | None = None
    ends_at: datetime | None = None
    timezone: str | None = None
    location: str | None = None
    meeting_url: str | None = None
    interviewers: list[Any] | None = None
    status: str | None = None
    confirmed_by_human: bool | None = None
    notes: str | None = None
    actor_id: str | None = None
