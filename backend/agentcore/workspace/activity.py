from datetime import datetime
from uuid import UUID

from pydantic import BaseModel
from sqlalchemy import Select, func, literal, select, union_all
from sqlalchemy.orm import Session

from agentcore.ai.models import AIJob
from agentcore.analytics.aggregation import UsageFilter
from agentcore.approvals.models import ApprovalDecision
from agentcore.compute.models import ToolExecution
from agentcore.db.models import Agent
from agentcore.evaluation.models import EvaluationExperiment
from agentcore.jobs.models import Job
from agentcore.patterns.models import ScriptGroup, SkillCandidate
from agentcore.pipeline.models import PipelineRun, PipelineStage, TesterRequest
from agentcore.scripts.models import Script
from agentcore.testing.models import RunRecord, SuiteRecord


class WorkspaceActivityEntry(BaseModel):
    id: UUID
    kind: str
    target: str
    identity: UUID
    project: str | None
    occurred_at: datetime
    status: str | None


def project_predicate(column, scope: UsageFilter):
    if scope.project is not None:
        return column == scope.project
    synthetic = column.startswith("synthetic-")
    return synthetic if scope.synthetic else (column.is_(None) | ~synthetic)


def operational_activity(
    db: Session, owner: UUID, scope: UsageFilter, *, include_agent_links: bool
) -> list[WorkspaceActivityEntry]:
    sources: list[Select] = []

    def entry(
        kind, target, row_id, target_id, owner_column, project, occurred, status=None
    ) -> Select:
        return select(
            row_id.label("id"),
            literal(kind).label("kind"),
            literal(target).label("target"),
            target_id.label("identity"),
            project.label("project"),
            occurred.label("occurred_at"),
            (status if status is not None else literal(None)).label("status"),
        ).where(
            owner_column == owner,
            project_predicate(project, scope),
            occurred >= scope.date_from,
            occurred < scope.date_to,
        )

    if include_agent_links:
        for kind, occurred in (
            ("agent.registered", Agent.created_at),
            ("agent.heartbeat", Agent.last_heartbeat_at),
        ):
            sources.append(
                entry(
                    kind, "agent", Agent.id, Agent.id, Agent.owner_id, Agent.project_slug, occurred
                )
            )
    sources.extend(
        (
            entry(
                "script.submitted",
                "script",
                Script.id,
                Script.id,
                Script.owner_id,
                Script.project_slug,
                Script.created_at,
            ).where(Script.expires_at > func.now()),
            entry(
                "candidate.detected",
                "candidate",
                SkillCandidate.id,
                SkillCandidate.id,
                ScriptGroup.owner_id,
                ScriptGroup.project_slug,
                ScriptGroup.created_at,
            ).join(ScriptGroup, ScriptGroup.id == SkillCandidate.group_id),
            entry(
                "approval.decided",
                "approval",
                ApprovalDecision.id,
                func.coalesce(ApprovalDecision.publication_id, ApprovalDecision.proposal_id),
                ApprovalDecision.owner_id,
                ApprovalDecision.project_slug,
                ApprovalDecision.created_at,
                ApprovalDecision.stage,
            ),
            entry(
                "builder.started",
                "pipeline",
                PipelineStage.id,
                PipelineRun.id,
                PipelineRun.owner_id,
                PipelineRun.project_slug,
                PipelineStage.created_at,
            )
            .join(PipelineRun, PipelineRun.id == PipelineStage.pipeline_id)
            .where(PipelineStage.state == "building"),
            entry(
                "reviewer.finished",
                "pipeline",
                AIJob.id,
                AIJob.pipeline_id,
                AIJob.owner_id,
                AIJob.project_slug,
                AIJob.finished_at,
                AIJob.status,
            ).where(AIJob.role == "reviewer"),
            entry(
                "test_suite.created",
                "suite",
                SuiteRecord.id,
                SuiteRecord.id,
                PipelineRun.owner_id,
                PipelineRun.project_slug,
                SuiteRecord.created_at,
            )
            .join(TesterRequest, TesterRequest.id == SuiteRecord.request_id)
            .join(PipelineRun, PipelineRun.id == TesterRequest.pipeline_id),
            entry(
                "test_run.failed",
                "suite",
                RunRecord.id,
                SuiteRecord.id,
                PipelineRun.owner_id,
                PipelineRun.project_slug,
                RunRecord.finished_at,
                RunRecord.status,
            )
            .join(SuiteRecord, SuiteRecord.id == RunRecord.suite_id)
            .join(TesterRequest, TesterRequest.id == SuiteRecord.request_id)
            .join(PipelineRun, PipelineRun.id == TesterRequest.pipeline_id)
            .where(RunRecord.status.in_(("failed", "timed_out", "error"))),
            entry(
                "tool.execution_finished",
                "job",
                ToolExecution.id,
                ToolExecution.job_id,
                ToolExecution.owner_id,
                ToolExecution.project_slug,
                ToolExecution.finished_at,
                Job.status,
            ).join(Job, Job.id == ToolExecution.job_id),
            entry(
                "experiment.finished",
                "experiment",
                EvaluationExperiment.id,
                EvaluationExperiment.id,
                EvaluationExperiment.owner_id,
                EvaluationExperiment.project_slug,
                EvaluationExperiment.finished_at,
                EvaluationExperiment.status,
            ),
        )
    )
    union = union_all(*sources).subquery()
    query = select(union).order_by(union.c.occurred_at.desc(), union.c.id, union.c.kind).limit(15)
    return [WorkspaceActivityEntry.model_validate(row) for row in db.execute(query).mappings()]
