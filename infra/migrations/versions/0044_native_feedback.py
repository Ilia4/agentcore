"""native_feedback

Revision ID: 0044
Revises: 0043
"""

import sqlalchemy as sa
from alembic import op

revision = "0044"
down_revision = "0043"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "native_feedback",
        sa.Column("agent_id", sa.Uuid(), nullable=False),
        sa.Column("event_id", sa.Uuid(), nullable=False),
        sa.Column("submission_id", sa.Uuid(), nullable=False),
        sa.Column("outcome", sa.String(length=16), nullable=False),
        sa.Column("suggestion", sa.String(length=32), nullable=True),
        sa.Column("duration_ms", sa.Integer(), nullable=True),
        sa.Column("call_id", sa.Uuid(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["agent_id"],
            ["agents.id"],
            name=op.f("fk_native_feedback_agent_id_agents"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["call_id"],
            ["model_calls.id"],
            name=op.f("fk_native_feedback_call_id_model_calls"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["submission_id"],
            ["native_skill_submissions.id"],
            name=op.f("fk_native_feedback_submission_id_native_skill_submissions"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("agent_id", "event_id", name=op.f("pk_native_feedback")),
        sa.UniqueConstraint("call_id", name=op.f("uq_native_feedback_call_id")),
    )
    op.create_index(
        op.f("ix_native_feedback_submission_id"), "native_feedback", ["submission_id"], unique=False
    )


def downgrade() -> None:
    op.drop_index(op.f("ix_native_feedback_submission_id"), table_name="native_feedback")
    op.drop_table("native_feedback")
