"""native_bridge_leases

Revision ID: 0046
Revises: 0045
"""

import sqlalchemy as sa
from alembic import op

revision = "0046"
down_revision = "0045"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("native_skill_submissions", sa.Column("review_claim", sa.Uuid(), nullable=True))
    op.add_column(
        "native_skill_submissions",
        sa.Column("claim_until", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column("native_skill_submissions", sa.Column("claimed_by", sa.Uuid(), nullable=True))
    op.add_column("native_skill_submissions", sa.Column("parent_id", sa.Uuid(), nullable=True))
    op.add_column("native_skill_submissions", sa.Column("builder_agent", sa.Uuid(), nullable=True))
    op.create_foreign_key(
        op.f("fk_native_skill_submissions_parent_id_native_skill_submissions"),
        "native_skill_submissions",
        "native_skill_submissions",
        ["parent_id"],
        ["id"],
        ondelete="RESTRICT",
    )
    op.create_foreign_key(
        op.f("fk_native_skill_submissions_claimed_by_agent_bridges"),
        "native_skill_submissions",
        "agent_bridges",
        ["claimed_by"],
        ["id"],
        ondelete="SET NULL",
    )


def downgrade() -> None:
    op.drop_constraint(
        op.f("fk_native_skill_submissions_claimed_by_agent_bridges"),
        "native_skill_submissions",
        type_="foreignkey",
    )
    op.drop_constraint(
        op.f("fk_native_skill_submissions_parent_id_native_skill_submissions"),
        "native_skill_submissions",
        type_="foreignkey",
    )
    op.drop_column("native_skill_submissions", "builder_agent")
    op.drop_column("native_skill_submissions", "parent_id")
    op.drop_column("native_skill_submissions", "claimed_by")
    op.drop_column("native_skill_submissions", "claim_until")
    op.drop_column("native_skill_submissions", "review_claim")
