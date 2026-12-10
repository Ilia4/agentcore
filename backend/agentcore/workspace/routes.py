from datetime import UTC, datetime
from importlib.metadata import version
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Query, Request
from pydantic import BaseModel
from sqlalchemy import Select, String, cast, func, or_, select, text, union

from agentcore.ai.bridge_provider import HEARTBEAT_TTL
from agentcore.ai.models import AgentBridge
from agentcore.config import Settings
from agentcore.db.dependencies import DbSession
from agentcore.db.models import Agent
from agentcore.evaluation.models import EvaluationExperiment
from agentcore.gateway.limits import rate_limit
from agentcore.identity.accounts import require_owner
from agentcore.identity.sessions import Authenticated
from agentcore.patterns.models import GroupMember, ScriptGroup, SkillCandidate
from agentcore.pipeline.models import PipelineRun
from agentcore.registry.models import Skill
from agentcore.scripts.models import Script
from agentcore.workspace.job_index import job_index
from agentcore.workspace.service_health import HeartbeatState, heartbeat_times, heartbeats

router = APIRouter(prefix="/api/v1/workspace", tags=["workspace"])
SearchKind = Literal["agent", "script", "skill", "candidate", "pipeline", "experiment", "job"]
Project = Annotated[str | None, Query(min_length=1, max_length=64)]


class SearchResult(BaseModel):
    kind: SearchKind
    identity: UUID
    title: str
    project: str | None


class ProjectList(BaseModel):
    items: list[str]


class WorkspaceJobLink(BaseModel):
    id: UUID
    kind: str
    status: str
    created_at: datetime
    project_slug: str


class WorkspaceJobIndex(BaseModel):
    active: int
    items: list[WorkspaceJobLink]


@router.get("/job-index")
def workspace_job_index(
    actor: Authenticated,
    db: DbSession,
    project: Project = None,
    identity: UUID | None = None,
    limit: Annotated[int, Query(ge=0, le=50)] = 25,
) -> WorkspaceJobIndex:
    jobs = job_index(actor.user.id, project)
    active = db.scalar(
        select(func.count()).select_from(jobs).where(jobs.c.status.in_(("queued", "running")))
    )
    query = select(jobs).order_by(jobs.c.created_at.desc(), jobs.c.id).limit(limit)
    if identity is not None:
        query = query.where(jobs.c.id == identity)
    items = (
        [WorkspaceJobLink.model_validate(row) for row in db.execute(query).mappings()]
        if limit
        else []
    )
    return WorkspaceJobIndex(active=active or 0, items=items)


class SystemInformation(BaseModel):
    app_version: str
    commit: str | None
    deployed_at: datetime | None
    database_version: str
    migrations: list[str]
    services: dict[str, HeartbeatState]
    execution_mode: str
    observations: dict[str, "SystemObservation"]
    resources: "WorkspaceResources"


class SystemObservation(BaseModel):
    status: HeartbeatState
    observed_at: datetime | None
    source: Literal["live", "heartbeat", "configuration", "unavailable"]


class WorkspaceResources(BaseModel):
    cpu_percent: float | None = None
    memory_used_bytes: int | None = None
    memory_available_bytes: int | None = None
    disk_available_bytes: int | None = None
    artifacts_bytes: int | None = None
    database_bytes: int | None
    queued: int
    running: int


@router.get("/system")
def system_information(actor: Authenticated, db: DbSession, request: Request) -> SystemInformation:
    require_owner(actor)
    settings: Settings = request.app.state.settings
    now = datetime.now(UTC)
    times = heartbeat_times(db)
    service_states = heartbeats(db, telegram_enabled=settings.telegram_enabled, times=times)
    bridge_at = db.scalar(
        select(func.max(AgentBridge.last_heartbeat))
        .join(Agent, Agent.id == AgentBridge.agent_id)
        .where(
            Agent.owner_id == actor.user.id,
            Agent.status == "active",
            AgentBridge.enabled.is_(True),
            Agent.project_slug.is_(None) | ~Agent.project_slug.startswith("synthetic-"),
        )
    )
    bridge_state: HeartbeatState = (
        "unknown"
        if bridge_at is None or bridge_at > now
        else "healthy"
        if bridge_at > now - HEARTBEAT_TTL
        else "stale"
    )
    queue = job_index(actor.user.id, None)
    queued, running = db.execute(
        select(
            func.count().filter(queue.c.status == "queued"),
            func.count().filter(queue.c.status == "running"),
        ).select_from(queue)
    ).one()
    observations = {
        key: SystemObservation(
            status=state,
            observed_at=times[key],
            source="configuration" if state == "disabled" else "heartbeat",
        )
        for key, state in service_states.items()
    }
    observations.update(
        api=SystemObservation(status="healthy", observed_at=now, source="live"),
        database=SystemObservation(status="healthy", observed_at=now, source="live"),
        frontend=SystemObservation(status="unknown", observed_at=None, source="unavailable"),
        bridge=SystemObservation(status=bridge_state, observed_at=bridge_at, source="heartbeat"),
        sandbox=SystemObservation(
            status="disabled" if settings.execution_mode == "disabled" else "unknown",
            observed_at=now if settings.execution_mode == "disabled" else None,
            source="configuration" if settings.execution_mode == "disabled" else "unavailable",
        ),
    )
    return SystemInformation(
        app_version=version("agentcore"),
        commit=settings.release,
        deployed_at=settings.deployed_at,
        database_version=str(db.scalar(text("SHOW server_version"))),
        migrations=list(db.scalars(text("SELECT version_num FROM alembic_version"))),
        services={
            "api": "healthy",
            "database": "healthy",
            **service_states,
        },
        execution_mode=settings.execution_mode,
        observations=observations,
        resources=WorkspaceResources(
            queued=queued,
            running=running,
            database_bytes=db.scalar(text("SELECT pg_database_size(current_database())")),
        ),
    )


@router.get("/projects")
def projects(actor: Authenticated, db: DbSession) -> ProjectList:
    owner = actor.user.id
    sources = union(
        select(Agent.project_slug).where(Agent.owner_id == owner),
        select(Skill.project_slug).where(Skill.owner_id == owner),
        select(Script.project_slug).where(Script.owner_id == owner),
        select(PipelineRun.project_slug).where(PipelineRun.owner_id == owner),
        select(EvaluationExperiment.project_slug).where(EvaluationExperiment.owner_id == owner),
    ).subquery()
    slugs = db.scalars(
        select(sources.c.project_slug)
        .where(sources.c.project_slug.is_not(None))
        .order_by(sources.c.project_slug)
        .limit(100)
    ).all()
    return ProjectList(items=list(slugs))


@router.get("/search")
def search(
    actor: Authenticated,
    db: DbSession,
    q: Annotated[str, Query(min_length=2, max_length=100)],
    project: Project = None,
) -> list[SearchResult]:
    term = q.strip().lower()
    if len(term) < 2:
        return []
    owner = actor.user.id
    rate_limit(db, subject=str(owner), action="workspace_search", maximum=60)
    now = datetime.now(UTC)
    scripts = select(Script.id, Script.name, Script.project_slug).where(
        Script.owner_id == owner, Script.expires_at > now
    )
    skills = select(Skill.id, Skill.tool_id, Skill.project_slug).where(Skill.owner_id == owner)
    pipelines = select(PipelineRun.id, PipelineRun.title, PipelineRun.project_slug).where(
        PipelineRun.owner_id == owner
    )
    experiments = select(
        EvaluationExperiment.id, EvaluationExperiment.name, EvaluationExperiment.project_slug
    ).where(EvaluationExperiment.owner_id == owner)
    jobs = job_index(owner, project)
    candidates = (
        select(SkillCandidate.id, Script.name, ScriptGroup.project_slug)
        .join(ScriptGroup, SkillCandidate.group_id == ScriptGroup.id)
        .join(GroupMember, GroupMember.group_id == ScriptGroup.id)
        .join(Script, GroupMember.script_id == Script.id)
        .where(ScriptGroup.owner_id == owner, Script.owner_id == owner, Script.expires_at > now)
    )
    records: list[SearchResult] = []
    agent_query = select(Agent.id, Agent.name, Agent.project_slug).where(Agent.owner_id == owner)
    queries: list[tuple[SearchKind, Select]] = [
        ("script", scripts),
        ("skill", skills),
        ("candidate", candidates),
        ("pipeline", pipelines),
        ("experiment", experiments),
        ("job", select(jobs.c.id, jobs.c.kind, jobs.c.project_slug)),
    ]
    if actor.user.role_name == "admin":
        queries.insert(0, ("agent", agent_query))
    for kind, statement in queries:
        entity = statement.subquery()
        identity, title, slug = tuple(entity.c)
        query = select(identity, func.min(title).label("title"), slug).where(
            or_(func.lower(title).contains(term, autoescape=True), cast(identity, String) == term)
        )
        if project is not None:
            query = query.where(slug == project)
        query = query.group_by(identity, slug).order_by(func.min(title), identity).limit(4)
        records.extend(
            SearchResult.model_validate(
                {"kind": kind, "identity": record_id, "title": name, "project": project_slug}
            )
            for record_id, name, project_slug in db.execute(query)
        )
    return records
