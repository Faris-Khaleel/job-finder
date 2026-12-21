"""POC platform: qualification v2, approval queue, schedules, lifecycle, policy, audit.

Revision ID: d9e0f1a2b3c4
Revises: c8d9e0f1a2b3
Create Date: 2026-12-21 09:00:00.000000
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "d9e0f1a2b3c4"
down_revision = "c8d9e0f1a2b3"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    is_postgres = bind.dialect.name == "postgresql"

    with op.batch_alter_table("candidate_profiles") as batch:
        batch.add_column(
            sa.Column(
                "application_mode",
                sa.String(length=20),
                nullable=False,
                server_default="approval",
            )
        )
        batch.add_column(sa.Column("work_authorization_countries", sa.JSON(), nullable=True))
        batch.add_column(sa.Column("work_authorization_status", sa.String(length=80), nullable=True))
        batch.add_column(sa.Column("notice_period_days", sa.Integer(), nullable=True))
        batch.add_column(sa.Column("languages", sa.JSON(), nullable=True))
        batch.add_column(sa.Column("relocation_allowed", sa.Boolean(), nullable=True))
        batch.add_column(
            sa.Column(
                "autopilot_min_score", sa.Float(), nullable=False, server_default="85"
            )
        )
        batch.add_column(
            sa.Column(
                "max_applications_per_day", sa.Integer(), nullable=False, server_default="10"
            )
        )
        batch.add_column(sa.Column("seniority_target", sa.String(length=40), nullable=True))
        batch.add_column(sa.Column("role_families", sa.JSON(), nullable=True))

    with op.batch_alter_table("job_openings") as batch:
        batch.add_column(
            sa.Column("status", sa.String(length=20), nullable=False, server_default="open")
        )
        batch.add_column(sa.Column("fingerprint", sa.String(length=255), nullable=True))
        batch.add_column(sa.Column("content_hash", sa.String(length=64), nullable=True))
        batch.add_column(sa.Column("description_hash", sa.String(length=64), nullable=True))
        batch.add_column(
            sa.Column("description_fetched_at", sa.DateTime(timezone=True), nullable=True)
        )
        batch.add_column(
            sa.Column(
                "description_insufficient",
                sa.Boolean(),
                nullable=False,
                server_default=sa.false(),
            )
        )
        batch.add_column(
            sa.Column("last_verified_at", sa.DateTime(timezone=True), nullable=True)
        )
        batch.add_column(sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True))
        batch.add_column(sa.Column("close_reason", sa.Text(), nullable=True))
        batch.add_column(sa.Column("repost_of_id", sa.Uuid(), nullable=True))
    op.create_index("ix_job_openings_status", "job_openings", ["status"])
    op.create_index("ix_job_openings_fingerprint", "job_openings", ["fingerprint"])
    op.create_index(
        "ix_job_openings_description_insufficient",
        "job_openings",
        ["description_insufficient"],
    )
    if is_postgres:
        op.create_foreign_key(
            "fk_job_openings_repost_of_id",
            "job_openings",
            "job_openings",
            ["repost_of_id"],
            ["id"],
            ondelete="SET NULL",
        )

    with op.batch_alter_table("job_sources") as batch:
        batch.add_column(
            sa.Column("status", sa.String(length=20), nullable=False, server_default="active")
        )
        batch.add_column(
            sa.Column("last_successful_poll_at", sa.DateTime(timezone=True), nullable=True)
        )
        batch.add_column(
            sa.Column("missing_polls", sa.Integer(), nullable=False, server_default="0")
        )
        batch.add_column(sa.Column("http_status", sa.Integer(), nullable=True))
    op.create_index("ix_job_sources_status", "job_sources", ["status"])

    with op.batch_alter_table("job_matches") as batch:
        batch.add_column(
            sa.Column(
                "eligibility_status",
                sa.String(length=20),
                nullable=False,
                server_default="needs_review",
            )
        )
        batch.add_column(sa.Column("eligibility_reasons", sa.JSON(), nullable=True))
        batch.add_column(sa.Column("explanation", sa.JSON(), nullable=True))
        batch.add_column(sa.Column("threshold", sa.Float(), nullable=True))
        batch.add_column(
            sa.Column(
                "passed_threshold",
                sa.Boolean(),
                nullable=False,
                server_default=sa.false(),
            )
        )
        batch.add_column(sa.Column("skip_reason", sa.Text(), nullable=True))
        batch.add_column(sa.Column("qualified_at", sa.DateTime(timezone=True), nullable=True))
    op.create_index("ix_job_matches_eligibility_status", "job_matches", ["eligibility_status"])
    op.create_index("ix_job_matches_passed_threshold", "job_matches", ["passed_threshold"])

    with op.batch_alter_table("job_applications") as batch:
        batch.add_column(
            sa.Column(
                "approval_status",
                sa.String(length=30),
                nullable=False,
                server_default="qualified",
            )
        )
        batch.add_column(sa.Column("decision_reason", sa.Text(), nullable=True))
        batch.add_column(sa.Column("blocked_reason", sa.Text(), nullable=True))
        batch.add_column(sa.Column("manual_handoff_reason", sa.Text(), nullable=True))
        batch.add_column(sa.Column("approved_by", sa.String(length=120), nullable=True))
        batch.add_column(sa.Column("approved_at", sa.DateTime(timezone=True), nullable=True))
        batch.add_column(sa.Column("decision_by", sa.String(length=120), nullable=True))
        batch.add_column(sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True))
        batch.add_column(
            sa.Column(
                "decision_locked",
                sa.Boolean(),
                nullable=False,
                server_default=sa.false(),
            )
        )
        batch.add_column(sa.Column("mode_at_submission", sa.String(length=20), nullable=True))
        batch.add_column(sa.Column("submission_fingerprint", sa.String(length=255), nullable=True))
        batch.add_column(sa.Column("next_action_at", sa.DateTime(timezone=True), nullable=True))
    op.create_index(
        "ix_job_applications_approval_status", "job_applications", ["approval_status"]
    )
    op.create_index(
        "ix_job_applications_decision_locked", "job_applications", ["decision_locked"]
    )

    with op.batch_alter_table("application_events") as batch:
        batch.add_column(
            sa.Column("actor_type", sa.String(length=20), nullable=False, server_default="human")
        )
        batch.add_column(sa.Column("actor_id", sa.String(length=120), nullable=True))
    if is_postgres:
        op.execute(
            "ALTER TABLE application_events DROP CONSTRAINT IF EXISTS "
            "application_events_application_id_fkey"
        )
        op.create_foreign_key(
            "fk_application_events_application_id",
            "application_events",
            "job_applications",
            ["application_id"],
            ["id"],
            ondelete="RESTRICT",
        )

    with op.batch_alter_table("discovery_runs") as batch:
        batch.add_column(sa.Column("schedule_id", sa.Uuid(), nullable=True))
        batch.add_column(sa.Column("scheduled_for", sa.DateTime(timezone=True), nullable=True))
        batch.add_column(sa.Column("run_kind", sa.String(length=40), nullable=True))
    op.create_index("ix_discovery_runs_schedule_id", "discovery_runs", ["schedule_id"])
    op.create_unique_constraint(
        "uq_discovery_run_schedule_slot",
        "discovery_runs",
        ["schedule_id", "scheduled_for"],
    )

    op.create_table(
        "schedules",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=255), nullable=False),
        sa.Column("kind", sa.String(length=60), nullable=False),
        sa.Column("timezone", sa.String(length=64), nullable=False, server_default="Asia/Dubai"),
        sa.Column("recurrence", sa.JSON(), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("paused_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("next_run_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_run_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("config", sa.JSON(), nullable=True),
        sa.Column("created_by", sa.String(length=120), nullable=False, server_default="system"),
        sa.Column("updated_by", sa.String(length=120), nullable=False, server_default="system"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("name", name="uq_schedules_name"),
    )
    op.create_index("ix_schedules_kind", "schedules", ["kind"])
    op.create_index("ix_schedules_enabled", "schedules", ["enabled"])
    op.create_index("ix_schedules_enabled_next", "schedules", ["enabled", "next_run_at"])
    if is_postgres:
        op.create_foreign_key(
            "fk_discovery_runs_schedule_id",
            "discovery_runs",
            "schedules",
            ["schedule_id"],
            ["id"],
            ondelete="SET NULL",
        )

    op.create_table(
        "company_watchlist",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("company_id", sa.Uuid(), nullable=False),
        sa.Column("priority", sa.String(length=20), nullable=False, server_default="normal"),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("check_interval_minutes", sa.Integer(), nullable=False, server_default="60"),
        sa.Column("last_checked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["company_id"], ["companies.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("company_id", name="uq_company_watchlist_company"),
    )
    op.create_index(
        "ix_company_watchlist_company_id", "company_watchlist", ["company_id"]
    )
    op.create_index("ix_company_watchlist_enabled", "company_watchlist", ["enabled"])

    op.create_table(
        "job_field_evidence",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("job_id", sa.Uuid(), nullable=False),
        sa.Column("field", sa.String(length=120), nullable=False),
        sa.Column("value_summary", sa.Text(), nullable=True),
        sa.Column("source_id", sa.Uuid(), nullable=True),
        sa.Column("source_url", sa.String(length=1024), nullable=True),
        sa.Column("extractor", sa.String(length=80), nullable=False, server_default="unknown"),
        sa.Column("confidence", sa.Float(), nullable=False, server_default="0.5"),
        sa.Column("observed_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["job_id"], ["job_openings.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["source_id"], ["job_sources.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_job_field_evidence_job_id", "job_field_evidence", ["job_id"])
    op.create_index(
        "ix_job_field_evidence_job_field", "job_field_evidence", ["job_id", "field"]
    )

    op.create_table(
        "job_lifecycle_events",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("job_id", sa.Uuid(), nullable=False),
        sa.Column("source_id", sa.Uuid(), nullable=True),
        sa.Column("event", sa.String(length=40), nullable=False),
        sa.Column("detail", sa.JSON(), nullable=True),
        sa.Column("actor", sa.String(length=120), nullable=False, server_default="system"),
        sa.Column("observed_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["job_id"], ["job_openings.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["source_id"], ["job_sources.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_job_lifecycle_events_job_id", "job_lifecycle_events", ["job_id"])
    op.create_index("ix_job_lifecycle_events_event", "job_lifecycle_events", ["event"])
    op.create_index(
        "ix_job_lifecycle_job_time", "job_lifecycle_events", ["job_id", "observed_at"]
    )

    op.create_table(
        "automation_policy",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("autopilot_enabled", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("emergency_stop", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column(
            "max_applications_per_day", sa.Integer(), nullable=False, server_default="10"
        ),
        sa.Column("min_autopilot_score", sa.Float(), nullable=False, server_default="85"),
        sa.Column(
            "require_employer_permission",
            sa.Boolean(),
            nullable=False,
            server_default=sa.true(),
        ),
        sa.Column("email_send_enabled", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column(
            "scheduler_timezone",
            sa.String(length=64),
            nullable=False,
            server_default="Asia/Dubai",
        ),
        sa.Column("updated_by", sa.String(length=120), nullable=False, server_default="system"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )

    op.create_table(
        "provider_state",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("provider", sa.String(length=80), nullable=False),
        sa.Column("status", sa.String(length=40), nullable=False, server_default="unknown"),
        sa.Column("last_success_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column(
            "consecutive_failures", sa.Integer(), nullable=False, server_default="0"
        ),
        sa.Column("circuit_open_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("provider", name="uq_provider_state_provider"),
    )
    op.create_index("ix_provider_state_provider", "provider_state", ["provider"])

    op.create_table(
        "audit_events",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("actor_type", sa.String(length=20), nullable=False, server_default="human"),
        sa.Column("actor_id", sa.String(length=120), nullable=True),
        sa.Column("action", sa.String(length=120), nullable=False),
        sa.Column("entity_type", sa.String(length=60), nullable=False),
        sa.Column("entity_id", sa.String(length=120), nullable=True),
        sa.Column("payload", sa.JSON(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_audit_events_action", "audit_events", ["action"])
    op.create_index("ix_audit_events_entity", "audit_events", ["entity_type", "entity_id"])
    op.create_index("ix_audit_events_created", "audit_events", ["created_at"])


def downgrade() -> None:
    for table in (
        "audit_events",
        "provider_state",
        "automation_policy",
        "job_lifecycle_events",
        "job_field_evidence",
        "company_watchlist",
        "schedules",
    ):
        op.drop_table(table)

    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        op.drop_constraint("fk_discovery_runs_schedule_id", "discovery_runs", type_="foreignkey")
    op.drop_constraint("uq_discovery_run_schedule_slot", "discovery_runs", type_="unique")
    op.drop_index("ix_discovery_runs_schedule_id", table_name="discovery_runs")
    with op.batch_alter_table("discovery_runs") as batch:
        batch.drop_column("run_kind")
        batch.drop_column("scheduled_for")
        batch.drop_column("schedule_id")

    if bind.dialect.name == "postgresql":
        op.drop_constraint(
            "fk_application_events_application_id", "application_events", type_="foreignkey"
        )
    with op.batch_alter_table("application_events") as batch:
        batch.drop_column("actor_id")
        batch.drop_column("actor_type")

    for index, table in (
        ("ix_job_applications_decision_locked", "job_applications"),
        ("ix_job_applications_approval_status", "job_applications"),
        ("ix_job_matches_passed_threshold", "job_matches"),
        ("ix_job_matches_eligibility_status", "job_matches"),
        ("ix_job_sources_status", "job_sources"),
        ("ix_job_openings_description_insufficient", "job_openings"),
        ("ix_job_openings_fingerprint", "job_openings"),
        ("ix_job_openings_status", "job_openings"),
    ):
        op.drop_index(index, table_name=table)
    if bind.dialect.name == "postgresql":
        op.drop_constraint("fk_job_openings_repost_of_id", "job_openings", type_="foreignkey")

    with op.batch_alter_table("job_applications") as batch:
        for column in (
            "next_action_at",
            "submission_fingerprint",
            "mode_at_submission",
            "decision_locked",
            "decided_at",
            "decision_by",
            "approved_at",
            "approved_by",
            "manual_handoff_reason",
            "blocked_reason",
            "decision_reason",
            "approval_status",
        ):
            batch.drop_column(column)
    with op.batch_alter_table("job_matches") as batch:
        for column in (
            "qualified_at",
            "skip_reason",
            "passed_threshold",
            "threshold",
            "explanation",
            "eligibility_reasons",
            "eligibility_status",
        ):
            batch.drop_column(column)
    with op.batch_alter_table("job_sources") as batch:
        for column in ("http_status", "missing_polls", "last_successful_poll_at", "status"):
            batch.drop_column(column)
    with op.batch_alter_table("job_openings") as batch:
        for column in (
            "repost_of_id",
            "close_reason",
            "closed_at",
            "last_verified_at",
            "description_insufficient",
            "description_fetched_at",
            "description_hash",
            "content_hash",
            "fingerprint",
            "status",
        ):
            batch.drop_column(column)
    with op.batch_alter_table("candidate_profiles") as batch:
        for column in (
            "role_families",
            "seniority_target",
            "max_applications_per_day",
            "autopilot_min_score",
            "relocation_allowed",
            "languages",
            "notice_period_days",
            "work_authorization_status",
            "work_authorization_countries",
            "application_mode",
        ):
            batch.drop_column(column)
