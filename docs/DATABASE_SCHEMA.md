# Database schema

PostgreSQL 16 in production, SQLite in unit tests. All primary keys are UUIDs
(`CHAR(32)` in SQLite, native `uuid` in PostgreSQL). Every mutable table has
`created_at` and `updated_at` from `TimestampMixin` (append-only audit tables such as `evidence`, `provider_usage`, `contact_verifications` and `suppression_list` carry only their own event timestamp).

30 metadata tables, grouped by purpose (key relationships shown):

```
companies ──< company_domains
    │     └──< company_locations
    │     └──< company_sources
    ├──< people ──< professional_profiles
    │        ├──< employment_history >── companies
    │        ├──< contact_methods ──< contact_verifications
    │        └──< campaign_contacts >── campaigns
    ├──< job_openings
    └──< hiring_signals

discovery_runs ──< discovery_tasks
       │
       └──< evidence (entity_type/entity_id, polymorphic)
       └──< provider_usage

campaigns ──< campaign_companies >── companies
suppression_list, app_settings, discovery_sources are standalone.
```

## Companies

### `companies`

One row per company, deduplicated by registrable domain.

| Column | Type | Notes |
| --- | --- | --- |
| id | uuid | PK |
| name | varchar(255) | display name |
| normalized_name | varchar(255) | indexed, legal suffixes removed |
| legal_name | varchar(255) | optional |
| domain | varchar(255) | **unique**, registrable domain (`tabby.ai`) |
| website_url | varchar(1024) | |
| description | text | |
| industry | varchar(120) | indexed |
| company_type | varchar(80) | |
| hq_country / hq_city | varchar | indexed |
| employee_count | integer | |
| employee_count_range | varchar(40) | e.g. `201-500` |
| linkedin_url / careers_url / github_url | varchar(1024) | |
| funding_stage / funding_total_usd / last_funding_at | | |
| tech_stack | json | |
| remote_hiring | boolean | |
| confidence | float | 0–1, default 0.4 |
| status | varchar(40) | default `discovered` |
| review_status | varchar(40) | indexed, default `pending` |
| notes | text | operator notes |
| hq_evidence_url | varchar(1024) | |
| discovered_at / last_enriched_at / last_verified_at / freshness_expires_at | timestamptz | |

Why a `domain` placeholder: when a company is discovered without a domain, a
`pending-<hash>.invalid` domain is stored so the unique constraint holds. Such
rows are still treated as "no domain" for deduplication.

### `company_domains`

Additional domains owned by a company (careers subdomains, country TLDs).

`id`, `company_id` → companies, `domain` (**unique**), `is_primary`,
`source_url`, `first_seen_at`, `last_seen_at`.

### `company_locations`

`id`, `company_id`, `kind` (`hq`/`office`/`remote`), `label`, `city`, `country`,
`is_uae`, `source_url`. Unique on `(company_id, city, country)`.

### `company_sources`

Every URL that mentioned the company.

`id`, `company_id`, `discovery_source_id`, `url`, `source_type`
(`seed`, `careers`, `about`, `search`, `job_board`), `title`, `snippet`,
`first_seen_at`. Unique on `(company_id, url)`.

## People

### `people`

| Column | Type | Notes |
| --- | --- | --- |
| id | uuid | PK |
| full_name | varchar(255) | |
| normalized_name | varchar(255) | indexed |
| first_name / last_name | varchar(120) | |
| current_title | varchar(255) | |
| title_normalized | varchar(255) | |
| current_company_id | uuid | FK companies, `SET NULL` |
| department | varchar(40) | indexed (`engineering`, `quality_assurance`, `integration`, `human_resources`, `other`) |
| seniority | varchar(40) | indexed (`c_level`, `vp`, `director`, `head`, `manager`, `lead`, `senior_ic`, `ic`, `unknown`) |
| location_city / location_country | varchar | |
| primary_profile_url / linkedin_url | varchar(1024) | |
| github_username | varchar(120) | |
| bio / headline | text/varchar | |
| relevance_score | float | indexed, 0–100 |
| confidence | float | 0–1 |
| hiring_influence | varchar(40) | `confirmed` or `inferred` |
| review_status | varchar(40) | indexed; `pending`, `needs_review`, `approved`, `rejected` |
| outreach_status | varchar(40) | indexed; `not_eligible`, `needs_review`, `approved`, `suppressed` |
| suppressed | boolean | indexed |
| discovered_at / last_verified_at / freshness_expires_at | timestamptz | |

Indexes: `(current_company_id, normalized_name)`, `(relevance_score, confidence)`.

### `professional_profiles`

`id`, `person_id`, `provider` (`linkedin`, `github`, `web`), `url`,
`normalized_url` (**unique**), `headline`, `raw_payload` json,
`discovered_at`, `last_seen_at`.

Profile URL is the first deduplication key for people, before name+company.

### `employment_history`

`id`, `person_id`, `company_id`, `title`, `department`, `seniority`,
`is_current` (indexed), `start_date`, `end_date`, `source_url`, `confidence`.

Unique on `(person_id, company_id, title)`. Historical roles are retained; the
current role is the one with `is_current = true`.

### `contact_methods`

| Column | Notes |
| --- | --- |
| id | PK |
| person_id | FK people, cascade |
| type | `email`, `phone`, `profile` |
| value / normalized_value | indexed |
| classification | indexed; see ordering below |
| source_url | where the address was published |
| provider | `public_site`, `pattern`, `hunter`, ... |
| confidence | 0–1 |
| is_public | whether it appeared publicly |
| verified_at / last_checked_at | |

Unique on `(person_id, type, normalized_value)`; index on
`(type, normalized_value)` for lookups. Classification order, strongest first:

```
publicly_published > provider_verified > domain_validated > catch_all > inferred > unverified > invalid
```

### `contact_verifications`

One row per check, never overwritten.

`id`, `contact_method_id`, `check` (`syntax`, `disposable`, `dns`, `mx`,
`smtp`, `catch_all`), `result` (`pass`, `fail`, `unknown`), `detail`,
`provider`, `cost_usd`, `checked_at`.

## Jobs and signals

### `job_openings`

Canonical role a person applies to. `id`, `company_id`, `title`, `department`,
`location`, `location_city`, `location_country`, `url`, `source`, `provider`,
`board`, `external_id`, `description`, `workplace_type`, `employment_type`,
`seniority`, `salary_min`, `salary_max`, `salary_currency`, `salary_interval`,
`skills` json, `experience_range`, `posted_at`, `expires_at`,
`relevance_score`/`relevance_breakdown`, `is_active`, `last_seen_at`, `raw`.
Unique on `(company_id, url)`. Distinct roles/cities are never merged.
POC additions: `status` (`open`/`closed`/`expired`), `fingerprint` (company +
title + city), `content_hash`, `description_hash`, `description_fetched_at`,
`description_insufficient`, `last_verified_at`, `closed_at`, `close_reason`,
`repost_of_id` (self-FK, `SET NULL`).

### `job_sources`

One provider record per posting, preserving provenance: `id`, `job_id`,
`provider`, `board`, `external_id`, `url`, `apply_url`, `title`,
`company_name`, `location`, `posted_at`, `expires_at`, `is_active`,
`first_seen_at`, `last_seen_at`, `raw` json.
Unique on `(provider, board, external_id)` and `(provider, url)`.
POC additions: `status` (`active`/`missing`/`gone`/`expired`),
`last_successful_poll_at`, `missing_polls`, `http_status`.

## Candidate matching and application tracking

### `candidate_profiles`

Job-seeker preferences used by deterministic matching: `name` unique, `summary`,
`current_title`, `positions`, `years_experience`, `target_titles`,
`target_locations`, `target_countries`, `work_modes`, `employment_types`,
`industries`, `skills`, salary fields, `work_authorization`,
`requires_sponsorship`, `excluded_titles`, `excluded_keywords`,
`excluded_companies`, `min_match_score`, `is_active`, `notes`.
POC additions (all operator supplied): `application_mode` (default `approval`),
`work_authorization_countries` json, `work_authorization_status`,
`notice_period_days`, `languages` json, `relocation_allowed`,
`autopilot_min_score` (default 85), `max_applications_per_day` (default 10),
`seniority_target`, `role_families` json.

### `candidate_cvs`

`profile_id`, `name`, `version`, `file_path`, `content_md`, `source_path`,
`summary`, `target_roles`, `keywords`, `skills`, `is_default`, `is_active`,
`notes`. `content_md` holds the Markdown base CV imported from a local file;
`source_path` records that file's original path. Unique on `(profile_id, name)`.

### `job_cvs`

Per-job tailored CVs, unique on `(job_id, profile_id)`. `base_cv_id`,
`status` (`generated`/`failed`), `method` (`deterministic`/`ollama`), `model`,
`content_md`, `file_path`, `matched_keywords`, `missing_keywords`,
`matched_skills`, `fact_check` json (gate checks, unsupported terms, base and
description sha256), `description_source`
(`job_description`/`short_description`/`title_only`), `error`, `generated_at`.
Stale rows are regenerated when the base CV or job description hash changes;
`missing_keywords` records job terms the base CV does not support and are never
written into the document.

### `job_matches`

One row per `(job_id, profile_id)`: `score` 0–100, `matching_skills`,
`missing_skills`, `disqualifiers`, `reasons`, `breakdown` json (component
scores/weights, threshold, optional LLM adjustment), `recommended_cv_id`,
`scoring_version`, `llm_used`, `scored_at`.
POC additions: `eligibility_status` (`eligible`/`needs_review`/`ineligible`),
`eligibility_reasons` json (rule, status, profile_fact, evidence),
`explanation` json (version, score, threshold, eligibility, components, hard
blockers, skip reason, description quality, recommended CV, legacy score),
`threshold`, `passed_threshold`, `skip_reason`, `qualified_at`.

### `job_contacts`

`job_id`, `person_id`, `role_type` (`hiring_manager`, `internal_recruiter`,
`agency_recruiter`, `employee`, `other`), `relevance_score`, `confidence`,
`reasons`, `breakdown`, `status`, `scored_at`.
Unique on `(job_id, person_id)`.

### `job_applications`

Single application per job: `job_id` unique, `profile_id`, `cv_id`, `status`
(one of the 12 lifecycle statuses), `notes`, `follow_up_at`, `applied_at`,
`interview_at`, `last_contact_at`, `closed_at`, `created_by`.
POC approval additions: `approval_status` (`qualified`/`awaiting_approval`/
`approved`/`rejected`/`needs_info`, default `qualified`), `decision_reason`,
`blocked_reason`, `manual_handoff_reason`, `approved_by`, `approved_at`,
`decision_by`, `decided_at`, `decision_locked`, `mode_at_submission`,
`submission_fingerprint`, `next_action_at`.

### `application_events`

Append-only audit: `application_id`, `kind` (`created`, `status_change`,
`update`, `note`, `contact_planned`, `contact_logged`, `contact_updated`,
`approval_queued`, `approval_decision`, `approval_status_change`),
`from_status`, `to_status`, `note`, `payload` json, `occurred_at`,
`created_by`, `actor_type`, `actor_id`.

### `application_contacts`

`application_id`, `person_id`, `contact_method_id`, `job_contact_id`,
`role_type`, `channel`, `status` (`planned`, `contacted`, `responded`,
`bounced`, `skipped`), `draft_text`, `notes`, `contacted_at`, `follow_up_at`.
Unique on `(application_id, person_id, channel)` to refuse duplicate outreach.

### POC platform tables (migration `d9e0f1a2b3c4`)

- `schedules` — `name` unique, `kind` (`discovery`/`watchlist`/`expiry`),
  `timezone` (Asia/Dubai), `recurrence` json, `enabled`, `paused_at`,
  `next_run_at`, `last_run_at`, `config` json, `created_by`, `updated_by`.
  `discovery_runs` gained `schedule_id`, `scheduled_for`, `run_kind` with a
  unique `(schedule_id, scheduled_for)` slot constraint.
- `company_watchlist` — `company_id` unique, `priority`
  (`urgent`/`high`/`normal`/`low`), `enabled`, `check_interval_minutes`,
  `last_checked_at`.
- `job_field_evidence` — append-only provenance: `job_id`, `field`,
  `value_summary`, `source_id`, `source_url`, `extractor`, `confidence`,
  `observed_at`.
- `job_lifecycle_events` — append-only lifecycle: `job_id`, `source_id`,
  `event`, `detail` json, `actor`, `observed_at`.
- `automation_policy` — singleton row (`id=1`): `autopilot_enabled`,
  `emergency_stop`, `max_applications_per_day`, `min_autopilot_score`,
  `require_employer_permission`, `email_send_enabled`, `scheduler_timezone`,
  `updated_by`.
- `provider_state` — per-provider `status`, `last_success_at`,
  `last_error_at`, `last_error`, `consecutive_failures`, `circuit_open_until`.
- `audit_events` — append-only human/policy audit: `actor_type`, `actor_id`,
  `action`, `entity_type`, `entity_id`, `payload` json (redacted),
  `created_at`.

`application_events`, `audit_events`, `job_field_evidence` and
`job_lifecycle_events` also raise on ORM update/delete (append-only guards in
`app.models`).

### Autopilot / application engine tables (migration `f4181f9577b7`)

- `answer_bank` — unique `(profile_id, key)`: `category`, `question`,
  plain `answer_text` (non-sensitive only), `encrypted_answer` (AES-GCM
  `<nonce>:<ciphertext>` for sensitive values), `structured_value`,
  `is_sensitive`, `requires_explicit_approval`, `version`, `approved_by/at`,
  `active`, `notes`.
- `application_packages` — unique `(application_id, version)`:
  `profile_id`, `cv_id`, `job_cv_id`, `cv_file_hash`, `cover_letter_md`,
  `introduction`, `recruiter_message`, `answers` JSON snapshot (sensitive
  values omitted, answer-bank id/version recorded), `content_hash`,
  `fact_check` JSON, `generator`, `status`
  (`draft`/`approved`/`rejected`/`superseded`), `approved_by/at`,
  `rejection_reason`.
- `application_questions` — per package question extraction: `source`,
  `field_key`, `question_text`, `field_type`, `required`, `options`,
  `is_sensitive`, `answer_bank_id`, `matched_answer_version`, `match_method`,
  `match_confidence`, `status`.
- `application_attempts` — unique `idempotency_key`, `application_id`,
  `package_id`, `attempt_no`, `channel`, `adapter`, `state`
  (`started`/`succeeded`/`failed`/`blocked`/`uncertain`),
  `request_fingerprint`, timestamps, `worker_id`, `error_code`,
  `error_message`, `confirmation_ref`.
- `evidence_artifacts` — append-only submission evidence: `attempt_id`,
  `application_id`, `kind`, `path`, `sha256`, `mime`, `bytes`, `redacted`.
- `secrets` — `name` unique, `kind`, `ciphertext`, `nonce`, `key_version`,
  `aad`, `scopes`, `created_by`, `rotated_at`, `last_used_at`.
- `api_keys` — `name`, `key_prefix`, `key_hash` unique, `scopes`,
  `revoked_at`, `expires_at`, `last_used_at`.
- `email_accounts` — `provider`, `email_address` unique, `secret_id`, `scopes`,
  `enabled`, `sync_cursor` JSON, `last_sync_at`, `last_error`.
- `email_threads`, `email_messages`, `email_classifications`,
  `email_reply_drafts` — account threads, provider messages (unique
  `provider_message_id`), append/override classification rows, and
  fact-checked reply drafts with draft/approved/sending/sent/failed/discarded
  status.
- `interviews` — `application_id`, `thread_id`, `round_name`, `kind`,
  `starts_at`, `ends_at`, `timezone` (Asia/Dubai), `location`,
  `meeting_url`, `interviewers` JSON, `status`, `source`,
  `confirmed_by_human`, `notes`.
- `daily_summaries` (`summary_date` unique, `payload`, `markdown`) and
  `daily_metrics` (rollup unique key).

Existing table additions: `companies.automation_allowed/_by/_at/_block_reason`;
`candidate_cvs.variant_key/role_family/content_hash/approved_for_autopilot/
approved_by/approved_at`; `job_applications.submission_status/channel/
confirmation_ref/note/submitted_at/approved_package_id`;
`application_contacts.content_hash/approved_by/approved_at/sent_message_id`.

### `hiring_signals`

`id`, `company_id`, `kind` (e.g. `job_postings`; `open_roles`, `funding`, `expansion`), `title`,
`detail`, `url`, `strength` 0–1, `observed_at`.
Unique on `(company_id, kind, url)`.

## Discovery and campaigns

### `discovery_sources`

Registry of where discovery can look.

`id`, `name` (unique), `provider`, `kind`, `base_url`, `enabled`, `config` json,
`health_status`, `last_health_at`.

### `campaigns`

| Column | Notes |
| --- | --- |
| id | PK |
| name | unique |
| description | |
| target_country | default `United Arab Emirates` |
| target_cities / industries / keywords / target_titles | json arrays |
| company_filters | json |
| contacts_per_company | default 4 |
| max_companies | default 50 |
| enabled_providers | json |
| discovery_frequency | `manual` by default |
| min_confidence | default 0.55 |
| budget_usd | optional cap |
| scoring_config | json; may contain `weights` |
| job_boards / job_search_terms | json arrays (campaign-driven board search) |
| jobs_per_query | default 15 |
| job_age_hours / min_job_score | optional job freshness / score floor |
| job_enrichment_enabled / contact_discovery_enabled | default true |
| status | indexed, default `active` |
| last_run_at / next_run_at | |

### `campaign_companies`

`id`, `campaign_id`, `company_id`, `status`, `score`, `added_at`.
Unique on `(campaign_id, company_id)`.

### `campaign_contacts`

`id`, `campaign_id`, `person_id`, `company_id`, `relevance_score`,
`confidence`, `rank`, `status` (`candidate`), `approved_at`.
Unique on `(campaign_id, person_id)`.

## Pipeline and operations

### `discovery_runs`

`id`, `campaign_id`, `status` (indexed: `pending`, `running`, `completed`,
`failed`, `cancelled`), `stage`, `started_at`, `finished_at`,
`cancel_requested`, `stats` json (`tasks_total`, `tasks_completed`,
`tasks_failed`, `by_stage`), `error`, `triggered_by`.

### `discovery_tasks`

The queue.

| Column | Notes |
| --- | --- |
| id | PK |
| run_id | FK runs |
| company_id | FK companies, nullable |
| stage | indexed; one of the seven task types |
| task_type | |
| payload | json |
| idempotency_key | unique index; `enqueue_task` handles the insert race |
| status | indexed; `pending`, `running`, `completed`, `failed`, `skipped` |
| attempts / max_attempts | |
| available_at | backoff gate |
| locked_at / locked_by | worker lease |
| started_at / finished_at | |
| error / result | json result holds stage counters |

Indexes: `(status, available_at)` for pickup, `(run_id, stage)` for inspection.

### `evidence`

The audit trail. Polymorphic by `(entity_type, entity_id)`.

`id`, `entity_type` (`company`, `person`, `contact`), `entity_id`, `field`
(`domain`, `hq_city`, `title`, `email`, `relevance_score`, ...), `value`,
`source_url`, `source_type`, `snippet`, `confidence`, `run_id`,
`extracted_at`.

Indexed on `(entity_type, entity_id)` and `(entity_type, field)`. Every exported
record can be traced back to the page or search result that produced it.

### `provider_usage`

`id`, `provider`, `operation`, `run_id`, `requests`, `cost_usd`, `latency_ms`,
`success`, `error`, `created_at`. Indexed on `(provider, created_at)`.
Written in a separate session so accounting survives a stage rollback.

### `suppression_list`

`id`, `type` (`email`, `domain`, `person`, `company`), `value`,
`normalized_value` (indexed), `reason`, `created_by`.
Unique on `(type, normalized_value)`. Checked at export, not just at insert.

### `app_settings`

Key/value store for operator overrides.

`key` (PK), `value` json, `updated_at`. Currently used for `overrides`
(scoring weights, contacts per company, publish confidence, retention), so
changing settings does not require a redeploy.

## Retention and deletion

- `RETENTION_DAYS` (default 365) is the policy input; `freshness_expires_at` on
  companies and people marks stale records.
- Deleting a person cascades to profiles, employment, contact methods and
  verifications. Evidence rows are polymorphic and are deleted explicitly by
  entity.
- Suppression is permanent and survives person deletion, so a re-discovery
  cannot resurrect an opted-out contact.

## Migrations

Alembic revisions live in `backend/alembic/versions/`:

- `68c19454c515` — initial schema
- `9f2a4c7d1e01` — person notes/approved_at
- `a3b4c5d6e7f8` — unique task idempotency
- `b7c8d9e0f1a2` — additive jobs, sources, candidate matching, contacts and
  application tracking (verified upgrade → downgrade → upgrade on PostgreSQL)
- `c8d9e0f1a2b3` — additive `candidate_cvs.content_md`/`source_path` and
  `job_cvs` tailored CV table (upgrade → downgrade → upgrade verified)
- `d9e0f1a2b3c4` — POC platform: qualification v2 fields, approval workflow
  fields, lifecycle/provenance, `schedules`, `company_watchlist`,
  `automation_policy`, `provider_state`, `audit_events`; applied to local
  PostgreSQL on 21 Dec 2026.
- `f4181f9577b7` — autopilot platform: answer bank, packages/questions,
  attempts/evidence artifacts, secrets/api keys, email accounts/threads/
  messages/classifications/drafts, interviews, daily summaries/metrics and
  submission/automation columns; applied to local PostgreSQL on 21 Dec 2026.

Run `alembic upgrade head` before starting the API or worker. The latest
migration is additive and reversible; existing rows are untouched (the derived
hashes for pre-POC jobs can be filled with `leadforge backfill-job-metadata`).
Tests create the schema with `Base.metadata.create_all`. Total metadata tables:
52.
