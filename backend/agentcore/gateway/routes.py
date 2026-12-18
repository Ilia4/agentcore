from datetime import UTC, datetime
from hashlib import sha256
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Request, Response
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select

from agentcore.api.errors import ApiError
from agentcore.config import CONNECTOR_FILENAME
from agentcore.db.dependencies import DbSession
from agentcore.db.models import Agent, AuditLog
from agentcore.gateway.events import (
    EventContract,
    ModelUsageEvent,
    ScriptCompletedEvent,
    SessionUsageEvent,
    store_event,
)
from agentcore.gateway.keys import (
    AgentPrincipal,
    authenticate_agent,
    issue_key,
    require_scope,
    revoke_all,
    revoke_key,
    rotate_key,
)
from agentcore.gateway.limits import rate_limit
from agentcore.gateway.models import AgentKey, Invitation
from agentcore.gateway.monitoring import (
    AgentMonitoring,
    ConnectionMetadata,
    LegacyHeartbeat,
    record_connection,
    summarize_connection,
)
from agentcore.gateway.registry import create_invitation, redeem_invitation
from agentcore.gateway.usage import store_usage
from agentcore.identity.models import User
from agentcore.identity.sessions import Authenticated, CsrfProtected, Principal
from agentcore.scripts.service import record_run, referenced_script

router = APIRouter(prefix="/api/v1", tags=["agents"])
BEARER = HTTPBearer(auto_error=False)


class InvitationInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    project_slug: str = Field(min_length=1, max_length=64, pattern=r"^[a-z][a-z0-9-]*$")
    owner_id: UUID | None = None
    scopes: list[
        Literal["tools:search", "tools:execute", "scripts:submit", "events:write", "skills:submit"]
    ] = Field(min_length=1, max_length=5)
    hours: int = Field(default=24, ge=1, le=168)


class InvitationOutput(BaseModel):
    id: UUID
    token: str
    expires_at: datetime
    project_slug: str
    scopes: list[str]


class ActiveOwner(BaseModel):
    id: UUID
    username: str


class EnrollInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    invitation_token: str = Field(min_length=43, max_length=43)
    name: str = Field(min_length=1, max_length=128)
    runtime: Literal["hermes", "openclaw", "other"]
    runtime_version: str | None = Field(default=None, max_length=80)
    model_name: str | None = Field(default=None, max_length=128)
    capabilities: list[str] = Field(default_factory=list, max_length=20)


class KeyOutput(BaseModel):
    id: UUID
    token: str
    expires_at: datetime
    scopes: list[str]


class AgentView(BaseModel):
    id: UUID
    name: str
    runtime: str
    runtime_version: str | None
    model_name: str | None
    owner_id: UUID | None
    project_slug: str | None
    capabilities: list[str]
    status: str
    created_at: datetime
    last_activity_at: datetime | None
    last_heartbeat_at: datetime | None


class EnrollOutput(BaseModel):
    agent: AgentView
    key: KeyOutput


class AgentPage(BaseModel):
    items: list[AgentView]
    total: int
    limit: int
    offset: int


class AgentStatusInput(BaseModel):
    status: Literal["active", "disabled", "revoked"]


class KeyMetadata(BaseModel):
    id: UUID
    scopes: list[str]
    created_at: datetime
    expires_at: datetime
    revoked_at: datetime | None


class KeyPage(BaseModel):
    items: list[KeyMetadata]
    total: int
    limit: int
    offset: int


class EventAccepted(BaseModel):
    id: UUID
    event_id: UUID
    duplicate: bool
    received_at: datetime
    usage_duplicate: bool | None = None


def _view(agent: Agent) -> AgentView:
    return AgentView.model_validate(agent, from_attributes=True)


def _admin_read(principal: Authenticated) -> Principal:
    if principal.user.role_name != "admin":
        raise ApiError(403, "forbidden", "Administrator permission required.")
    return principal


def _admin_write(principal: CsrfProtected) -> Principal:
    if principal.user.role_name != "admin":
        raise ApiError(403, "forbidden", "Administrator permission required.")
    return principal


AdminRead = Annotated[Principal, Depends(_admin_read)]
AdminWrite = Annotated[Principal, Depends(_admin_write)]


def managed_agent(db: DbSession, actor: Principal, identity: UUID) -> Agent:
    agent = db.get(Agent, identity)
    if agent is None or (not actor.user.is_platform_owner and agent.owner_id != actor.user.id):
        raise ApiError(404, "agent_not_found", "Agent was not found.")
    return agent


@router.get("/admin/agent-owners")
def agent_owners(admin: AdminRead, db: DbSession, response: Response) -> list[ActiveOwner]:
    response.headers["Cache-Control"] = "no-store"
    query = select(User.id, User.username).where(User.is_active.is_(True))
    if not admin.user.is_platform_owner:
        query = query.where(User.id == admin.user.id)
    users = db.execute(query.order_by(User.username).limit(100))
    return [ActiveOwner(id=user.id, username=user.username) for user in users]


@router.get(
    "/admin/connector-package",
    response_class=Response,
    responses={
        200: {"content": {"application/zip": {"schema": {"type": "string", "format": "binary"}}}}
    },
)
def connector_package(admin: AdminRead, request: Request) -> Response:
    archive = request.app.state.settings.connector_archive
    try:
        with archive.open("rb") as stream:
            data = stream.read(1024 * 1024 + 1)
            if not data.startswith(b"PK\x03\x04") or len(data) > 1024 * 1024:
                raise OSError
    except OSError:
        raise ApiError(
            503, "connector_package_unavailable", "Connector package is unavailable."
        ) from None
    return Response(
        data,
        media_type="application/zip",
        headers={
            "Cache-Control": "no-store",
            "Content-Disposition": f'attachment; filename="{CONNECTOR_FILENAME}"',
            "X-Connector-SHA256": sha256(data).hexdigest(),
        },
    )


def agent_auth(
    db: DbSession,
    authorization: Annotated[HTTPAuthorizationCredentials | None, Depends(BEARER)],
) -> AgentPrincipal:
    token = authorization.credentials if authorization else None
    return authenticate_agent(db, token)


AgentAuth = Annotated[AgentPrincipal, Depends(agent_auth)]


@router.post("/admin/agent-invitations", status_code=201)
def invite(
    body: InvitationInput, admin: AdminWrite, db: DbSession, response: Response
) -> InvitationOutput:
    owner_id = body.owner_id or admin.user.id
    if owner_id != admin.user.id and not admin.user.is_platform_owner:
        raise ApiError(404, "owner_not_found", "Active owner was not found.")
    owner = db.get(User, owner_id)
    if owner is None or not owner.is_active:
        raise ApiError(404, "owner_not_found", "Active owner was not found.")
    try:
        invitation, raw = create_invitation(
            db,
            owner_id=owner_id,
            project_slug=body.project_slug,
            scopes=list(body.scopes),
            hours=body.hours,
        )
    except ValueError:
        raise ApiError(422, "invalid_invitation", "Invitation configuration is invalid.") from None
    db.add(
        AuditLog(
            actor_id=admin.user.id,
            action="agent.invited",
            details={"invitation_id": str(invitation.id), "project": invitation.project_slug},
        )
    )
    db.commit()
    response.headers["Cache-Control"] = "no-store"
    return InvitationOutput(
        id=invitation.id,
        token=raw,
        expires_at=invitation.expires_at,
        project_slug=invitation.project_slug,
        scopes=invitation.scopes,
    )


@router.post("/agents/enroll", status_code=201)
def enroll(body: EnrollInput, db: DbSession, response: Response) -> EnrollOutput:
    rate_limit(db, subject="anonymous", action="enroll", maximum=30)
    if any(len(capability) > 64 or not capability.isascii() for capability in body.capabilities):
        raise ApiError(422, "invalid_capabilities", "Capabilities must be short ASCII identifiers.")
    agent = redeem_invitation(
        db,
        token=body.invitation_token,
        name=body.name,
        runtime=body.runtime,
        runtime_version=body.runtime_version,
        model_name=body.model_name,
        capabilities=body.capabilities,
    )
    # The newly consumed invitation is the sole source of enrollment permissions.
    invitation = db.scalar(select(Invitation).where(Invitation.agent_id == agent.id))
    assert invitation is not None
    key, raw = issue_key(db, agent=agent, scopes=invitation.scopes)
    db.add(
        AuditLog(
            actor_id=agent.owner_id,
            action="agent.enrolled",
            details={"agent_id": str(agent.id), "project": agent.project_slug},
        )
    )
    db.commit()
    response.headers["Cache-Control"] = "no-store"
    return EnrollOutput(
        agent=_view(agent),
        key=KeyOutput(id=key.id, token=raw, expires_at=key.expires_at, scopes=key.scopes),
    )


@router.get("/agents/me")
def me(principal: AgentAuth, response: Response) -> AgentView:
    response.headers["Cache-Control"] = "no-store"
    return _view(principal.agent)


@router.post("/agents/heartbeat")
def heartbeat(
    principal: AgentAuth,
    db: DbSession,
    metadata: ConnectionMetadata | LegacyHeartbeat | None = None,
) -> AgentView:
    rate_limit(db, subject=str(principal.agent.id), action="heartbeat", maximum=60)
    now = datetime.now(UTC)
    principal.agent.last_heartbeat_at = now
    principal.agent.last_activity_at = principal.agent.last_heartbeat_at
    if isinstance(metadata, ConnectionMetadata):
        record_connection(db, principal.agent.id, metadata, now)
    db.commit()
    return _view(principal.agent)


@router.post("/events", status_code=201, responses={200: {"model": EventAccepted}})
def ingest_event(
    body: EventContract, principal: AgentAuth, db: DbSession, response: Response
) -> EventAccepted:
    require_scope(principal, "events:write")
    rate_limit(db, subject=str(principal.agent.id), action="events", maximum=120)
    script = None
    if isinstance(body, ScriptCompletedEvent) and body.payload.script_ref is not None:
        require_scope(principal, "scripts:submit")
        db.execute(select(Agent.id).where(Agent.id == principal.agent.id).with_for_update())
        script = referenced_script(db, principal.agent, body)
    stored, inserted = store_event(db, agent=principal.agent, event=body)
    if inserted and script is not None and isinstance(body, ScriptCompletedEvent):
        record_run(db, script, stored, body)
    usage_duplicate = None
    if isinstance(body, (ModelUsageEvent, SessionUsageEvent)):
        usage_duplicate = not store_usage(db, agent=principal.agent, event=body, row=stored)
    db.commit()
    response.status_code = 201 if inserted else 200
    return EventAccepted(
        id=stored.id,
        event_id=stored.event_id,
        duplicate=not inserted,
        received_at=stored.received_at,
        usage_duplicate=usage_duplicate,
    )


@router.get("/admin/agents")
def list_agents(
    admin: AdminRead,
    db: DbSession,
    response: Response,
    limit: int = 50,
    offset: int = 0,
    project: str | None = None,
) -> AgentPage:
    response.headers["Cache-Control"] = "no-store"
    if not 1 <= limit <= 100 or offset < 0:
        raise ApiError(422, "invalid_page", "Pagination is invalid.")
    query = select(Agent)
    if not admin.user.is_platform_owner:
        query = query.where(Agent.owner_id == admin.user.id)
    if project is not None:
        query = query.where(Agent.project_slug == project)
    total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
    rows = db.scalars(query.order_by(Agent.created_at, Agent.id).limit(limit).offset(offset)).all()
    return AgentPage(
        items=[_view(agent) for agent in rows], total=total, limit=limit, offset=offset
    )


@router.get("/admin/agents/{agent_id}")
def get_agent(agent_id: UUID, admin: AdminRead, db: DbSession, response: Response) -> AgentView:
    response.headers["Cache-Control"] = "no-store"
    return _view(managed_agent(db, admin, agent_id))


@router.get("/admin/agents/{agent_id}/keys")
def list_keys(
    agent_id: UUID,
    admin: AdminRead,
    db: DbSession,
    response: Response,
    limit: int = 50,
    offset: int = 0,
) -> KeyPage:
    response.headers["Cache-Control"] = "no-store"
    if not 1 <= limit <= 100 or offset < 0:
        raise ApiError(422, "invalid_page", "Pagination is invalid.")
    managed_agent(db, admin, agent_id)
    query = select(AgentKey).where(AgentKey.agent_id == agent_id)
    total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
    keys = db.scalars(query.order_by(AgentKey.created_at, AgentKey.id).limit(limit).offset(offset))
    return KeyPage(
        items=[KeyMetadata.model_validate(key, from_attributes=True) for key in keys],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get("/admin/agents/{agent_id}/monitoring")
def agent_monitoring(
    agent_id: UUID, admin: AdminRead, db: DbSession, response: Response
) -> AgentMonitoring:
    response.headers["Cache-Control"] = "no-store"
    managed_agent(db, admin, agent_id)
    return summarize_connection(db, agent_id, datetime.now(UTC))


@router.patch("/admin/agents/{agent_id}/status")
def set_status(
    agent_id: UUID, body: AgentStatusInput, admin: AdminWrite, db: DbSession
) -> AgentView:
    agent = managed_agent(db, admin, agent_id)
    if agent.status == "revoked" and body.status != "revoked":
        raise ApiError(409, "agent_revoked", "A revoked agent cannot be reactivated.")
    previous = agent.status
    agent.status = body.status
    if body.status == "revoked":
        revoke_all(db, agent=agent)
    db.add(
        AuditLog(
            actor_id=admin.user.id,
            action="agent.status_changed",
            details={
                "agent_id": str(agent.id),
                "status": body.status,
                "previous_status": previous,
                "result": "success",
            },
        )
    )
    db.commit()
    return _view(agent)


@router.post("/admin/agents/{agent_id}/keys/{key_id}/rotate")
def rotate(
    agent_id: UUID, key_id: UUID, admin: AdminWrite, db: DbSession, response: Response
) -> KeyOutput:
    agent = managed_agent(db, admin, agent_id)
    key, raw = rotate_key(db, agent=agent, key_id=key_id)
    db.add(
        AuditLog(
            actor_id=admin.user.id,
            action="agent.key_rotated",
            details={"agent_id": str(agent.id), "key_id": str(key.id)},
        )
    )
    db.commit()
    response.headers["Cache-Control"] = "no-store"
    return KeyOutput(id=key.id, token=raw, expires_at=key.expires_at, scopes=key.scopes)


@router.delete("/admin/agents/{agent_id}/keys/{key_id}", status_code=204)
def revoke(agent_id: UUID, key_id: UUID, admin: AdminWrite, db: DbSession) -> None:
    agent = managed_agent(db, admin, agent_id)
    revoke_key(db, agent=agent, key_id=key_id)
    db.add(
        AuditLog(
            actor_id=admin.user.id,
            action="agent.key_revoked",
            details={"agent_id": str(agent.id), "key_id": str(key_id)},
        )
    )
    db.commit()
