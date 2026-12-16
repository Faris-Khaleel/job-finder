"""person notes and approved_at

Revision ID: 9f2a4c7d1e01
Revises: 68c19454c515
Create Date: 2026-12-16 10:30:00.000000
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = "9f2a4c7d1e01"
down_revision = "68c19454c515"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("people", sa.Column("notes", sa.Text(), nullable=True))
    op.add_column("people", sa.Column("approved_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    op.drop_column("people", "approved_at")
    op.drop_column("people", "notes")
