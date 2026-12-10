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
