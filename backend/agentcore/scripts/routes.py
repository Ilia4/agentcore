from datetime import UTC, date, datetime, time, timedelta
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response
from fastapi.security import HTTPAuthorizationCredentials
from pydantic import BaseModel, ConfigDict
from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError

from agentcore.api.errors import ApiError
from agentcore.config import Settings
from agentcore.db.dependencies import DbSession
from agentcore.db.models import Agent, ModelCall
from agentcore.gateway.keys import authenticate_agent, require_scope
from agentcore.gateway.limits import rate_limit
from agentcore.gateway.routes import BEARER, AgentAuth
from agentcore.identity.sessions import CsrfProtected, authenticated
from agentcore.scripts.models import Script, ScriptRun
from agentcore.scripts.retention import erase_script
from agentcore.scripts.service import Submission, agent_scripts, submit

router = APIRouter(prefix="/api/v1/scripts", tags=["scripts"])
Bearer = Annotated[HTTPAuthorizationCredentials | None, Depends(BEARER)]


class ScriptSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    name: str
    description: str
    language: str
    sha256: str
    source: str
    permission: str
    provenance_ref: UUID
    agent_id: UUID
    project_slug: str
    created_at: datetime
    expires_at: datetime
    review_status: str
    scanner_version: str


class ScriptDetail(ScriptSummary):
    code: str


class CatalogItem(ScriptSummary):
    agent_name: str
    run_count: int


class ScriptPage(BaseModel):
    items: list[CatalogItem]
    total: int
    total_runs: int


class RunView(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    occurred_at: datetime
    execution_status: str
    result_status: str
    source: str
    duration_ms: int | None
    retries: int | None
    input_type: str | None
    output_type: str | None
    error_code: str | None
    task_id: UUID | None
    model_call_id: str | None = None
    model: str | None = None
    total_tokens: int | None = None
    usage_status: str | None = None


class RunPage(BaseModel):
    items: list[RunView]
    total: int


def visible_scripts(request: Request, db: DbSession, bearer: Bearer):
    if request.headers.get("authorization") is not None:
        principal = authenticate_agent(db, bearer.credentials if bearer else None)
        require_scope(principal, "scripts:submit")
        return (
            *agent_scripts(principal.agent),
            Script.expires_at > func.now(),
            Script.review_status == "passed",
        )
    user = authenticated(request, db).user
    return (
        Script.owner_id == user.id,
        Script.expires_at > func.now(),
        Script.review_status == "passed",
    )


VisibleScripts = Annotated[tuple, Depends(visible_scripts)]


@router.post("", status_code=201, responses={200: {"model": ScriptSummary}})
def upload_script(
    body: Submission, principal: AgentAuth, db: DbSession, request: Request, response: Response
) -> ScriptSummary:
    require_scope(principal, "scripts:submit")
    rate_limit(db, subject=str(principal.agent.id), action="scripts", maximum=30)
    settings: Settings = request.app.state.settings
    script, created = submit(db, principal.agent, body, settings.script_retention_hours)
    db.commit()
    response.status_code = 201 if created else 200
    response.headers["Cache-Control"] = "no-store"
    response.headers["Location"] = f"/api/v1/scripts/{script.id}"
    return ScriptSummary.model_validate(script)


@router.get("")
def list_scripts(
    visibility: VisibleScripts,
    db: DbSession,
    response: Response,
    q: Annotated[str, Query(max_length=100)] = "",
    agent_id: UUID | None = None,
    project: Annotated[str | None, Query(max_length=64)] = None,
    language: Literal["python"] | None = None,
    status: Literal["passed", "pending"] | None = None,
    execution_status: Literal["succeeded", "failed", "none"] | None = None,
    source: Literal["manual", "wrapper", "synthetic"] | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    sort: Literal["newest", "oldest", "name", "runs"] = "newest",
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0, le=1_000_000)] = 0,
) -> ScriptPage:
    response.headers["Cache-Control"] = "no-store"
    if (date_from and date_to and date_from > date_to) or date_to == date.max:
        raise ApiError(422, "invalid_dates", "Date range is invalid.")
    filters = list(visibility)
    for column, value in (
        (Script.agent_id, agent_id),
        (Script.project_slug, project),
        (Script.language, language),
        (Script.review_status, status),
        (Script.source, source),
    ):
        if value is not None:
            filters.append(column == value)
    if q.strip():
        filters.append(
            or_(
                Script.name.icontains(q.strip(), autoescape=True),
                Script.description.icontains(q.strip(), autoescape=True),
            )
        )
    if execution_status is not None:
        runs = select(ScriptRun.id).where(ScriptRun.script_id == Script.id)
        if execution_status == "none":
            filters.append(~runs.exists())
        else:
            filters.append(runs.where(ScriptRun.execution_status == execution_status).exists())
    if date_from:
        filters.append(Script.created_at >= datetime.combine(date_from, time.min, tzinfo=UTC))
    if date_to:
        filters.append(
            Script.created_at < datetime.combine(date_to + timedelta(days=1), time.min, tzinfo=UTC)
        )
    ids = select(Script.id).where(*filters)
    total = db.scalar(select(func.count()).select_from(ids.subquery())) or 0
    total_runs = (
        db.scalar(select(func.count()).select_from(ScriptRun).where(ScriptRun.script_id.in_(ids)))
        or 0
    )
    run_count = (
        select(func.count())
        .where(ScriptRun.script_id == Script.id)
        .correlate(Script)
        .scalar_subquery()
    )
    order = {
        "newest": Script.created_at.desc(),
        "oldest": Script.created_at.asc(),
        "name": func.lower(Script.name).asc(),
        "runs": run_count.desc(),
    }[sort]
    rows = db.execute(
        select(Script, Agent.name, run_count)
        .join(Agent, Agent.id == Script.agent_id)
        .where(*filters)
        .order_by(order, Script.id)
        .limit(limit)
        .offset(offset)
    )
    return ScriptPage(
        items=[
            CatalogItem(
                **ScriptSummary.model_validate(script).model_dump(),
                agent_name=name,
                run_count=count,
            )
            for script, name, count in rows
        ],
        total=total,
        total_runs=total_runs,
    )


@router.get("/{script_id}")
def get_script(
    script_id: UUID, visibility: VisibleScripts, db: DbSession, response: Response
) -> ScriptDetail:
    response.headers["Cache-Control"] = "no-store"
    script = db.scalar(select(Script).where(Script.id == script_id, *visibility))
    if script is None:
        raise ApiError(404, "script_not_found", "Script was not found.")
    return ScriptDetail.model_validate(script)


@router.get("/{script_id}/runs")
def get_runs(
    script_id: UUID,
    visibility: VisibleScripts,
    db: DbSession,
    response: Response,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
    offset: Annotated[int, Query(ge=0, le=1_000_000)] = 0,
) -> RunPage:
    response.headers["Cache-Control"] = "no-store"
    if db.scalar(select(Script.id).where(Script.id == script_id, *visibility)) is None:
        raise ApiError(404, "script_not_found", "Script was not found.")
    total = (
        db.scalar(
            select(func.count()).select_from(ScriptRun).where(ScriptRun.script_id == script_id)
        )
        or 0
    )
    rows = db.execute(
        select(ScriptRun, ModelCall)
        .outerjoin(ModelCall, ModelCall.id == ScriptRun.model_call_row_id)
        .where(ScriptRun.script_id == script_id)
        .order_by(ScriptRun.occurred_at.desc(), ScriptRun.id)
        .limit(limit)
        .offset(offset)
    )
    items = []
    for run, call in rows:
        item = RunView.model_validate(run)
        if call is not None:
            item.model_call_id = call.model_call_id
            item.model = call.model
            item.total_tokens = call.total_tokens
            item.usage_status = call.usage_status
        items.append(item)
    return RunPage(items=items, total=total)


@router.delete("/{script_id}", status_code=204)
def remove_script(script_id: UUID, principal: CsrfProtected, db: DbSession) -> None:
    script = db.scalar(
        select(Script)
        .where(Script.id == script_id, Script.owner_id == principal.user.id)
        .with_for_update()
    )
    if script is None:
        raise ApiError(404, "script_not_found", "Script was not found.")
    try:
        erase_script(db, script, actor_id=principal.user.id)
        db.commit()
    except IntegrityError as error:
        if getattr(error.orig, "sqlstate", None) != "23503":
            raise
        raise ApiError(409, "script_referenced", "Script has active references.") from None
