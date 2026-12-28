"""Native package receipts bind one authenticated source to an immutable Registry package."""

from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import DateTime, ForeignKey, String, UniqueConstraint, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from agentcore.db.base import Base


class LibraryGrant(Base):
    """Platform owner maintains exact project or organization grants per user."""

    __tablename__ = "native_library_grants"
    user_id: Mapped[UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    organization: Mapped[str] = mapped_column(String(64), primary_key=True)
    project: Mapped[str] = mapped_column(String(64), primary_key=True)
    granted_by: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    granted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class NativeSubmission(Base):
    review_claim: Mapped[UUID | None]
    claim_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    claimed_by: Mapped[UUID | None] = mapped_column(
        ForeignKey("agent_bridges.id", ondelete="SET NULL")
    )
    parent_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("native_skill_submissions.id", ondelete="RESTRICT")
    )
    builder_agent: Mapped[UUID | None]
    __tablename__ = "native_skill_submissions"
    __table_args__ = (
        UniqueConstraint("agent_id", "category", "slug", "digest", name="uq_native_content"),
        UniqueConstraint("agent_id", "category", "slug", "revision", name="uq_native_revision"),
    )
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    agent_id: Mapped[UUID] = mapped_column(ForeignKey("agents.id", ondelete="RESTRICT"))
    package_id: Mapped[UUID] = mapped_column(ForeignKey("skill_packages.id", ondelete="RESTRICT"))
    category: Mapped[str] = mapped_column(String(63))
    slug: Mapped[str] = mapped_column(String(63))
    revision: Mapped[int]
    digest: Mapped[str] = mapped_column(String(64))
    platform: Mapped[str] = mapped_column(String(64))
    runtime_version: Mapped[str | None] = mapped_column(String(80))
    status: Mapped[str] = mapped_column(String(24), default="quarantined")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    analysis: Mapped[dict[str, str] | None] = mapped_column(JSONB)
    audience: Mapped[str] = mapped_column(String(16), server_default="private")
    version_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("skill_versions.id", ondelete="RESTRICT"), unique=True
    )


class NativeReport(Base):
    __tablename__ = "native_reports"
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    submission_id: Mapped[UUID] = mapped_column(
        ForeignKey("native_skill_submissions.id", ondelete="RESTRICT"), index=True
    )
    revision: Mapped[int]
    digest: Mapped[str] = mapped_column(String(64))
    package_id: Mapped[UUID] = mapped_column(ForeignKey("skill_packages.id", ondelete="RESTRICT"))
    audience: Mapped[str] = mapped_column(String(16))
    analysis: Mapped[dict[str, str] | None] = mapped_column(JSONB)
    evidence: Mapped[dict] = mapped_column(JSONB)
    approved_by: Mapped[UUID | None] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class NativeFeedback(Base):
    __tablename__ = "native_feedback"
    agent_id: Mapped[UUID] = mapped_column(
        ForeignKey("agents.id", ondelete="RESTRICT"), primary_key=True
    )
    event_id: Mapped[UUID] = mapped_column(primary_key=True)
    submission_id: Mapped[UUID] = mapped_column(
        ForeignKey("native_skill_submissions.id", ondelete="RESTRICT"), index=True
    )
    outcome: Mapped[str] = mapped_column(String(16))
    suggestion: Mapped[str | None] = mapped_column(String(32))
    duration_ms: Mapped[int | None]
    call_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("model_calls.id", ondelete="RESTRICT"), unique=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
