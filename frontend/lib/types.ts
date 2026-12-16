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
  title: string;
  department: string | null;
  location: string | null;
  url: string;
  source: string | null;
  posted_at: string | null;
  is_active: boolean;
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
