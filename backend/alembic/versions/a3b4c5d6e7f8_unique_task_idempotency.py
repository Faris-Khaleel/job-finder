"""unique task idempotency key

Revision ID: a3b4c5d6e7f8
Revises: 9f2a4c7d1e01
Create Date: 2026-12-16 10:45:00.000000
"""
from __future__ import annotations

from alembic import op


revision = "a3b4c5d6e7f8"
down_revision = "9f2a4c7d1e01"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_index(op.f("ix_discovery_tasks_idempotency_key"), table_name="discovery_tasks")
    op.create_index(
        op.f("ix_discovery_tasks_idempotency_key"),
        "discovery_tasks",
        ["idempotency_key"],
        unique=True,
    )


def downgrade() -> None:
    op.drop_index(op.f("ix_discovery_tasks_idempotency_key"), table_name="discovery_tasks")
    op.create_index(
        op.f("ix_discovery_tasks_idempotency_key"),
        "discovery_tasks",
        ["idempotency_key"],
        unique=False,
    )
