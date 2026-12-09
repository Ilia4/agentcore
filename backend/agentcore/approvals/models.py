from datetime import datetime
from uuid import UUID, uuid4

from pydantic import JsonValue
from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    String,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from agentcore.approvals.workflow import (
    DEVELOPMENT_STATES,
    MODES,
    PROPOSAL_STATES,
    PUBLICATION_STATES,
)
from agentcore.db.base import Base


def state_constraint(column: str, states: tuple[str, ...]) -> CheckConstraint:
    values = ", ".join(f"'{value}'" for value in states)
    return CheckConstraint(f"{column} IN ({values})", name=column)


class ApprovalProposal(Base):
    __tablename__ = "approval_proposals"
    __table_args__ = (state_constraint("status", PROPOSAL_STATES),)

    # The candidate identity remains useful for audit after Collector retention has run.
    id: Mapped[UUID] = mapped_column(primary_key=True)
    owner_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"), index=True)
    project_slug: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(24), server_default="pending")
    evidence_version: Mapped[int]
    evidence_digest: Mapped[str] = mapped_column(String(64))
    last_decision_id: Mapped[UUID | None]
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ApprovalRequirement(Base):
    __tablename__ = "approval_requirements"
    __table_args__ = (CheckConstraint("revision > 0", name="positive_revision"),)

    proposal_id: Mapped[UUID] = mapped_column(
        ForeignKey("approval_proposals.id", ondelete="RESTRICT"), primary_key=True
    )
    revision: Mapped[int] = mapped_column(primary_key=True)
    evidence_version: Mapped[int]
    evidence_digest: Mapped[str] = mapped_column(String(64))
    details: Mapped[dict[str, JsonValue]] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class BuildRequest(Base):
    __tablename__ = "approval_build_requests"
    __table_args__ = (
        ForeignKeyConstraint(
            ["proposal_id", "requirements_revision"],
            ["approval_requirements.proposal_id", "approval_requirements.revision"],
            ondelete="RESTRICT",
        ),
        state_constraint("status", DEVELOPMENT_STATES),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    proposal_id: Mapped[UUID] = mapped_column(unique=True)
    requirements_revision: Mapped[int]
    status: Mapped[str] = mapped_column(String(24), server_default="awaiting_builder")
    job_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("jobs.id", ondelete="SET NULL"), unique=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class PublicationReview(Base):
    __tablename__ = "approval_publications"
    __table_args__ = (state_constraint("status", PUBLICATION_STATES),)

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    build_request_id: Mapped[UUID] = mapped_column(
        ForeignKey("approval_build_requests.id", ondelete="RESTRICT"), index=True
    )
    version_id: Mapped[UUID] = mapped_column(
        ForeignKey("skill_versions.id", ondelete="RESTRICT"), unique=True
    )
    requirements_revision: Mapped[int]
    package_digest: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(24), server_default="pending")
    last_decision_id: Mapped[UUID | None]
    test_run_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("test_runs.id", ondelete="RESTRICT")
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class RevisionRequest(Base):
    __tablename__ = "approval_revision_requests"
    __table_args__ = (
        ForeignKeyConstraint(
            ["proposal_id", "requirements_revision"],
            ["approval_requirements.proposal_id", "approval_requirements.revision"],
            ondelete="RESTRICT",
        ),
        UniqueConstraint("proposal_id", "requirements_revision"),
        state_constraint("status", ("awaiting_builder", "consumed", "cancelled")),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    proposal_id: Mapped[UUID]
    requirements_revision: Mapped[int]
    publication_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("approval_publications.id", ondelete="RESTRICT")
    )
    reason: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(24), server_default="awaiting_builder")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ApprovalDecision(Base):
    __tablename__ = "approval_decisions"
    __table_args__ = (
        UniqueConstraint("proposal_id", "request_key"),
        CheckConstraint("stage IN ('proposal', 'publication')", name="stage"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    proposal_id: Mapped[UUID] = mapped_column(
        ForeignKey("approval_proposals.id", ondelete="RESTRICT"), index=True
    )
    request_key: Mapped[UUID]
    request_digest: Mapped[str] = mapped_column(String(64))
    actor_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    actor_role: Mapped[str] = mapped_column(String(40))
    owner_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"), index=True)
    project_slug: Mapped[str] = mapped_column(String(64))
    publication_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("approval_publications.id", ondelete="RESTRICT")
    )
    evidence_version: Mapped[int]
    evidence_digest: Mapped[str] = mapped_column(String(64))
    version_id: Mapped[UUID | None]
    package_digest: Mapped[str | None] = mapped_column(String(64))
    stage: Mapped[str] = mapped_column(String(16))
    action: Mapped[str] = mapped_column(String(32))
    reason: Mapped[str] = mapped_column(String(64))
    comment: Mapped[str | None] = mapped_column(String(1000))
    previous_status: Mapped[str] = mapped_column(String(24))
    new_status: Mapped[str] = mapped_column(String(24))
    checks: Mapped[dict[str, JsonValue]] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ApprovalMode(Base):
    __tablename__ = "approval_modes"
    __table_args__ = (state_constraint("mode", MODES),)

    owner_id: Mapped[UUID] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"), primary_key=True
    )
    project_slug: Mapped[str] = mapped_column(String(64), primary_key=True)
    mode: Mapped[str] = mapped_column(String(16), server_default="manual")
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
