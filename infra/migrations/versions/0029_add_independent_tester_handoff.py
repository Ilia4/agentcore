"""add independent tester handoff

Revision ID: 0029
Revises: 0028
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0029"
down_revision = "0028"
branch_labels = None
depends_on = None

PREVIOUS = (
    "'awaiting_builder', 'queued', 'waiting_for_agent', 'building', 'validating', "
    "'static_analysis', 'reviewing', 'revision', 'awaiting_testing', 'needs_revision', "
    "'requires_reconsideration', 'failed', 'cancelled'"
)
ADDED = (
    "'waiting_for_tester', 'generating_tests', 'validating_tests', 'awaiting_oracle_confirmation'"
)


def pipeline_status(states: str) -> None:
    name = op.f("ck_ai_pipeline_runs_status")
    op.drop_constraint(name, "ai_pipeline_runs", type_="check")
    op.create_check_constraint(name, "ai_pipeline_runs", f"status IN ({states})")


def upgrade() -> None:
    pipeline_status(f"{PREVIOUS}, {ADDED}")
    op.execute("UPDATE ai_pipeline_runs SET next_role = 'tester' WHERE status = 'awaiting_testing'")
    op.add_column("ai_tester_requests", sa.Column("tester_job_id", sa.Uuid(), nullable=True))
    op.add_column("ai_tester_requests", sa.Column("proposed_suite", JSONB, nullable=True))
    op.create_foreign_key(
        op.f("fk_ai_tester_requests_tester_job_id_ai_jobs"),
        "ai_tester_requests",
        "ai_jobs",
        ["tester_job_id"],
        ["id"],
        ondelete="RESTRICT",
    )
    op.create_unique_constraint(
        op.f("uq_ai_tester_requests_tester_job_id"), "ai_tester_requests", ["tester_job_id"]
    )


def downgrade() -> None:
    op.execute(
        "UPDATE ai_pipeline_runs SET status = 'awaiting_testing', active_job_id = NULL "
        f"WHERE status IN ({ADDED})"
    )
    op.execute(
        "UPDATE ai_pipeline_runs SET next_role = 'reviewer' WHERE status = 'awaiting_testing'"
    )
    pipeline_status(PREVIOUS)
    op.drop_column("ai_tester_requests", "proposed_suite")
    op.drop_column("ai_tester_requests", "tester_job_id")
