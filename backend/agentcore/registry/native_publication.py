"""Native Tester reports are created on the server, never uploaded by an agent."""

from uuid import UUID

from fastapi import Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select

from agentcore.ai.bridge_provider import permit
from agentcore.api.errors import ApiError
from agentcore.db.dependencies import DbSession
from agentcore.db.models import Agent
from agentcore.gateway.routes import AdminWrite
from agentcore.registry.models import SkillPackage
from agentcore.registry.native import NativeReport, NativeSubmission
from agentcore.registry.native_review import verified_files
from agentcore.testing.gate import native_admission
from agentcore.testing.native_tester import test_package

from .native_catalog import router


class Binding(BaseModel):
    model_config = ConfigDict(extra="forbid")
    digest: str = Field(pattern="^[a-f0-9]{64}$")
    revision: int = Field(ge=1, strict=True)


def owned(db: DbSession, identity: UUID, admin: AdminWrite, body: Binding) -> NativeSubmission:
    row = db.scalar(
        select(NativeSubmission)
        .join(Agent)
        .where(
            Agent.owner_id == admin.user.id,
            Agent.status == "active",
            NativeSubmission.id == identity,
            NativeSubmission.digest == body.digest,
            NativeSubmission.revision == body.revision,
        )
        .with_for_update()
    )
    if not row:
        raise ApiError(404, "skill_missing", "No matching revision.")
    return row


@router.post("/submissions/{identity}/test")
def test_revision(identity: UUID, body: Binding, admin: AdminWrite, db: DbSession) -> dict:
    item = owned(db, identity, admin, body)
    if item.status != "awaiting_tests" and not item.status.startswith("blocked_"):
        raise ApiError(409, "verification_unavailable", "Review required before testing.")
    result = record_tests(db, item)
    db.commit()
    return result


def record_tests(db: DbSession, item: NativeSubmission) -> dict:
    package = db.get_one(SkillPackage, item.package_id)
    evidence = test_package(package.files, item.digest, item.slug)
    if package.digest != item.digest or evidence["digest"] != item.digest:
        raise ApiError(409, "digest_changed", "Artifact integrity failure.")
    report = NativeReport(
        submission_id=item.id,
        revision=item.revision,
        digest=item.digest,
        package_id=item.package_id,
        analysis=item.analysis,
        audience=item.audience,
        evidence=evidence,
    )
    db.add(report)
    db.flush()
    if item.status == "awaiting_tests":
        verified_files(package, item)
        item.status = (
            "awaiting_approval" if evidence["disposition"] == "passed" else "blocked_tests"
        )
    result = dict(
        id=report.id, submission_id=item.id, revision=item.revision, status=item.status, **evidence
    )
    return result


class Publish(Binding):
    report_id: UUID
    audience: str = Field(pattern="^(private|project|organization)$")
    reviewed_document: bool = Field(strict=True)


@router.post("/submissions/{identity}/publish")
def publish_revision(
    identity: UUID, body: Publish, admin: AdminWrite, db: DbSession, request: Request
) -> dict:
    item = owned(db, identity, admin, body)
    report = db.get(NativeReport, body.report_id, with_for_update=True)
    author = db.get_one(Agent, item.agent_id)
    permit(request.app.state.settings, author.project_slug or "")
    if not (
        body.reviewed_document
        and item.status == "awaiting_approval"
        and item.audience == body.audience
        and report
        and native_admission(db, item, author, report)
    ):
        raise ApiError(409, "native_gate_closed", "Current reports and explicit approval required.")
    if item.audience == "organization":
        from agentcore.registry.native import LibraryGrant

        if not db.scalar(
            select(LibraryGrant)
            .where(LibraryGrant.user_id == admin.user.id, LibraryGrant.project == "*")
            .with_for_update()
        ):
            raise ApiError(403, "membership_required", "Organization membership required.")
    report.approved_by = admin.user.id
    item.status = "published"
    db.commit()
    return {"id": identity, "status": "published", "report_id": body.report_id}
