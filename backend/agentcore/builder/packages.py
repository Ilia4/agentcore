import json
from difflib import unified_diff
from itertools import islice

from sqlalchemy import select
from sqlalchemy.orm import Session

from agentcore.ai.models import AgentBridge, AIJob
from agentcore.api.errors import ApiError
from agentcore.approvals.handoff import ApprovedBuildInput
from agentcore.builder.context import safe_text
from agentcore.builder.contracts import BuildPackage
from agentcore.builder.generalization import draft_version, target_tool_id, validate_plan
from agentcore.builder.models import BuildArtifact
from agentcore.builder.prompts import BUILDER_VERSION
from agentcore.registry.models import Skill
from agentcore.registry.packages import (
    CheckedPackage,
    check_package,
    create_version,
    package_digest,
)


def validate_package(
    result: BuildPackage,
    accepted: ApprovedBuildInput,
    *,
    attempt: int,
    max_bytes: int,
) -> CheckedPackage:
    validate_plan(result.plan, accepted.requirements)
    for value in result.files.values():
        safe_text(value)
    safe_text(result.model_dump_json(exclude={"files"}))
    package = check_package(result.files)
    manifest = package.manifest
    expected = target_tool_id(accepted.proposal_id)
    if (
        manifest.tool_id != expected
        or manifest.machine_name != expected
        or manifest.version != draft_version(accepted.requirements_revision, attempt)
    ):
        raise ApiError(
            422,
            "builder_version_mismatch",
            "The manifest identifier or revision differs from the assignment.",
        )
    if package.size_bytes > max_bytes:
        raise ApiError(413, "package_too_large", "Package exceeds the budget limit.")
    if manifest.dependencies:
        raise ApiError(
            422, "builder_dependencies_denied", "Generated packages use the standard library only."
        )
    if result.required_permissions or manifest.required_permissions:
        raise ApiError(
            403,
            "builder_permissions_denied",
            "Generated packages cannot request elevated permissions.",
        )
    names = {param.name for param in result.plan.parameters}
    schema_fields = manifest.input_schema.get("properties")
    if not isinstance(schema_fields, dict) or names != set(schema_fields):
        raise ApiError(
            422, "builder_parameters_conflict", "Generalized inputs must match the manifest schema."
        )
    return package


def store_draft(
    db: Session, job: AIJob, accepted: ApprovedBuildInput, package: CheckedPackage
) -> tuple[BuildArtifact, bool]:
    if (
        job.status != "completed"
        or job.role != "builder"
        or job.owner_id != accepted.owner_id
        or job.project_slug != accepted.project_slug
        or job.build_request_id != accepted.request_id
    ):
        raise ApiError(
            409, "builder_provenance_conflict", "Draft provenance does not match the approved job."
        )
    manifest = package.manifest.model_dump(mode="json")
    manifest["version"] = "0.0.0"
    content_digest = package_digest(
        {**package.files, "manifest.json": json.dumps(manifest, sort_keys=True)}
    )
    previous = db.scalar(
        select(BuildArtifact).where(
            BuildArtifact.pipeline_id == job.pipeline_id,
            BuildArtifact.content_digest == content_digest,
        )
    )
    if previous is not None:
        return previous, False
    current_skill = db.scalar(
        select(Skill)
        .where(
            Skill.owner_id == accepted.owner_id,
            Skill.project_slug == accepted.project_slug,
            Skill.tool_id == package.manifest.tool_id,
        )
        .with_for_update()
    )
    if current_skill is not None and current_skill.candidate_ref != accepted.proposal_id:
        raise ApiError(
            409, "builder_tool_conflict", "Existing tool identity is unrelated to the candidate."
        )
    skill, version = create_version(db, accepted.owner_id, accepted.project_slug, package)
    skill.candidate_ref = accepted.proposal_id
    bridge = db.get_one(AgentBridge, job.bridge_id)
    result = BuildArtifact(
        job_id=job.id,
        pipeline_id=job.pipeline_id,
        version_id=version.id,
        digest=package.digest,
        content_digest=content_digest,
        evidence_digest=accepted.evidence_digest,
        evidence_version=accepted.evidence_version,
        requirements_revision=accepted.requirements_revision,
        provenance={
            "candidate_id": str(accepted.proposal_id),
            "build_request_id": str(accepted.request_id),
            "attempt_id": str(job.attempt_id),
            "agent_id": str(bridge.agent_id),
            "source_ids": [str(item) for item in accepted.source_ids],
            "session_id": (job.usage or {}).get("session_id"),
            "model": (job.usage or {}).get("model"),
            "prompt_version": BUILDER_VERSION,
            "synthetic": True,
        },
    )
    db.add(result)
    db.flush()
    return result, True


def bounded_diff(before: str, after: str, left: str, right: str) -> tuple[list[str], bool]:
    old, new = before.splitlines(), after.splitlines()
    result = list(islice(unified_diff(old[:1500], new[:1500], left, right, lineterm=""), 241))
    bounded: list[str] = []
    remaining = 32 * 1024
    for line in result[:240]:
        size = len(line.encode("utf-8"))
        if size > remaining:
            return bounded, True
        bounded.append(line)
        remaining -= size
    return bounded, max(len(old), len(new)) > 1500 or len(result) > 240
