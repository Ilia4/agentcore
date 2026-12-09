import json
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from hmac import compare_digest
from secrets import token_urlsafe
from typing import cast
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from agentcore.ai.budget import settle
from agentcore.ai.contracts import (
    BridgeDeclaration,
    BridgeView,
    Complete,
    Fence,
    JobLease,
    JobView,
    Role,
    Usage,
)
from agentcore.ai.models import AgentBridge, AIJob, BudgetReservation, RoleAssignment
from agentcore.ai.provider import JobSpec
from agentcore.api.errors import ApiError
from agentcore.config import Settings
from agentcore.db.models import Agent
from agentcore.gateway.events import KNOWN_SECRET
from agentcore.gateway.keys import AgentPrincipal
from agentcore.patterns.ast_features import digest
from agentcore.registry.lifecycle import synthetic_project
from agentcore.registry.manifest import bounded_json

HEARTBEAT_TTL = timedelta(seconds=90)
LEASE_TTL = timedelta(seconds=45)


def permit(settings: Settings, project: str) -> None:
    if (
        not settings.ai_synthetic_mode
        or settings.environment not in {"development", "test"}
        or not synthetic_project(project)
    ):
        raise ApiError(
            403, "ai_profile_unverified", "AI Bridge is limited to the enabled synthetic contour."
        )


def register(
    db: Session, principal: AgentPrincipal, body: BridgeDeclaration, settings: Settings
) -> AgentBridge:
    agent = principal.agent
    project = agent.project_slug or ""
    permit(settings, project)
    allowed = {f"ai:role:{role}" for role in body.roles}
    if (
        agent.runtime != body.runtime
        or agent.runtime_version != body.version
        or not allowed <= set(principal.key.scopes)
        or len(allowed) != len(body.roles)
    ):
        raise ApiError(403, "ai_capability_forbidden", "Bridge roles or runtime are incompatible.")
    db.refresh(agent, with_for_update=True)
    found = db.scalar(select(AgentBridge).where(AgentBridge.agent_id == agent.id).with_for_update())
    declaration = body.model_dump(mode="json")
    if found is None:
        found = AgentBridge(
            agent_id=agent.id,
            declaration=declaration,
            verified={
                "authenticated_transport": True,
                "production_profile": False,
                "hard_budget_control": False,
            },
        )
        db.add(found)
    else:
        found.declaration = declaration
    found.last_heartbeat = datetime.now(UTC)
    db.flush()
    return found


def own_bridge(
    db: Session, principal: AgentPrincipal, identity: UUID, *, lock: bool = False
) -> AgentBridge:
    query = select(AgentBridge).where(
        AgentBridge.id == identity, AgentBridge.agent_id == principal.agent.id
    )
    if lock:
        query = query.with_for_update()
    bridge = db.scalar(query)
    if bridge is None or not bridge.enabled:
        raise ApiError(404, "ai_bridge_not_found", "Bridge was not found or is unavailable.")
    return bridge


def own_job(db: Session, binding: AgentBridge, principal: AgentPrincipal, identity: UUID) -> AIJob:
    job = db.scalar(
        select(AIJob)
        .where(
            AIJob.id == identity,
            AIJob.bridge_id == binding.id,
            AIJob.owner_id == principal.agent.owner_id,
            AIJob.project_slug == principal.agent.project_slug,
        )
        .with_for_update()
    )
    if job is None:
        raise ApiError(404, "ai_job_not_found", "AI job was not found.")
    return job


def view_job(item: AIJob) -> JobView:
    return JobView(
        job_id=item.id,
        attempt_id=item.attempt_id,
        status=item.status,
        cancel_requested=item.cancel_requested,
        lease_expires_at=item.lease_expires_at,
        error=item.error,
    )


def view_bridge(db: Session, bridge: AgentBridge, agent: Agent) -> BridgeView:
    assignments = db.scalars(
        select(RoleAssignment.role)
        .where(RoleAssignment.bridge_id == bridge.id)
        .order_by(RoleAssignment.role)
    )
    counters = dict(
        db.execute(
            select(AIJob.status, func.count())
            .where(AIJob.bridge_id == bridge.id)
            .group_by(AIJob.status)
        )
        .tuples()
        .all()
    )
    last_error = db.scalar(
        select(AIJob.error)
        .where(AIJob.bridge_id == bridge.id, AIJob.error.is_not(None))
        .order_by(AIJob.finished_at.desc(), AIJob.id)
        .limit(1)
    )
    return BridgeView(
        id=bridge.id,
        agent_id=agent.id,
        project=agent.project_slug or "",
        name=agent.name,
        enabled=bridge.enabled,
        online=(
            bridge.enabled
            and agent.status == "active"
            and bridge.last_heartbeat > datetime.now(UTC) - HEARTBEAT_TTL
        ),
        last_heartbeat=bridge.last_heartbeat,
        declaration=BridgeDeclaration.model_validate(bridge.declaration),
        verified=bridge.verified,
        assignments=[cast(Role, item) for item in assignments],
        running=counters.get("running", 0),
        completed=counters.get("completed", 0),
        last_error=last_error,
    )


def expire_job(item: AIJob, now: datetime) -> None:
    if item.status == "running" and (
        item.deadline <= now or (item.lease_expires_at is not None and item.lease_expires_at <= now)
    ):
        item.status, item.error, item.finished_at = "unknown", "usage_unknown", now
        item.payload = {}
    elif item.status == "queued" and item.deadline <= now:
        item.status, item.error, item.finished_at = "failed", "deadline_exceeded", now
        item.payload = {}


def verify_fence(job: AIJob, body: Fence) -> None:
    if (
        job.attempt_id != body.attempt_id
        or job.lease_hash is None
        or not compare_digest(job.lease_hash, sha256(body.lease.encode("ascii")).hexdigest())
    ):
        raise ApiError(409, "ai_lease_conflict", "Lease does not match the current attempt.")


def pulse(db: Session, job: AIJob, body: Fence) -> JobView:
    now = datetime.now(UTC)
    verify_fence(job, body)
    expire_job(job, now)
    settle(db, job)
    if job.status == "running":
        job.lease_expires_at = min(job.deadline, now + LEASE_TTL)
    return view_job(job)


def report_usage(job: AIJob, value: Usage) -> None:
    encoded = value.model_dump(mode="json")
    if job.usage is not None and job.usage != encoded:
        raise ApiError(409, "ai_usage_conflict", "Usage snapshot differs from the accepted one.")
    job.usage = encoded


def complete(db: Session, job: AIJob, body: Complete) -> JobView:
    verify_fence(job, body)
    checksum = digest(body.model_dump(mode="json", exclude={"lease"}))
    if job.result_digest is not None:
        if job.result_digest != checksum:
            raise ApiError(409, "ai_result_conflict", "Another result was already accepted.")
        return view_job(job)
    now = datetime.now(UTC)
    expire_job(job, now)
    if job.status != "running":
        settle(db, job)
        return view_job(job)
    if (body.status == "completed") != (body.result is not None):
        raise ApiError(422, "ai_invalid_result", "Result is inconsistent with the reported state.")
    if body.result is not None:
        try:
            bounded_json(body.result, max_bytes=220 * 1024, nodes=8000, depth=20)
            if KNOWN_SECRET.search(json.dumps(body.result, ensure_ascii=False)):
                raise ValueError
        except ValueError:
            raise ApiError(422, "ai_invalid_result", "Result failed input checks.") from None
    if body.usage is not None:
        report_usage(job, body.usage)
    job.status = "cancelled" if job.cancel_requested else body.status
    job.error = "cancelled" if job.cancel_requested else body.error
    job.finished_at = now
    job.result_digest = checksum
    job.result = body.result if job.status == "completed" else None
    job.payload = {}
    settle(db, job)
    return view_job(job)


class AgentBridgeProvider:
    def create_job(self, db: Session, spec: JobSpec) -> AIJob:
        bounded_json(spec.payload, max_bytes=180 * 1024, nodes=5500, depth=20)
        job = AIJob(
            owner_id=spec.owner_id,
            project_slug=spec.project,
            pipeline_id=spec.pipeline_id,
            build_request_id=spec.build_request_id,
            bridge_id=spec.bridge_id,
            role=spec.role,
            deadline=spec.deadline,
            payload=spec.payload,
        )
        db.add(job)
        db.flush()
        return job

    def result(self, db: Session, job_id: UUID) -> AIJob | None:
        return db.get(AIJob, job_id)

    def claim(
        self,
        db: Session,
        bridge: AgentBridge,
        principal: AgentPrincipal,
        *,
        authorize: Callable[[AIJob], bool],
    ) -> JobLease | None:
        now = datetime.now(UTC)
        scope = (
            AIJob.bridge_id == bridge.id,
            AIJob.owner_id == principal.agent.owner_id,
            AIJob.project_slug == principal.agent.project_slug,
        )
        for live in db.scalars(
            select(AIJob).where(*scope, AIJob.status == "running").limit(2).with_for_update()
        ):
            expire_job(live, now)
            settle(db, live)
            if live.status == "running":
                return None
        roles = db.scalars(
            select(RoleAssignment.role).where(
                RoleAssignment.bridge_id == bridge.id,
                RoleAssignment.owner_id == principal.agent.owner_id,
                RoleAssignment.project_slug == principal.agent.project_slug,
            )
        )
        allowed = {role for role in roles if f"ai:role:{role}" in principal.key.scopes}
        declaration = BridgeDeclaration.model_validate(bridge.declaration)
        if (
            bridge.last_heartbeat <= now - HEARTBEAT_TTL
            or not declaration.independent_sessions
            or not declaration.structured_output
            or not declaration.restricted_profile
        ):
            return None
        candidates = db.scalars(
            select(AIJob)
            .where(
                *scope,
                AIJob.role.in_(allowed & set(declaration.roles)),
                AIJob.status == "queued",
            )
            .order_by(AIJob.created_at, AIJob.id)
            .limit(8)
            .with_for_update(skip_locked=True)
        )
        for item in candidates:
            expire_job(item, now)
            settle(db, item)
            if item.status != "queued":
                continue
            reservation = db.get(BudgetReservation, item.id)
            if reservation is None or reservation.status != "reserved":
                continue
            if not authorize(item):
                continue
            raw = token_urlsafe(32)
            item.lease_hash = sha256(raw.encode("ascii")).hexdigest()
            item.lease_expires_at = min(item.deadline, now + LEASE_TTL)
            item.status = "running"
            return JobLease(
                job_id=item.id,
                attempt_id=item.attempt_id,
                bridge_id=bridge.id,
                pipeline_id=item.pipeline_id,
                build_request_id=item.build_request_id,
                role=cast(Role, item.role),
                lease=raw,
                deadline=item.deadline,
                payload=item.payload,
            )
        return None
