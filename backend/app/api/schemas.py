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
    title: str
    department: str | None = None
    location: str | None = None
    url: str
    source: str | None = None
    posted_at: datetime | None = None
    is_active: bool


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
    created_at: datetime


class TaskOut(ORMModel):
    id: uuid.UUID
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
