from uuid import UUID

from sqlalchemy import (
    DateTime,
    Integer,
    Select,
    String,
    Uuid,
    cast,
    func,
    literal,
    select,
    union_all,
)
from sqlalchemy.orm import InstrumentedAttribute

from agentcore.ai.models import AgentBridge, AIJob
from agentcore.compute.models import ToolExecution
from agentcore.evaluation.models import EvaluationExperiment, EvaluationRun
from agentcore.jobs.models import Job
from agentcore.patterns.models import AnalysisRun
from agentcore.pipeline.models import PipelineRun, TesterRequest
from agentcore.testing.models import RunRecord, SuiteRecord


def job_index(owner: UUID, project: str | None):
    """Project access follows each source record, never the queue's opaque scope."""

    def null(sql_type):
        return cast(None, sql_type)

    def queue(
        source,
        reference,
        slug,
        *,
        agent=None,
        started=None,
        finished=None,
        error=None,
        duration=None,
        identity=Job.id,
        kind=Job.kind,
        status=Job.status,
        created=Job.created_at,
    ) -> Select:
        return select(
            identity.label("id"),
            kind.label("kind"),
            status.label("status"),
            created.label("created_at"),
            slug.label("project_slug"),
            literal(source).label("source"),
            reference.label("reference_id"),
            (agent if agent is not None else null(Uuid)).label("agent_id"),
            (started if started is not None else null(DateTime(timezone=True))).label("started_at"),
            (finished if finished is not None else null(DateTime(timezone=True))).label(
                "finished_at"
            ),
            (error if error is not None else null(String)).label("error"),
            (duration if duration is not None else null(Integer)).label("duration_ms"),
            Job.attempts,
            Job.max_attempts,
            Job.deadline_at,
            Job.lease_expires_at,
            null(Uuid).label("bridge_id"),
            literal(False).label("cancel_requested"),
        )

    sources: list[tuple[Select, InstrumentedAttribute, InstrumentedAttribute]] = [
        (
            queue(
                "analysis",
                AnalysisRun.id,
                AnalysisRun.project_slug,
                finished=AnalysisRun.finished_at,
            ).join(AnalysisRun, AnalysisRun.job_id == Job.id),
            AnalysisRun.owner_id,
            AnalysisRun.project_slug,
        ),
        (
            queue("pipeline", PipelineRun.id, PipelineRun.project_slug)
            .join(PipelineRun, Job.payload["pipeline_id"].astext == cast(PipelineRun.id, String))
            .where(Job.kind == "ai.pipeline"),
            PipelineRun.owner_id,
            PipelineRun.project_slug,
        ),
        (
            queue(
                "execution",
                ToolExecution.id,
                ToolExecution.project_slug,
                agent=ToolExecution.agent_id,
                started=ToolExecution.started_at,
                finished=ToolExecution.finished_at,
                error=ToolExecution.error_code,
                duration=ToolExecution.duration_ms,
            ).join(ToolExecution, ToolExecution.job_id == Job.id),
            ToolExecution.owner_id,
            ToolExecution.project_slug,
        ),
        (
            queue(
                "test",
                SuiteRecord.id,
                PipelineRun.project_slug,
                started=RunRecord.started_at,
                finished=RunRecord.finished_at,
                error=RunRecord.reason,
                duration=RunRecord.duration_ms,
                identity=func.coalesce(Job.id, RunRecord.id),
                kind=literal("testing.run"),
                status=RunRecord.status,
                created=RunRecord.created_at,
            )
            .select_from(RunRecord)
            .outerjoin(Job, RunRecord.job_id == Job.id)
            .join(SuiteRecord, SuiteRecord.id == RunRecord.suite_id)
            .join(TesterRequest, TesterRequest.id == SuiteRecord.request_id)
            .join(PipelineRun, PipelineRun.id == TesterRequest.pipeline_id),
            PipelineRun.owner_id,
            PipelineRun.project_slug,
        ),
        (
            queue(
                "evaluation",
                EvaluationExperiment.id,
                EvaluationExperiment.project_slug,
                started=EvaluationRun.started_at,
                finished=EvaluationRun.finished_at,
                identity=func.coalesce(Job.id, EvaluationRun.id),
                kind=literal("evaluation.turn"),
                status=EvaluationRun.status,
                created=EvaluationExperiment.created_at,
            )
            .select_from(EvaluationRun)
            .outerjoin(Job, EvaluationRun.job_id == Job.id)
            .join(EvaluationExperiment, EvaluationExperiment.id == EvaluationRun.experiment_id),
            EvaluationExperiment.owner_id,
            EvaluationExperiment.project_slug,
        ),
        (
            select(
                AIJob.id,
                literal("ai.") + AIJob.role,
                AIJob.status,
                AIJob.created_at,
                AIJob.project_slug,
                literal("bridge").label("source"),
                AIJob.pipeline_id.label("reference_id"),
                AgentBridge.agent_id.label("agent_id"),
                null(DateTime(timezone=True)).label("started_at"),
                AIJob.finished_at.label("finished_at"),
                AIJob.error.label("error"),
                null(Integer).label("duration_ms"),
                null(Integer).label("attempts"),
                null(Integer).label("max_attempts"),
                AIJob.deadline.label("deadline_at"),
                AIJob.lease_expires_at,
                AIJob.bridge_id,
                AIJob.cancel_requested,
            ).join(AgentBridge, AgentBridge.id == AIJob.bridge_id),
            AIJob.owner_id,
            AIJob.project_slug,
        ),
    ]
    return union_all(
        *(
            statement.where(scope == owner, *([slug == project] if project is not None else []))
            for statement, scope, slug in sources
        )
    ).subquery()
