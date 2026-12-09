import json
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from math import ceil
from uuid import UUID, uuid4

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from agentcore.api.errors import ApiError
from agentcore.compute.contracts import ERROR_MESSAGES, ExecuteInput, ExecutionView, SafeError
from agentcore.compute.models import ToolExecution
from agentcore.config import Settings
from agentcore.gateway.events import KNOWN_SECRET
from agentcore.jobs.models import Job
from agentcore.jobs.queue import enqueue
from agentcore.registry import lifecycle
from agentcore.registry.manifest import Manifest, bounded_json, check_version, validate_payload
from agentcore.registry.models import Skill, SkillActive, SkillVersion
from agentcore.testing.gate import eligible_generated

JOB_KIND = "tool.execute"


@dataclass(frozen=True)
class Caller:
    owner_id: UUID
    project: str | None = None
    agent_id: UUID | None = None
    key_id: UUID | None = None

    @property
    def source(self) -> str:
        return "agent" if self.agent_id else "playground"


def execution_enabled(settings: Settings) -> bool:
    return settings.sandbox_backend is not None or (
        settings.execution_mode == "trusted_fixture" and lifecycle.fixtures_enabled(settings)
    )


def package_verified(db, settings, skill, version, digest):
    if not execution_enabled(settings) or not lifecycle.synthetic_project(skill.project_slug):
        raise ApiError(503, "sandbox_unavailable", "Trusted fixture execution is unavailable.")
    active = db.get(SkillActive, skill.id)
    if (
        not skill.enabled
        or version.status != "published"
        or active is None
        or active.version_id != version.id
    ):
        raise ApiError(404, "tool_unavailable", "This exact tool version is unavailable.")
    try:
        package = lifecycle.checked_package(db, version)
    except ApiError:
        raise ApiError(409, "integrity_failed", "The package did not pass verification.") from None
    if package.digest != digest:
        raise ApiError(409, "integrity_failed", "The package did not pass verification.")
    if version.origin == "trusted_fixture":
        if (
            settings.execution_mode != "trusted_fixture"
            or (skill.tool_id, version.version, digest) not in lifecycle.TRUSTED_PACKAGES
        ):
            raise ApiError(409, "integrity_failed", "The package did not pass verification.")
    elif not eligible_generated(db, settings, skill, version):
        raise ApiError(404, "tool_unavailable", "This exact tool version is unavailable.")
    manifest = Manifest.model_validate(version.manifest)
    if manifest.dependencies or manifest.required_permissions:
        raise ApiError(403, "permission_denied", "The package requires unavailable permissions.")
    return package, manifest


def validate_parameters(manifest, parameters):
    try:
        validate_payload(manifest.input_schema, parameters)
        if KNOWN_SECRET.search(json.dumps(parameters)):
            raise ValueError
    except ValueError:
        raise ApiError(
            422, "invalid_parameters", "Parameters do not match the tool contract."
        ) from None


def lock_project(db: Session, owner: UUID, project: str) -> None:
    raw = sha256(f"compute/project/{owner}/{project}".encode()).digest()[:8]
    db.execute(select(func.pg_advisory_xact_lock(int.from_bytes(raw, "big", signed=True))))


def submit(
    db: Session, caller: Caller, settings: Settings, tool_id: str, exact: str, body: ExecuteInput
):
    if not execution_enabled(settings):
        raise ApiError(503, "sandbox_unavailable", "Trusted fixture execution is unavailable.")
    try:
        check_version(exact)
        bounded_json(body.parameters, max_bytes=128 * 1024, nodes=12_000, depth=20)
    except ValueError:
        raise ApiError(422, "invalid_parameters", "Version or parameters are invalid.") from None
    if body.input_artifacts:
        raise ApiError(403, "permission_denied", "These tools do not accept artifact references.")

    query = select(Skill).where(Skill.owner_id == caller.owner_id)
    if caller.project is not None:
        query = query.where(Skill.project_slug == caller.project)
    try:
        tool_uuid = UUID(tool_id)
    except ValueError:
        query = query.where(Skill.tool_id == tool_id)
    else:
        query = query.where(Skill.id == tool_uuid)
    tools = db.scalars(query.limit(2)).all()
    if len(tools) != 1:
        raise ApiError(404, "tool_unavailable", "This exact tool version is unavailable.")
    skill = tools[0]
    lock_project(db, caller.owner_id, skill.project_slug)
    # Re-read with registry lifecycle lock after acquiring the project quota lock.
    db.refresh(skill, with_for_update={"read": True})
    scope = sha256(
        f"{caller.owner_id}/{skill.project_slug}/{caller.agent_id or 'playground'}".encode()
    ).hexdigest()
    request = body.model_dump(mode="json", exclude={"idempotency_key"})
    fingerprint = sha256(
        json.dumps(
            [str(skill.id), exact, request],
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        ).encode()
    ).hexdigest()
    existing = db.scalar(
        select(ToolExecution).where(
            ToolExecution.scope == scope,
            ToolExecution.idempotency_key == body.idempotency_key,
        )
    )
    if existing is not None:
        if existing.fingerprint != fingerprint:
            raise ApiError(
                409, "idempotency_conflict", "This key already refers to a different request."
            )
        return existing, db.get_one(Job, existing.job_id), False
    version = db.scalar(
        select(SkillVersion).where(SkillVersion.skill_id == skill.id, SkillVersion.version == exact)
    )
    if version is None:
        raise ApiError(404, "tool_unavailable", "This exact tool version is unavailable.")
    _, manifest = package_verified(db, settings, skill, version, body.expected_digest)
    validate_parameters(manifest, body.parameters)

    pending = (
        select(func.count())
        .select_from(ToolExecution)
        .join(Job, Job.id == ToolExecution.job_id)
        .where(
            ToolExecution.owner_id == caller.owner_id,
            ToolExecution.project_slug == skill.project_slug,
            Job.status.in_(("queued", "running")),
            Job.deadline_at > func.now(),
        )
    )
    project_count = db.scalar(pending) or 0
    actor_count = db.scalar(pending.where(ToolExecution.agent_id == caller.agent_id)) or 0
    if (
        project_count >= settings.execution_project_queue
        or actor_count >= settings.execution_agent_queue
    ):
        raise ApiError(429, "queue_full", "The execution queue has reached its limit.")

    now = datetime.now(UTC)
    identity = uuid4()
    job_id = enqueue(
        db,
        kind=JOB_KIND,
        payload={"execution_id": str(identity)},
        idempotency_key=body.idempotency_key,
        owner_scope=scope,
        max_attempts=1,
        timeout_seconds=ceil(manifest.resource_limits.timeout_ms / 1000),
        deadline_at=now + timedelta(seconds=300),
    )
    execution = ToolExecution(
        id=identity,
        owner_id=caller.owner_id,
        project_slug=skill.project_slug,
        agent_id=caller.agent_id,
        agent_key_id=caller.key_id,
        source=caller.source,
        task_id=body.task_id,
        skill_id=skill.id,
        version_id=version.id,
        tool_id=skill.tool_id,
        version=version.version,
        package_digest=body.expected_digest,
        job_id=job_id,
        scope=scope,
        idempotency_key=body.idempotency_key,
        fingerprint=fingerprint,
        parameters=body.parameters,
        payload_expires_at=now + timedelta(hours=settings.execution_payload_hours),
    )
    db.add(execution)
    db.flush()
    return execution, db.get_one(Job, job_id), True


def visible(db, caller):
    query = (
        select(ToolExecution, Job)
        .join(Job, Job.id == ToolExecution.job_id)
        .where(ToolExecution.owner_id == caller.owner_id)
    )
    if caller.agent_id is not None:
        query = query.where(
            ToolExecution.agent_id == caller.agent_id,
            ToolExecution.project_slug == caller.project,
        )
    return query


def view(execution: ToolExecution, job: Job) -> ExecutionView:
    def elapsed(end, start):
        return max(0, round((end - start).total_seconds() * 1000)) if end and start else None

    expired = execution.payload_expires_at <= datetime.now(UTC)
    code = execution.error_code
    if code is None:
        code = {
            "timed_out": "execution_timeout",
            "failed": "execution_failed",
            "cancelled": "cancelled",
        }.get(job.status)
    return ExecutionView(
        execution_id=execution.id,
        job_id=job.id,
        task_id=execution.task_id,
        agent_id=execution.agent_id,
        project=execution.project_slug,
        source=execution.source,
        tool_id=execution.tool_id,
        version=execution.version,
        package_digest=execution.package_digest,
        status=job.status,
        result=execution.result if not expired else None,
        error=SafeError(code=code, message=ERROR_MESSAGES[code])
        if code in ERROR_MESSAGES
        else None,
        created_at=execution.created_at,
        started_at=execution.started_at,
        finished_at=execution.finished_at,
        queue_wait_ms=elapsed(execution.started_at, execution.created_at),
        duration_ms=execution.duration_ms,
        total_duration_ms=elapsed(execution.finished_at, execution.created_at),
        cpu_ms=execution.cpu_ms,
        peak_memory_bytes=execution.peak_memory_bytes,
        payload_expired=expired,
        attempts=job.attempts,
        output_validated=execution.output_validated,
    )
