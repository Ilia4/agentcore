"""add usage reporting indexes

Revision ID: 0034
Revises: 0033
"""

from alembic import op

revision = "0034"
down_revision = "0033"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_index("ix_agents_owner_project", "agents", ["owner_id", "project_slug"])
    op.create_index(
        "ix_ai_jobs_owner_project_time",
        "ai_jobs",
        ["owner_id", "project_slug", "finished_at", "created_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_ai_jobs_owner_project_time", table_name="ai_jobs")
    op.drop_index("ix_agents_owner_project", table_name="agents")
