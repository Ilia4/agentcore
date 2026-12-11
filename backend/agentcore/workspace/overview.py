from datetime import UTC, datetime, timedelta
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Query, Request
from pydantic import BaseModel
from pydantic_core import to_jsonable_python
from sqlalchemy import case, func, select, tuple_
from sqlalchemy.orm import Session

from agentcore.ai.bridge_provider import HEARTBEAT_TTL
from agentcore.ai.models import AgentBridge
from agentcore.analytics.aggregation import (
    Bucket,
    UsageFilter,
    counter_values,
    metric_columns,
    period_rows,
    time_bucket,
)
from agentcore.analytics.economics import economics
from agentcore.analytics.report_money import TariffTimeline, report_money
from agentcore.api.errors import ApiError
from agentcore.approvals.models import ApprovalProposal, PublicationReview
from agentcore.approvals.proposals import proposal_ids, view_proposal
from agentcore.approvals.publications import scoped_publications
from agentcore.compute.models import ToolExecution
from agentcore.config import Settings
from agentcore.db.dependencies import DbSession
from agentcore.db.models import Agent, Event
from agentcore.gateway.usage_models import ModelCall
from agentcore.identity.sessions import Authenticated
from agentcore.jobs.models import Job
from agentcore.patterns.models import ScriptGroup, SkillCandidate
from agentcore.pipeline.models import PIPELINE_GROUPS, PipelineRun
from agentcore.registry.models import Skill, SkillActive, SkillVersion
from agentcore.scripts.models import Script, ScriptRun
from agentcore.workspace.activity import (
    WorkspaceActivityEntry,
    operational_activity,
    project_predicate,
)
from agentcore.workspace.agents import connection_state
from agentcore.workspace.service_health import HeartbeatState, heartbeats

router = APIRouter(prefix="/api/v1/workspace", tags=["workspace"])


class Dashboard(BaseModel):
    synthetic: bool
    usage: dict[str, Any]
    series: list[dict[str, Any]]
    agent_series: list[dict[str, Any]]
    job_series: list[dict[str, Any]]
    agents: int
    registered_agents: int
    online_agents: int
    unknown_agents: int
    published_skills: int
    scripts: int
    script_runs: int
    verified_script_runs: int
    incorrect_script_runs: int
    groups: int
    candidates: int
    pending_count: int
    pending_publications: int
    active_pipelines: int
    reuse_rate: None = None
    stages: dict[str, int]
    approvals: list[dict[str, Any]]
    top_skills: list[dict[str, Any]]
    activity: list[dict[str, Any]]
    operational_activity: list[WorkspaceActivityEntry]
    measured_economy: dict[str, Any] | None
    execution_mode: str
    services: dict[str, HeartbeatState]


def registered_agents(db: Session, owner: UUID, scope: UsageFilter) -> tuple[int, int, int, int]:
    state = connection_state(datetime.now(UTC))
    enabled = Agent.status == "active"
    active, registered, online, unknown = db.execute(
        select(
            func.count().filter(enabled),
            func.count(),
            func.count().filter(state == "online"),
            func.count().filter(state == "unknown"),
        ).where(Agent.owner_id == owner, project_predicate(Agent.project_slug, scope))
    ).one()
    return active, registered, online, unknown


def script_run_counts(db: Session, owner: UUID, scope: UsageFilter) -> tuple[int, int, int]:
    total, verified, incorrect = db.execute(
        select(
            func.count(ScriptRun.id),
            func.count().filter(ScriptRun.result_status == "verified"),
            func.count().filter(ScriptRun.result_status == "incorrect"),
        )
        .join(Script, Script.id == ScriptRun.script_id)
        .where(
            Script.owner_id == owner,
            Script.expires_at > func.now(),
            project_predicate(Script.project_slug, scope),
            ScriptRun.occurred_at >= scope.date_from,
            ScriptRun.occurred_at < scope.date_to,
        )
    ).one()
    return total, verified, incorrect


def bridge_health(db: Session, owner: UUID, scope: UsageFilter) -> HeartbeatState:
    latest = db.scalar(
        select(func.max(AgentBridge.last_heartbeat))
        .join(Agent, Agent.id == AgentBridge.agent_id)
        .where(
            Agent.owner_id == owner,
            Agent.status == "active",
            AgentBridge.enabled.is_(True),
            project_predicate(Agent.project_slug, scope),
        )
    )
    if latest is None:
        return "unknown"
    return "healthy" if latest > datetime.now(UTC) - HEARTBEAT_TTL else "stale"


def pending_proposals(
    db: Session, owner: UUID, scope: UsageFilter, settings: Settings
) -> tuple[int, list[dict]]:
    total = 0
    summaries: list[dict] = []
    for identity in proposal_ids(db, owner, scope.project):
        try:
            row = view_proposal(db, owner, identity, settings)
        except ApiError as error:
            if error.status == 404:
                continue
            raise
        if row.status != "pending" or row.project_slug.startswith("synthetic-") != scope.synthetic:
            continue
        total += 1
        if len(summaries) >= 5:
            continue
        candidate = row.candidate
        proposal = candidate.proposal if candidate is not None else None
        summaries.append(
            {
                "id": row.id,
                "name": proposal.name if proposal else None,
                "purpose": proposal.purpose if proposal else None,
                "tasks": candidate.task_count if candidate else None,
                "project": row.project_slug,
                "status": row.status,
                "updated_at": row.updated_at,
            }
        )
    return total, summaries


def pipeline_counts(db: Session, owner: UUID, scope: UsageFilter) -> dict[str, int]:
    records = db.execute(
        select(PipelineRun.status, func.count())
        .where(
            PipelineRun.owner_id == owner,
            project_predicate(PipelineRun.project_slug, scope),
            PipelineRun.created_at >= scope.date_from,
            PipelineRun.created_at < scope.date_to,
        )
        .group_by(PipelineRun.status)
    )
    counts = {status: count for status, count in records}
    groups = {
        stage: sum(counts.get(status, 0) for status in statuses)
        for stage, statuses in PIPELINE_GROUPS.items()
    }
    groups["active"] = sum(
        count
        for status, count in counts.items()
        if status not in {"published", "failed", "cancelled", "tests_failed"}
    )
    return groups


def popular_skills(db: Session, owner: UUID, scope: UsageFilter) -> list[dict]:
    category = SkillVersion.manifest["category"].astext
    runs = func.count(ToolExecution.id).label("executions")
    query = (
        select(
            ToolExecution.skill_id.label("id"),
            ToolExecution.tool_id.label("name"),
            category.label("category"),
            ToolExecution.version,
            SkillVersion.status,
            runs,
        )
        .join(Job, ToolExecution.job_id == Job.id)
        .join(SkillVersion, ToolExecution.version_id == SkillVersion.id)
        .where(
            ToolExecution.owner_id == owner,
            project_predicate(ToolExecution.project_slug, scope),
            ToolExecution.finished_at >= scope.date_from,
            ToolExecution.finished_at < scope.date_to,
            Job.status == "succeeded",
            ToolExecution.output_validated.is_(True),
        )
        .group_by(
            ToolExecution.skill_id,
            ToolExecution.tool_id,
            category,
            ToolExecution.version,
            SkillVersion.status,
        )
        .order_by(runs.desc(), ToolExecution.tool_id, ToolExecution.version)
        .limit(6)
    )
    return [dict(row) for row in db.execute(query).mappings()]


def recent_activity(db: Session, owner: UUID, scope: UsageFilter) -> list[dict]:
    status = Event.payload["status"].astext
    safe_status = case(
        (status.in_(("success", "succeeded", "failed", "error", "cancelled", "timeout")), status)
    )
    query = (
        select(
            Event.id,
            Agent.id.label("agent_id"),
            Agent.name.label("agent"),
            Event.task_id,
            Event.project_slug.label("project"),
            Event.event_type,
            Event.occurred_at,
            safe_status.label("status"),
            ModelCall.total_tokens,
            ModelCall.duration_ms,
        )
        .join(Agent, Agent.id == Event.agent_id)
        .outerjoin(ModelCall, ModelCall.event_row_id == Event.id)
        .where(
            Agent.owner_id == owner,
            project_predicate(Event.project_slug, scope),
            Event.occurred_at >= scope.date_from,
            Event.occurred_at < scope.date_to,
        )
        .order_by(Event.occurred_at.desc(), Event.id)
        .limit(10)
    )
    return [dict(row) for row in db.execute(query).mappings()]


@router.get("/overview")
def overview(
    actor: Authenticated,
    db: DbSession,
    request: Request,
    scope: Annotated[UsageFilter, Query()],
) -> Dashboard:
    if scope.project is not None and scope.project.startswith("synthetic-") != scope.synthetic:
        raise ApiError(422, "invalid_cohort", "Select the cohort matching the project.")
    owner = actor.user.id
    settings: Settings = request.app.state.settings
    rows = period_rows(owner, scope)
    bucket: Bucket = (
        "hour" if scope.date_to - scope.date_from <= timedelta(days=1, minutes=1) else "day"
    )
    key = time_bucket(db, rows, scope, bucket)
    cohort = case((rows.c.grain == "ai_job", "job_series"), else_="agent_series")
    timeline = (
        select(key.label("key"), cohort.label("cohort"), *metric_columns(rows))
        .select_from(rows)
        .group_by(func.grouping_sets(tuple_(), tuple_(key), tuple_(key, cohort)))
        .order_by(key)
    )
    series: dict[str, list[dict]] = {"series": [], "agent_series": [], "job_series": []}
    usage: dict = {}
    for row in db.execute(timeline).mappings():
        point = counter_values(row)
        group = point.pop("cohort")
        if point["key"] is None:
            point.pop("key")
            usage = point
        else:
            series[group or "series"].append(point)
    money, truncated = report_money(db, TariffTimeline(db, owner, scope), rows)
    usage["money"] = money.get(None, {"known": 0, "by_currency": {}})
    usage["money_truncated"] = truncated
    pending_count, approvals = pending_proposals(db, owner, scope, settings)
    pending_publications = db.scalar(
        select(func.count()).select_from(
            scoped_publications(owner)
            .where(
                PublicationReview.status == "pending",
                project_predicate(ApprovalProposal.project_slug, scope),
            )
            .subquery()
        )
    )
    active, registered, online, unknown = registered_agents(db, owner, scope)
    script_runs, verified, incorrect = script_run_counts(db, owner, scope)
    groups, candidates = db.execute(
        select(func.count(ScriptGroup.id), func.count(SkillCandidate.id))
        .outerjoin(SkillCandidate, SkillCandidate.group_id == ScriptGroup.id)
        .where(
            ScriptGroup.owner_id == owner,
            project_predicate(ScriptGroup.project_slug, scope),
            ScriptGroup.created_at >= scope.date_from,
            ScriptGroup.created_at < scope.date_to,
        )
    ).one()
    stages = pipeline_counts(db, owner, scope)
    measured = None
    if not scope.synthetic:
        measured = to_jsonable_python(economics(db, owner, scope, include_breakdown=False))
    return Dashboard(
        synthetic=scope.synthetic,
        usage=to_jsonable_python(usage),
        series=series["series"],
        agent_series=series["agent_series"],
        job_series=series["job_series"],
        agents=active,
        registered_agents=registered,
        online_agents=online,
        unknown_agents=unknown,
        published_skills=db.scalar(
            select(func.count(Skill.id))
            .join(SkillActive, SkillActive.skill_id == Skill.id)
            .join(SkillVersion, SkillVersion.id == SkillActive.version_id)
            .where(
                Skill.owner_id == owner,
                Skill.enabled.is_(True),
                SkillVersion.status == "published",
                project_predicate(Skill.project_slug, scope),
            )
        )
        or 0,
        scripts=db.scalar(
            select(func.count(Script.id)).where(
                Script.owner_id == owner,
                Script.expires_at > func.now(),
                Script.created_at >= scope.date_from,
                Script.created_at < scope.date_to,
                project_predicate(Script.project_slug, scope),
            )
        )
        or 0,
        pending_count=pending_count,
        pending_publications=pending_publications or 0,
        groups=groups,
        candidates=candidates,
        script_runs=script_runs,
        verified_script_runs=verified,
        incorrect_script_runs=incorrect,
        active_pipelines=stages.pop("active"),
        stages={"candidate": candidates, **stages},
        approvals=approvals,
        top_skills=popular_skills(db, owner, scope),
        activity=recent_activity(db, owner, scope),
        operational_activity=operational_activity(
            db, owner, scope, include_agent_links=actor.user.role_name == "admin"
        ),
        measured_economy=measured,
        execution_mode=settings.execution_mode,
        services={
            **heartbeats(db, telegram_enabled=settings.telegram_enabled),
            "bridge": bridge_health(db, owner, scope),
        },
    )
