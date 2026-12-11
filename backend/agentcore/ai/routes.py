from datetime import UTC, datetime
from typing import Annotated, cast
from uuid import UUID

from fastapi import APIRouter, Query, Request, Response
from pydantic import ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert

from agentcore.ai.bridge_provider import (
    AgentBridgeProvider,
    complete,
    expire_job,
    own_bridge,
    own_job,
    permit,
    pulse,
    register,
    report_usage,
    verify_fence,
    view_bridge,
    view_job,
)
from agentcore.ai.budget import settle
from agentcore.ai.contracts import (
    BridgeDeclaration,
    BridgeKey,
    BridgeView,
    ClaimView,
    Complete,
    Fence,
    JobView,
    Role,
    Usage,
    WireModel,
)
from agentcore.ai.models import AgentBridge, RoleAssignment
from agentcore.ai.scopes import (
    BRIDGE_CLAIM,
    BRIDGE_COMPLETE,
    BRIDGE_HEARTBEAT,
    BRIDGE_SCOPES,
    BRIDGE_USAGE,
)
from agentcore.api.errors import ApiError
from agentcore.config import BRIDGE_FILENAME
from agentcore.db.dependencies import DbSession
from agentcore.db.models import Agent, AuditLog
from agentcore.gateway.keys import require_scope
from agentcore.gateway.limits import rate_limit
from agentcore.gateway.registry import create_invitation
from agentcore.gateway.routes import AdminRead, AdminWrite, AgentAuth, InvitationOutput
from agentcore.identity.models import User
from agentcore.patterns.grouping import lock_scope
from agentcore.pipeline.service import authorized_claim, job_claimed, notify_result

router = APIRouter(prefix="/api/v1/ai", tags=["ai-bridge"])
admin_router = APIRouter(prefix="/api/v1/admin/ai", tags=["ai-admin"])
provider = AgentBridgeProvider()


class BridgeInvite(WireModel):
    project: str = Field(min_length=1, max_length=64, pattern=r"^[a-z][a-z0-9-]*$")
    owner_id: UUID | None = None
    roles: list[Role] = Field(min_length=1, max_length=3)
    hours: int = Field(default=24, ge=1, le=168)


class AssignmentInput(WireModel):
    bridge_id: UUID
    role: Role
    assigned: bool = True


class BridgeUpdate(WireModel):
    enabled: bool


class BridgeAvailability(WireModel):
    online: bool
    synthetic_only: bool = True
    production_verified: bool = False


class UsageInput(Fence):
    usage: Usage


class BridgeHistory(WireModel):
    model_config = ConfigDict(extra="forbid", from_attributes=True)

    id: UUID
    action: str
    created_at: datetime


@admin_router.get(
    "/connector-package",
    response_class=Response,
    responses={
        200: {"content": {"application/zip": {"schema": {"type": "string", "format": "binary"}}}},
    },
)
def bridge_archive(actor: AdminRead, request: Request) -> Response:
    archive = request.app.state.settings.ai_bridge_archive
    if not archive.is_file() or archive.stat().st_size > 2 * 1024 * 1024:
        raise ApiError(503, "ai_bridge_package_unavailable", "Bridge package is unavailable.")
    return Response(
        archive.read_bytes(),
        media_type="application/zip",
        headers={
            "Cache-Control": "no-store",
            "Content-Disposition": f'attachment; filename="{BRIDGE_FILENAME}"',
        },
    )


@admin_router.post("/invitations", status_code=201)
def invite_bridge(
    body: BridgeInvite, actor: AdminWrite, db: DbSession, request: Request, response: Response
) -> InvitationOutput:
    permit(request.app.state.settings, body.project)
    owner_id = body.owner_id or actor.user.id
    owner = db.get(User, owner_id)
    if owner is None or not owner.is_active:
        raise ApiError(404, "owner_not_found", "Active owner was not found.")
    if len(set(body.roles)) != len(body.roles):
        raise ApiError(422, "invalid_invitation", "Bridge roles must be distinct.")
    invitation, raw = create_invitation(
        db,
        owner_id=owner_id,
        project_slug=body.project,
        scopes=sorted(BRIDGE_SCOPES | {f"ai:role:{role}" for role in body.roles}),
        hours=body.hours,
    )
    db.add(
        AuditLog(
            actor_id=actor.user.id,
            action="ai.invited",
            details={
                "invitation_id": str(invitation.id),
                "project": body.project,
            },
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


@router.post("/bridges/register")
def register_bridge(
    body: BridgeDeclaration, actor: AgentAuth, db: DbSession, request: Request
) -> BridgeView:
    require_scope(actor, BRIDGE_HEARTBEAT)
    rate_limit(db, subject=str(actor.agent.id), action="bridge_register", maximum=12)
    value = view_bridge(db, register(db, actor, body, request.app.state.settings), actor.agent)
    db.commit()
    return value


@router.post("/bridges/heartbeat")
def heartbeat_bridge(
    body: BridgeKey, actor: AgentAuth, db: DbSession, request: Request
) -> BridgeView:
    require_scope(actor, BRIDGE_HEARTBEAT)
    permit(request.app.state.settings, actor.agent.project_slug or "")
    item = own_bridge(db, actor, body.bridge_id)
    item.last_heartbeat = datetime.now(UTC)
    value = view_bridge(db, item, actor.agent)
    db.commit()
    return value


@router.post("/jobs/claim")
def claim_job(
    body: BridgeKey, actor: AgentAuth, db: DbSession, request: Request, response: Response
) -> ClaimView:
    require_scope(actor, BRIDGE_CLAIM)
    permit(request.app.state.settings, actor.agent.project_slug or "")
    rate_limit(db, subject=str(actor.agent.id), action="bridge_claim", maximum=60)
    owner, project = actor.agent.owner_id, actor.agent.project_slug
    if owner is None or project is None:
        raise ApiError(403, "ai_scope_forbidden", "Bridge lacks a project scope.")
    lock_scope(db, owner, project)
    job = provider.claim(
        db,
        own_bridge(db, actor, body.bridge_id, lock=True),
        actor,
        authorize=lambda item: authorized_claim(db, item, request.app.state.settings),
    )
    if job is not None:
        job_claimed(db, job.pipeline_id, job.role)
    db.commit()
    response.headers["Cache-Control"] = "no-store"
    return ClaimView(job=job)


@router.get("/jobs/{identity}")
def ai_job(identity: UUID, actor: AgentAuth, db: DbSession) -> JobView:
    require_scope(actor, BRIDGE_HEARTBEAT)
    bridge_id = db.scalar(select(AgentBridge.id).where(AgentBridge.agent_id == actor.agent.id))
    if bridge_id is None:
        raise ApiError(404, "ai_bridge_not_found", "Bridge was not found or is unavailable.")
    job = own_job(db, own_bridge(db, actor, bridge_id), actor, identity)
    expire_job(job, datetime.now(UTC))
    settle(db, job)
    value = view_job(job)
    db.commit()
    return value


@router.post("/jobs/{identity}/heartbeat")
def heartbeat_job(identity: UUID, body: Fence, actor: AgentAuth, db: DbSession) -> JobView:
    require_scope(actor, BRIDGE_HEARTBEAT)
    value = pulse(db, own_job(db, own_bridge(db, actor, body.bridge_id), actor, identity), body)
    db.commit()
    return value


@router.post("/jobs/{identity}/complete")
def finish_job(
    identity: UUID,
    body: Complete,
    actor: AgentAuth,
    db: DbSession,
    request: Request,
) -> JobView:
    require_scope(actor, BRIDGE_COMPLETE)
    if body.usage is not None:
        require_scope(actor, BRIDGE_USAGE)
    owner, project = actor.agent.owner_id, actor.agent.project_slug
    if owner is None or project is None:
        raise ApiError(403, "ai_scope_forbidden", "Bridge lacks a project scope.")
    lock_scope(db, owner, project)
    job = own_job(db, own_bridge(db, actor, body.bridge_id), actor, identity)
    verify_fence(job, body)
    if job.status == "running":
        authorized_claim(db, job, request.app.state.settings)
    value = complete(db, job, body)
    notify_result(db, job)
    db.commit()
    return value


@router.post("/jobs/{identity}/usage")
def usage_job(identity: UUID, body: UsageInput, actor: AgentAuth, db: DbSession) -> JobView:
    require_scope(actor, BRIDGE_USAGE)
    job = own_job(db, own_bridge(db, actor, body.bridge_id), actor, identity)
    verify_fence(job, body)
    expire_job(job, datetime.now(UTC))
    settle(db, job)
    if job.status == "running":
        report_usage(job, body.usage)
    value = view_job(job)
    db.commit()
    return value


def scoped_bridge(
    db: DbSession, owner: UUID, identity: UUID, *, lock: bool = False
) -> tuple[AgentBridge, Agent]:
    query = (
        select(AgentBridge, Agent)
        .join(Agent)
        .where(Agent.owner_id == owner, AgentBridge.id == identity)
    )
    if lock:
        query = query.with_for_update(of=AgentBridge)
    row = db.execute(query).one_or_none()
    if row is None:
        raise ApiError(404, "ai_bridge_not_found", "Bridge was not found or is unavailable.")
    return row[0], row[1]


@admin_router.get("/agents")
def agents(
    actor: AdminRead,
    db: DbSession,
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
    offset: Annotated[int, Query(ge=0, le=10_000)] = 0,
    project: Annotated[str | None, Query(min_length=1, max_length=64)] = None,
) -> list[BridgeView]:
    query = select(AgentBridge, Agent).join(Agent).where(Agent.owner_id == actor.user.id)
    if project:
        query = query.where(Agent.project_slug == project)
    rows = db.execute(
        query.order_by(AgentBridge.last_heartbeat.desc(), AgentBridge.id)
        .limit(limit)
        .offset(offset)
    )
    return [view_bridge(db, bridge, agent) for bridge, agent in rows]


@admin_router.get("/agents/{identity}")
def inspect_bridge(identity: UUID, actor: AdminRead, db: DbSession) -> BridgeView:
    bridge, agent = scoped_bridge(db, actor.user.id, identity)
    return view_bridge(db, bridge, agent)


@admin_router.get("/agents/{identity}/history")
def bridge_history(identity: UUID, actor: AdminRead, db: DbSession) -> list[BridgeHistory]:
    scoped_bridge(db, actor.user.id, identity)
    return [
        BridgeHistory.model_validate(item)
        for item in db.scalars(
            select(AuditLog)
            .where(
                AuditLog.actor_id == actor.user.id,
                AuditLog.details["bridge_id"].astext == str(identity),
            )
            .order_by(AuditLog.created_at.desc(), AuditLog.id)
            .limit(50)
        )
    ]


@admin_router.post("/agents/{identity}")
def update_bridge(
    identity: UUID, body: BridgeUpdate, actor: AdminWrite, db: DbSession
) -> BridgeView:
    bridge, agent = scoped_bridge(db, actor.user.id, identity, lock=True)
    if bridge.enabled != body.enabled:
        bridge.enabled = body.enabled
        db.add(
            AuditLog(
                actor_id=actor.user.id,
                action="ai.bridge_changed",
                details={
                    "bridge_id": str(identity),
                    "project": agent.project_slug,
                    "enabled": body.enabled,
                },
            )
        )
    value = view_bridge(db, bridge, agent)
    db.commit()
    return value


@admin_router.get("/assignments")
def assignments(actor: AdminRead, db: DbSession) -> list[AssignmentInput]:
    rows = db.scalars(
        select(RoleAssignment)
        .where(RoleAssignment.owner_id == actor.user.id)
        .order_by(RoleAssignment.project_slug, RoleAssignment.role)
        .limit(100)
    )
    return [AssignmentInput(bridge_id=item.bridge_id, role=cast(Role, item.role)) for item in rows]


@admin_router.post("/assignments")
def assign(body: AssignmentInput, actor: AdminWrite, db: DbSession) -> BridgeView:
    _, agent = scoped_bridge(db, actor.user.id, body.bridge_id)
    if agent.project_slug is None:
        raise ApiError(409, "ai_role_unavailable", "Bridge project is required.")
    lock_scope(db, actor.user.id, agent.project_slug)
    bridge, agent = scoped_bridge(db, actor.user.id, body.bridge_id, lock=True)
    declaration = BridgeDeclaration.model_validate(bridge.declaration)
    if body.role not in declaration.roles or agent.project_slug is None:
        raise ApiError(409, "ai_role_unavailable", "Bridge did not declare this role.")
    key = (actor.user.id, agent.project_slug, body.role)
    old = db.get(RoleAssignment, key)
    previous = str(old.bridge_id) if old else None
    current = previous
    if body.assigned:
        statement = insert(RoleAssignment).values(
            owner_id=key[0], project_slug=key[1], role=key[2], bridge_id=bridge.id
        )
        db.execute(
            statement.on_conflict_do_update(
                index_elements=[
                    RoleAssignment.owner_id,
                    RoleAssignment.project_slug,
                    RoleAssignment.role,
                ],
                set_={"bridge_id": bridge.id},
            )
        )
        current = str(bridge.id)
    elif old is not None and old.bridge_id == bridge.id:
        db.delete(old)
        current = None
    db.add(
        AuditLog(
            actor_id=actor.user.id,
            action="ai.assignment_changed",
            details={
                "bridge_id": str(bridge.id),
                "project": key[1],
                "role": body.role,
                "assigned": body.assigned,
                "previous": previous,
                "new": current,
                "result": "success",
            },
        )
    )
    db.flush()
    value = view_bridge(db, bridge, agent)
    db.commit()
    return value
