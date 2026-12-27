"""Explicit, digest-bound synthetic review through an assigned M09 Bridge."""

from datetime import UTC, datetime, timedelta
from typing import Literal
from uuid import UUID, uuid4

from connector.common.http import ConnectorError
from connector.common.native_package import package_files
from connector.common.skill_header import document
from connector.common.skill_tree import checksums, content_id
from fastapi import Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, or_, select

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
    return claim_native(bridge_id, actor, db, "awaiting_review")


def claim_native(bridge_id: UUID, actor: AgentAuth, db: DbSession, state: str) -> dict:
    row = db.execute(
        select(NativeSubmission, SkillPackage)
        .join(Agent, Agent.id == NativeSubmission.agent_id)
        .join(SkillPackage, SkillPackage.id == NativeSubmission.package_id)
        .where(
            Agent.owner_id == actor.agent.owner_id,
            Agent.project_slug == actor.agent.project_slug,
            Agent.status == "active",
            NativeSubmission.status == state,
            NativeSubmission.agent_id != actor.agent.id,
            or_(
                NativeSubmission.builder_agent.is_(None),
                NativeSubmission.builder_agent != actor.agent.id,
            ),
            or_(NativeSubmission.claim_until.is_(None), NativeSubmission.claim_until <= func.now()),
        )
        .order_by(NativeSubmission.created_at)
        .limit(1)
        .with_for_update(of=NativeSubmission, skip_locked=True)
    ).first()
    if not row:
        return {"job": None}
    item, package = row
    if (
        state == "awaiting_build"
        and item.analysis
        and item.analysis.get("bridge_id") == str(bridge_id)
    ):
        return {"job": None}
    files = verified_files(package, item)
    item.review_claim = uuid4()
    item.claim_until = datetime.now(UTC) + timedelta(seconds=100)
    item.claimed_by = bridge_id
    task = {
        "job": {
            "name": item.slug,
            "claim": item.review_claim,
            "id": item.id,
            "digest": item.digest,
            "files": files,
            "synthetic": True,
            "schema": (Analysis if state == "awaiting_review" else Improvement).model_json_schema(),
        }
    }

    db.commit()
    return task


def authorize_review(
    bridge_id: UUID,
    actor: AgentAuth,
    db: DbSession,
    request: Request,
    scope: str,
    position: str = "reviewer",
) -> None:
    require_scope(actor, scope)
    require_scope(actor, f"ai:role:{position}")
    project = actor.agent.project_slug or ""
    permit(request.app.state.settings, project)
    bridge = own_bridge(db, actor, bridge_id, lock=True)
    role = db.get(RoleAssignment, (actor.agent.owner_id, project, position))
    roles = bridge.declaration.get("roles")
    if (
        not role
        or role.bridge_id != bridge.id
        or not isinstance(roles, list)
        or position not in roles
    ):
        raise ApiError(403, "review_unassigned", "Assigned reviewer required.")


class Assessment(Analysis):
    claim: UUID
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
            NativeSubmission.review_claim == body.claim,
            NativeSubmission.claimed_by == bridge_id,
            NativeSubmission.claim_until > func.now(),
            NativeSubmission.agent_id != actor.agent.id,
            or_(
                NativeSubmission.builder_agent.is_(None),
                NativeSubmission.builder_agent != actor.agent.id,
            ),
            NativeSubmission.status == "awaiting_review",
        )
        .with_for_update()
    )
    if not item:
        raise ApiError(409, "review_unavailable", "Review is no longer current.")
    verified_files(db.get_one(SkillPackage, item.package_id), item)
    item.analysis = {**body.model_dump(mode="json", exclude={"claim"}), "bridge_id": str(bridge_id)}
    item.status = disposition(body)
    item.review_claim = None
    item.claim_until = None
    item.claimed_by = None
    if item.status == "suggest_build" and not item.parent_id:
        item.status = "awaiting_build"
    if item.status == "awaiting_tests":
        from .native_publication import record_tests

        record_tests(db, item)

    db.commit()
    return {"status": item.status}


def disposition(body: Analysis) -> str:
    if body.permissions != "none" or body.dependencies != "none" or body.quality == "reject":
        return "blocked_review"
    if body.audience == "specialized" or body.quality == "revise":
        return "suggest_build"
    return "awaiting_tests"


class Improvement(BaseModel):
    model_config = ConfigDict(extra="forbid")
    markdown: str = Field(min_length=10, max_length=4096)


class CompletedBuild(Improvement):
    claim: UUID
    digest: str = Field(pattern="^[0-9a-f]{64}$")


@router.post("/build/{bridge_id}/next")
def next_build(bridge_id: UUID, actor: AgentAuth, db: DbSession, request: Request) -> dict:
    authorize_review(bridge_id, actor, db, request, BRIDGE_CLAIM, "builder")
    return claim_native(bridge_id, actor, db, "awaiting_build")


@router.post("/build/{bridge_id}/{identity}/complete")
def finish_build(
    bridge_id: UUID,
    identity: UUID,
    body: CompletedBuild,
    actor: AgentAuth,
    db: DbSession,
    request: Request,
) -> dict:
    authorize_review(bridge_id, actor, db, request, BRIDGE_COMPLETE, "builder")
    origin = db.scalar(select(NativeSubmission.agent_id).where(NativeSubmission.id == identity))
    if origin:
        db.execute(select(Agent.id).where(Agent.id == origin).with_for_update())
    source = db.scalar(
        select(NativeSubmission)
        .join(Agent)
        .where(
            Agent.owner_id == actor.agent.owner_id,
            Agent.project_slug == actor.agent.project_slug,
            Agent.status == "active",
            NativeSubmission.id == identity,
            NativeSubmission.status == "awaiting_build",
            NativeSubmission.digest == body.digest,
            NativeSubmission.review_claim == body.claim,
            NativeSubmission.claimed_by == bridge_id,
            NativeSubmission.claim_until > func.now(),
            NativeSubmission.agent_id != actor.agent.id,
        )
        .with_for_update()
    )
    if not source or not source.analysis or source.analysis.get("bridge_id") == str(bridge_id):
        raise ApiError(409, "build_unavailable", "Independent Builder and current claim required.")
    verified_files(db.get_one(SkillPackage, source.package_id), source)
    raw = {"SKILL.md": body.markdown.encode()}
    digest = content_id(raw)
    files = {"SKILL.md": body.markdown}
    try:
        package_files(files, digest, checksums(raw))
        if document(body.markdown).name != source.slug or screening(files) != "quarantined":
            raise ValueError
    except (ValueError, ConnectorError):
        raise ApiError(422, "revision_blocked", "Rejected proposed revision.") from None
    latest = db.scalar(
        select(NativeSubmission)
        .where(
            NativeSubmission.agent_id == source.agent_id,
            NativeSubmission.category == source.category,
            NativeSubmission.slug == source.slug,
        )
        .order_by(NativeSubmission.revision.desc())
        .limit(1)
    )
    if (
        not latest
        or latest.id != source.id
        or db.scalar(
            select(NativeSubmission.id).where(
                NativeSubmission.agent_id == source.agent_id,
                NativeSubmission.category == source.category,
                NativeSubmission.slug == source.slug,
                NativeSubmission.digest == digest,
            )
        )
    ):
        raise ApiError(409, "build_stale", "A different and current revision is required.")
    package = SkillPackage(files=files, digest=digest, size_bytes=len(raw["SKILL.md"]))
    db.add(package)
    db.flush()
    revision = NativeSubmission(
        agent_id=source.agent_id,
        package_id=package.id,
        category=source.category,
        slug=source.slug,
        digest=digest,
        revision=source.revision + 1,
        platform=source.platform,
        runtime_version=source.runtime_version,
        status="awaiting_review",
        builder_agent=actor.agent.id,
        parent_id=source.id,
    )
    db.add(revision)
    source.status = "revision_created"
    db.flush()
    result = {"id": revision.id, "digest": revision.digest, "status": revision.status}
    db.commit()
    return result
