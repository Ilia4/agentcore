from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Request, Response
from fastapi.security import HTTPAuthorizationCredentials
from pydantic import BaseModel, ConfigDict
from sqlalchemy import func, select

from agentcore.api.errors import ApiError
from agentcore.config import Settings
from agentcore.db.dependencies import DbSession
from agentcore.gateway.keys import authenticate_agent, require_scope
from agentcore.gateway.limits import rate_limit
from agentcore.gateway.routes import BEARER, AgentAuth
from agentcore.identity.sessions import authenticated
from agentcore.scripts.models import Script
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


class ScriptPage(BaseModel):
    items: list[ScriptSummary]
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
def list_scripts(visibility: VisibleScripts, db: DbSession, response: Response) -> ScriptPage:
    response.headers["Cache-Control"] = "no-store"
    total = db.scalar(select(func.count()).select_from(Script).where(*visibility)) or 0
    scripts = db.scalars(
        select(Script).where(*visibility).order_by(Script.created_at.desc(), Script.id).limit(50)
    )
    return ScriptPage(
        total=total, items=[ScriptSummary.model_validate(script) for script in scripts]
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
