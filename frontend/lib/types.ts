export type ReviewStatus = "pending" | "approved" | "rejected" | "needs_review";

export interface Company {
  id: string;
  name: string;
  domain: string;
  website_url: string | null;
  description: string | null;
  industry: string | null;
  hq_country: string | null;
  hq_city: string | null;
  employee_count: number | null;
  employee_count_range: string | null;
  linkedin_url: string | null;
  careers_url: string | null;
  funding_stage: string | null;
  confidence: number;
  status: string;
  review_status: ReviewStatus;
  notes: string | null;
  discovered_at: string;
  last_enriched_at: string | null;
  automation_allowed?: boolean;
  automation_allowed_by?: string | null;
  automation_allowed_at?: string | null;
  automation_block_reason?: string | null;
  people_count?: number;
  open_jobs?: number;
}

export interface CompanyLocation {
  id: string;
  kind: string;
  label: string | null;
  city: string | null;
  country: string | null;
  is_uae: boolean;
  source_url: string | null;
}

export interface CompanySource {
  url: string;
  source_type: string;
  title: string | null;
  snippet: string | null;
  first_seen_at: string;
}

export interface CompanyDetail extends Company {
  locations: CompanyLocation[];
  sources: CompanySource[];
  top_people: Person[];
}

export interface ContactMethod {
  id: string;
  type: string;
  value: string;
  classification: string;
  source_url: string | null;
  provider: string | null;
  confidence: number;
  is_public: boolean;
  verified_at: string | null;
  last_checked_at: string | null;
  checks: Array<{
    check: string;
    result: string;
    detail: string | null;
    provider: string | null;
    checked_at: string;
  }>;
}

export interface Employment {
  id: string;
  company_id: string;
  title: string;
  department: string | null;
  seniority: string | null;
  is_current: boolean;
  start_date: string | null;
  end_date: string | null;
  source_url: string | null;
  confidence: number;
}

export interface Profile {
  id: string;
  provider: string;
  url: string;
  headline: string | null;
}

export interface Person {
  id: string;
  full_name: string;
  current_title: string | null;
  current_company_id: string | null;
  company_name: string | null;
  department: string;
  seniority: string;
  location_city: string | null;
  location_country: string | null;
  primary_profile_url: string | null;
  linkedin_url: string | null;
  relevance_score: number;
  confidence: number;
  hiring_influence: string;
  review_status: ReviewStatus;
  outreach_status: string;
  suppressed: boolean;
  headline: string | null;
  discovered_at: string;
  best_contact_classification: string | null;
  email: string | null;
}

export interface Evidence {
  id: string;
  entity_type: string;
  field: string;
  value: string | null;
  source_url: string | null;
  source_type: string;
  snippet: string | null;
  confidence: number;
  extracted_at: string;
}

export interface PersonDetail extends Person {
  contact_methods: ContactMethod[];
  employment: Employment[];
  profiles: Profile[];
  score_breakdown: Record<string, unknown> | null;
  evidence: Evidence[];
}

export interface Campaign {
  id: string;
  name: string;
  description: string | null;
  target_country: string;
  target_cities: string[] | null;
  industries: string[] | null;
  keywords: string[] | null;
  target_titles: string[] | null;
  contacts_per_company: number;
  max_companies: number;
  min_confidence: number;
  scoring_config: Record<string, unknown> | null;
  discovery_frequency: string;
  status: string;
  job_boards: string[] | null;
  job_search_terms: string[] | null;
  jobs_per_query: number;
  job_age_hours: number | null;
  min_job_score: number | null;
  job_enrichment_enabled: boolean;
  contact_discovery_enabled: boolean;
  last_run_at: string | null;
  next_run_at: string | null;
  created_at: string;
}

export interface CampaignContact {
  person: Person;
  company_name: string;
  relevance_score: number;
  rank: number | null;
  status: string;
}

export interface Run {
  id: string;
  campaign_id: string | null;
  status: string;
  stage: string;
  started_at: string | null;
  finished_at: string | null;
  cancel_requested: boolean;
  stats: {
    tasks_total?: number;
    tasks_completed?: number;
    tasks_failed?: number;
    by_stage?: Record<string, Record<string, number>>;
  } | null;
  error: string | null;
  triggered_by: string;
  schedule_id?: string | null;
  scheduled_for?: string | null;
  run_kind?: string | null;
  created_at: string;
}

export interface Task {
  id: string;
  stage: string;
  task_type: string;
  status: string;
  attempts: number;
  max_attempts: number;
  error: string | null;
  result: Record<string, unknown> | null;
  available_at: string;
  finished_at: string | null;
}

export interface RunDetail extends Run {
  tasks: Task[];
}

export interface ProviderStatus {
  name: string;
  capabilities: string[];
  enabled: boolean;
  paid: boolean;
  healthy: boolean;
  detail: string;
  latency_ms: number | null;
  requests_24h: number;
  cost_24h_usd: number;
}

export interface Overview {
  companies: number;
  companies_uae: number;
  people: number;
  people_needs_review: number;
  people_approved: number;
  contacts: number;
  contacts_verified: number;
  jobs: number;
  jobs_total: number;
  jobs_scored: number;
  jobs_high_match: number;
  jobs_by_provider: Record<string, number>;
  candidate_profiles: number;
  applications: number;
  applications_active: number;
  followups_due: number;
  shortlisted_jobs: number;
  active_runs: number;
  campaigns: number;
  email_classifications: Record<string, number>;
  recent_runs: Run[];
  top_companies: Array<{
    id: string;
    name: string;
    domain: string;
    industry: string | null;
    people: number;
    avg_score: number;
  }>;
  providers: ProviderStatus[];
  generated_at: string;
}

export interface Settings {
  app_name: string;
  environment: string;
  weights: Record<string, number>;
  weighted_defaults: Record<string, number>;
  default_contacts_per_company: number;
  min_publish_confidence: number;
  min_relevance_score: number;
  retention_days: number;
  provider_flags: Record<string, boolean>;
  smtp_probe_enabled: boolean;
  email_pattern_inference_enabled: boolean;
  respect_robots_txt: boolean;
}

export interface Suppression {
  id: string;
  type: string;
  value: string;
  normalized_value: string;
  reason: string | null;
  created_at: string;
  created_by: string;
}

export interface Job {
  id: string;
  company_id?: string | null;
  company_name?: string | null;
  company_domain?: string | null;
  title: string;
  department: string | null;
  location: string | null;
  location_city?: string | null;
  location_country?: string | null;
  url: string;
  source: string | null;
  provider?: string | null;
  board?: string | null;
  external_id?: string | null;
  workplace_type?: string | null;
  employment_type?: string | null;
  seniority?: string | null;
  salary_min?: number | null;
  salary_max?: number | null;
  salary_currency?: string | null;
  salary_interval?: string | null;
  skills?: string[] | null;
  experience_range?: string | null;
  description?: string | null;
  posted_at: string | null;
  expires_at?: string | null;
  is_active: boolean;
  relevance_score?: number;
  relevance_breakdown?: Record<string, unknown> | null;
  first_seen_at?: string | null;
  last_seen_at?: string | null;
  status?: string | null;
  fingerprint?: string | null;
  content_hash?: string | null;
  description_hash?: string | null;
  description_fetched_at?: string | null;
  description_insufficient?: boolean;
  last_verified_at?: string | null;
  closed_at?: string | null;
  close_reason?: string | null;
  repost_of_id?: string | null;
}

export interface JobList {
  items: Job[];
  total: number;
  limit: number;
  offset: number;
}

export interface JobSource {
  id: string;
  provider: string;
  board: string | null;
  external_id: string | null;
  url: string;
  apply_url: string | null;
  title: string;
  company_name: string | null;
  location: string | null;
  posted_at: string | null;
  expires_at: string | null;
  is_active: boolean;
  first_seen_at: string;
  last_seen_at: string;
  status?: string | null;
  http_status?: number | null;
  missing_polls?: number;
  last_successful_poll_at?: string | null;
}

export interface JobMatchBreakdownComponent {
  score: number | null;
  weight: number;
  contribution: number;
  detail: string | null;
  applicable: boolean;
}

export interface EligibilityRule {
  rule: string;
  status: "pass" | "fail" | "needs_review" | string;
  profile_fact: string;
  evidence: string;
}

export interface QualificationComponent {
  weight: number;
  applicable: boolean;
  score: number | null;
  detail?: string | null;
  contribution?: number;
}

export interface QualificationExplanation {
  version?: string;
  score?: number;
  threshold?: number;
  eligibility?: {
    status?: string;
    rules?: EligibilityRule[];
  };
  components?: Record<string, QualificationComponent>;
  hard_blockers?: string[];
  skip_reason?: string | null;
  description_quality?: {
    chars?: number;
    insufficient?: boolean;
  } | null;
  recommended_cv_id?: string | null;
  legacy_score?: number;
  llm?: Record<string, unknown> | null;
  [key: string]: unknown;
}

export interface JobMatch {
  id: string;
  job_id: string;
  profile_id: string;
  profile_name: string | null;
  score: number;
  matching_skills: string[];
  missing_skills: string[];
  disqualifiers: string[];
  reasons: string[];
  breakdown: {
    components?: Record<string, JobMatchBreakdownComponent>;
    effective_weights?: Record<string, number>;
    threshold?: number;
    passed_threshold?: boolean;
    llm?: Record<string, unknown>;
    recommended_cv?: Record<string, unknown>;
    [key: string]: unknown;
  } | null;
  scoring_version: string;
  llm_used: boolean;
  passed_threshold: boolean;
  threshold: number | null;
  disqualified: boolean;
  eligibility_status?: string | null;
  eligibility_reasons?: EligibilityRule[];
  explanation?: QualificationExplanation;
  skip_reason?: string | null;
  hard_blockers?: string[];
  qualified_at?: string | null;
  recommended_cv_id: string | null;
  recommended_cv: {
    id: string;
    name: string;
    version: string | null;
    file_path: string | null;
    [key: string]: unknown;
  } | null;
  scored_at: string | null;
}

export interface JobProvenance {
  id: string;
  field: string;
  value_summary: string | null;
  source_id: string | null;
  source_url: string | null;
  extractor: string;
  confidence: number;
  observed_at: string;
}

export interface JobLifecycleEvent {
  id: string;
  event: string;
  source_id: string | null;
  detail: Record<string, unknown> | null;
  actor: string;
  observed_at: string;
}

export interface JobQualification {
  match_id: string;
  profile_id: string;
  score: number;
  threshold: number | null;
  passed_threshold: boolean;
  scoring_version: string;
  eligibility_status: string;
  eligibility_reasons: EligibilityRule[];
  explanation: QualificationExplanation;
  skip_reason: string | null;
  hard_blockers: string[];
  recommended_cv: {
    id: string;
    name: string;
    version: string | null;
    [key: string]: unknown;
  } | null;
  scored_at: string | null;
  qualified_at: string | null;
}

export interface JobContactEmail {
  email: string;
  classification: string;
  is_public: boolean;
  provider: string | null;
  verified_at: string | null;
}

export interface JobContact {
  id: string;
  job_id: string;
  person_id: string;
  full_name: string | null;
  title: string | null;
  department: string | null;
  seniority: string | null;
  location_city?: string | null;
  location_country?: string | null;
  linkedin_url?: string | null;
  primary_profile_url?: string | null;
  role_type: string;
  relevance_score: number;
  confidence: number;
  reasons: string[];
  breakdown: Record<string, unknown> | null;
  status: string;
  review_status?: string | null;
  outreach_status?: string | null;
  suppressed?: boolean;
  has_exportable_email: boolean;
  approved_for_outreach: boolean;
  emails: JobContactEmail[];
  scored_at: string | null;
}

export interface JobCVFactCheck {
  passed?: boolean;
  checks?: Record<string, boolean>;
  new_numbers?: string[];
  changed_bullets?: string[];
  unsupported_skills?: string[];
  llm_used?: boolean;
  llm_rejected?: string | null;
  base_sha256?: string;
  job_description_sha256?: string;
  [key: string]: unknown;
}

export interface JobCV {
  id: string;
  job_id: string;
  profile_id: string;
  base_cv_id: string | null;
  status: string;
  method: string | null;
  model: string | null;
  description_source: string | null;
  matched_keywords: string[];
  missing_keywords: string[];
  fact_check: JobCVFactCheck | null;
  error: string | null;
  generated_at: string | null;
  download_url: string | null;
  filename: string | null;
}

export interface JobDetail extends Job {
  description?: string | null;
  sources: JobSource[];
  matches: JobMatch[];
  tailored_cvs: JobCV[];
  contacts: JobContact[];
  applications: Application[];
  qualification: JobQualification | null;
  provenance: JobProvenance[];
  lifecycle: JobLifecycleEvent[];
  repost_of: { id: string; title: string; url: string } | null;
}

export type ApplicationStatus =
  | "discovered"
  | "shortlisted"
  | "not_relevant"
  | "ready_to_apply"
  | "applied"
  | "contacted_recruiter"
  | "follow_up_required"
  | "interview_scheduled"
  | "rejected"
  | "offer_received"
  | "closed"
  | "expired";

export interface ApplicationEvent {
  id: string;
  application_id: string;
  kind: string;
  from_status: string | null;
  to_status: string | null;
  note: string | null;
  payload: Record<string, unknown> | null;
  occurred_at: string;
  created_by: string;
  actor_type?: string | null;
  actor_id?: string | null;
  created_at: string;
}

export interface ApplicationContactLog {
  id: string;
  application_id: string;
  person_id: string;
  person_name: string | null;
  job_contact_id: string | null;
  role_type: string | null;
  channel: string;
  status: string;
  draft_text: string | null;
  notes: string | null;
  contacted_at: string | null;
  follow_up_at: string | null;
  created_at: string | null;
  updated_at: string | null;
}

export interface Application {
  id: string;
  job_id: string;
  job_title: string | null;
  company_id: string | null;
  company_name: string | null;
  company_domain: string | null;
  location: string | null;
  workplace_type: string | null;
  job_url: string | null;
  job_is_active: boolean | null;
  provider: string | null;
  board: string | null;
  profile_id: string | null;
  cv_id: string | null;
  cv: {
    id: string;
    name: string;
    version: string | null;
    file_path: string | null;
    [key: string]: unknown;
  } | null;
  status: ApplicationStatus | string;
  notes: string | null;
  follow_up_at: string | null;
  applied_at: string | null;
  interview_at: string | null;
  last_contact_at: string | null;
  closed_at: string | null;
  created_by: string;
  created_at: string | null;
  updated_at: string | null;
  approval_status?: string | null;
  decision_reason?: string | null;
  blocked_reason?: string | null;
  manual_handoff_reason?: string | null;
  approved_by?: string | null;
  approved_at?: string | null;
  decision_by?: string | null;
  decided_at?: string | null;
  decision_locked?: boolean;
  mode_at_submission?: string | null;
  submission_fingerprint?: string | null;
  next_action_at?: string | null;
  submission_status?: string | null;
  submission_channel?: string | null;
  submission_confirmation_ref?: string | null;
  submission_note?: string | null;
  submitted_at?: string | null;
  approved_package_id?: string | null;
  score?: number | null;
  eligibility_status?: string | null;
  passed_threshold?: boolean | null;
  skip_reason?: string | null;
  qualified_at?: string | null;
  recommended_cv?: {
    id: string;
    name: string;
    version: string | null;
    [key: string]: unknown;
  } | null;
  match: {
    id?: string;
    score: number;
    threshold?: number | null;
    passed_threshold?: boolean;
    scoring_version?: string;
    eligibility_status?: string | null;
    eligibility_reasons?: EligibilityRule[];
    explanation?: QualificationExplanation;
    skip_reason?: string | null;
    hard_blockers?: string[];
    matching_skills: string[];
    missing_skills: string[];
    disqualifiers: string[];
    reasons: string[];
    recommended_cv?: {
      id: string;
      name: string;
      version: string | null;
      [key: string]: unknown;
    } | null;
  } | null;
}

export interface ApplicationDetail extends Application {
  events: ApplicationEvent[];
  contacts: ApplicationContactLog[];
}

export interface CandidateCV {
  id: string;
  profile_id: string;
  name: string;
  version: string | null;
  file_path: string | null;
  summary: string | null;
  target_roles: string[] | null;
  keywords: string[] | null;
  skills: string[] | null;
  is_default: boolean;
  is_active: boolean;
  notes: string | null;
  variant_key?: string | null;
  role_family?: string | null;
  content_hash?: string | null;
  approved_for_autopilot?: boolean;
  approved_by?: string | null;
  approved_at?: string | null;
}

export interface CandidateProfile {
  id: string;
  name: string;
  summary: string | null;
  current_title: string | null;
  years_experience: number | null;
  target_titles: string[] | null;
  target_locations: string[] | null;
  target_countries: string[] | null;
  work_modes: string[] | null;
  skills: string[] | null;
  salary_min: number | null;
  salary_currency: string | null;
  salary_period: string;
  min_match_score: number | null;
  work_authorization?: string | null;
  requires_sponsorship: boolean | null;
  application_mode: string;
  work_authorization_countries: string[] | null;
  work_authorization_status: string | null;
  notice_period_days: number | null;
  languages: string[] | null;
  relocation_allowed: boolean | null;
  autopilot_min_score: number;
  max_applications_per_day: number;
  seniority_target: string | null;
  role_families: string[] | null;
  is_active: boolean;
  notes: string | null;
  cvs: CandidateCV[];
}

export interface Page<T> {
  items: T[];
  total: number;
  page: number;
  page_size: number;
}

// --- Firecrawl job hunt report ---------------------------------------------

export interface JobHuntFit {
  rank: number;
  company: string;
  role: string;
  location: string;
  salary: string;
  posted: string;
  link: string;
  why: string;
}

export interface JobHuntPayRow {
  company: string;
  role: string;
  location: string;
  salary: string;
  posted: string;
  link: string;
}

export interface JobHuntSalaryBenchmark {
  role: string;
  job_link: string;
  median: string;
  p25: string;
  p75: string;
  sample_size: number;
  confidence_grade: string;
  confidence_label: string;
  usable: boolean;
  sample_note: string;
  reasons: string[];
  takeaway: string;
}

export interface JobHuntExec {
  name: string;
  title: string;
  linkedin: string;
  confidence: string;
  confidence_pct: number;
  ownership: string;
  email_verified: string;
  email_notes: string;
}

export interface JobHuntCompany {
  name: string;
  domain: string;
  role: string;
  role_link: string;
  note: string;
  people: JobHuntExec[];
}

export interface JobHuntActivityItem {
  kind: string;
  date: string;
  text: string;
  url: string;
  company_news: boolean;
}

export interface JobHuntActivity {
  company: string;
  person: string;
  title: string;
  linkedin: string;
  recent_90d: boolean;
  recent_note: string;
  newest_own: { date: string; text: string; url: string; note: string };
  x: string;
  talks: string;
  opt_out: string;
  items: JobHuntActivityItem[];
}

export interface JobHuntDraft {
  company: string;
  person: string;
  title: string;
  hook_source: string;
  hook_date: string;
  hook_stale?: boolean;
  hook_age_days?: number;
  subject: string;
  body: string;
}

export interface JobHuntReport {
  generated_at: string;
  source: string;
  credits_used: number;
  credits_remaining: number;
  profile: {
    name: string;
    headline: string;
    location: string;
    summary: string;
    strengths: string[];
    target_titles: string[];
  };
  campaign: {
    location: string;
    posted_within_days: number;
    raw_hirebase_rows: number;
    raw_blitzapi_rows: number;
    unique_after_merge: number;
    recruiters_skipped: string[];
    note: string;
  };
  summary: {
    strong_fits: number;
    best_paying_known: number;
    companies: number;
    executives: number;
    verified_emails: number | null;
    email_lookup_status?: string;
    email_lookup_note?: string;
  };
  strong_fits: JobHuntFit[];
  best_paying: JobHuntPayRow[];
  best_paying_note: string;
  salary_benchmark: JobHuntSalaryBenchmark;
  companies: JobHuntCompany[];
  activity: JobHuntActivity[];
  drafts: JobHuntDraft[];
}


// --- POC platform payloads ------------------------------------------------

export interface ApprovalQueueRow extends Application {
  profile_name?: string | null;
  latest_event?: ApplicationEvent | null;
  job_status?: string | null;
  job_description_insufficient?: boolean;
  source?: string | null;
  eligibility_reasons?: EligibilityRule[];
}

export interface ApprovalQueueResponse {
  items: ApprovalQueueRow[];
  total: number;
  counts: Record<string, number>;
  limit: number;
  offset: number;
  sort: string;
  order: string;
}

export interface Schedule {
  id: string;
  name: string;
  kind: string;
  timezone: string;
  recurrence: {
    kind?: string;
    minutes?: number;
    anchor?: string;
    time?: string;
    [key: string]: unknown;
  };
  enabled: boolean;
  paused_at: string | null;
  next_run_at: string | null;
  last_run_at: string | null;
  config: Record<string, unknown>;
  created_by: string;
  updated_by: string;
  created_at: string | null;
  updated_at: string | null;
  active_run: {
    id: string;
    status: string;
    stage: string;
    started_at: string | null;
  } | null;
}

export interface ScheduleRun extends Run {
  schedule_id?: string | null;
  scheduled_for?: string | null;
}

export interface WatchlistEntry {
  id: string;
  company_id: string;
  company_name: string | null;
  company_domain: string | null;
  careers_url: string | null;
  hq_city: string | null;
  hq_country: string | null;
  priority: string;
  enabled: boolean;
  check_interval_minutes: number;
  last_checked_at: string | null;
  active_jobs: number | null;
  created_at: string | null;
  updated_at: string | null;
}

export interface AutomationPolicy {
  id: number;
  autopilot_enabled: boolean;
  emergency_stop: boolean;
  max_applications_per_day: number;
  min_autopilot_score: number;
  require_employer_permission: boolean;
  email_send_enabled: boolean;
  scheduler_timezone: string;
  updated_by: string;
  updated_at: string | null;
  halted?: boolean;
}

export interface ProviderStatePayload {
  provider: string;
  status: string;
  last_success_at: string | null;
  last_error_at: string | null;
  last_error: string | null;
  consecutive_failures: number;
  circuit_open_until: string | null;
  updated_at: string | null;
  circuit_open?: boolean;
}

export interface ProviderHealthItem extends ProviderStatus {
  state: ProviderStatePayload | null;
  circuit_open: boolean;
}

export interface ProviderHealth {
  generated_at: string;
  halted: boolean;
  providers: ProviderHealthItem[];
  boards: {
    jobspy_sites_configured: string[];
    jobspy_sites_supported: string[];
    robots_gated: boolean;
    last_blocked_boards: string[];
    supported_ats: string[];
    manual_intake_only: string[];
    ats_labels: Record<string, string>;
  };
  spend: {
    window_hours: number;
    by_provider: Array<{
      provider: string;
      calls: number;
      requests: number;
      failures: number;
      cost_usd: number;
    }>;
    total_window_usd: number;
    total_all_time_usd: number;
  };
}

export interface PocSummary {
  generated_at: string;
  automation?: {
    packages: Record<string, number>;
    attempts: Record<string, number>;
    submission_states: Record<string, number>;
    submitted: number;
    submission_uncertain: number;
    manual_handoff: number;
    interviews: Record<string, number>;
    upcoming_interviews: number;
    outreach: Record<string, number>;
    email_threads: number;
    emails_needing_reply: number;
    email_messages: number;
    daily_summaries: number;
  };
  jobs: {
    total: number;
    active: number;
    new_7d: number;
    by_status: Record<string, number>;
    sources_total: number;
    sources_new_7d: number;
    description_coverage_pct: number;
    described_active: number;
    description_insufficient_active: number;
  };
  qualification: {
    matches_total: number;
    eligible: number;
    needs_review: number;
    ineligible: number;
    passed_threshold: number;
    qualified: number;
    avg_score: number;
    scoring_versions: Record<string, number>;
    skip_reasons: Array<{ reason: string; count: number }>;
    skip_reason_categories: Record<string, number>;
    needs_review_rules: Record<string, number>;
  };
  approvals: {
    states: Record<string, number>;
    awaiting_approval: number;
    approved: number;
    rejected: number;
    needs_info: number;
    qualified: number;
    decisions: Record<string, number>;
    audit_events: number;
    total: number;
  };
  discovery: {
    runs_total: number;
    runs_scheduled: number;
    runs_completed: number;
    runs_failed: number;
    runs_active: number;
    runs_last_24h: number;
    duplicates_prevented: number;
    jobs_discovered_events: number;
    jobs_closed_events: number;
    feeds_ok: number;
    feeds_failed: number;
    backfill_updated: number;
    last_run_at: string | null;
  };
  timing: {
    avg_time_to_qualify_hours: number | null;
    time_to_qualify_samples: number;
    avg_time_to_decision_hours: number | null;
    time_to_decision_samples: number;
  };
  providers: {
    states: ProviderStatePayload[];
    spend: ProviderHealth["spend"];
  };
}

export interface AuditEvent {
  id: string;
  actor_type: string;
  actor_id: string | null;
  action: string;
  entity_type: string;
  entity_id: string | null;
  payload: Record<string, unknown>;
  created_at: string | null;
}

export interface ExecutionLog {
  id: string;
  run_id: string;
  run_kind: string | null;
  run_status: string | null;
  run_error: string | null;
  triggered_by: string | null;
  schedule_id: string | null;
  stage: string;
  task_type: string;
  company_id: string | null;
  status: string;
  attempts: number;
  max_attempts: number;
  error: string | null;
  result: Record<string, unknown> | null;
  payload: Record<string, unknown>;
  created_at: string | null;
  started_at: string | null;
  finished_at: string | null;
  available_at: string | null;
}

export interface JobIntakeResponse {
  job_id: string;
  run_id: string;
  company_id: string | null;
  company_name: string | null;
  title: string;
  url: string;
  created_job: boolean;
  duplicate_prevented: boolean;
  detected_ats: string | null;
  detected_board: string | null;
  extractor: string;
  description_insufficient: boolean;
  run_status: string;
}


// --- Autopilot / application engine / email / interviews -------------------

export interface AnswerBankEntry {
  id: string;
  profile_id: string;
  key: string;
  category: string;
  question: string | null;
  is_sensitive: boolean;
  requires_explicit_approval: boolean;
  version: number;
  approved: boolean;
  approved_by: string | null;
  approved_at: string | null;
  active: boolean;
  has_answer: boolean;
  answer_text: string | null;
  structured_value: Record<string, unknown> | null;
  notes: string | null;
  created_at: string | null;
  updated_at: string | null;
}

export interface ApplicationProfileField {
  key: string;
  section: string;
  label: string;
  question: string;
  input:
    | "text"
    | "textarea"
    | "select"
    | "multi_select"
    | "yes_no"
    | "date"
    | "email"
    | "tel"
    | "url"
    | "number";
  options: string[];
  placeholder: string;
  help: string;
  sensitive: boolean;
  asked_in: string[];
  important: boolean;
  entry_id: string | null;
  has_answer: boolean;
  approved: boolean;
  active: boolean;
  version: number | null;
  updated_at: string | null;
  answer_text: string | null;
  structured_value: Record<string, unknown> | null;
  notes: string | null;
}

export interface ApplicationProfileSection {
  id: string;
  title: string;
  description: string;
  fields: ApplicationProfileField[];
}

export interface PendingProfileQuestion {
  key: string;
  label: string;
  question: string;
  sensitive: boolean;
  asked_in: string[];
}

export interface OpenPackageQuestion {
  application_id: string;
  company_name: string | null;
  job_title: string | null;
  field_key: string | null;
  answer_key: string | null;
  question_text: string;
  field_type: string | null;
}

export interface ApplicationProfile {
  profile_id: string;
  profile_name: string;
  sections: ApplicationProfileSection[];
  answered_count: number;
  total_count: number;
  other_entries: AnswerBankEntry[];
  entries: AnswerBankEntry[];
  pending_catalog_questions: PendingProfileQuestion[];
  open_package_questions: OpenPackageQuestion[];
  saved_keys?: string[];
}

export interface PackageAnswer {
  field_key: string;
  question_text: string;
  field_type: string;
  required: boolean;
  is_sensitive: boolean;
  answer_bank_id: string | null;
  answer_key: string | null;
  matched_answer_version: number | null;
  match_method: string | null;
  match_confidence: number | null;
  status: string;
  value_preview?: string | null;
  has_sensitive_value?: boolean;
}

export interface ApplicationPackage {
  id: string;
  application_id: string;
  profile_id: string | null;
  version: number;
  cv_id: string | null;
  job_cv_id: string | null;
  cv: { id: string; name: string; approved_for_autopilot: boolean } | null;
  cv_file_hash: string | null;
  content_hash: string;
  fact_check: {
    passed?: boolean;
    checks?: Record<string, boolean>;
    new_numbers?: string[];
    unsupported_skills?: string[];
    new_contact_details?: string[];
    [key: string]: unknown;
  };
  generator: string;
  status: string;
  approved_by: string | null;
  approved_at: string | null;
  rejection_reason: string | null;
  cover_letter_md?: string | null;
  introduction?: string | null;
  recruiter_message?: string | null;
  answers: PackageAnswer[];
  questions: Array<{
    id: string;
    field_key: string;
    question_text: string;
    field_type: string;
    required: boolean;
    is_sensitive: boolean;
    status: string;
  }>;
  fresh: boolean;
  created_at: string | null;
  updated_at: string | null;
}

export interface ApplicationAttempt {
  id: string;
  application_id: string;
  package_id: string | null;
  attempt_no: number;
  channel: string;
  adapter: string | null;
  state: string;
  idempotency_key: string;
  started_at: string | null;
  finished_at: string | null;
  error_code: string | null;
  error_message: string | null;
  confirmation_ref: string | null;
}

export interface EvidenceArtifact {
  id: string;
  attempt_id: string | null;
  application_id: string;
  kind: string;
  path: string | null;
  sha256: string | null;
  mime: string | null;
  bytes: number | null;
  redacted: boolean;
  created_at: string | null;
}

export interface ApplicationSubmission {
  application_id: string;
  submission_status: string;
  submission_channel: string | null;
  submission_confirmation_ref: string | null;
  submission_note: string | null;
  submitted_at: string | null;
  approved_package_id: string | null;
  profile_mode: string | null;
  autopilot_enabled: boolean;
  emergency_stop: boolean;
  package: ApplicationPackage | null;
  attempts: ApplicationAttempt[];
  evidence: EvidenceArtifact[];
}

export interface OutreachEntry {
  id: string;
  application_id: string;
  person_id: string;
  person_name: string | null;
  person_title: string | null;
  channel: string;
  role_type: string | null;
  status: string;
  draft_text: string | null;
  content_hash: string | null;
  approved_by: string | null;
  approved_at: string | null;
  contacted_at: string | null;
  sent_message_id: string | null;
  notes: string | null;
  created_at: string | null;
}

export interface EmailAccount {
  id: string;
  provider: string;
  email_address: string;
  secret_id: string | null;
  scopes: string[];
  enabled: boolean;
  last_sync_at: string | null;
  last_error: string | null;
  created_at: string | null;
}

export interface EmailClassificationEntry {
  id: string;
  category: string;
  confidence: number;
  evidence: Record<string, unknown>;
  method: string;
  status: string;
  human_category: string | null;
  decided_by: string | null;
  decided_at: string | null;
}

export interface EmailMessageEntry {
  id: string;
  thread_id: string;
  provider_message_id: string;
  direction: string;
  from_address: string;
  to_addresses: string[];
  cc_addresses: string[];
  subject: string | null;
  snippet: string | null;
  body_text: string | null;
  received_at: string | null;
  sent_at: string | null;
  attachments: Array<Record<string, unknown>>;
  untrusted_flags: Record<string, unknown>;
  classification: EmailClassificationEntry | null;
}

export interface EmailReplyDraftEntry {
  id: string;
  thread_id: string;
  in_reply_to_message_id: string | null;
  body_md: string;
  content_hash: string;
  fact_check: { passed?: boolean; [key: string]: unknown };
  status: string;
  approved_by: string | null;
  approved_at: string | null;
  sent_message_id: string | null;
  error: string | null;
  created_at: string | null;
}

export interface EmailThreadEntry {
  id: string;
  account_id: string;
  provider_thread_id: string | null;
  subject: string | null;
  participants: string[];
  application_id: string | null;
  job_title: string | null;
  company_name: string | null;
  classification: string | null;
  classification_status: string;
  link_status: string;
  needs_reply: boolean;
  last_message_at: string | null;
  messages: EmailMessageEntry[];
  drafts: EmailReplyDraftEntry[];
}

export interface InterviewEntry {
  id: string;
  application_id: string | null;
  thread_id: string | null;
  round_name: string | null;
  kind: string;
  starts_at: string | null;
  ends_at: string | null;
  timezone: string;
  location: string | null;
  meeting_url: string | null;
  interviewers: unknown[];
  status: string;
  source: string;
  confirmed_by_human: boolean;
  notes: string | null;
  created_at: string | null;
  updated_at: string | null;
}

export interface DailySummaryEntry {
  id: string;
  summary_date: string;
  payload: Record<string, unknown>;
  markdown: string | null;
  created_at: string | null;
}

export interface SecretMetadata {
  id: string;
  name: string;
  kind: string;
  key_version: number;
  scopes: string[];
  created_by: string | null;
  rotated_at: string | null;
  last_used_at: string | null;
  created_at: string | null;
  updated_at: string | null;
}

export interface ApiKeyMetadata {
  id: string;
  name: string;
  key_prefix: string;
  scopes: string[];
  revoked_at: string | null;
  expires_at: string | null;
  last_used_at: string | null;
  created_at: string | null;
  key?: string;
}
