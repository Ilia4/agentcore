from datetime import datetime
from uuid import UUID

from pydantic import JsonValue
from sqlalchemy import DateTime, ForeignKey, Index, String, UniqueConstraint, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from agentcore.db.base import Base


class ToolExecution(Base):
    __tablename__ = "tool_executions"
    __table_args__ = (
        UniqueConstraint("scope", "idempotency_key", name="uq_execution_scope_key"),
        Index("ix_tool_executions_scope_time", "owner_id", "project_slug", "created_at"),
        Index("ix_tool_executions_version", "version_id"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    owner_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    project_slug: Mapped[str] = mapped_column(String(64))
    agent_id: Mapped[UUID | None] = mapped_column(ForeignKey("agents.id", ondelete="RESTRICT"))
    agent_key_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("agent_keys.id", ondelete="SET NULL")
    )
    source: Mapped[str] = mapped_column(String(16))
    task_id: Mapped[UUID]
    skill_id: Mapped[UUID] = mapped_column(ForeignKey("skills.id", ondelete="RESTRICT"))
    version_id: Mapped[UUID] = mapped_column(ForeignKey("skill_versions.id", ondelete="RESTRICT"))
    tool_id: Mapped[str] = mapped_column(String(64))
    version: Mapped[str] = mapped_column(String(64))
    package_digest: Mapped[str] = mapped_column(String(64))
    job_id: Mapped[UUID] = mapped_column(ForeignKey("jobs.id", ondelete="RESTRICT"), unique=True)
    scope: Mapped[str] = mapped_column(String(64))
    idempotency_key: Mapped[str] = mapped_column(String(128))
    fingerprint: Mapped[str] = mapped_column(String(64))
    parameters: Mapped[dict[str, JsonValue] | None] = mapped_column(JSONB(none_as_null=True))
    result: Mapped[dict[str, JsonValue] | None] = mapped_column(JSONB(none_as_null=True))
    error_code: Mapped[str | None] = mapped_column(String(32))
    output_validated: Mapped[bool | None]
    duration_ms: Mapped[int | None]
    cpu_ms: Mapped[int | None]
    peak_memory_bytes: Mapped[int | None]
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    payload_expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
