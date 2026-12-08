"""Agent registry, one-time invitations, and scoped job idempotency.

Revision ID: 0005
Revises: 0004
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("agents", sa.Column("model_name", sa.String(128)))
    op.add_column("agents", sa.Column("owner_id", sa.Uuid()))
    op.add_column("agents", sa.Column("project_slug", sa.String(64)))
    op.add_column("agents", sa.Column("capabilities", JSONB(), nullable=False, server_default="[]"))
    op.add_column(
        "agents", sa.Column("status", sa.String(16), nullable=False, server_default="active")
    )
    op.add_column("agents", sa.Column("last_activity_at", sa.DateTime(timezone=True)))
    op.add_column("agents", sa.Column("last_heartbeat_at", sa.DateTime(timezone=True)))
    op.create_foreign_key(
        op.f("fk_agents_owner_id_users"),
        "agents",
        "users",
        ["owner_id"],
        ["id"],
        ondelete="RESTRICT",
    )
    op.create_index(op.f("ix_agents_project_slug"), "agents", ["project_slug"])
    op.create_check_constraint(
        "agent_status", "agents", "status IN ('active', 'disabled', 'revoked')"
    )
    op.create_table(
        "agent_invitations",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("token_hash", sa.String(64), nullable=False, unique=True),
        sa.Column(
            "owner_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
        ),
        sa.Column("project_slug", sa.String(64), nullable=False),
        sa.Column("scopes", JSONB(), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("consumed_at", sa.DateTime(timezone=True)),
        sa.Column("agent_id", sa.Uuid(), sa.ForeignKey("agents.id", ondelete="RESTRICT")),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
    )
    op.add_column(
        "jobs", sa.Column("owner_scope", sa.String(128), nullable=False, server_default="platform")
    )
    op.drop_constraint("uq_jobs_idempotency_key", "jobs", type_="unique")
    op.create_unique_constraint(
        "uq_jobs_owner_idempotency", "jobs", ["owner_scope", "idempotency_key"]
    )


def downgrade() -> None:
    op.drop_constraint("uq_jobs_owner_idempotency", "jobs", type_="unique")
    op.create_unique_constraint("uq_jobs_idempotency_key", "jobs", ["idempotency_key"])
    op.drop_column("jobs", "owner_scope")
    op.drop_table("agent_invitations")
    op.drop_constraint("agent_status", "agents", type_="check")
    op.drop_index(op.f("ix_agents_project_slug"), "agents")
    op.drop_constraint(op.f("fk_agents_owner_id_users"), "agents", type_="foreignkey")
    for column in (
        "last_heartbeat_at",
        "last_activity_at",
        "status",
        "capabilities",
        "project_slug",
        "owner_id",
        "model_name",
    ):
        op.drop_column("agents", column)
