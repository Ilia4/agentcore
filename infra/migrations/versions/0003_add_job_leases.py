"""Add persistent worker leases.

Revision ID: 0003
Revises: 0002
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "jobs", sa.Column("payload", JSONB(), server_default=sa.text("'{}'::jsonb"), nullable=False)
    )
    op.add_column("jobs", sa.Column("idempotency_key", sa.String(128), nullable=True))
    op.add_column("jobs", sa.Column("attempts", sa.Integer(), server_default="0", nullable=False))
    op.add_column(
        "jobs", sa.Column("max_attempts", sa.Integer(), server_default="3", nullable=False)
    )
    op.add_column(
        "jobs", sa.Column("timeout_seconds", sa.Integer(), server_default="30", nullable=False)
    )
    op.add_column("jobs", sa.Column("deadline_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("jobs", sa.Column("lease_token", sa.Uuid(), nullable=True))
    op.add_column("jobs", sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True))
    op.execute(
        "UPDATE jobs SET idempotency_key = 'legacy-' || id::text, "
        "deadline_at = created_at + interval '1 day'"
    )
    op.alter_column("jobs", "idempotency_key", nullable=False)
    op.alter_column("jobs", "deadline_at", nullable=False)
    op.create_unique_constraint("uq_jobs_idempotency_key", "jobs", ["idempotency_key"])
    op.create_check_constraint(
        op.f("ck_jobs_status"),
        "jobs",
        "status IN ('queued', 'running', 'succeeded', 'failed', 'timed_out', 'cancelled')",
    )
    op.create_check_constraint(
        op.f("ck_jobs_attempts"), "jobs", "attempts >= 0 AND attempts <= max_attempts"
    )
    op.create_check_constraint(
        op.f("ck_jobs_max_attempts"), "jobs", "max_attempts BETWEEN 1 AND 10"
    )
    op.create_check_constraint(
        op.f("ck_jobs_timeout_seconds"), "jobs", "timeout_seconds BETWEEN 1 AND 300"
    )
    op.create_index("ix_jobs_status_created_at", "jobs", ["status", "created_at"])


def downgrade() -> None:
    op.drop_index("ix_jobs_status_created_at", table_name="jobs")
    op.drop_constraint(op.f("ck_jobs_timeout_seconds"), "jobs", type_="check")
    op.drop_constraint(op.f("ck_jobs_max_attempts"), "jobs", type_="check")
    op.drop_constraint(op.f("ck_jobs_attempts"), "jobs", type_="check")
    op.drop_constraint(op.f("ck_jobs_status"), "jobs", type_="check")
    op.drop_constraint("uq_jobs_idempotency_key", "jobs", type_="unique")
    for column in (
        "lease_expires_at",
        "lease_token",
        "deadline_at",
        "timeout_seconds",
        "max_attempts",
        "attempts",
        "idempotency_key",
        "payload",
    ):
        op.drop_column("jobs", column)
