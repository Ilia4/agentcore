from collections import defaultdict
from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Query
from pydantic import BaseModel
from sqlalchemy import Select, String, cast, func, literal, select, union_all
from sqlalchemy.orm import Session

from agentcore.ai.contracts import Usage
from agentcore.analytics.aggregation import UsageFilter
from agentcore.api.errors import ApiError
from agentcore.approvals.models import ApprovalDecision
from agentcore.compute.models import ToolExecution
from agentcore.db.dependencies import DbSession
from agentcore.db.models import Agent, AuditLog, Event
from agentcore.evaluation.metrics import EVALUATED, OBSERVATIONS, side_summary
from agentcore.evaluation.models import (
    EvaluationExperiment,
    EvaluationPairRecord,
    EvaluationResult,
    EvaluationRun,
)
from agentcore.identity.sessions import Authenticated
from agentcore.jobs.models import Job
from agentcore.patterns.models import ScriptGroup, SkillCandidate
from agentcore.registry.models import Skill
from agentcore.scripts.models import Script
from agentcore.workspace.activity import project_predicate

router = APIRouter(prefix="/api/v1/workspace", tags=["workspace"])
PROVENANCES = ("fake", "hermes_loopback", "model_synthetic_input", "model_approved_input")
EvaluationSide = Literal["A", "B"]
EVALUATION_SIDES: tuple[EvaluationSide, ...] = ("A", "B")


class TrendCount(BaseModel):
    day: datetime
    metric: str
    count: int


class TrendEvaluationMode(BaseModel):
    planned: int
    terminal: int
    evaluated: int
    correctness: float | None
    errors: int
    total_tokens: int | None
    known_token_runs: int
    mean_wall_ms: float | None


class TrendEvaluation(BaseModel):
    provenance: str
    experiments: int
    evaluated_tasks: int
    modes: dict[EvaluationSide, TrendEvaluationMode]


class WorkspaceTrends(BaseModel):
    synthetic: bool
    counts: list[TrendCount]
    evaluations: list[TrendEvaluation]
    evaluation_truncated: bool


def counted_activity(db: Session, owner: UUID, scope: UsageFilter) -> list[TrendCount]:
    def metric(name: str, occurred, owner_column, project) -> Select:
        day = func.date_trunc("day", occurred, "UTC")
        return (
            select(day.label("day"), literal(name).label("metric"), func.count().label("count"))
            .where(
                owner_column == owner,
                project_predicate(project, scope),
                occurred >= scope.date_from,
                occurred < scope.date_to,
            )
            .group_by(day)
        )

    def searches(name: str, *conditions) -> Select:
        return (
            metric(name, Event.occurred_at, Agent.owner_id, Event.project_slug)
            .join(Agent, Agent.id == Event.agent_id)
            .where(Event.event_type == "tool.searched", *conditions)
        )

    matches = Event.payload["result_count"].astext
    recorded = (
        metric("scripts", Script.created_at, Script.owner_id, Script.project_slug).where(
            Script.expires_at > func.now()
        ),
        metric(
            "executions",
            ToolExecution.finished_at,
            ToolExecution.owner_id,
            ToolExecution.project_slug,
        )
        .join(Job, Job.id == ToolExecution.job_id)
        .where(Job.status == "succeeded", ToolExecution.output_validated.is_(True)),
        searches("searches"),
        searches("search_hits", matches.is_not(None), matches != "0"),
        searches("search_misses", matches == "0"),
        metric(
            "candidates", ScriptGroup.created_at, ScriptGroup.owner_id, ScriptGroup.project_slug
        ).join(SkillCandidate, SkillCandidate.group_id == ScriptGroup.id),
        metric(
            "publications",
            ApprovalDecision.created_at,
            ApprovalDecision.owner_id,
            ApprovalDecision.project_slug,
        ).where(ApprovalDecision.stage == "publication", ApprovalDecision.action == "publish"),
        *(
            metric(label, AuditLog.created_at, Skill.owner_id, Skill.project_slug)
            .join(Skill, AuditLog.details["skill_id"].astext == cast(Skill.id, String))
            .where(AuditLog.action == action, AuditLog.actor_id == owner)
            for label, action in (
                ("fixtures_published", "registry.fixture_published"),
                ("disabled_tools", "registry.disabled"),
                ("revoked_versions", "registry.revoked"),
            )
        ),
    )
    counts = union_all(*recorded).subquery()
    return [
        TrendCount.model_validate(row)
        for row in db.execute(select(counts).order_by(counts.c.day, counts.c.metric)).mappings()
    ]


def evaluation_summaries(
    db: Session, owner: UUID, scope: UsageFilter
) -> tuple[list[TrendEvaluation], bool]:
    provenance = EvaluationExperiment.configuration["snapshot"]["profile"]["provenance"].astext
    experiments = db.execute(
        select(EvaluationExperiment.id, provenance)
        .where(
            EvaluationExperiment.owner_id == owner,
            project_predicate(EvaluationExperiment.project_slug, scope),
            EvaluationExperiment.created_at >= scope.date_from,
            EvaluationExperiment.created_at < scope.date_to,
            provenance.in_(PROVENANCES[:-1] if scope.synthetic else PROVENANCES[-1:]),
        )
        .order_by(EvaluationExperiment.created_at.desc(), EvaluationExperiment.id)
        .limit(101)
    ).all()
    by_id: dict[UUID, str] = {identity: profile for identity, profile in experiments[:100]}
    groups: dict[str, list[UUID]] = defaultdict(list)
    for identity, profile in by_id.items():
        groups[profile].append(identity)
    modes = defaultdict(list)
    evaluated_tasks = defaultdict(set)
    if by_id:
        runs = db.execute(
            select(
                EvaluationRun.experiment_id,
                EvaluationRun.mode,
                EvaluationRun.status,
                EvaluationPairRecord.task_id,
                EvaluationResult.usage,
                EvaluationResult.wall_ms,
            )
            .join(EvaluationPairRecord, EvaluationPairRecord.id == EvaluationRun.pair_id)
            .outerjoin(EvaluationResult, EvaluationResult.run_id == EvaluationRun.id)
            .where(EvaluationRun.experiment_id.in_(by_id))
        )
        for identity, side, status, task, usage, wall_ms in runs:
            profile = by_id[identity]
            observed = Usage.model_validate(usage) if usage else None
            row = {field: getattr(observed, field, None) for field in OBSERVATIONS}
            modes[profile, side].append(row | {"status": status, "wall_ms": wall_ms})
            if status in EVALUATED:
                evaluated_tasks[profile].add(task)
    outputs = []
    for profile, items in groups.items():
        sections: dict[EvaluationSide, TrendEvaluationMode] = {}
        for side in EVALUATION_SIDES:
            result = side_summary(modes[profile, side])
            sections[side] = TrendEvaluationMode(
                planned=result["planned"],
                terminal=result["terminal"],
                evaluated=result["evaluated"],
                correctness=result["correctness"],
                errors=result["terminal"] - result["evaluated"],
                total_tokens=result["total_tokens"]["total"],
                known_token_runs=result["total_tokens"]["known"],
                mean_wall_ms=result["wall_ms"]["mean"],
            )
        outputs.append(
            TrendEvaluation(
                provenance=profile,
                experiments=len(items),
                evaluated_tasks=len(evaluated_tasks[profile]),
                modes=sections,
            )
        )
    return outputs, len(experiments) > 100


@router.get("/trends")
def trends(
    actor: Authenticated, db: DbSession, scope: Annotated[UsageFilter, Query()]
) -> WorkspaceTrends:
    if scope.project is not None and scope.project.startswith("synthetic-") != scope.synthetic:
        raise ApiError(422, "invalid_cohort", "Select the cohort matching the project.")
    owner = actor.user.id
    evaluations, truncated = evaluation_summaries(db, owner, scope)
    return WorkspaceTrends(
        synthetic=scope.synthetic,
        counts=counted_activity(db, owner, scope),
        evaluations=evaluations,
        evaluation_truncated=truncated,
    )
