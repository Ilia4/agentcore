from datetime import UTC, datetime, timedelta
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Query
from pydantic import BaseModel
from sqlalchemy import String, case, cast, func, literal, select
from sqlalchemy.orm import Session

from agentcore.ai.models import AgentBridge, AIJob, RoleAssignment
from agentcore.analytics.aggregation import UsageFilter, grouped, period_rows
from agentcore.api.errors import ApiError
from agentcore.compute.models import ToolExecution
from agentcore.db.dependencies import DbSession
from agentcore.db.models import Agent, AuditLog, Event
from agentcore.gateway.models import AgentConnection, AgentKey
from agentcore.gateway.monitoring import AgentMonitoring, summarize_connection
from agentcore.gateway.routes import AdminRead
from agentcore.gateway.usage_models import ModelCall
from agentcore.jobs.models import Job
from agentcore.scripts.models import Script
from agentcore.workspace.activity import project_predicate

router = APIRouter(prefix="/api/v1/workspace/agents", tags=["workspace"])
AGENT_HEARTBEAT_TTL = timedelta(minutes=5)


class WorkspaceAgentRow(BaseModel):
    id: UUID
    name: str
    runtime: str
    runtime_version: str | None
    model_name: str | None
    project_slug: str | None
    provider: str | None
    state: Literal["online", "stale", "unknown", "disabled", "revoked"]
    connector_version: str | None
    collection_mode: str | None
    key_state: Literal["active", "expired", "revoked", "missing"]
    roles: list[str]
    last_activity_at: datetime | None
    last_heartbeat_at: datetime | None
    last_error: str | None
    tasks: int
    total_tokens: int | None
    known_token_rows: int
    usage_rows: int
    active_job: UUID | None


class WorkspaceAgentPage(BaseModel):
    items: list[WorkspaceAgentRow]
    total: int


class WorkspaceAgentEvent(BaseModel):
    id: UUID
    kind: str
    occurred_at: datetime
    task_id: UUID | None
    run_id: str | None
    code: str | None


class WorkspaceAgentTool(BaseModel):
    id: UUID
    tool: str
    executions: int
    failures: int
    mean_duration_ms: float | None
    last_version: str | None


class WorkspaceAgentRecord(BaseModel):
    id: UUID
    label: str
    occurred_at: datetime


class WorkspaceAgentDetails(BaseModel):
    agent: WorkspaceAgentRow
    connection: AgentMonitoring
    bridge_enabled: bool | None
    bridge_heartbeat: datetime | None
    bridge_verified: list[str]
    events: list[WorkspaceAgentEvent]
    scripts: list[WorkspaceAgentRecord]
    tools: list[WorkspaceAgentTool]
    history: list[WorkspaceAgentRecord]


def connection_state(now: datetime):
    return case(
        (Agent.status.in_(("disabled", "revoked")), Agent.status),
        (
            Agent.last_heartbeat_at.is_(None) | (Agent.last_heartbeat_at > now),
            "unknown",
        ),
        (Agent.last_heartbeat_at > now - AGENT_HEARTBEAT_TTL, "online"),
        else_="stale",
    )


def agents_page(
    db: Session,
    owner: UUID,
    scope: UsageFilter,
    state: str | None,
    offset: int,
    limit: int,
) -> WorkspaceAgentPage:
    now = datetime.now(UTC)
    retention = connection_state(now)
    query = select(Agent).where(
        Agent.owner_id == owner, project_predicate(Agent.project_slug, scope)
    )
    if scope.agent_id:
        query = query.where(Agent.id == scope.agent_id)
    if state:
        query = query.where(retention == state)
    total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
    selected = query.order_by(Agent.name, Agent.id).offset(offset).limit(limit).subquery()
    ids = select(selected.c.id)
    latest_provider = (
        select(ModelCall.provider)
        .where(ModelCall.agent_id == Agent.id, project_predicate(ModelCall.project_slug, scope))
        .order_by(ModelCall.occurred_at.desc(), ModelCall.id)
        .limit(1)
        .correlate(Agent)
        .scalar_subquery()
    )
    error = (
        select(Event.payload["code"].astext)
        .where(
            Event.agent_id == Agent.id,
            Event.event_type == "connector.error",
            project_predicate(Event.project_slug, scope),
        )
        .order_by(Event.received_at.desc(), Event.id)
        .limit(1)
        .correlate(Agent)
        .scalar_subquery()
    )
    tasks = (
        select(func.count(func.distinct(Event.task_id)))
        .where(
            Event.agent_id == Agent.id,
            Event.event_type.in_(("task.started", "task.completed")),
            project_predicate(Event.project_slug, scope),
            Event.occurred_at >= scope.date_from,
            Event.occurred_at < scope.date_to,
        )
        .correlate(Agent)
        .scalar_subquery()
    )
    active_job = (
        select(AIJob.id)
        .join(AgentBridge)
        .where(
            AgentBridge.agent_id == Agent.id,
            AIJob.owner_id == owner,
            project_predicate(AIJob.project_slug, scope),
            AIJob.status == "running",
        )
        .order_by(AIJob.created_at.desc(), AIJob.id)
        .limit(1)
        .correlate(Agent)
        .scalar_subquery()
    )
    roles = (
        select(func.array_agg(RoleAssignment.role))
        .join(AgentBridge)
        .where(
            AgentBridge.agent_id == Agent.id,
            RoleAssignment.owner_id == owner,
            RoleAssignment.project_slug == Agent.project_slug,
        )
        .correlate(Agent)
        .scalar_subquery()
    )
    keys = (
        select(
            AgentKey.agent_id,
            func.count()
            .filter(AgentKey.revoked_at.is_(None) & (AgentKey.expires_at > now))
            .label("active"),
            func.count().filter(AgentKey.revoked_at.is_(None)).label("unrevoked"),
            func.count().label("issued"),
        )
        .where(AgentKey.agent_id.in_(ids))
        .group_by(AgentKey.agent_id)
        .subquery()
    )
    key_state = case(
        (keys.c.active > 0, "active"),
        (keys.c.unrevoked > 0, "expired"),
        (keys.c.issued > 0, "revoked"),
        else_="missing",
    )
    records = db.execute(
        select(
            Agent,
            AgentConnection,
            retention,
            latest_provider,
            error,
            tasks,
            active_job,
            roles,
            key_state,
        )
        .join(selected, selected.c.id == Agent.id)
        .outerjoin(AgentConnection, AgentConnection.agent_id == Agent.id)
        .outerjoin(keys, keys.c.agent_id == Agent.id)
        .order_by(Agent.name, Agent.id)
    ).all()
    metrics: dict[UUID, dict] = {}
    if records:
        measures = period_rows(owner, scope)
        usage = select(measures).where(measures.c.agent_id.in_(ids)).subquery()
        metrics = {row["key"]: row for row in grouped(db, usage, usage.c.agent_id, limit=limit)}
    items = []
    for agent, connection, health, provider, last_error, count, running, assigned, key in records:
        usage_row = metrics.get(agent.id, {})
        items.append(
            WorkspaceAgentRow(
                id=agent.id,
                name=agent.name,
                runtime=agent.runtime,
                runtime_version=agent.runtime_version,
                model_name=agent.model_name,
                project_slug=agent.project_slug,
                provider=provider,
                state=health,
                connector_version=connection.connector_version if connection else None,
                collection_mode=connection.collection_mode if connection else None,
                key_state=key,
                roles=sorted(assigned or []),
                last_activity_at=agent.last_activity_at,
                last_heartbeat_at=agent.last_heartbeat_at,
                last_error=last_error,
                tasks=count,
                total_tokens=usage_row.get("total_tokens"),
                known_token_rows=usage_row.get("known_total_tokens", 0),
                usage_rows=usage_row.get("observations", 0),
                active_job=running,
            )
        )
    return WorkspaceAgentPage(total=total, items=items)


@router.get("")
def list_workspace_agents(
    admin: AdminRead,
    db: DbSession,
    scope: Annotated[UsageFilter, Query()],
    state: Literal["online", "stale", "unknown", "disabled", "revoked"] | None = None,
    offset: Annotated[int, Query(ge=0, le=10_000)] = 0,
    limit: Annotated[int, Query(ge=1, le=50)] = 25,
) -> WorkspaceAgentPage:
    return agents_page(db, admin.user.id, scope, state, offset, limit)


@router.get("/{identity}")
def workspace_agent(
    identity: UUID,
    admin: AdminRead,
    db: DbSession,
    scope: Annotated[UsageFilter, Query()],
    event_id: UUID | None = None,
) -> WorkspaceAgentDetails:
    owner = admin.user.id
    page = agents_page(db, owner, scope.model_copy(update={"agent_id": identity}), None, 0, 1)
    if not page.items:
        raise ApiError(404, "agent_not_found", "Agent was not found.")
    agent = page.items[0]
    bridge = db.scalar(select(AgentBridge).where(AgentBridge.agent_id == identity))
    window = (Event.occurred_at >= scope.date_from) & (Event.occurred_at < scope.date_to)
    if event_id is not None:
        window = window | (Event.id == event_id)
    first = case((Event.id == event_id, 0), else_=1)
    events = db.execute(
        select(
            Event.id,
            Event.event_type.label("kind"),
            Event.occurred_at,
            Event.task_id,
            Event.run_id,
            case((Event.event_type == "connector.error", Event.payload["code"].astext)).label(
                "code"
            ),
        )
        .where(
            Event.agent_id == identity,
            window,
            project_predicate(Event.project_slug, scope),
        )
        .order_by(first, Event.occurred_at.desc(), Event.id)
        .limit(100)
    ).mappings()
    bridge_events = db.execute(
        select(
            AIJob.id,
            (literal("bridge.") + AIJob.status).label("kind"),
            func.coalesce(AIJob.finished_at, AIJob.created_at).label("occurred_at"),
            literal(None).label("task_id"),
            cast(AIJob.id, String).label("run_id"),
            AIJob.error.label("code"),
        )
        .join(AgentBridge, AgentBridge.id == AIJob.bridge_id)
        .where(
            AgentBridge.agent_id == identity,
            AIJob.owner_id == owner,
            project_predicate(AIJob.project_slug, scope),
            func.coalesce(AIJob.finished_at, AIJob.created_at) >= scope.date_from,
            func.coalesce(AIJob.finished_at, AIJob.created_at) < scope.date_to,
        )
        .order_by(func.coalesce(AIJob.finished_at, AIJob.created_at).desc(), AIJob.id)
        .limit(25)
    ).mappings()
    timeline = [WorkspaceAgentEvent.model_validate(row) for row in [*events, *bridge_events]]
    timeline.sort(key=lambda row: (row.id == event_id, row.occurred_at, row.id), reverse=True)
    scripts = db.execute(
        select(Script.id, Script.name.label("label"), Script.created_at.label("occurred_at"))
        .where(
            Script.owner_id == owner,
            Script.agent_id == identity,
            Script.expires_at > func.now(),
            Script.created_at >= scope.date_from,
            Script.created_at < scope.date_to,
            project_predicate(Script.project_slug, scope),
        )
        .order_by(Script.created_at.desc(), Script.id)
        .limit(25)
    ).mappings()
    tool_rows = (
        select(
            ToolExecution.skill_id,
            ToolExecution.tool_id,
            ToolExecution.version,
            ToolExecution.finished_at,
            ToolExecution.duration_ms,
            Job.status,
            ToolExecution.output_validated,
        )
        .join(Job, Job.id == ToolExecution.job_id)
        .where(
            ToolExecution.owner_id == owner,
            ToolExecution.agent_id == identity,
            project_predicate(ToolExecution.project_slug, scope),
            ToolExecution.finished_at >= scope.date_from,
            ToolExecution.finished_at < scope.date_to,
        )
        .subquery()
    )
    latest = tool_rows.alias()
    version = (
        select(latest.c.version)
        .where(latest.c.skill_id == tool_rows.c.skill_id)
        .order_by(latest.c.finished_at.desc(), latest.c.version)
        .limit(1)
        .correlate(tool_rows)
        .scalar_subquery()
    )
    count = func.count().filter((tool_rows.c.status == "succeeded") & tool_rows.c.output_validated)
    tools = db.execute(
        select(
            tool_rows.c.skill_id.label("id"),
            tool_rows.c.tool_id.label("tool"),
            count.label("executions"),
            func.count().filter(tool_rows.c.status.in_(("failed", "timed_out"))).label("failures"),
            func.avg(tool_rows.c.duration_ms).label("mean_duration_ms"),
            version.label("last_version"),
        )
        .group_by(tool_rows.c.skill_id, tool_rows.c.tool_id)
        .order_by(count.desc(), tool_rows.c.tool_id, tool_rows.c.skill_id)
        .limit(25)
    ).mappings()
    history = db.execute(
        select(
            AuditLog.id, AuditLog.action.label("label"), AuditLog.created_at.label("occurred_at")
        )
        .where(
            AuditLog.details["agent_id"].astext == cast(identity, String),
            AuditLog.action.in_(
                ("agent.enrolled", "agent.status_changed", "agent.key_rotated", "agent.key_revoked")
            ),
        )
        .order_by(AuditLog.created_at.desc(), AuditLog.id)
        .limit(25)
    ).mappings()
    return WorkspaceAgentDetails(
        agent=agent,
        connection=summarize_connection(db, identity, datetime.now(UTC)),
        bridge_enabled=bridge.enabled if bridge else None,
        bridge_heartbeat=bridge.last_heartbeat if bridge else None,
        bridge_verified=sorted(name for name, value in bridge.verified.items() if value)
        if bridge
        else [],
        events=timeline[:100],
        scripts=[WorkspaceAgentRecord.model_validate(row) for row in scripts],
        tools=[WorkspaceAgentTool.model_validate(row) for row in tools],
        history=[WorkspaceAgentRecord.model_validate(row) for row in history],
    )
