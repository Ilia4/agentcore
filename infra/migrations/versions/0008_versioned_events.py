"""Versioned append-only event envelope.

Revision ID: 0008
Revises: 0007
"""

import sqlalchemy as sa
from alembic import op

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "events", sa.Column("schema_version", sa.Integer(), nullable=False, server_default="1")
    )
    op.add_column("events", sa.Column("project_slug", sa.String(64)))
    op.add_column("events", sa.Column("task_id", sa.Uuid()))
    op.add_column("events", sa.Column("run_id", sa.String(128)))
    op.add_column("events", sa.Column("trace_id", sa.Uuid()))
    op.add_column("events", sa.Column("parent_id", sa.Uuid()))
    op.add_column(
        "events", sa.Column("payload_sha256", sa.String(64), nullable=False, server_default="")
    )
    op.create_index(op.f("ix_events_project_slug"), "events", ["project_slug"])
    op.create_index(op.f("ix_events_task_id"), "events", ["task_id"])


def downgrade() -> None:
    op.drop_index(op.f("ix_events_task_id"), "events")
    op.drop_index(op.f("ix_events_project_slug"), "events")
    for column in (
        "payload_sha256",
        "parent_id",
        "trace_id",
        "run_id",
        "task_id",
        "project_slug",
        "schema_version",
    ):
        op.drop_column("events", column)
