from datetime import datetime
from decimal import Decimal
from typing import Literal
from uuid import UUID

from pydantic import BaseModel
from sqlalchemy import (
    BigInteger,
    Boolean,
    Numeric,
    String,
    Uuid,
    case,
    cast,
    func,
    literal,
    null,
    select,
    union_all,
)
from sqlalchemy.orm import aliased

from agentcore.ai.models import AgentBridge, AIJob
from agentcore.builder.models import BuildArtifact
from agentcore.db.models import Agent, Event, ScriptRun
from agentcore.gateway.usage_models import ModelCall, SessionUsageSnapshot
from agentcore.pipeline.models import TesterRequest
from agentcore.registry.models import SkillVersion
from agentcore.reviewer.models import ReviewResult

Purpose = Literal[
    "normal",
    "script_generation",
    "tool_search",
    "tool_selection",
    "parameter_generation",
    "result_processing",
    "builder",
    "reviewer",
    "tester",
    "revision",
    "evaluation",
    "embedding",
    "auxiliary",
    "retry",
    "unknown",
]
TOKENS = (
    "input_tokens",
    "output_tokens",
    "total_tokens",
    "cached_input_tokens",
    "cache_write_tokens",
    "reasoning_tokens",
)


class UsageRecord(BaseModel):
    record_id: UUID
    owner_id: UUID
    project: str | None = None
    agent_id: UUID
    bridge_id: UUID | None = None
    task_id: UUID | None = None
    run_id: str | None = None
    pipeline_id: UUID | None = None
    build_request_id: UUID | None = None
    attempt_id: UUID | None = None
    ai_job_id: UUID | None = None
    skill_id: UUID | None = None
    skill_version: str | None = None
    package_digest: str | None = None
    session_id: str | None = None
    model_call_id: str | None = None
    provider: str | None = None
    model: str | None = None
    model_version: str | None = None
    role: Literal["builder", "reviewer", "tester"] | None = None
    purpose: Purpose
    revision: bool | None = None
    retry_count: int | None = None
    occurred_at: datetime
    duration_ms: int | None = None
    status: str | None = None
    usage_source: str
    grain: Literal["model_call", "session_snapshot", "ai_job"]
    provenance: Literal["observed", "estimated", "synthetic", "unknown"]
    synthetic: bool
    overlap: (
        Literal["bridge_agent", "call_identity", "session_and_calls", "session_source"] | None
    ) = None
    generation: int | None = None
    snapshot_sequence: int | None = None
    observed_calls: int | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None
    total_tokens: int | None = None
    cached_input_tokens: int | None = None
    cache_write_tokens: int | None = None
    reasoning_tokens: int | None = None
    cached_input_semantics: str | None = None
    reasoning_semantics: str | None = None
    cost_status: Literal["billed", "estimated", "unknown", "not_applicable"]
    cost_amount: Decimal | None = None
    currency: str | None = None


UUID_FIELDS = frozenset(
    {
        "record_id",
        "owner_id",
        "agent_id",
        "bridge_id",
        "task_id",
        "pipeline_id",
        "build_request_id",
        "attempt_id",
        "ai_job_id",
        "skill_id",
    }
)
NUMBER_FIELDS = frozenset(
    (*TOKENS, "duration_ms", "retry_count", "generation", "snapshot_sequence", "observed_calls")
)


def project_columns(**columns):
    return select(
        *[
            (
                columns[name]
                if name in columns
                else cast(
                    null(),
                    Uuid
                    if name in UUID_FIELDS
                    else BigInteger
                    if name in NUMBER_FIELDS
                    else Boolean
                    if name in {"synthetic", "revision"}
                    else Numeric
                    if name == "cost_amount"
                    else String,
                )
            ).label(name)
            for name in UsageRecord.model_fields
        ]
    )


def provenance(synthetic, status):
    return case(
        (status == "estimated", "estimated"),
        (synthetic, "synthetic"),
        (status == "actual", "observed"),
        else_="unknown",
    )


def gateway_calls(owner: UUID, project: str | None):
    row = ModelCall
    other = aliased(ModelCall)
    event = Event.payload
    synthetic = func.coalesce(row.project_slug.like("synthetic-%"), False)
    overlap = case(
        (
            select(AgentBridge.id).where(AgentBridge.agent_id == row.agent_id).exists(),
            "bridge_agent",
        ),
        (
            select(other.id)
            .where(
                other.agent_id == row.agent_id,
                other.model_call_id == row.model_call_id,
                other.usage_source != row.usage_source,
            )
            .exists(),
            "call_identity",
        ),
    )
    phase = event["phase"].astext
    purpose = case(
        (phase == "search", "tool_search"),
        (phase == "selection", "tool_selection"),
        (phase == "parameters", "parameter_generation"),
        (phase == "result_processing", "result_processing"),
        (phase == "service", "auxiliary"),
        ((phase == "script_generation") | ScriptRun.id.is_not(None), "script_generation"),
        else_="unknown",
    )
    query = (
        project_columns(
            record_id=row.id,
            owner_id=Agent.owner_id,
            project=row.project_slug,
            agent_id=row.agent_id,
            task_id=row.task_id,
            run_id=row.run_id,
            model_call_id=row.model_call_id,
            provider=row.provider,
            model=row.model,
            model_version=row.model_version,
            occurred_at=row.occurred_at,
            status=event["call_status"].astext,
            duration_ms=row.duration_ms,
            retry_count=event["retry_count"].as_integer(),
            purpose=purpose,
            usage_source=row.usage_source,
            grain=literal("model_call"),
            synthetic=synthetic,
            provenance=provenance(synthetic, row.usage_status),
            overlap=overlap,
            observed_calls=literal(1),
            cached_input_semantics=row.cached_input_semantics,
            reasoning_semantics=row.reasoning_semantics,
            cost_status=case((synthetic, "unknown"), else_=row.cost_status),
            cost_amount=case((~synthetic, row.cost_amount)),
            currency=case((~synthetic, row.currency)),
            **{name: getattr(row, name) for name in TOKENS if name != "cache_write_tokens"},
        )
        .select_from(row)
        .join(Agent, Agent.id == row.agent_id)
        .join(Event, Event.id == row.event_row_id)
        .outerjoin(
            ScriptRun,
            ScriptRun.model_call_row_id == row.id,
        )
        .where(Agent.owner_id == owner, Agent.project_slug.is_not_distinct_from(row.project_slug))
    )
    return query.where(row.project_slug == project) if project is not None else query


def snapshots(owner: UUID, project: str | None):
    row = SessionUsageSnapshot
    other = aliased(SessionUsageSnapshot)
    payload = row.payload
    synthetic = func.coalesce(row.project_slug.like("synthetic-%"), False)
    overlap = case(
        (
            select(AgentBridge.id).where(AgentBridge.agent_id == row.agent_id).exists(),
            "bridge_agent",
        ),
        (
            select(ModelCall.id).where(ModelCall.agent_id == row.agent_id).exists(),
            "session_and_calls",
        ),
        (
            select(other.id)
            .where(other.agent_id == row.agent_id, other.usage_source != row.usage_source)
            .exists(),
            "session_source",
        ),
    )
    query = (
        project_columns(
            record_id=row.id,
            owner_id=Agent.owner_id,
            project=row.project_slug,
            agent_id=row.agent_id,
            session_id=row.session_id,
            occurred_at=row.occurred_at,
            generation=row.generation,
            snapshot_sequence=row.snapshot_sequence,
            provider=payload["provider"].astext,
            model=payload["model"].astext,
            purpose=literal("unknown"),
            usage_source=row.usage_source,
            grain=literal("session_snapshot"),
            synthetic=synthetic,
            overlap=overlap,
            provenance=provenance(synthetic, payload["usage_status"].astext),
            cost_status=literal("unknown"),
            cached_input_semantics=payload["cached_input_semantics"].astext,
            reasoning_semantics=payload["reasoning_semantics"].astext,
            **{name: cast(payload[name].astext, BigInteger) for name in TOKENS},
        )
        .select_from(row)
        .join(Agent, Agent.id == row.agent_id)
        .where(
            Agent.owner_id == owner,
            Agent.project_slug.is_not_distinct_from(row.project_slug),
        )
    )
    return query.where(row.project_slug == project) if project is not None else query


def bridge_jobs(owner: UUID, project: str | None):
    row = AIJob
    previous = aliased(AIJob)
    payload = row.usage
    query = (
        project_columns(
            record_id=row.id,
            owner_id=row.owner_id,
            project=row.project_slug,
            agent_id=AgentBridge.agent_id,
            bridge_id=row.bridge_id,
            pipeline_id=row.pipeline_id,
            build_request_id=row.build_request_id,
            attempt_id=row.attempt_id,
            ai_job_id=row.id,
            skill_id=SkillVersion.skill_id,
            skill_version=SkillVersion.version,
            package_digest=BuildArtifact.digest,
            session_id=payload["session_id"].astext,
            provider=payload["provider"].astext,
            model=payload["model"].astext,
            role=row.role,
            purpose=row.role,
            revision=select(previous.id)
            .where(
                previous.pipeline_id == row.pipeline_id,
                previous.role == row.role,
                previous.created_at < row.created_at,
            )
            .exists(),
            status=row.status,
            occurred_at=func.coalesce(row.finished_at, row.created_at),
            duration_ms=payload["duration_ms"].as_integer(),
            observed_calls=payload["observed_calls"].as_integer(),
            usage_source=literal("agent_bridge"),
            grain=literal("ai_job"),
            synthetic=literal(True),
            provenance=case(
                (payload["source"].astext == "synthetic", "synthetic"), else_="unknown"
            ),
            cost_status=literal("unknown"),
            **{name: cast(payload[name].astext, BigInteger) for name in TOKENS},
        )
        .select_from(row)
        .join(AgentBridge, AgentBridge.id == row.bridge_id)
        .join(
            Agent,
            (Agent.id == AgentBridge.agent_id)
            & (Agent.owner_id == row.owner_id)
            & (Agent.project_slug == row.project_slug),
        )
        .outerjoin(ReviewResult, ReviewResult.job_id == row.id)
        .outerjoin(TesterRequest, TesterRequest.tester_job_id == row.id)
        .outerjoin(
            BuildArtifact,
            (BuildArtifact.job_id == row.id)
            | (BuildArtifact.id == ReviewResult.artifact_id)
            | (BuildArtifact.id == TesterRequest.artifact_id),
        )
        .outerjoin(
            SkillVersion,
            SkillVersion.id == BuildArtifact.version_id,
        )
        .where(row.owner_id == owner)
    )
    return query.where(row.project_slug == project) if project is not None else query


def usage_records(owner: UUID, project: str | None = None):
    """Project existing receipts without copying model calls or reading agent content."""
    return (
        union_all(
            gateway_calls(owner, project), snapshots(owner, project), bridge_jobs(owner, project)
        )
        .cte("normalized_usage")
        .prefix_with("NOT MATERIALIZED")
    )
