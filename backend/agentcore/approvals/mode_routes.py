from typing import Annotated

from fastapi import APIRouter, Path

from agentcore.api.errors import ApiError
from agentcore.approvals.modes import mode_view, set_mode
from agentcore.approvals.routes import writable
from agentcore.approvals.schemas import ModeInput, ModeView
from agentcore.db.dependencies import DbSession
from agentcore.gateway.registry import PROJECT_PATTERN
from agentcore.identity.sessions import Authenticated, CsrfProtected

router = APIRouter(prefix="/api/v1/approvals/modes", tags=["approvals"])
Project = Annotated[str, Path(pattern=PROJECT_PATTERN.pattern, max_length=64)]


@router.get("/{project}")
def get_mode(project: Project, actor: Authenticated, db: DbSession) -> ModeView:
    return mode_view(db, actor.user.id, project)


@router.post("/{project}")
def change_mode(project: Project, body: ModeInput, actor: CsrfProtected, db: DbSession) -> ModeView:
    if actor.user.role_name != "admin":
        raise ApiError(403, "forbidden", "You do not have permission.")
    writable(actor, db)
    value = set_mode(db, actor.user.id, project, body.mode)
    db.commit()
    return value
