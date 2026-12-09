from datetime import datetime
from uuid import UUID, uuid4

from pydantic import JsonValue
from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    String,
    UniqueConstraint,
    func,
    true,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from agentcore.db.base import Base


class AgentBridge(Base):
    __tablename__ = "agent_bridges"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    agent_id: Mapped[UUID] = mapped_column(
        ForeignKey("agents.id", ondelete="RESTRICT"), unique=True
    )
    enabled: Mapped[bool] = mapped_column(Boolean, server_default=true())
    declaration: Mapped[dict[str, JsonValue]] = mapped_column(JSONB)
    verified: Mapped[dict[str, bool]] = mapped_column(JSONB)
    last_heartbeat: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class RoleAssignment(Base):
    __tablename__ = "ai_role_assignments"
    __table_args__ = (CheckConstraint("role IN ('builder', 'reviewer', 'tester')", name="role"),)

    owner_id: Mapped[UUID] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"), primary_key=True
    )
    project_slug: Mapped[str] = mapped_column(String(64), primary_key=True)
    role: Mapped[str] = mapped_column(String(12), primary_key=True)
    bridge_id: Mapped[UUID] = mapped_column(
        ForeignKey("agent_bridges.id", ondelete="CASCADE"), index=True
    )


class AIJob(Base):
    __tablename__ = "ai_jobs"
    __table_args__ = (
        UniqueConstraint("attempt_id"),
        CheckConstraint("role IN ('builder', 'reviewer', 'tester')", name="role"),
        CheckConstraint(
            "status IN ('queued', 'running', 'completed', 'failed', 'cancelled', 'unknown')",
            name="status",
        ),
        Index("ix_ai_jobs_bridge_status", "bridge_id", "status"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    attempt_id: Mapped[UUID] = mapped_column(default=uuid4)
    owner_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    project_slug: Mapped[str] = mapped_column(String(64))
    bridge_id: Mapped[UUID] = mapped_column(ForeignKey("agent_bridges.id", ondelete="RESTRICT"))
    pipeline_id: Mapped[UUID] = mapped_column(index=True)
    build_request_id: Mapped[UUID] = mapped_column(
        ForeignKey("approval_build_requests.id", ondelete="RESTRICT"), index=True
    )
    role: Mapped[str] = mapped_column(String(12))
    payload: Mapped[dict[str, JsonValue]] = mapped_column(JSONB)
    status: Mapped[str] = mapped_column(String(12), server_default="queued")
    lease_hash: Mapped[str | None] = mapped_column(String(64))
    lease_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    deadline: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    cancel_requested: Mapped[bool] = mapped_column(Boolean, default=False)
    result_digest: Mapped[str | None] = mapped_column(String(64))
    result: Mapped[dict[str, JsonValue] | None] = mapped_column(JSONB)
    usage: Mapped[dict[str, JsonValue] | None] = mapped_column(JSONB)
    error: Mapped[str | None] = mapped_column(String(40))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
