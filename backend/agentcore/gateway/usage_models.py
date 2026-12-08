from datetime import datetime
from decimal import Decimal
from uuid import UUID, uuid4

from sqlalchemy import (
    BigInteger,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from agentcore.db.base import Base


class ModelCall(Base):
    __tablename__ = "model_calls"
    __table_args__ = (
        UniqueConstraint("agent_id", "usage_source", "model_call_id", name="uq_model_call_source"),
        Index("ix_model_calls_project_time", "project_slug", "occurred_at"),
        Index("ix_model_calls_agent_task", "agent_id", "project_slug", "task_id", "occurred_at"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    event_row_id: Mapped[UUID] = mapped_column(
        ForeignKey("events.id", ondelete="RESTRICT"), unique=True
    )
    agent_id: Mapped[UUID] = mapped_column(ForeignKey("agents.id", ondelete="RESTRICT"))
    project_slug: Mapped[str | None] = mapped_column(String(64))
    task_id: Mapped[UUID | None]
    run_id: Mapped[str | None] = mapped_column(String(128))
    model_call_id: Mapped[str] = mapped_column(String(128))
    usage_source: Mapped[str] = mapped_column(String(96))
    provider: Mapped[str] = mapped_column(String(64))
    model: Mapped[str] = mapped_column(String(128))
    model_version: Mapped[str | None] = mapped_column(String(80))
    input_tokens: Mapped[int | None] = mapped_column(BigInteger)
    output_tokens: Mapped[int | None] = mapped_column(BigInteger)
    total_tokens: Mapped[int | None] = mapped_column(BigInteger)
    cached_input_tokens: Mapped[int | None] = mapped_column(BigInteger)
    reasoning_tokens: Mapped[int | None] = mapped_column(BigInteger)
    cached_input_semantics: Mapped[str] = mapped_column(String(32))
    reasoning_semantics: Mapped[str] = mapped_column(String(32))
    usage_status: Mapped[str] = mapped_column(String(16))
    cost_status: Mapped[str] = mapped_column(String(16))
    cost_amount: Mapped[Decimal | None] = mapped_column(Numeric(18, 6, asdecimal=True))
    currency: Mapped[str | None] = mapped_column(String(3))
    duration_ms: Mapped[int | None]
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    usage_sha256: Mapped[str] = mapped_column(String(64))


class SessionUsageSnapshot(Base):
    __tablename__ = "session_usage_snapshots"
    __table_args__ = (
        UniqueConstraint(
            "agent_id",
            "usage_source",
            "session_id",
            "generation",
            "snapshot_sequence",
            name="uq_session_usage_snapshot",
        ),
        Index("ix_session_usage_project_time", "project_slug", "occurred_at"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    event_row_id: Mapped[UUID] = mapped_column(
        ForeignKey("events.id", ondelete="RESTRICT"), unique=True
    )
    agent_id: Mapped[UUID] = mapped_column(ForeignKey("agents.id", ondelete="RESTRICT"))
    project_slug: Mapped[str | None] = mapped_column(String(64))
    task_id: Mapped[UUID | None]
    run_id: Mapped[str | None] = mapped_column(String(128))
    session_id: Mapped[str] = mapped_column(String(128))
    generation: Mapped[int] = mapped_column(Integer)
    snapshot_sequence: Mapped[int] = mapped_column(Integer)
    usage_source: Mapped[str] = mapped_column(String(96))
    payload: Mapped[dict] = mapped_column(JSONB)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    usage_sha256: Mapped[str] = mapped_column(String(64))
