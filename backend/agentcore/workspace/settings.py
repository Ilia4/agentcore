from datetime import UTC, datetime
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Request
from pydantic import BaseModel
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from agentcore.ai.bridge_provider import permit
from agentcore.ai.budget import BudgetLimits, balance, limits_for
from agentcore.ai.models import AIJob, BudgetReservation
from agentcore.api.errors import ApiError
from agentcore.config import Settings
from agentcore.db.dependencies import DbSession
from agentcore.evaluation.models import EvaluationExperiment
from agentcore.evaluation.planning import ExperimentLimits
from agentcore.gateway.routes import AdminRead
from agentcore.testing.sandbox import SANDBOX_POLICY
from agentcore.workspace.routes import Project

router = APIRouter(prefix="/api/v1/admin/settings", tags=["settings"])


class WorkspaceBudgetStatus(BaseModel):
    day_utc: datetime
    tokens_reserved: int
    tokens_held: int
    tokens_observed: int | None
    unknown_jobs: int
    available_daily_tokens: int | None


class WorkspaceExperimentBudget(BaseModel):
    id: UUID
    limits: ExperimentLimits


class WorkspaceRetention(BaseModel):
    scripts_hours: int
    artifacts_hours: int
    execution_payload_hours: int
    artifact_cleanup_grace_hours: int
    session_seconds: int
    gateway_telemetry_hours: None = None
    jobs_hours: None = None


class WorkspaceExecutionPolicy(BaseModel):
    mode: str
    policy_version: str
    sandbox_adapter_available: bool
    authority: Literal["deployment"] = "deployment"
    admission_requires_verification: Literal[True] = True
    final_approval_required: Literal[True] = True
    isolated_mode_editable: Literal[False] = False
    parallel_limit: int
    agent_queue_limit: int
    project_queue_limit: int


class WorkspaceSettings(BaseModel):
    environment: str
    project: str | None
    retention: WorkspaceRetention
    execution: WorkspaceExecutionPolicy
    budgets: BudgetLimits | None
    budget_status: WorkspaceBudgetStatus | None
    budget_editable: bool
    experiments: list[WorkspaceExperimentBudget]
    evaluation_available: bool
    telegram_configured: bool


def budget_status(
    db: Session, owner: UUID, project: str, limits: BudgetLimits
) -> WorkspaceBudgetStatus:
    day = datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
    rows = db.scalars(
        select(BudgetReservation)
        .join(AIJob)
        .where(
            AIJob.owner_id == owner,
            AIJob.project_slug == project,
            BudgetReservation.status != "released",
            or_(
                BudgetReservation.created_at >= day,
                BudgetReservation.status.in_(("reserved", "held")),
            ),
        )
    ).all()
    observed = [row.observed_tokens for row in rows if row.observed_tokens is not None]
    unknown = sum(
        row.observed_tokens is None and (row.status == "held" or row.status == "settled")
        for row in rows
    )
    return WorkspaceBudgetStatus(
        day_utc=day,
        tokens_reserved=sum(balance(row, "tokens") for row in rows if row.status == "reserved"),
        tokens_held=sum(balance(row, "tokens") for row in rows if row.status == "held"),
        tokens_observed=sum(observed) if observed else None,
        unknown_jobs=unknown,
        available_daily_tokens=max(
            0, limits.daily_tokens - sum(balance(row, "tokens") for row in rows)
        )
        if not unknown
        else None,
    )


@router.get("")
def platform_settings(
    actor: AdminRead,
    db: DbSession,
    request: Request,
    project: Project = None,
) -> WorkspaceSettings:
    settings: Settings = request.app.state.settings
    owner = actor.user.id
    limits = limits_for(db, owner, project) if project else None
    status = budget_status(db, owner, project, limits) if project and limits else None
    editable = False
    experiments = []
    if project:
        try:
            permit(settings, project)
        except ApiError:
            pass
        else:
            editable = True
        recorded = db.execute(
            select(
                EvaluationExperiment.id, EvaluationExperiment.configuration["snapshot"]["limits"]
            )
            .where(
                EvaluationExperiment.owner_id == owner, EvaluationExperiment.project_slug == project
            )
            .order_by(EvaluationExperiment.created_at.desc(), EvaluationExperiment.id)
            .limit(10)
        )
        experiments = [
            WorkspaceExperimentBudget(id=identity, limits=ExperimentLimits.model_validate(config))
            for identity, config in recorded
        ]
    return WorkspaceSettings(
        environment=settings.environment,
        project=project,
        retention=WorkspaceRetention(
            scripts_hours=settings.script_retention_hours,
            artifacts_hours=settings.artifact_retention_hours,
            execution_payload_hours=settings.execution_payload_hours,
            artifact_cleanup_grace_hours=settings.artifact_cleanup_grace_hours,
            session_seconds=settings.session_lifetime_seconds,
        ),
        execution=WorkspaceExecutionPolicy(
            mode=settings.execution_mode,
            policy_version=SANDBOX_POLICY,
            sandbox_adapter_available=settings.sandbox_backend is not None,
            parallel_limit=settings.execution_parallel,
            agent_queue_limit=settings.execution_agent_queue,
            project_queue_limit=settings.execution_project_queue,
        ),
        budgets=limits,
        budget_status=status,
        budget_editable=editable,
        experiments=experiments,
        evaluation_available=settings.evaluation_adapter is not None,
        telegram_configured=settings.telegram_enabled,
    )
