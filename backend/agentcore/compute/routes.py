from datetime import UTC, datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response
from fastapi.security import HTTPAuthorizationCredentials
from sqlalchemy import func, select

from agentcore.api.errors import ApiError
from agentcore.compute.contracts import ExecuteInput, ExecutionPage, ExecutionView, Status
from agentcore.compute.models import ToolExecution
from agentcore.compute.service import Caller, submit, view, visible
from agentcore.config import Settings
from agentcore.db.dependencies import DbSession
from agentcore.gateway.keys import authenticate_agent, require_scope
from agentcore.gateway.limits import rate_limit
from agentcore.gateway.routes import BEARER
from agentcore.gateway.usage_models import ModelCall
from agentcore.identity.sessions import authenticated, protect_csrf
from agentcore.jobs.models import Job
from agentcore.jobs.queue import cancel

router = APIRouter(prefix="/api/v1", tags=["compute"])
Bearer = Annotated[HTTPAuthorizationCredentials | None, Depends(BEARER)]


def caller(request: Request, db: DbSession, authorization: Bearer) -> Caller:
    if request.headers.get("authorization") is not None:
        principal = authenticate_agent(db, authorization.credentials if authorization else None)
        require_scope(principal, "tools:execute")
        if principal.agent.owner_id is None or principal.agent.project_slug is None:
            raise ApiError(403, "permission_denied", "Agent has no execution scope.")
        return Caller(
            principal.agent.owner_id,
            principal.agent.project_slug,
            principal.agent.id,
            principal.key.id,
        )
    session = authenticated(request, db)
    if request.method != "GET":
        protect_csrf(request, session)
        if session.user.role_name not in {"admin", "reviewer"}:
            raise ApiError(
                403, "permission_denied", "Execution requires administrator or reviewer access."
            )
    return Caller(session.user.id)


ExecutionCaller = Annotated[Caller, Depends(caller)]


@router.post(
    "/tools/{tool_id}/versions/{version}/execute",
    status_code=202,
    responses={200: {"model": ExecutionView}},
)
def execute(
    tool_id: str,
    version: str,
    body: ExecuteInput,
    scope: ExecutionCaller,
    db: DbSession,
    request: Request,
    response: Response,
) -> ExecutionView:
    settings: Settings = request.app.state.settings
    rate_limit(db, subject=str(scope.agent_id or scope.owner_id), action="execute", maximum=60)
    execution, job, created = submit(db, scope, settings, tool_id, version, body)
    db.commit()
    response.status_code = 202 if created else 200
    response.headers["Location"] = f"/api/v1/executions/{execution.id}"
    response.headers["Cache-Control"] = "no-store"
    return view(execution, job)


@router.get("/executions")
def list_executions(
    scope: ExecutionCaller,
    db: DbSession,
    response: Response,
    status: Status | None = None,
    task_id: UUID | None = None,
    project: Annotated[str | None, Query(max_length=64)] = None,
    tool_id: Annotated[str | None, Query(max_length=64)] = None,
    version: Annotated[str | None, Query(max_length=64)] = None,
    source: Literal["agent", "playground"] | None = None,
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
    offset: Annotated[int, Query(ge=0, le=100_000)] = 0,
) -> ExecutionPage:
    response.headers["Cache-Control"] = "no-store"
    query = visible(db, scope)
    for field, value in (
        (Job.status, status),
        (ToolExecution.task_id, task_id),
        (ToolExecution.project_slug, project),
        (ToolExecution.tool_id, tool_id),
        (ToolExecution.version, version),
        (ToolExecution.source, source),
    ):
        if value is not None:
            query = query.where(field == value)
    total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
    rows = db.execute(
        query.order_by(ToolExecution.created_at.desc(), ToolExecution.id)
        .limit(limit)
        .offset(offset)
    )
    return ExecutionPage(total=total, items=[view(execution, job) for execution, job in rows])


def find_execution(db, scope, execution_id, *, locked: bool = False):
    query = visible(db, scope).where(ToolExecution.id == execution_id)
    if locked:
        query = query.with_for_update(of=Job)
    row = db.execute(query).one_or_none()
    if row is None:
        raise ApiError(404, "execution_not_found", "Execution was not found.")
    return row


@router.get("/executions/{execution_id}")
def get_execution(
    execution_id: UUID, scope: ExecutionCaller, db: DbSession, response: Response
) -> ExecutionView:
    response.headers["Cache-Control"] = "no-store"
    execution, job = find_execution(db, scope, execution_id)
    record = view(execution, job)
    if execution.agent_id is not None:
        related = db.scalars(
            select(ModelCall.id)
            .where(
                ModelCall.agent_id == execution.agent_id,
                ModelCall.project_slug == execution.project_slug,
                ModelCall.task_id == execution.task_id,
            )
            .order_by(ModelCall.occurred_at.desc(), ModelCall.id)
            .limit(50)
        )
        record.related_model_call_ids = list(related) or None
    return record


@router.post("/executions/{execution_id}/cancel")
def cancel_execution(
    execution_id: UUID, scope: ExecutionCaller, db: DbSession, response: Response
) -> ExecutionView:
    execution, job = find_execution(db, scope, execution_id, locked=True)
    if job.status != "cancelled":
        if not cancel(db, job.id):
            raise ApiError(409, "execution_finished", "Execution has already finished.")
        execution.finished_at = datetime.now(UTC)
        execution.error_code = "cancelled"
    db.commit()
    response.headers["Cache-Control"] = "no-store"
    return view(execution, job)
