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
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from agentcore.db.base import Base

PIPELINE_STATES = (
    "awaiting_builder",
    "queued",
    "waiting_for_agent",
    "building",
    "validating",
    "static_analysis",
    "reviewing",
    "revision",
    "awaiting_testing",
    "waiting_for_tester",
    "generating_tests",
    "validating_tests",
    "awaiting_oracle_confirmation",
    "waiting_for_sandbox",
    "tests_failed",
    "testing",
    "awaiting_publication",
    "publication_blocked",
    "published",
    "needs_revision",
    "requires_reconsideration",
    "failed",
    "cancelled",
)


PIPELINE_GROUPS = {
    "building": (
        "awaiting_builder",
        "queued",
        "waiting_for_agent",
        "building",
        "validating",
        "static_analysis",
        "revision",
        "needs_revision",
    ),
    "review": ("reviewing",),
    "testing": (
        "awaiting_testing",
        "waiting_for_tester",
        "generating_tests",
        "validating_tests",
        "awaiting_oracle_confirmation",
        "testing",
    ),
    "approval": ("awaiting_publication",),
    "published": ("published",),
    "blocked": ("waiting_for_sandbox", "publication_blocked", "requires_reconsideration"),
    "failed": ("tests_failed", "failed"),
    "cancelled": ("cancelled",),
    "waiting": ("awaiting_builder", "waiting_for_agent", "waiting_for_tester"),
    "revision": ("revision", "needs_revision", "requires_reconsideration"),
}


class PipelineRun(Base):
    __tablename__ = "ai_pipeline_runs"
    __table_args__ = (
        UniqueConstraint("build_request_id", "requirements_revision"),
        Index("ix_ai_pipeline_scope", "owner_id", "project_slug"),
        Index("ix_ai_pipeline_next_probe", "status", "next_probe_at"),
        CheckConstraint(
            "status IN (" + ", ".join(f"'{value}'" for value in PIPELINE_STATES) + ")",
            name="status",
        ),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    build_request_id: Mapped[UUID] = mapped_column(
        ForeignKey("approval_build_requests.id", ondelete="RESTRICT")
    )
    proposal_id: Mapped[UUID] = mapped_column(
        ForeignKey("approval_proposals.id", ondelete="RESTRICT")
    )
    owner_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    project_slug: Mapped[str] = mapped_column(String(64))
    title: Mapped[str] = mapped_column(String(200))
    category: Mapped[str] = mapped_column(String(64))
    purpose: Mapped[str] = mapped_column(String(400))
    source_count: Mapped[int]
    requirements_revision: Mapped[int]
    evidence_version: Mapped[int]
    evidence_digest: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(32), default="queued")
    next_role: Mapped[str] = mapped_column(String(12), default="builder")
    active_job_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("ai_jobs.id", ondelete="RESTRICT")
    )
    artifact_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("ai_build_packages.id", ondelete="RESTRICT")
    )
    attempts: Mapped[int] = mapped_column(default=0)
    error: Mapped[str | None] = mapped_column(String(64))
    feedback: Mapped[list[dict[str, JsonValue]]] = mapped_column(JSONB, default=list)
    transfer_allowed: Mapped[bool] = mapped_column(Boolean, default=False)
    deadline: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    next_probe_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class PipelineStage(Base):
    __tablename__ = "ai_pipeline_stages"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    pipeline_id: Mapped[UUID] = mapped_column(
        ForeignKey("ai_pipeline_runs.id", ondelete="RESTRICT"), index=True
    )
    state: Mapped[str] = mapped_column(String(32))
    reason: Mapped[str | None] = mapped_column(String(64))
    job_id: Mapped[UUID | None] = mapped_column(ForeignKey("ai_jobs.id", ondelete="RESTRICT"))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.clock_timestamp()
    )


class TesterRequest(Base):
    __tablename__ = "ai_tester_requests"
    __table_args__ = (UniqueConstraint("pipeline_id", "artifact_id"),)

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    pipeline_id: Mapped[UUID] = mapped_column(
        ForeignKey("ai_pipeline_runs.id", ondelete="RESTRICT")
    )
    artifact_id: Mapped[UUID] = mapped_column(
        ForeignKey("ai_build_packages.id", ondelete="RESTRICT")
    )
    review_id: Mapped[UUID] = mapped_column(ForeignKey("ai_review_results.id", ondelete="RESTRICT"))
    static_run_id: Mapped[UUID] = mapped_column(
        ForeignKey("ai_static_runs.id", ondelete="RESTRICT")
    )
    digest: Mapped[str] = mapped_column(String(64))
    tester_job_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("ai_jobs.id", ondelete="RESTRICT"), unique=True
    )
    proposed_suite: Mapped[dict[str, JsonValue] | None] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
