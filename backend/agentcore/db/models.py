from datetime import datetime
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import DateTime, ForeignKey, Index, String, UniqueConstraint, func, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from agentcore.ai.models import (
    AgentBridge,
    AIJob,
    BudgetPolicy,
    BudgetReservation,
    ModelPrice,
    RoleAssignment,
)
from agentcore.analytics.models import EconomicMeasurement
from agentcore.approvals.models import (
    ApprovalDecision,
    ApprovalMode,
    ApprovalProposal,
    ApprovalRequirement,
    BuildRequest,
    PublicationReview,
    RevisionRequest,
)
from agentcore.artifacts.models import Artifact
from agentcore.builder.models import BuildArtifact
from agentcore.compute.models import ToolExecution
from agentcore.db.base import Base
from agentcore.evaluation.models import (
    BenchmarkSuite,
    BenchmarkTask,
    EvaluationExperiment,
    EvaluationPairRecord,
    EvaluationResult,
    EvaluationReview,
    EvaluationRun,
)
from agentcore.gateway.limits import GatewayRate
from agentcore.gateway.models import AgentConnection, AgentKey, Invitation
from agentcore.gateway.usage_models import ModelCall, SessionUsageSnapshot
from agentcore.identity.models import Role, UiSession, User
from agentcore.identity.notifications import RegistrationNotice
from agentcore.jobs.models import Job
from agentcore.patterns.models import (
    AnalysisRun,
    CandidateEvidence,
    CandidateSource,
    GroupMember,
    PatternExclusion,
    ScriptFingerprint,
    ScriptGroup,
    SimilarityResult,
    SkillCandidate,
)
from agentcore.pipeline.models import PipelineRun, PipelineStage, TesterRequest
from agentcore.registry.models import (
    Skill,
    SkillActive,
    SkillPackage,
    SkillPermission,
    SkillVersion,
)
from agentcore.registry.native import NativeSubmission
from agentcore.reviewer.models import ReviewResult
from agentcore.scripts.models import Script, ScriptRun, ScriptSubmission
from agentcore.static_analysis.models import StaticRun
from agentcore.testing.models import (
    CaseRecord,
    OracleEvidence,
    ResultRecord,
    RunRecord,
    SandboxRecord,
    SandboxVerification,
    SuiteRecord,
)

__all__ = [
    "BenchmarkSuite",
    "BenchmarkTask",
    "EvaluationExperiment",
    "EvaluationPairRecord",
    "EvaluationResult",
    "EvaluationReview",
    "EvaluationRun",
    "AgentBridge",
    "AIJob",
    "RoleAssignment",
    "BudgetPolicy",
    "BudgetReservation",
    "ModelPrice",
    "Agent",
    "AgentConnection",
    "AnalysisRun",
    "ApprovalDecision",
    "ApprovalMode",
    "ApprovalProposal",
    "ApprovalRequirement",
    "BuildRequest",
    "BuildArtifact",
    "ReviewResult",
    "StaticRun",
    "PipelineRun",
    "PipelineStage",
    "TesterRequest",
    "CaseRecord",
    "OracleEvidence",
    "ResultRecord",
    "RunRecord",
    "SandboxRecord",
    "SandboxVerification",
    "SuiteRecord",
    "PublicationReview",
    "RevisionRequest",
    "CandidateEvidence",
    "CandidateSource",
    "AgentKey",
    "NativeSubmission",
    "Artifact",
    "AuditLog",
    "Base",
    "Event",
    "EconomicMeasurement",
    "GatewayRate",
    "GroupMember",
    "Job",
    "Invitation",
    "ModelCall",
    "PatternExclusion",
    "Role",
    "RegistrationNotice",
    "Script",
    "ScriptFingerprint",
    "ScriptGroup",
    "SimilarityResult",
    "SkillCandidate",
    "ScriptRun",
    "ScriptSubmission",
    "Setting",
    "Skill",
    "SkillActive",
    "SkillPackage",
    "SkillPermission",
    "SkillVersion",
    "ToolExecution",
    "SessionUsageSnapshot",
    "UiSession",
    "User",
]


class Agent(Base):
    __tablename__ = "agents"
    __table_args__ = (Index("ix_agents_owner_project", "owner_id", "project_slug"),)

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    name: Mapped[str] = mapped_column(String(128))
    runtime: Mapped[str] = mapped_column(String(64))
    runtime_version: Mapped[str | None] = mapped_column(String(80))
    model_name: Mapped[str | None] = mapped_column(String(128))
    owner_id: Mapped[UUID | None] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    project_slug: Mapped[str | None] = mapped_column(String(64), index=True)
    capabilities: Mapped[list[str]] = mapped_column(JSONB, default=list)
    status: Mapped[str] = mapped_column(String(16), default="active")
    last_activity_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Event(Base):
    __tablename__ = "events"
    __table_args__ = (UniqueConstraint("agent_id", "event_id", name="uq_events_agent_event"),)

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    agent_id: Mapped[UUID] = mapped_column(ForeignKey("agents.id", ondelete="RESTRICT"))
    event_id: Mapped[UUID]
    event_type: Mapped[str] = mapped_column(String(80))
    schema_version: Mapped[int]
    project_slug: Mapped[str | None] = mapped_column(String(64), index=True)
    task_id: Mapped[UUID | None] = mapped_column(index=True)
    run_id: Mapped[str | None] = mapped_column(String(128))
    trace_id: Mapped[UUID | None]
    parent_id: Mapped[UUID | None]
    payload_sha256: Mapped[str] = mapped_column(String(64))
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    received_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), index=True
    )


class AuditLog(Base):
    __tablename__ = "audit_logs"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    actor_id: Mapped[UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    action: Mapped[str] = mapped_column(String(96))
    details: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), index=True
    )


class Setting(Base):
    __tablename__ = "settings"

    key: Mapped[str] = mapped_column(String(96), primary_key=True)
    value: Mapped[dict[str, Any]] = mapped_column(JSONB)
