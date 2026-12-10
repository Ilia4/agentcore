from datetime import datetime
from uuid import UUID, uuid4

from pydantic import JsonValue
from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, String, UniqueConstraint, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from agentcore.db.base import Base


class BenchmarkSuite(Base):
    __tablename__ = "benchmark_suites"
    __table_args__ = (
        UniqueConstraint("series_id", "version"),
        Index("ix_benchmark_suites_owner_project", "owner_id", "project_slug"),
        CheckConstraint("status IN ('draft','frozen','archived')", name="status"),
        CheckConstraint("version >= 1 AND task_count >= 1", name="version_and_count"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    series_id: Mapped[UUID] = mapped_column(ForeignKey("benchmark_suites.id", ondelete="RESTRICT"))
    owner_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    author_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    project_slug: Mapped[str] = mapped_column(String(64))
    name: Mapped[str] = mapped_column(String(128))
    purpose: Mapped[str] = mapped_column(String(16))
    source: Mapped[str] = mapped_column(String(16))
    status: Mapped[str] = mapped_column(String(16))
    version: Mapped[int]
    task_count: Mapped[int]
    digest: Mapped[str] = mapped_column(String(64))
    definition: Mapped[dict[str, JsonValue]] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class BenchmarkTask(Base):
    __tablename__ = "benchmark_tasks"
    __table_args__ = (UniqueConstraint("suite_id", "task_key"),)

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    suite_id: Mapped[UUID] = mapped_column(ForeignKey("benchmark_suites.id", ondelete="RESTRICT"))
    task_key: Mapped[str] = mapped_column(String(96))
    input_digest: Mapped[str] = mapped_column(String(64))
    digest: Mapped[str] = mapped_column(String(64))
    specification: Mapped[dict[str, JsonValue]] = mapped_column(JSONB)


class EvaluationExperiment(Base):
    __tablename__ = "evaluation_experiments"
    __table_args__ = (
        UniqueConstraint("owner_id", "project_slug", "request_key"),
        Index("ix_evaluation_experiments_owner_created", "owner_id", "created_at"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    suite_id: Mapped[UUID] = mapped_column(ForeignKey("benchmark_suites.id", ondelete="RESTRICT"))
    owner_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    project_slug: Mapped[str] = mapped_column(String(64))
    request_key: Mapped[str] = mapped_column(String(64))
    name: Mapped[str] = mapped_column(String(128))
    status: Mapped[str] = mapped_column(String(24))
    configuration: Mapped[dict[str, JsonValue]] = mapped_column(JSONB)
    fingerprint: Mapped[str] = mapped_column(String(64))
    reason: Mapped[str | None] = mapped_column(String(64))
    deadline: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class EvaluationPairRecord(Base):
    __tablename__ = "evaluation_pairs"
    __table_args__ = (
        UniqueConstraint("experiment_id", "position", name="uq_evaluation_pairs_position"),
        UniqueConstraint(
            "experiment_id", "task_id", "repetition", name="uq_evaluation_pairs_task_repeat"
        ),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    experiment_id: Mapped[UUID] = mapped_column(
        ForeignKey("evaluation_experiments.id", ondelete="RESTRICT")
    )
    task_id: Mapped[UUID] = mapped_column(ForeignKey("benchmark_tasks.id", ondelete="RESTRICT"))
    repetition: Mapped[int]
    position: Mapped[int]
    first_mode: Mapped[str] = mapped_column(String(1))


class EvaluationRun(Base):
    __tablename__ = "evaluation_runs"
    __table_args__ = (
        UniqueConstraint("pair_id", "mode"),
        UniqueConstraint("session_id"),
        Index("ix_evaluation_runs_experiment_position", "experiment_id", "position"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    pair_id: Mapped[UUID] = mapped_column(ForeignKey("evaluation_pairs.id", ondelete="RESTRICT"))
    experiment_id: Mapped[UUID] = mapped_column(
        ForeignKey("evaluation_experiments.id", ondelete="RESTRICT")
    )
    session_id: Mapped[UUID]
    mode: Mapped[str] = mapped_column(String(1))
    position: Mapped[int]
    status: Mapped[str] = mapped_column(String(24))
    job_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("jobs.id", ondelete="RESTRICT"), unique=True
    )
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class EvaluationResult(Base):
    __tablename__ = "evaluation_results"

    run_id: Mapped[UUID] = mapped_column(
        ForeignKey("evaluation_runs.id", ondelete="RESTRICT"), primary_key=True
    )
    assessment: Mapped[dict[str, JsonValue]] = mapped_column(JSONB)
    output: Mapped[dict[str, JsonValue] | None] = mapped_column(JSONB)
    usage: Mapped[dict[str, JsonValue] | None] = mapped_column(JSONB)
    wall_ms: Mapped[int | None]
    digest: Mapped[str] = mapped_column(String(64))


class EvaluationReview(Base):
    __tablename__ = "evaluation_reviews"
    __table_args__ = (UniqueConstraint("run_id", "reviewer_id", "rubric_version"),)

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    run_id: Mapped[UUID] = mapped_column(ForeignKey("evaluation_runs.id", ondelete="RESTRICT"))
    reviewer_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    rubric_version: Mapped[str] = mapped_column(String(96))
    outcome: Mapped[str] = mapped_column(String(24))
    comment: Mapped[str] = mapped_column(String(1000))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
