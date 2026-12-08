from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from agentcore.db.base import Base


class Script(Base):
    __tablename__ = "scripts"
    __table_args__ = (
        UniqueConstraint(
            "owner_id",
            "project_slug",
            "agent_id",
            "language",
            "sha256",
            name="uq_scripts_acl_digest",
        ),
        CheckConstraint("review_status IN ('pending', 'passed')", name="review_status"),
        Index("ix_scripts_owner_created", "owner_id", "created_at"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    name: Mapped[str] = mapped_column(String(128))
    description: Mapped[str] = mapped_column(String(500))
    language: Mapped[str] = mapped_column(String(24))
    code: Mapped[str] = mapped_column(Text)
    sha256: Mapped[str] = mapped_column(String(64))
    source: Mapped[str] = mapped_column(String(24))
    permission: Mapped[str] = mapped_column(String(32))
    provenance_ref: Mapped[UUID]
    agent_id: Mapped[UUID] = mapped_column(ForeignKey("agents.id", ondelete="RESTRICT"))
    owner_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    project_slug: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    review_status: Mapped[str] = mapped_column(String(16))
    scanner_version: Mapped[str]
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)


class ScriptRun(Base):
    __tablename__ = "script_runs"
    __table_args__ = (
        CheckConstraint(
            "result_status IN ('unverified', 'verified', 'incorrect')", name="result_status"
        ),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    script_id: Mapped[UUID] = mapped_column(
        ForeignKey("scripts.id", ondelete="CASCADE"), index=True
    )
    event_row_id: Mapped[UUID] = mapped_column(
        ForeignKey("events.id", ondelete="CASCADE"), unique=True
    )
    model_call_row_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("model_calls.id", ondelete="SET NULL"), unique=True
    )
    task_id: Mapped[UUID | None]
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    duration_ms: Mapped[int | None]
    execution_status: Mapped[str] = mapped_column(String(16))
    result_status: Mapped[str] = mapped_column(String(16), default="unverified")
    source: Mapped[str] = mapped_column(String(24))
    retries: Mapped[int | None]
    input_type: Mapped[str | None] = mapped_column(String(24))
    output_type: Mapped[str | None] = mapped_column(String(24))
    error_code: Mapped[str | None] = mapped_column(String(32))


class ScriptSubmission(Base):
    __tablename__ = "script_submissions"

    agent_id: Mapped[UUID] = mapped_column(
        ForeignKey("agents.id", ondelete="RESTRICT"), primary_key=True
    )
    client_submission_id: Mapped[UUID] = mapped_column(primary_key=True)
    request_hash: Mapped[str] = mapped_column(String(64))
    script_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("scripts.id", ondelete="SET NULL"), index=True
    )
    erased_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)
