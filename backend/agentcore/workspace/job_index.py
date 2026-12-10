from uuid import UUID

from sqlalchemy import Select, literal, select, union_all
from sqlalchemy.orm import InstrumentedAttribute

from agentcore.ai.models import AIJob
from agentcore.compute.models import ToolExecution
from agentcore.evaluation.models import EvaluationExperiment, EvaluationRun
from agentcore.jobs.models import Job
from agentcore.patterns.models import AnalysisRun
from agentcore.pipeline.models import PipelineRun, TesterRequest
from agentcore.testing.models import RunRecord, SuiteRecord


def job_index(owner: UUID, project: str | None):
    """Project access follows each source record, never the queue's opaque scope."""
    sources: list[tuple[Select, InstrumentedAttribute, InstrumentedAttribute]] = [
        (
            select(Job.id, Job.kind, Job.status, Job.created_at, AnalysisRun.project_slug).join(
                AnalysisRun, AnalysisRun.job_id == Job.id
            ),
            AnalysisRun.owner_id,
            AnalysisRun.project_slug,
        ),
        (
            select(Job.id, Job.kind, Job.status, Job.created_at, ToolExecution.project_slug).join(
                ToolExecution, ToolExecution.job_id == Job.id
            ),
            ToolExecution.owner_id,
            ToolExecution.project_slug,
        ),
        (
            select(Job.id, Job.kind, Job.status, Job.created_at, PipelineRun.project_slug)
            .join(RunRecord, RunRecord.job_id == Job.id)
            .join(SuiteRecord, SuiteRecord.id == RunRecord.suite_id)
            .join(TesterRequest, TesterRequest.id == SuiteRecord.request_id)
            .join(PipelineRun, PipelineRun.id == TesterRequest.pipeline_id),
            PipelineRun.owner_id,
            PipelineRun.project_slug,
        ),
        (
            select(Job.id, Job.kind, Job.status, Job.created_at, EvaluationExperiment.project_slug)
            .join(EvaluationRun, EvaluationRun.job_id == Job.id)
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
            ),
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
