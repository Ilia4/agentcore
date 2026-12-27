"""Policy binding for instruction-only reports. No executable can use this path."""

from uuid import UUID

from pydantic import ValidationError
from sqlalchemy.orm import Session

from agentcore.ai.models import AgentBridge, RoleAssignment
from agentcore.db.models import Agent
from agentcore.identity.models import User
from agentcore.registry.models import SkillPackage
from agentcore.registry.native import NativeReport, NativeSubmission
from agentcore.registry.native_review import Analysis, disposition
from agentcore.testing.native_tester import test_package


def instruction_checks(
    db: Session, item: NativeSubmission, author: Agent, report: NativeReport
) -> bool:
    if not (
        item.status in {"awaiting_approval", "published"}
        and author.id == item.agent_id
        and author.owner_id
        and author.project_slug
        and author.status == "active"
        and item.analysis
        and item.digest == report.digest
        and item.package_id == report.package_id
        and item.id == report.submission_id
        and item.revision == report.revision
        and report.analysis == item.analysis
        and report.audience == item.audience
        and item.platform == author.runtime == "hermes"
        and item.runtime_version == author.runtime_version == "0.21.5"
    ):
        return False
    owner = db.get(User, author.owner_id)
    if not owner or not owner.can_sign_in:
        return False
    try:
        review = Analysis.model_validate(
            {k: v for k, v in item.analysis.items() if k not in {"bridge_id", "digest"}}
        )
        bridge_id = UUID(item.analysis["bridge_id"])
    except (ValidationError, ValueError, TypeError, KeyError):
        return False
    assignment = db.get(RoleAssignment, (author.owner_id, author.project_slug, "reviewer"))
    bridge = db.get(AgentBridge, bridge_id)
    reviewer = db.get(Agent, bridge.agent_id) if bridge else None
    if not (
        bridge
        and bridge.enabled
        and assignment
        and assignment.bridge_id == bridge.id
        and reviewer
        and reviewer.id != author.id
        and reviewer.status == "active"
        and reviewer.owner_id == author.owner_id
        and reviewer.project_slug == author.project_slug
        and item.analysis.get("digest") == item.digest
        and disposition(review) == "awaiting_tests"
    ):
        return False
    package = db.get_one(SkillPackage, item.package_id)
    report_now = test_package(package.files, item.digest, item.slug)
    return bool(
        package.digest == item.digest
        and report_now["disposition"] == "passed"
        and report.evidence == report_now
    )
