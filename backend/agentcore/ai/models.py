from datetime import datetime
from decimal import Decimal
from uuid import UUID, uuid4

from pydantic import JsonValue
from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Numeric,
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
        Index(
            "ix_ai_jobs_owner_project_time", "owner_id", "project_slug", "finished_at", "created_at"
        ),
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


class BudgetPolicy(Base):
    __tablename__ = "ai_budget_policies"

    owner_id: Mapped[UUID] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"), primary_key=True
    )
    project_slug: Mapped[str] = mapped_column(String(64), primary_key=True)
    limits: Mapped[dict[str, JsonValue]] = mapped_column(JSONB)


class ModelPrice(Base):
    __tablename__ = "ai_model_pricing"
    __table_args__ = (
        UniqueConstraint("owner_id", "provider", "model", "version"),
        CheckConstraint("input_rate >= 0 AND output_rate >= 0 AND cached_rate >= 0", name="rates"),
        CheckConstraint("unit_tokens IN (1, 1000, 1000000)", name="unit"),
        CheckConstraint("valid_to IS NULL OR valid_to > effective_at", name="period"),
        Index(
            "ix_ai_price_timeline",
            "owner_id",
            "provider",
            "model",
            "currency",
            "model_version",
            "effective_at",
        ),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    owner_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"), index=True)
    provider: Mapped[str] = mapped_column(String(128))
    model: Mapped[str] = mapped_column(String(128))
    version: Mapped[str] = mapped_column(String(40))
    currency: Mapped[str] = mapped_column(String(3))
    input_rate: Mapped[Decimal] = mapped_column(Numeric(18, 8))
    output_rate: Mapped[Decimal] = mapped_column(Numeric(18, 8))
    cached_rate: Mapped[Decimal | None] = mapped_column(Numeric(18, 8))
    effective_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    valid_to: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    model_version: Mapped[str | None] = mapped_column(String(80))
    unit_tokens: Mapped[int] = mapped_column(server_default="1000000")
    cache_write_rate: Mapped[Decimal | None] = mapped_column(Numeric(18, 8))
    reasoning_rate: Mapped[Decimal | None] = mapped_column(Numeric(18, 8))
    cached_input_semantics: Mapped[str | None] = mapped_column(String(24))
    reasoning_semantics: Mapped[str | None] = mapped_column(String(24))
    billing_mode: Mapped[str] = mapped_column(String(24), server_default="metered")
    source: Mapped[str | None] = mapped_column(String(200))
    verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    author_id: Mapped[UUID | None] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))


class BudgetReservation(Base):
    __tablename__ = "ai_budget_reservations"
    __table_args__ = (
        CheckConstraint("status IN ('reserved', 'held', 'settled', 'released')", name="status"),
        CheckConstraint("tokens > 0 AND calls > 0", name="limits"),
    )

    job_id: Mapped[UUID] = mapped_column(
        ForeignKey("ai_jobs.id", ondelete="RESTRICT"), primary_key=True
    )
    tokens: Mapped[int]
    calls: Mapped[int]
    observed_tokens: Mapped[int | None]
    observed_calls: Mapped[int | None]
    price_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("ai_model_pricing.id", ondelete="RESTRICT")
    )
    estimated_ceiling: Mapped[Decimal | None] = mapped_column(Numeric(24, 12))
    status: Mapped[str] = mapped_column(String(12), server_default="reserved")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), index=True, server_default=func.now()
    )
