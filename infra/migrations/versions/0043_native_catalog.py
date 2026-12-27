"""native_catalog

Revision ID: 0043
Revises: 0042
"""

import sqlalchemy as sa
from alembic import op

revision = "0043"
down_revision = "0042"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "native_skill_submissions",
        sa.Column("audience", sa.String(length=16), server_default="private", nullable=False),
    )
    op.add_column("native_skill_submissions", sa.Column("version_id", sa.Uuid(), nullable=True))
    op.create_unique_constraint(
        op.f("uq_native_skill_submissions_version_id"), "native_skill_submissions", ["version_id"]
    )
    op.create_foreign_key(
        op.f("fk_native_skill_submissions_version_id_skill_versions"),
        "native_skill_submissions",
        "skill_versions",
        ["version_id"],
        ["id"],
        ondelete="RESTRICT",
    )


def downgrade() -> None:
    op.drop_constraint(
        op.f("fk_native_skill_submissions_version_id_skill_versions"),
        "native_skill_submissions",
        type_="foreignkey",
    )
    op.drop_constraint(
        op.f("uq_native_skill_submissions_version_id"), "native_skill_submissions", type_="unique"
    )
    op.drop_column("native_skill_submissions", "version_id")
    op.drop_column("native_skill_submissions", "audience")
