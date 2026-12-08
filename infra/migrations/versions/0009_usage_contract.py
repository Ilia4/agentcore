"""Call-level usage and separate session snapshots.

Revision ID: 0009
Revises: 0008
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "model_calls",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "event_row_id",
            sa.Uuid(),
            sa.ForeignKey("events.id", ondelete="RESTRICT"),
            nullable=False,
            unique=True,
        ),
        sa.Column(
            "agent_id", sa.Uuid(), sa.ForeignKey("agents.id", ondelete="RESTRICT"), nullable=False
        ),
        sa.Column("project_slug", sa.String(64)),
        sa.Column("task_id", sa.Uuid()),
        sa.Column("run_id", sa.String(128)),
        sa.Column("model_call_id", sa.String(128), nullable=False),
        sa.Column("usage_source", sa.String(96), nullable=False),
        sa.Column("provider", sa.String(64), nullable=False),
        sa.Column("model", sa.String(128), nullable=False),
        sa.Column("model_version", sa.String(80)),
        sa.Column("input_tokens", sa.BigInteger()),
        sa.Column("output_tokens", sa.BigInteger()),
        sa.Column("total_tokens", sa.BigInteger()),
        sa.Column("cached_input_tokens", sa.BigInteger()),
        sa.Column("reasoning_tokens", sa.BigInteger()),
        sa.Column("cached_input_semantics", sa.String(32), nullable=False),
        sa.Column("reasoning_semantics", sa.String(32), nullable=False),
        sa.Column("usage_status", sa.String(16), nullable=False),
        sa.Column("cost_status", sa.String(16), nullable=False),
        sa.Column("cost_amount", sa.Numeric(18, 6)),
        sa.Column("currency", sa.String(3)),
        sa.Column("duration_ms", sa.Integer()),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("usage_sha256", sa.String(64), nullable=False),
        sa.UniqueConstraint(
            "agent_id", "usage_source", "model_call_id", name="uq_model_call_source"
        ),
    )
    op.create_index("ix_model_calls_project_time", "model_calls", ["project_slug", "occurred_at"])
    op.create_table(
        "session_usage_snapshots",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "event_row_id",
            sa.Uuid(),
            sa.ForeignKey("events.id", ondelete="RESTRICT"),
            nullable=False,
            unique=True,
        ),
        sa.Column(
            "agent_id", sa.Uuid(), sa.ForeignKey("agents.id", ondelete="RESTRICT"), nullable=False
        ),
        sa.Column("project_slug", sa.String(64)),
        sa.Column("task_id", sa.Uuid()),
        sa.Column("run_id", sa.String(128)),
        sa.Column("session_id", sa.String(128), nullable=False),
        sa.Column("generation", sa.Integer(), nullable=False),
        sa.Column("snapshot_sequence", sa.Integer(), nullable=False),
        sa.Column("usage_source", sa.String(96), nullable=False),
        sa.Column("payload", JSONB(), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("usage_sha256", sa.String(64), nullable=False),
        sa.UniqueConstraint(
            "agent_id",
            "usage_source",
            "session_id",
            "generation",
            "snapshot_sequence",
            name="uq_session_usage_snapshot",
        ),
    )
    op.create_index(
        "ix_session_usage_project_time", "session_usage_snapshots", ["project_slug", "occurred_at"]
    )


def downgrade() -> None:
    op.drop_index("ix_session_usage_project_time", "session_usage_snapshots")
    op.drop_table("session_usage_snapshots")
    op.drop_index("ix_model_calls_project_time", "model_calls")
    op.drop_table("model_calls")
