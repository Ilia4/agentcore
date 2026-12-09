from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from agentcore.ai.budget import limits_for
from agentcore.ai.models import BudgetReservation, ModelPrice
from agentcore.analytics.aggregation import UsageFilter, grouped, period_rows, summary_for
from agentcore.api.errors import ApiError
from agentcore.approvals.models import ApprovalDecision, PublicationReview
from agentcore.builder.models import BuildArtifact
from agentcore.compute.models import ToolExecution
from agentcore.jobs.models import Job
from agentcore.pipeline.models import PipelineRun, TesterRequest
from agentcore.registry.models import Skill, SkillPackage, SkillVersion
from agentcore.testing.models import RunRecord, SuiteRecord


def owned_pipelines(owner: UUID, scope: UsageFilter):
    query = select(PipelineRun).where(PipelineRun.owner_id == owner)
    if scope.project is not None:
        query = query.where(PipelineRun.project_slug == scope.project)
    return query


def owned_skill(db: Session, owner: UUID, identity: UUID, scope: UsageFilter) -> Skill:
    query = select(Skill).where(Skill.id == identity, Skill.owner_id == owner)
    if scope.project is not None:
        query = query.where(Skill.project_slug == scope.project)
    skill = db.scalar(query)
    if skill is None:
        raise ApiError(404, "analytics_skill_not_found", "Tool was not found in this report scope.")
    return skill


def pipeline_cost(db: Session, owner: UUID, identity: UUID, scope: UsageFilter) -> dict:
    pipeline = db.scalar(owned_pipelines(owner, scope).where(PipelineRun.id == identity))
    if pipeline is None or not scope.synthetic:
        raise ApiError(
            404, "analytics_pipeline_not_found", "Pipeline was not found in this report scope."
        )
    scoped = scope.model_copy(update={"pipeline_id": identity, "project": pipeline.project_slug})
    rows = period_rows(owner, scoped)
    c = rows.c
    reservations = (
        db.execute(
            select(
                BudgetReservation.status,
                ModelPrice.currency,
                func.count().label("jobs"),
                func.sum(BudgetReservation.tokens).label("reserved_tokens"),
                func.sum(BudgetReservation.calls).label("reserved_calls"),
                func.sum(BudgetReservation.estimated_ceiling).label("estimated_ceiling"),
            )
            .join(rows, rows.c.ai_job_id == BudgetReservation.job_id)
            .outerjoin(ModelPrice, ModelPrice.id == BudgetReservation.price_id)
            .group_by(BudgetReservation.status, ModelPrice.currency)
            .order_by(BudgetReservation.status, ModelPrice.currency)
        )
        .mappings()
        .all()
    )
    version_id = (
        select(BuildArtifact.version_id)
        .where(BuildArtifact.id == pipeline.artifact_id)
        .scalar_subquery()
    )
    version = db.scalar(select(SkillVersion).where(SkillVersion.id == version_id))
    publication = db.scalar(
        select(PublicationReview.status).where(PublicationReview.version_id == version_id)
    )
    tests = (
        db.execute(
            select(
                func.count().label("test_runs"),
                func.count(RunRecord.started_at).label("started"),
                func.sum(RunRecord.cpu_ms).label("observed_cpu_ms"),
                func.max(RunRecord.peak_memory_bytes).label("observed_peak_memory_bytes"),
                func.sum(RunRecord.duration_ms).label("observed_wall_ms"),
            )
            .join(SuiteRecord, SuiteRecord.id == RunRecord.suite_id)
            .join(TesterRequest, TesterRequest.id == SuiteRecord.request_id)
            .where(
                TesterRequest.pipeline_id == identity,
                RunRecord.created_at >= scope.date_from,
                RunRecord.created_at < scope.date_to,
            )
        )
        .mappings()
        .one()
    )
    released_at = db.scalar(
        select(func.min(ApprovalDecision.created_at)).where(
            ApprovalDecision.owner_id == owner,
            ApprovalDecision.project_slug == pipeline.project_slug,
            ApprovalDecision.proposal_id == pipeline.proposal_id,
            ApprovalDecision.action == "publish",
        )
    )
    return {
        "pipeline_id": pipeline.id,
        "build_request_id": pipeline.build_request_id,
        "title": pipeline.title,
        "project": pipeline.project_slug,
        "status": pipeline.status,
        "reason": pipeline.error,
        "attempts": pipeline.attempts,
        "version": version.version if version else None,
        "publication": publication,
        "allocation": "maintenance"
        if released_at and released_at < pipeline.created_at
        else "development",
        "created_at": pipeline.created_at,
        "usage": summary_for(db, rows),
        "by_role": grouped(db, rows, c.role, limit=3),
        "attempt_usage": [
            dict(row)
            for row in db.execute(
                select(
                    c.ai_job_id,
                    c.attempt_id,
                    c.role,
                    c.status,
                    c.revision,
                    c.counted_total_tokens.label("total_tokens"),
                    c.observed_calls,
                    c.duration_ms,
                    c.package_digest,
                    c.skill_version,
                )
                .order_by(c.occurred_at, c.record_id)
                .limit(100)
            ).mappings()
        ],
        "reservations": [dict(row) for row in reservations],
        "current_budget": limits_for(db, owner, pipeline.project_slug).model_dump(mode="json"),
        "money": None,
        "money_status": "unknown",
        "testing": dict(tests),
        "infrastructure_cost": None,
        "human_cost": None,
        "storage_cost": None,
    }


def pipeline_page(db: Session, owner: UUID, scope: UsageFilter, limit: int, offset: int) -> dict:
    if not scope.synthetic:
        return {"items": [], "total": 0}
    matched = period_rows(owner, scope)
    query = owned_pipelines(owner, scope).where(
        ((PipelineRun.created_at >= scope.date_from) & (PipelineRun.created_at < scope.date_to))
        | select(matched.c.pipeline_id).where(matched.c.pipeline_id == PipelineRun.id).exists()
    )
    active_filters = (
        scope.agent_id,
        scope.bridge_id,
        scope.provider,
        scope.model,
        scope.role,
        scope.purpose,
        scope.status,
        scope.task_id,
        scope.pipeline_id,
        scope.skill_id,
        scope.skill_version,
        scope.currency,
        scope.usage_source,
    )
    if any(value is not None for value in active_filters):
        query = query.where(
            select(matched.c.pipeline_id).where(matched.c.pipeline_id == PipelineRun.id).exists()
        )
    total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
    entries = db.scalars(
        query.order_by(PipelineRun.created_at.desc(), PipelineRun.id).limit(limit).offset(offset)
    ).all()
    return {"total": total, "items": [pipeline_cost(db, owner, row.id, scope) for row in entries]}


def skill_cost(db: Session, owner: UUID, identity: UUID, scope: UsageFilter) -> dict:
    skill = owned_skill(db, owner, identity, scope)
    versions = select(SkillVersion).where(SkillVersion.skill_id == identity)
    if scope.skill_version:
        versions = versions.where(SkillVersion.version == scope.skill_version)
    selected = db.scalars(
        versions.order_by(SkillVersion.created_at.desc(), SkillVersion.id).limit(30)
    ).all()
    related = select(PipelineRun.id).where(
        PipelineRun.owner_id == owner,
        PipelineRun.project_slug == skill.project_slug,
        PipelineRun.proposal_id == skill.candidate_ref,
    )
    local = scope.model_copy(
        update={"project": skill.project_slug, "skill_id": None, "skill_version": None}
    )
    rows = period_rows(owner, local)
    family = select(rows).where(rows.c.pipeline_id.in_(related)).subquery()
    exact = select(family).where(family.c.skill_id == skill.id)
    if scope.skill_version:
        exact = exact.where(family.c.skill_version == scope.skill_version)
    exact_rows = exact.subquery()
    executions = (
        select(func.count())
        .select_from(ToolExecution)
        .join(Job, Job.id == ToolExecution.job_id)
        .where(
            ToolExecution.owner_id == owner,
            ToolExecution.project_slug == skill.project_slug,
            ToolExecution.skill_id == skill.id,
            Job.status == "succeeded",
            ToolExecution.output_validated.is_(True),
            ToolExecution.finished_at >= scope.date_from,
            ToolExecution.finished_at < scope.date_to,
        )
    )
    if scope.skill_version:
        executions = executions.where(ToolExecution.version == scope.skill_version)
    if scope.agent_id:
        executions = executions.where(ToolExecution.agent_id == scope.agent_id)
    return {
        "skill_id": skill.id,
        "tool_id": skill.tool_id,
        "project": skill.project_slug,
        "versions": [
            {
                "id": row.id,
                "version": row.version,
                "name": row.manifest.get("name"),
                "status": row.status,
                "created_at": row.created_at,
                "package_digest": db.get_one(SkillPackage, row.package_id).digest,
            }
            for row in selected
        ],
        "family_usage": summary_for(db, family),
        "exact_usage": summary_for(db, exact_rows),
        "by_role": grouped(db, exact_rows, exact_rows.c.role, limit=3),
        "unallocated_usage": summary_for(
            db, select(family).where(family.c.skill_id.is_(None)).subquery()
        ),
        "verified_executions": (db.scalar(executions) or 0)
        if scope.synthetic == skill.project_slug.startswith("synthetic-")
        else None,
        "money": None,
        "money_status": "unknown",
    }
