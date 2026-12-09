"""preserve test handoffs on revision

Revision ID: 0031
Revises: 0030
"""

from alembic import op

revision = "0031"
down_revision = "0030"
branch_labels = None
depends_on = None

STATES = (
    "'awaiting_builder', 'queued', 'waiting_for_agent', 'building', 'validating', "
    "'static_analysis', 'reviewing', 'revision', 'awaiting_testing', 'needs_revision', "
    "'requires_reconsideration', 'failed', 'cancelled', 'waiting_for_tester', "
    "'generating_tests', 'validating_tests', 'awaiting_oracle_confirmation', 'waiting_for_sandbox'"
)


def statuses(values: str) -> None:
    name = op.f("ck_ai_pipeline_runs_status")
    op.drop_constraint(name, "ai_pipeline_runs", type_="check")
    op.create_check_constraint(name, "ai_pipeline_runs", f"status IN ({values})")


def uniqueness(columns: list[str]) -> None:
    name = op.f("uq_ai_tester_requests_pipeline_id")
    op.drop_constraint(name, "ai_tester_requests", type_="unique")
    op.create_unique_constraint(name, "ai_tester_requests", columns)


def upgrade() -> None:
    statuses(f"{STATES}, 'tests_failed'")
    uniqueness(["pipeline_id", "artifact_id"])


def downgrade() -> None:
    # Refuse to collapse history if a pipeline already has multiple tested versions.
    uniqueness(["pipeline_id"])
    op.execute(
        "UPDATE ai_pipeline_runs SET status = 'needs_revision' WHERE status = 'tests_failed'"
    )
    statuses(STATES)
