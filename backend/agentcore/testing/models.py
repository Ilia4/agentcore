from datetime import datetime
from uuid import UUID, uuid4

from pydantic import JsonValue
from sqlalchemy import DateTime, ForeignKey, String, UniqueConstraint, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from agentcore.db.base import Base


class SuiteRecord(Base):
    __tablename__ = "skill_test_suites"
    __table_args__ = (UniqueConstraint("request_id", "version"),)

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    request_id: Mapped[UUID] = mapped_column(
        ForeignKey("ai_tester_requests.id", ondelete="RESTRICT")
    )
    version: Mapped[int]
    digest: Mapped[str] = mapped_column(String(64), unique=True)
    header: Mapped[dict[str, JsonValue]] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class OracleEvidence(Base):
    __tablename__ = "test_oracle_evidence"

    digest: Mapped[str] = mapped_column(String(64), primary_key=True)
    request_id: Mapped[UUID] = mapped_column(
        ForeignKey("ai_tester_requests.id", ondelete="RESTRICT"), index=True
    )
    actor_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    details: Mapped[dict[str, JsonValue]] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class CaseRecord(Base):
    __tablename__ = "skill_tests"
    __table_args__ = (
        UniqueConstraint("suite_id", "test_id", name="uq_skill_tests_suite_test"),
        UniqueConstraint("suite_id", "position", name="uq_skill_tests_suite_position"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    suite_id: Mapped[UUID] = mapped_column(ForeignKey("skill_test_suites.id", ondelete="RESTRICT"))
    test_id: Mapped[str] = mapped_column(String(96))
    position: Mapped[int]
    definition: Mapped[dict[str, JsonValue]] = mapped_column(JSONB)


class SandboxRecord(Base):
    __tablename__ = "sandbox_backends"
    __table_args__ = (UniqueConstraint("owner_id", "project_slug", "identity"),)

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    owner_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    project_slug: Mapped[str] = mapped_column(String(64))
    identity: Mapped[str] = mapped_column(String(96))
    environment: Mapped[dict[str, JsonValue]] = mapped_column(JSONB)
    enabled: Mapped[bool] = mapped_column(default=False)


class SandboxVerification(Base):
    __tablename__ = "sandbox_verifications"
    __table_args__ = (UniqueConstraint("sandbox_id", "digest"),)

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    sandbox_id: Mapped[UUID] = mapped_column(ForeignKey("sandbox_backends.id", ondelete="RESTRICT"))
    digest: Mapped[str] = mapped_column(String(64))
    attestation: Mapped[dict[str, JsonValue]] = mapped_column(JSONB)
    verified_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class RunRecord(Base):
    __tablename__ = "test_runs"
    __table_args__ = (UniqueConstraint("suite_id", "request_key"),)

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    suite_id: Mapped[UUID] = mapped_column(ForeignKey("skill_test_suites.id", ondelete="RESTRICT"))
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    job_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("jobs.id", ondelete="RESTRICT"), unique=True
    )
    verification_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("sandbox_verifications.id", ondelete="RESTRICT")
    )
    request_key: Mapped[str] = mapped_column(String(96))
    suite_digest: Mapped[str] = mapped_column(String(64))
    package_digest: Mapped[str] = mapped_column(String(64))
    requirements_revision: Mapped[int]
    review_id: Mapped[UUID] = mapped_column(ForeignKey("ai_review_results.id", ondelete="RESTRICT"))
    static_run_id: Mapped[UUID] = mapped_column(
        ForeignKey("ai_static_runs.id", ondelete="RESTRICT")
    )
    harness_version: Mapped[str] = mapped_column(String(64))
    environment: Mapped[dict[str, JsonValue] | None] = mapped_column(JSONB)
    status: Mapped[str] = mapped_column(String(24), index=True)
    total: Mapped[int]
    passed: Mapped[int] = mapped_column(default=0)
    failed: Mapped[int] = mapped_column(default=0)
    skipped: Mapped[int] = mapped_column(default=0)
    report_digest: Mapped[str | None] = mapped_column(String(64))
    reason: Mapped[str | None] = mapped_column(String(64))
    duration_ms: Mapped[int | None]
    cpu_ms: Mapped[int | None]
    peak_memory_bytes: Mapped[int | None]
    line_coverage: Mapped[float | None]
    branch_coverage: Mapped[float | None]
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ResultRecord(Base):
    __tablename__ = "test_case_results"

    run_id: Mapped[UUID] = mapped_column(
        ForeignKey("test_runs.id", ondelete="RESTRICT"), primary_key=True
    )
    case_id: Mapped[UUID] = mapped_column(
        ForeignKey("skill_tests.id", ondelete="RESTRICT"), primary_key=True
    )
    observation: Mapped[dict[str, JsonValue]] = mapped_column(JSONB)
