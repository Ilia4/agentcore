"""Keep bounded idempotency receipts after script erasure."""

import sqlalchemy as sa
from alembic import op

revision = "0011"
down_revision = "0010"
branch_labels = None
depends_on = None

FK = "fk_script_submissions_script_id_scripts"


def upgrade() -> None:
    op.add_column("script_submissions", sa.Column("erased_at", sa.DateTime(timezone=True)))
    op.create_index(op.f("ix_script_submissions_erased_at"), "script_submissions", ["erased_at"])
    op.drop_constraint(op.f(FK), "script_submissions", type_="foreignkey")
    op.alter_column("script_submissions", "script_id", nullable=True)
    op.create_foreign_key(
        op.f(FK), "script_submissions", "scripts", ["script_id"], ["id"], ondelete="SET NULL"
    )


def downgrade() -> None:
    op.execute("DELETE FROM script_submissions WHERE script_id IS NULL")
    op.drop_constraint(op.f(FK), "script_submissions", type_="foreignkey")
    op.alter_column("script_submissions", "script_id", nullable=False)
    op.create_foreign_key(
        op.f(FK), "script_submissions", "scripts", ["script_id"], ["id"], ondelete="CASCADE"
    )
    op.drop_index(op.f("ix_script_submissions_erased_at"), table_name="script_submissions")
    op.drop_column("script_submissions", "erased_at")
