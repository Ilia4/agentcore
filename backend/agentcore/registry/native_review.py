"""Explicit, digest-bound synthetic review through an assigned M09 Bridge."""

from typing import Literal
from uuid import UUID

from connector.common.skill_tree import content_id
from fastapi import Request
from pydantic import Field
from sqlalchemy import select

from agentcore.ai.bridge_provider import own_bridge, permit
from agentcore.ai.contracts import WireModel
from agentcore.ai.models import RoleAssignment
from agentcore.ai.scopes import BRIDGE_CLAIM, BRIDGE_COMPLETE
from agentcore.api.errors import ApiError
from agentcore.db.dependencies import DbSession
from agentcore.db.models import Agent
from agentcore.gateway.keys import require_scope
from agentcore.gateway.routes import AdminWrite, AgentAuth
from agentcore.registry.models import SkillPackage
from agentcore.registry.native import NativeSubmission
from agentcore.registry.native_security import screening

from .exchange_routes import router


class Analysis(WireModel):
    purpose: Literal["summary", "conversion", "validation", "extraction", "other"]
    audience: Literal["general", "specialized"]
    quality: Literal["good", "revise", "reject"]
    benefit: Literal["likely", "limited", "unknown"]
    improvement: Literal["none", "examples", "generalize", "documentation", "simplify"]
    permissions: Literal["none", "required", "unknown"]
    dependencies: Literal["none", "required", "unknown"]


def verified_files(package: SkillPackage, item: NativeSubmission) -> dict[str, str]:
    files = package.files
    actual = content_id({k: v.encode() for k, v in files.items()})
    if actual != item.digest or actual != package.digest or screening(files) != "quarantined":
        raise ApiError(409, "native_review_blocked", "Package requires security review.")
    return files


@router.post("/review/{identity}/request")
def request_review(identity: UUID, admin: AdminWrite, db: DbSession, request: Request) -> dict:
    item = db.scalar(
        select(NativeSubmission)
        .join(Agent)
        .where(NativeSubmission.id == identity, Agent.owner_id == admin.user.id)
        .with_for_update()
    )
    if not item or item.status != "quarantined":
        raise ApiError(409, "review_unavailable", "Select a quarantined package.")
    agent = db.get_one(Agent, item.agent_id)
    permit(request.app.state.settings, agent.project_slug or "")
    verified_files(db.get_one(SkillPackage, item.package_id), item)
    item.status = "awaiting_review"
    db.commit()
    return {"status": "awaiting_review"}


@router.post("/review/{bridge_id}/next")
def next_review(bridge_id: UUID, actor: AgentAuth, db: DbSession, request: Request) -> dict:
    authorize_review(bridge_id, actor, db, request, BRIDGE_CLAIM)
    row = db.execute(
        select(NativeSubmission, SkillPackage)
        .join(Agent, Agent.id == NativeSubmission.agent_id)
        .join(SkillPackage, SkillPackage.id == NativeSubmission.package_id)
        .where(
            Agent.owner_id == actor.agent.owner_id,
            Agent.project_slug == actor.agent.project_slug,
            Agent.status == "active",
            NativeSubmission.status == "awaiting_review",
        )
        .order_by(NativeSubmission.created_at)
        .limit(1)
    ).first()
    if not row:
        return {"job": None}
    item, package = row
    files = verified_files(package, item)
    return {
        "job": {
            "id": item.id,
            "digest": item.digest,
            "files": files,
            "synthetic": True,
            "schema": Analysis.model_json_schema(),
        }
    }


def authorize_review(
    bridge_id: UUID, actor: AgentAuth, db: DbSession, request: Request, scope: str
) -> None:
    require_scope(actor, scope)
    require_scope(actor, "ai:role:reviewer")
    project = actor.agent.project_slug or ""
    permit(request.app.state.settings, project)
    bridge = own_bridge(db, actor, bridge_id, lock=True)
    role = db.get(RoleAssignment, (actor.agent.owner_id, project, "reviewer"))
    roles = bridge.declaration.get("roles")
    if (
        not role
        or role.bridge_id != bridge.id
        or not isinstance(roles, list)
        or "reviewer" not in roles
    ):
        raise ApiError(403, "review_unassigned", "Assigned reviewer required.")


class Assessment(Analysis):
    digest: str = Field(pattern="^[a-f0-9]{64}$")


@router.post("/review/{bridge_id}/{identity}/complete")
def finish_review(
    bridge_id: UUID,
    identity: UUID,
    body: Assessment,
    actor: AgentAuth,
    db: DbSession,
    request: Request,
) -> dict:
    authorize_review(bridge_id, actor, db, request, BRIDGE_COMPLETE)
    item = db.scalar(
        select(NativeSubmission)
        .join(Agent)
        .where(
            Agent.owner_id == actor.agent.owner_id,
            Agent.project_slug == actor.agent.project_slug,
            Agent.status == "active",
            NativeSubmission.id == identity,
            NativeSubmission.digest == body.digest,
            NativeSubmission.status == "awaiting_review",
        )
        .with_for_update()
    )
    if not item:
        raise ApiError(409, "review_unavailable", "Review is no longer current.")
    verified_files(db.get_one(SkillPackage, item.package_id), item)
    item.analysis = {**body.model_dump(mode="json"), "bridge_id": str(bridge_id)}
    item.status = disposition(body)
    db.commit()
    return {"status": item.status}


def disposition(body: Analysis) -> str:
    if body.permissions != "none" or body.dependencies != "none" or body.quality == "reject":
        return "blocked_review"
    if body.audience == "specialized" or body.quality == "revise":
        return "suggest_build"
    return "awaiting_tests"
