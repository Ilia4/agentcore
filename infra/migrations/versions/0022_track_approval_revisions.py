"""track pending approval revisions

Revision ID: 0022
Revises: 0021
"""

import sqlalchemy as sa
from alembic import op

revision = "0022"
down_revision = "0021"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "approval_revision_requests",
        sa.Column("status", sa.String(24), server_default="awaiting_builder", nullable=False),
    )
    op.create_check_constraint(
        op.f("ck_approval_revision_requests_status"),
        "approval_revision_requests",
        "status IN ('awaiting_builder', 'consumed', 'cancelled')",
    )


def downgrade() -> None:
    op.drop_constraint(
        op.f("ck_approval_revision_requests_status"),
        "approval_revision_requests",
        type_="check",
    )
    op.drop_column("approval_revision_requests", "status")
