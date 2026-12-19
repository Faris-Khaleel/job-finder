"""tailored per-job CVs and base CV content

Revision ID: c8d9e0f1a2b3
Revises: b7c8d9e0f1a2
Create Date: 2026-12-18 12:00:00.000000
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "c8d9e0f1a2b3"
down_revision = "b7c8d9e0f1a2"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Additive columns: the candidate's base CV can now hold its canonical
    # Markdown text (used as the only source of facts for tailoring).
    with op.batch_alter_table("candidate_cvs") as batch:
        batch.add_column(sa.Column("content_md", sa.Text(), nullable=True))
        batch.add_column(sa.Column("source_path", sa.String(length=1024), nullable=True))

    op.create_table(
        "job_cvs",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("job_id", sa.Uuid(), nullable=False),
        sa.Column("profile_id", sa.Uuid(), nullable=False),
        sa.Column("base_cv_id", sa.Uuid(), nullable=True),
        sa.Column("status", sa.String(length=40), nullable=False),
        sa.Column("method", sa.String(length=40), nullable=False),
        sa.Column("model", sa.String(length=120), nullable=True),
        sa.Column("content_md", sa.Text(), nullable=True),
        sa.Column("file_path", sa.String(length=1024), nullable=True),
        sa.Column("matched_keywords", sa.JSON(), nullable=True),
        sa.Column("missing_keywords", sa.JSON(), nullable=True),
        sa.Column("matched_skills", sa.JSON(), nullable=True),
        sa.Column("fact_check", sa.JSON(), nullable=True),
        sa.Column("description_source", sa.String(length=40), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("generated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["job_id"], ["job_openings.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["profile_id"], ["candidate_profiles.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["base_cv_id"], ["candidate_cvs.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("job_id", "profile_id", name="uq_job_cv_job_profile"),
    )
    op.create_index("ix_job_cvs_job_id", "job_cvs", ["job_id"])
    op.create_index("ix_job_cvs_profile_id", "job_cvs", ["profile_id"])
    op.create_index("ix_job_cvs_status", "job_cvs", ["status"])
    op.create_index("ix_job_cvs_profile_generated", "job_cvs", ["profile_id", "generated_at"])


def downgrade() -> None:
    for index in (
        "ix_job_cvs_profile_generated",
        "ix_job_cvs_status",
        "ix_job_cvs_profile_id",
        "ix_job_cvs_job_id",
    ):
        op.drop_index(index, table_name="job_cvs")
    op.drop_table("job_cvs")

    with op.batch_alter_table("candidate_cvs") as batch:
        batch.drop_column("source_path")
        batch.drop_column("content_md")
