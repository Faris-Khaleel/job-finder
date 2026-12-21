from __future__ import annotations

from functools import lru_cache
from typing import Any

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Runtime configuration. Everything has a safe, local-first default.

    Paid providers are disabled unless the operator sets an API key AND flips
    the matching ``*_ENABLED`` flag. This guarantees a fresh checkout can never
    incur cost.
    """

    model_config = SettingsConfigDict(env_file=(".env", "../.env"), extra="ignore")

    app_name: str = "LeadForge"
    environment: str = "development"
    api_base_url: str = "http://localhost:8000"

    database_url: str = "postgresql+psycopg://leadforge:leadforge@localhost:5433/leadforge"
    database_echo: bool = False

    # --- local search -----------------------------------------------------
    searxng_url: str = "http://localhost:8888"
    searxng_enabled: bool = True
    searxng_engines: str = ""  # optional comma separated engine list
    searxng_people_engines: str = "yahoo,mojeek"  # engines that surface profiles
    searxng_timeout_seconds: float = 20.0
    searxng_max_results: int = 20

    # --- scraping ---------------------------------------------------------
    scraping_provider: str = "native"  # native | firecrawl_local | crawl4ai
    firecrawl_local_url: str = "http://localhost:3002"
    firecrawl_local_enabled: bool = False
    firecrawl_cloud_api_key: str = ""
    firecrawl_cloud_enabled: bool = False
    crawl4ai_url: str = "http://localhost:11235"
    crawl4ai_enabled: bool = False

    http_timeout_seconds: float = 20.0
    http_user_agent: str = (
        "LeadForge/0.1 (+self-hosted research agent; contact: operator@example.com)"
    )
    respect_robots_txt: bool = True
    max_pages_per_company: int = 8
    playwright_enabled: bool = False
    playwright_timeout_ms: int = 25_000

    # --- email enrichment / verification ----------------------------------
    smtp_probe_enabled: bool = False
    smtp_probe_timeout_seconds: float = 8.0
    smtp_probe_from_domain: str = "example.com"
    smtp_probe_max_per_run: int = 40
    email_pattern_inference_enabled: bool = True

    # paid providers (off by default)
    hunter_api_key: str = ""
    hunter_enabled: bool = False
    prospeo_api_key: str = ""
    prospeo_enabled: bool = False

    # --- job boards (python-jobspy) --------------------------------------
    # Free/local-first but opt-in: enabling makes outbound requests to public
    # job boards. The robots gate blocks boards whose job endpoints disallow
    # generic crawlers (by default LinkedIn, Indeed, Glassdoor, ZipRecruiter).
    jobspy_enabled: bool = False
    jobspy_sites: str = "bayt,linkedin,indeed,glassdoor"
    jobspy_results_per_query: int = 15
    jobspy_timeout_seconds: float = 45.0
    jobspy_max_retries: int = 2
    jobspy_backoff_seconds: float = 2.0
    jobspy_rate_limit_per_minute: int = 10
    jobspy_max_concurrency: int = 3
    jobspy_fetch_description: bool = False
    jobspy_max_age_days: int = 30
    job_freshness_days: int = 14
    job_dedupe_window_days: int = 30
    job_discovery_max_queries_per_run: int = 25

    # --- candidate matching ------------------------------------------------
    candidate_match_threshold: float = 60.0
    candidate_semantic_enabled: bool = True
    candidate_llm_enabled: bool = False
    candidate_llm_score_floor: float = 55.0
    candidate_llm_max_adjustment: float = 8.0
    job_contacts_per_job: int = 5

    # --- tailored CVs ------------------------------------------------------
    # Deterministic and local by default. Enabling the pipeline step generates
    # a per-job CV PDF for passing jobs; on-demand API generation always works.
    cv_tailoring_enabled: bool = False
    cv_tailoring_min_score: float = 50.0
    cv_tailoring_max_per_run: int = 50
    cv_output_dir: str = "backend/app/data/cvs"

    # --- llm --------------------------------------------------------------
    ollama_url: str = "http://localhost:11434"
    ollama_model: str = "llama3.1"
    ollama_enabled: bool = False

    # --- worker -----------------------------------------------------------
    worker_poll_seconds: float = 1.5
    worker_concurrency: int = 2
    task_max_attempts: int = 3
    task_backoff_seconds: float = 15.0

    # --- autopilot / application automation -------------------------------
    secret_key: str = ""  # optional master key override; prefer env/file, never DB
    secret_key_file: str = ".artifacts/secrets.key"  # noqa: S105
    evidence_dir: str = ".artifacts/evidence"
    submission_playwright_enabled: bool = True
    submission_domain_pacing_seconds: float = 30.0
    submission_reconcile_after_seconds: float = 300.0
    email_sync_initial_days: int = 90
    gmail_client_id: str = ""
    gmail_client_secret: str = ""
    microsoft_client_id: str = ""
    microsoft_client_secret: str = ""
    microsoft_tenant_id: str = "common"
    email_oauth_redirect_url: str = ""

    # --- governance -------------------------------------------------------
    min_publish_confidence: float = 0.55
    default_contacts_per_company: int = 4
    min_relevance_score: float = 35.0
    retention_days: int = 365
    freshness_days: int = 30
    rate_limit_per_minute: int = 30
    api_rate_limit_per_minute: int = 600
    worker_maintenance_seconds: float = 60.0

    # --- scoring defaults (percent weights) -------------------------------
    score_weight_department: float = 30.0
    score_weight_seniority: float = 25.0
    score_weight_employment: float = 20.0
    score_weight_geography: float = 15.0
    score_weight_hiring: float = 10.0

    admin_api_key: str = ""
    allowed_origins: str = "http://localhost:3000"

    def weights(self) -> dict[str, float]:
        return {
            "department": self.score_weight_department,
            "seniority": self.score_weight_seniority,
            "employment": self.score_weight_employment,
            "geography": self.score_weight_geography,
            "hiring": self.score_weight_hiring,
        }

    def provider_flags(self) -> dict[str, Any]:
        return {
            "searxng": self.searxng_enabled,
            "firecrawl_local": self.firecrawl_local_enabled,
            "firecrawl_cloud": self.firecrawl_cloud_enabled and bool(self.firecrawl_cloud_api_key),
            "crawl4ai": self.crawl4ai_enabled,
            "playwright": self.playwright_enabled,
            "ollama": self.ollama_enabled,
            "jobspy": self.jobspy_enabled,
            "hunter": self.hunter_enabled and bool(self.hunter_api_key),
            "prospeo": self.prospeo_enabled and bool(self.prospeo_api_key),
            "smtp_probe": self.smtp_probe_enabled,
        }


@lru_cache
def get_settings() -> Settings:
    return Settings()
