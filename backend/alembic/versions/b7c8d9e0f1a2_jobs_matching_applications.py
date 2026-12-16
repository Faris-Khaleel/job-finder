"""job board fields, sources, candidate matching and application tracking

Revision ID: b7c8d9e0f1a2
Revises: a3b4c5d6e7f8
Create Date: 2026-12-17 12:00:00.000000
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "b7c8d9e0f1a2"
down_revision = "a3b4c5d6e7f8"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # --- extend existing tables (additive, nullable/defaulted) -----------
    with op.batch_alter_table("campaigns") as batch:
        batch.add_column(sa.Column("job_boards", sa.JSON(), nullable=True))
        batch.add_column(sa.Column("job_search_terms", sa.JSON(), nullable=True))
        batch.add_column(
            sa.Column("jobs_per_query", sa.Integer(), nullable=False, server_default="15")
        )
        batch.add_column(sa.Column("job_age_hours", sa.Integer(), nullable=True))
        batch.add_column(sa.Column("min_job_score", sa.Float(), nullable=True))
        batch.add_column(
            sa.Column(
                "job_enrichment_enabled", sa.Boolean(), nullable=False, server_default=sa.true()
            )
        )
        batch.add_column(
            sa.Column(
                "contact_discovery_enabled",
                sa.Boolean(),
                nullable=False,
                server_default=sa.true(),
            )
        )

    with op.batch_alter_table("job_openings") as batch:
        batch.add_column(sa.Column("location_city", sa.String(length=120), nullable=True))
        batch.add_column(sa.Column("location_country", sa.String(length=80), nullable=True))
        batch.add_column(sa.Column("provider", sa.String(length=80), nullable=True))
        batch.add_column(sa.Column("board", sa.String(length=80), nullable=True))
        batch.add_column(sa.Column("external_id", sa.String(length=255), nullable=True))
        batch.add_column(sa.Column("description", sa.Text(), nullable=True))
        batch.add_column(sa.Column("workplace_type", sa.String(length=40), nullable=True))
        batch.add_column(sa.Column("employment_type", sa.String(length=60), nullable=True))
        batch.add_column(sa.Column("seniority", sa.String(length=60), nullable=True))
        batch.add_column(sa.Column("salary_min", sa.Float(), nullable=True))
        batch.add_column(sa.Column("salary_max", sa.Float(), nullable=True))
        batch.add_column(sa.Column("salary_currency", sa.String(length=10), nullable=True))
        batch.add_column(sa.Column("salary_interval", sa.String(length=40), nullable=True))
        batch.add_column(sa.Column("skills", sa.JSON(), nullable=True))
        batch.add_column(sa.Column("experience_range", sa.String(length=80), nullable=True))
        batch.add_column(sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True))
        batch.add_column(
            sa.Column(
                "relevance_score", sa.Float(), nullable=False, server_default="0.0"
            )
        )
        batch.add_column(sa.Column("relevance_breakdown", sa.JSON(), nullable=True))
        batch.alter_column("source", type_=sa.String(length=120), existing_type=sa.String(80))

    op.create_index("ix_job_openings_location_city", "job_openings", ["location_city"])
    op.create_index("ix_job_openings_location_country", "job_openings", ["location_country"])
    op.create_index("ix_job_openings_provider", "job_openings", ["provider"])
    op.create_index("ix_job_openings_board", "job_openings", ["board"])
    op.create_index("ix_job_openings_workplace_type", "job_openings", ["workplace_type"])
    op.create_index("ix_job_openings_posted_at", "job_openings", ["posted_at"])
    op.create_index("ix_job_openings_expires_at", "job_openings", ["expires_at"])
    op.create_index("ix_job_openings_relevance_score", "job_openings", ["relevance_score"])
    op.create_index(
        "ix_job_openings_company_active", "job_openings", ["company_id", "is_active"]
    )
    op.create_index(
        "ix_job_openings_company_city", "job_openings", ["company_id", "location_city"]
    )

    # --- new tables ------------------------------------------------------
    op.create_table(
        "candidate_profiles",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=255), nullable=False),
        sa.Column("summary", sa.Text(), nullable=True),
        sa.Column("current_title", sa.String(length=255), nullable=True),
        sa.Column("positions", sa.JSON(), nullable=True),
        sa.Column("years_experience", sa.Float(), nullable=True),
        sa.Column("target_titles", sa.JSON(), nullable=True),
        sa.Column("target_locations", sa.JSON(), nullable=True),
        sa.Column("target_countries", sa.JSON(), nullable=True),
        sa.Column("work_modes", sa.JSON(), nullable=True),
        sa.Column("employment_types", sa.JSON(), nullable=True),
        sa.Column("industries", sa.JSON(), nullable=True),
        sa.Column("skills", sa.JSON(), nullable=True),
        sa.Column("salary_min", sa.Float(), nullable=True),
        sa.Column("salary_currency", sa.String(length=10), nullable=True),
        sa.Column("salary_period", sa.String(length=20), nullable=False),
        sa.Column("work_authorization", sa.String(length=255), nullable=True),
        sa.Column("requires_sponsorship", sa.Boolean(), nullable=True),
        sa.Column("excluded_titles", sa.JSON(), nullable=True),
        sa.Column("excluded_keywords", sa.JSON(), nullable=True),
        sa.Column("excluded_companies", sa.JSON(), nullable=True),
        sa.Column("min_match_score", sa.Float(), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("name"),
    )
    op.create_index("ix_candidate_profiles_is_active", "candidate_profiles", ["is_active"])

    op.create_table(
        "candidate_cvs",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("profile_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=255), nullable=False),
        sa.Column("version", sa.String(length=80), nullable=True),
        sa.Column("file_path", sa.String(length=1024), nullable=True),
        sa.Column("summary", sa.Text(), nullable=True),
        sa.Column("target_roles", sa.JSON(), nullable=True),
        sa.Column("keywords", sa.JSON(), nullable=True),
        sa.Column("skills", sa.JSON(), nullable=True),
        sa.Column("is_default", sa.Boolean(), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["profile_id"], ["candidate_profiles.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("profile_id", "name", name="uq_candidate_cv_name"),
    )
    op.create_index("ix_candidate_cvs_profile_id", "candidate_cvs", ["profile_id"])
    op.create_index("ix_candidate_cvs_is_active", "candidate_cvs", ["is_active"])

    op.create_table(
        "job_sources",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("job_id", sa.Uuid(), nullable=False),
        sa.Column("provider", sa.String(length=80), nullable=False),
        sa.Column("board", sa.String(length=80), nullable=True),
        sa.Column("external_id", sa.String(length=255), nullable=True),
        sa.Column("url", sa.String(length=1024), nullable=False),
        sa.Column("apply_url", sa.String(length=1024), nullable=True),
        sa.Column("title", sa.String(length=255), nullable=False),
        sa.Column("company_name", sa.String(length=255), nullable=True),
        sa.Column("location", sa.String(length=255), nullable=True),
        sa.Column("posted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("first_seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("raw", sa.JSON(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["job_id"], ["job_openings.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "provider",
            "board",
            "external_id",
            name="uq_job_source_provider_board_external",
        ),
        sa.UniqueConstraint("provider", "url", name="uq_job_source_provider_url"),
    )
    op.create_index("ix_job_sources_job_id", "job_sources", ["job_id"])
    op.create_index("ix_job_sources_provider", "job_sources", ["provider"])
    op.create_index("ix_job_sources_board", "job_sources", ["board"])
    op.create_index("ix_job_sources_is_active", "job_sources", ["is_active"])
    op.create_index("ix_job_sources_job_provider", "job_sources", ["job_id", "provider"])

    op.create_table(
        "job_matches",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("job_id", sa.Uuid(), nullable=False),
        sa.Column("profile_id", sa.Uuid(), nullable=False),
        sa.Column("recommended_cv_id", sa.Uuid(), nullable=True),
        sa.Column("score", sa.Float(), nullable=False),
        sa.Column("matching_skills", sa.JSON(), nullable=True),
        sa.Column("missing_skills", sa.JSON(), nullable=True),
        sa.Column("disqualifiers", sa.JSON(), nullable=True),
        sa.Column("reasons", sa.JSON(), nullable=True),
        sa.Column("breakdown", sa.JSON(), nullable=True),
        sa.Column("scoring_version", sa.String(length=40), nullable=False),
        sa.Column("llm_used", sa.Boolean(), nullable=False),
        sa.Column("scored_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["job_id"], ["job_openings.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["profile_id"], ["candidate_profiles.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["recommended_cv_id"], ["candidate_cvs.id"], ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("job_id", "profile_id", name="uq_job_match_job_profile"),
    )
    op.create_index("ix_job_matches_job_id", "job_matches", ["job_id"])
    op.create_index("ix_job_matches_profile_id", "job_matches", ["profile_id"])
    op.create_index("ix_job_matches_score", "job_matches", ["score"])
    op.create_index(
        "ix_job_matches_profile_score", "job_matches", ["profile_id", "score"]
    )

    op.create_table(
        "job_contacts",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("job_id", sa.Uuid(), nullable=False),
        sa.Column("person_id", sa.Uuid(), nullable=False),
        sa.Column("role_type", sa.String(length=40), nullable=False),
        sa.Column("relevance_score", sa.Float(), nullable=False),
        sa.Column("confidence", sa.Float(), nullable=False),
        sa.Column("reasons", sa.JSON(), nullable=True),
        sa.Column("breakdown", sa.JSON(), nullable=True),
        sa.Column("status", sa.String(length=40), nullable=False),
        sa.Column("scored_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["job_id"], ["job_openings.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["person_id"], ["people.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("job_id", "person_id", name="uq_job_contact_job_person"),
    )
    op.create_index("ix_job_contacts_job_id", "job_contacts", ["job_id"])
    op.create_index("ix_job_contacts_person_id", "job_contacts", ["person_id"])
    op.create_index("ix_job_contacts_role_type", "job_contacts", ["role_type"])
    op.create_index("ix_job_contacts_relevance_score", "job_contacts", ["relevance_score"])
    op.create_index("ix_job_contacts_status", "job_contacts", ["status"])
    op.create_index(
        "ix_job_contacts_job_score", "job_contacts", ["job_id", "relevance_score"]
    )

    op.create_table(
        "job_applications",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("job_id", sa.Uuid(), nullable=False),
        sa.Column("profile_id", sa.Uuid(), nullable=True),
        sa.Column("cv_id", sa.Uuid(), nullable=True),
        sa.Column("status", sa.String(length=40), nullable=False),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("follow_up_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("applied_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("interview_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_contact_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_by", sa.String(length=120), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["job_id"], ["job_openings.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["profile_id"], ["candidate_profiles.id"], ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(["cv_id"], ["candidate_cvs.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("job_id", name="uq_job_application_job"),
    )
    op.create_index("ix_job_applications_job_id", "job_applications", ["job_id"])
    op.create_index("ix_job_applications_profile_id", "job_applications", ["profile_id"])
    op.create_index("ix_job_applications_status", "job_applications", ["status"])
    op.create_index(
        "ix_job_applications_status_followup",
        "job_applications",
        ["status", "follow_up_at"],
    )

    op.create_table(
        "application_events",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("application_id", sa.Uuid(), nullable=False),
        sa.Column("kind", sa.String(length=40), nullable=False),
        sa.Column("from_status", sa.String(length=40), nullable=True),
        sa.Column("to_status", sa.String(length=40), nullable=True),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("payload", sa.JSON(), nullable=True),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_by", sa.String(length=120), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["application_id"], ["job_applications.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_application_events_application_id", "application_events", ["application_id"]
    )
    op.create_index("ix_application_events_kind", "application_events", ["kind"])
    op.create_index(
        "ix_application_events_occurred_at", "application_events", ["occurred_at"]
    )
    op.create_index(
        "ix_application_events_app_time",
        "application_events",
        ["application_id", "occurred_at"],
    )

    op.create_table(
        "application_contacts",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("application_id", sa.Uuid(), nullable=False),
        sa.Column("person_id", sa.Uuid(), nullable=False),
        sa.Column("contact_method_id", sa.Uuid(), nullable=True),
        sa.Column("job_contact_id", sa.Uuid(), nullable=True),
        sa.Column("role_type", sa.String(length=40), nullable=True),
        sa.Column("channel", sa.String(length=40), nullable=False),
        sa.Column("status", sa.String(length=40), nullable=False),
        sa.Column("draft_text", sa.Text(), nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("contacted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("follow_up_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["application_id"], ["job_applications.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(["person_id"], ["people.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["contact_method_id"], ["contact_methods.id"], ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["job_contact_id"], ["job_contacts.id"], ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "application_id", "person_id", "channel", name="uq_application_contact"
        ),
    )
    op.create_index(
        "ix_application_contacts_application_id",
        "application_contacts",
        ["application_id"],
    )
    op.create_index("ix_application_contacts_person_id", "application_contacts", ["person_id"])
    op.create_index("ix_application_contacts_status", "application_contacts", ["status"])
    op.create_index(
        "ix_application_contacts_app_status",
        "application_contacts",
        ["application_id", "status"],
    )


def downgrade() -> None:
    for table in (
        "application_contacts",
        "application_events",
        "job_applications",
        "job_contacts",
        "job_matches",
        "job_sources",
        "candidate_cvs",
        "candidate_profiles",
    ):
        op.drop_table(table)

    for index in (
        "ix_job_openings_company_city",
        "ix_job_openings_company_active",
        "ix_job_openings_relevance_score",
        "ix_job_openings_expires_at",
        "ix_job_openings_posted_at",
        "ix_job_openings_workplace_type",
        "ix_job_openings_board",
        "ix_job_openings_provider",
        "ix_job_openings_location_country",
        "ix_job_openings_location_city",
    ):
        op.drop_index(index, table_name="job_openings")

    job_columns = (
        "relevance_breakdown",
        "relevance_score",
        "expires_at",
        "experience_range",
        "skills",
        "salary_interval",
        "salary_currency",
        "salary_max",
        "salary_min",
        "seniority",
        "employment_type",
        "workplace_type",
        "description",
        "external_id",
        "board",
        "provider",
        "location_country",
        "location_city",
    )
    with op.batch_alter_table("job_openings") as batch:
        batch.alter_column("source", type_=sa.String(length=80), existing_type=sa.String(120))
        for column in job_columns:
            batch.drop_column(column)

    campaign_columns = (
        "contact_discovery_enabled",
        "job_enrichment_enabled",
        "min_job_score",
        "job_age_hours",
        "jobs_per_query",
        "job_search_terms",
        "job_boards",
    )
    with op.batch_alter_table("campaigns") as batch:
        for column in campaign_columns:
            batch.drop_column(column)
