import ast
import json
from hashlib import sha256
from uuid import UUID

from pydantic import JsonValue
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from agentcore.ai.bridge_provider import permit
from agentcore.ai.budget import limits_for
from agentcore.api.errors import ApiError
from agentcore.approvals.handoff import ApprovedBuildInput, approved_build_input
from agentcore.builder.contracts import BUILDER_RESULT
from agentcore.builder.generalization import (
    EDGE_CASES,
    draft_version,
    require_filter_rule,
    rules_for,
    target_tool_id,
)
from agentcore.builder.prompts import BUILDER_PROMPT, BUILDER_VERSION
from agentcore.config import Settings
from agentcore.patterns.evidence import members
from agentcore.patterns.models import ScriptFingerprint
from agentcore.scripts.models import Script
from agentcore.scripts.sanitation import DECLARED_SECRET, RULES, scan_python


def safe_text(value: str) -> None:
    if DECLARED_SECRET.search(value) or any(rule.search(value) for rule in RULES):
        raise ApiError(
            422, "ai_transfer_denied", "An approved source or field failed transfer screening."
        )


def cleaned_source(item: Script) -> str:
    raw = item.code.encode("utf-8")
    if len(raw) > 16 * 1024 or sha256(raw).hexdigest() != item.sha256:
        raise ApiError(409, "ai_source_changed", "Source changed or exceeds the transfer limit.")
    scan_python(item.code, item.name, item.description)
    tree = ast.parse(item.code)
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            first = node.body[0] if node.body else None
            if (
                isinstance(first, ast.Expr)
                and isinstance(first.value, ast.Constant)
                and isinstance(first.value.value, str)
            ):
                node.body[0] = ast.copy_location(ast.Pass(), first)
    return ast.unparse(tree)


def approved_sources(db: Session, accepted: ApprovedBuildInput) -> list[dict[str, JsonValue]]:
    rows = db.execute(
        select(Script, ScriptFingerprint)
        .join(ScriptFingerprint)
        .where(
            Script.id.in_(accepted.source_ids),
            Script.owner_id == accepted.owner_id,
            Script.project_slug == accepted.project_slug,
            Script.language == "python",
            Script.permission == "owner_approved",
            Script.review_status == "passed",
            Script.expires_at > func.clock_timestamp(),
            ScriptFingerprint.status == "analyzed",
        )
        .order_by(Script.id)
    ).all()
    if not rows or len(rows) != len(accepted.source_ids):
        raise ApiError(
            409, "ai_source_unavailable", "One or more approved sources are unavailable."
        )
    items: list[dict[str, JsonValue]] = []
    formats = {
        item.id: sorted(item.evidence.io)
        for item in members(
            db,
            accepted.owner_id,
            accepted.project_slug,
            identities=accepted.source_ids,
        )
    }
    for source, fingerprint in rows:
        features = fingerprint.features or {}
        items.append(
            {
                "source_id": str(source.id),
                "source_sha256": source.sha256,
                "python": cleaned_source(source),
                "operations": features.get("operations", []),
                "parameters": features.get("parameters", []),
                "structural_fingerprint": features.get("structural"),
                "observed_io": list[JsonValue](formats.get(source.id, [])),
            }
        )
    return items


def prepare_builder(
    db: Session,
    owner: UUID,
    request: UUID,
    settings: Settings,
    *,
    allow_synthetic_transfer: bool,
) -> tuple[ApprovedBuildInput, dict[str, JsonValue]]:
    if not allow_synthetic_transfer:
        raise ApiError(
            403, "ai_transfer_denied", "Explicit synthetic transfer approval is required."
        )
    accepted = approved_build_input(db, owner, request, settings)
    return accepted, builder_payload(db, accepted, settings)


def builder_payload(
    db: Session,
    accepted: ApprovedBuildInput,
    settings: Settings,
    findings: list[dict[str, JsonValue]] | None = None,
    *,
    attempt: int = 1,
) -> dict[str, JsonValue]:
    permit(settings, accepted.project_slug)
    requirements = accepted.requirements.model_dump(mode="json", exclude_none=True)
    for value in requirements.values():
        if isinstance(value, str):
            safe_text(value)
    limits = limits_for(db, accepted.owner_id, accepted.project_slug)
    sources = approved_sources(db, accepted)
    require_filter_rule([str(source["python"]) for source in sources], accepted.requirements)
    payload: dict[str, JsonValue] = {
        "role": "builder",
        "prompt_version": BUILDER_VERSION,
        "system_prompt": BUILDER_PROMPT,
        "max_output_tokens": 4096,
        "purpose": "Generalize the approved computation while preserving its rules.",
        "evidence_version": accepted.evidence_version,
        "evidence_digest": accepted.evidence_digest,
        "requirements_revision": accepted.requirements_revision,
        "requirements": requirements,
        "sources": list[JsonValue](sources),
        "approved_rules": dict[str, JsonValue](rules_for(accepted.requirements)),
        "boundary_cases": list[JsonValue](EDGE_CASES),
        "proposal_kind": accepted.proposal_kind,
        "target_tool_id": target_tool_id(accepted.proposal_id),
        "target_version": draft_version(accepted.requirements_revision, attempt),
        "registry_related_tools": list[JsonValue](accepted.related_tool_ids),
        "allowed_dependencies": [],
        "allowed_permissions": [],
        "package_limit_bytes": limits.max_package_bytes,
        "review_findings": list[JsonValue](findings or []),
        "expected_response_schema": BUILDER_RESULT.json_schema(),
    }
    if len(json.dumps(payload, ensure_ascii=False).encode()) > limits.max_context_bytes:
        raise ApiError(
            409, "context_limit_exceeded", "Approved context exceeds the configured budget."
        )
    return payload
