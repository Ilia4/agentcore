from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import (
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    String,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from agentcore.db.base import Base


class ScriptFingerprint(Base):
    __tablename__ = "script_fingerprints"
    __table_args__ = (
        Index("ix_fingerprint_scope_digest", "owner_id", "project_slug", "language", "normalized"),
    )

    script_id: Mapped[UUID] = mapped_column(
        ForeignKey("scripts.id", ondelete="CASCADE"), primary_key=True
    )
    owner_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    project_slug: Mapped[str] = mapped_column(String(64))
    language: Mapped[str] = mapped_column(String(24))
    sha256: Mapped[str] = mapped_column(String(64))
    normalized: Mapped[str | None] = mapped_column(String(64))
    normalizer: Mapped[str] = mapped_column(String(24))
    status: Mapped[str] = mapped_column(String(24))
    analyzed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    structural: Mapped[str | None] = mapped_column(String(64))
    features: Mapped[dict | None] = mapped_column(JSONB)


class AnalysisRun(Base):
    __tablename__ = "pattern_analysis_runs"
    __table_args__ = (
        UniqueConstraint("owner_id", "project_slug", "request_key", name="uq_pattern_request"),
        Index("ix_pattern_runs_scope_created", "owner_id", "project_slug", "created_at"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    owner_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    project_slug: Mapped[str] = mapped_column(String(64))
    job_id: Mapped[UUID] = mapped_column(ForeignKey("jobs.id", ondelete="CASCADE"), unique=True)
    request_key: Mapped[UUID]
    refresh: Mapped[bool]
    algorithm: Mapped[str] = mapped_column(String(32))
    threshold: Mapped[float]
    min_tasks: Mapped[int]
    examined: Mapped[int | None]
    failed: Mapped[int | None]
    remaining: Mapped[int | None]
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ScriptGroup(Base):
    __tablename__ = "script_groups"
    __table_args__ = (Index("ix_script_groups_scope", "owner_id", "project_slug"),)

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    owner_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    project_slug: Mapped[str] = mapped_column(String(64))
    algorithm: Mapped[str] = mapped_column(String(32))
    locked: Mapped[bool] = mapped_column(default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    analyzed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class GroupMember(Base):
    __tablename__ = "group_members"

    script_id: Mapped[UUID] = mapped_column(
        ForeignKey("scripts.id", ondelete="CASCADE"), primary_key=True
    )
    group_id: Mapped[UUID] = mapped_column(
        ForeignKey("script_groups.id", ondelete="CASCADE"), index=True
    )


class PatternExclusion(Base):
    __tablename__ = "pattern_exclusions"

    script_id: Mapped[UUID] = mapped_column(
        ForeignKey("scripts.id", ondelete="CASCADE"), primary_key=True
    )


class SimilarityResult(Base):
    __tablename__ = "similarity_results"

    left_id: Mapped[UUID] = mapped_column(
        ForeignKey("scripts.id", ondelete="CASCADE"), primary_key=True
    )
    right_id: Mapped[UUID] = mapped_column(
        ForeignKey("scripts.id", ondelete="CASCADE"), primary_key=True, index=True
    )
    algorithm: Mapped[str] = mapped_column(String(32), primary_key=True)
    details: Mapped[dict] = mapped_column(JSONB)


class SkillCandidate(Base):
    __tablename__ = "skill_candidates"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    group_id: Mapped[UUID] = mapped_column(
        ForeignKey("script_groups.id", ondelete="CASCADE"), unique=True
    )
    status: Mapped[str] = mapped_column(String(24))
    evidence_version: Mapped[int]
    evidence_digest: Mapped[str] = mapped_column(String(64))
    rejected_digest: Mapped[str | None] = mapped_column(String(64))


class CandidateEvidence(Base):
    __tablename__ = "candidate_evidence"

    candidate_id: Mapped[UUID] = mapped_column(
        ForeignKey("skill_candidates.id", ondelete="CASCADE"), primary_key=True
    )
    revision: Mapped[int] = mapped_column(primary_key=True)
    digest: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    details: Mapped[dict] = mapped_column(JSONB)


class CandidateSource(Base):
    __tablename__ = "candidate_sources"
    __table_args__ = (
        ForeignKeyConstraint(
            ["candidate_id", "revision"],
            ["candidate_evidence.candidate_id", "candidate_evidence.revision"],
            ondelete="CASCADE",
        ),
    )

    candidate_id: Mapped[UUID] = mapped_column(primary_key=True)
    revision: Mapped[int] = mapped_column(primary_key=True)
    script_id: Mapped[UUID] = mapped_column(
        ForeignKey("scripts.id", ondelete="CASCADE"), primary_key=True, index=True
    )
