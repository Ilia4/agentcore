from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from agentcore.api.errors import ApiError
from agentcore.compute.models import ToolExecution
from agentcore.compute.service import package_verified, validate_parameters
from agentcore.config import Settings
from agentcore.db.models import Agent
from agentcore.gateway.models import AgentKey
from agentcore.identity.models import User
from agentcore.registry.models import Skill, SkillVersion
from agentcore.registry.packages import check_package


@dataclass(frozen=True)
class TrustedInvocation:
    source: str
    parameters: dict
    output_schema: dict
    timeout_ms: int
    isolated_digest: str | None = None


def permission_valid(db: Session, execution: ToolExecution) -> bool:
    owner = db.get(User, execution.owner_id)
    if owner is None or not owner.is_active:
        return False
    if execution.agent_id is None:
        return owner.role_name in {"admin", "reviewer"}
    agent = db.get(Agent, execution.agent_id)
    key = db.get(AgentKey, execution.agent_key_id) if execution.agent_key_id else None
    return bool(
        agent
        and agent.status == "active"
        and agent.owner_id == execution.owner_id
        and agent.project_slug == execution.project_slug
        and key
        and key.agent_id == agent.id
        and key.revoked_at is None
        and key.expires_at > datetime.now(UTC)
        and "tools:execute" in key.scopes
    )


def prepare(db: Session, settings: Settings, execution: ToolExecution) -> TrustedInvocation:
    if not permission_valid(db, execution):
        raise ApiError(403, "permission_denied", "Execution authorization is no longer valid.")
    skill = db.scalar(
        select(Skill).where(Skill.id == execution.skill_id).with_for_update(read=True)
    )
    version = db.get(SkillVersion, execution.version_id)
    if (
        skill is None
        or version is None
        or skill.owner_id != execution.owner_id
        or skill.project_slug != execution.project_slug
        or skill.tool_id != execution.tool_id
        or version.skill_id != skill.id
        or version.version != execution.version
    ):
        raise ApiError(404, "tool_unavailable", "This exact tool version is unavailable.")
    package, manifest = package_verified(db, settings, skill, version, execution.package_digest)
    if check_package(package.files, execution.package_digest).manifest != manifest:
        raise ApiError(409, "integrity_failed", "The stored manifest did not match the package.")
    if execution.parameters is None or execution.payload_expires_at <= datetime.now(UTC):
        raise ApiError(422, "invalid_parameters", "Execution parameters have expired.")
    validate_parameters(manifest, execution.parameters)
    return TrustedInvocation(
        source=package.files["main.py"],
        parameters=execution.parameters,
        output_schema=manifest.output_schema,
        timeout_ms=manifest.resource_limits.timeout_ms,
        isolated_digest=package.digest if version.origin != "trusted_fixture" else None,
    )
