from dataclasses import dataclass
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from agentcore.api.errors import ApiError
from agentcore.approvals.models import (
    ApprovalDecision,
    ApprovalProposal,
    ApprovalRequirement,
    BuildRequest,
    PublicationReview,
)
from agentcore.approvals.proposals import (
    decision_history,
    latest_revision,
    prior_decision,
    request_revision,
    view_proposal,
)
from agentcore.approvals.schemas import PublicationDecisionInput, PublicationView, Requirements
from agentcore.config import Settings
from agentcore.db.models import AuditLog
from agentcore.identity.models import User
from agentcore.patterns.ast_features import digest
from agentcore.patterns.grouping import lock_scope
from agentcore.pipeline.service import transition
from agentcore.registry.lifecycle import checked_package, lock_owned_tool
from agentcore.registry.models import (
    Skill,
    SkillActive,
    SkillPackage,
    SkillPermission,
    SkillVersion,
)
from agentcore.testing.gate import release_checks, reviewed_draft


def scoped_publications(owner: UUID):
    return (
        select(PublicationReview, BuildRequest, ApprovalProposal, SkillVersion, Skill)
        .join(BuildRequest, BuildRequest.id == PublicationReview.build_request_id)
        .join(ApprovalProposal, ApprovalProposal.id == BuildRequest.proposal_id)
        .join(SkillVersion, SkillVersion.id == PublicationReview.version_id)
        .join(Skill, Skill.id == SkillVersion.skill_id)
        .where(
            ApprovalProposal.owner_id == owner,
            Skill.owner_id == owner,
            Skill.project_slug == ApprovalProposal.project_slug,
            Skill.candidate_ref == ApprovalProposal.id,
            SkillVersion.origin == "draft_upload",
        )
    )


@dataclass(frozen=True)
class Publication:
    review: PublicationReview
    build: BuildRequest
    proposal: ApprovalProposal
    version: SkillVersion
    skill: Skill


def publication(db: Session, owner: UUID, identity: UUID) -> Publication:
    row = db.execute(
        scoped_publications(owner).where(PublicationReview.id == identity)
    ).one_or_none()
    if row is None:
        raise ApiError(404, "publication_not_found", "Publication review was not found.")
    return Publication(*row)


def register_publication(
    db: Session, owner: UUID, build_id: UUID, version_id: UUID, *, test_run_id: UUID | None = None
) -> PublicationReview:
    """Bind the future Builder handoff to an existing, separately stored draft."""
    row = db.execute(
        select(BuildRequest, ApprovalProposal)
        .join(ApprovalProposal, ApprovalProposal.id == BuildRequest.proposal_id)
        .where(BuildRequest.id == build_id, ApprovalProposal.owner_id == owner)
    ).one_or_none()
    if row is None:
        raise ApiError(404, "approval_not_found", "Approval was not found.")
    build, proposal = row
    lock_scope(db, owner, proposal.project_slug)
    db.refresh(proposal)
    db.refresh(build)
    version = db.get(SkillVersion, version_id)
    if version is None:
        raise ApiError(404, "publication_not_found", "Draft was not found.")
    skill = lock_owned_tool(db, owner, version.skill_id)
    if skill.project_slug != proposal.project_slug or skill.candidate_ref != proposal.id:
        raise ApiError(404, "publication_not_found", "Draft was not found.")
    if (version.status, version.origin) != ("draft", "draft_upload") or (
        build.status != "awaiting_publication" or proposal.status != "approved"
    ):
        raise ApiError(409, "publication_unavailable", "This draft is not awaiting publication.")
    if previous := db.scalar(
        select(PublicationReview).where(PublicationReview.version_id == version_id)
    ):
        if previous.build_request_id != build_id:
            raise ApiError(
                409, "publication_version_conflict", "This draft belongs to another request."
            )
        if test_run_id is not None and previous.status == "pending":
            previous.test_run_id = test_run_id
        return previous
    review = PublicationReview(
        build_request_id=build.id,
        version_id=version.id,
        requirements_revision=build.requirements_revision,
        package_digest=checked_package(db, version).digest,
        test_run_id=test_run_id,
    )
    db.add(review)
    db.flush()
    return review


def public_view(
    db: Session, item: Publication, settings: Settings, *, detail: bool = False
) -> PublicationView:
    review, build, record, version, skill = (
        item.review,
        item.build,
        item.proposal,
        item.version,
        item.skill,
    )
    pinned = db.get_one(ApprovalRequirement, (record.id, review.requirements_revision))
    assessment = view_proposal(db, record.owner_id, record.id, settings)
    listed = version.manifest.get("required_permissions")
    permissions = list(
        db.scalars(
            select(SkillPermission.permission)
            .where(SkillPermission.version_id == version.id)
            .order_by(SkillPermission.permission)
        )
    )
    integrity = False
    stored = db.get(SkillPackage, version.package_id)
    if stored is not None and review.package_digest == stored.digest:
        try:
            checked_package(db, version)
            integrity = True
        except ApiError as exc:
            if exc.code != "package_integrity_failed":
                raise
    checks = {
        "exact_version": version.status == "draft" and skill.enabled,
        "package_integrity": integrity,
        "requirements_approved": record.status == "approved"
        and build.requirements_revision == pinned.revision
        and pinned.details.get("rules_reviewed") is True,
        "current_evidence": assessment.build is not None
        and not assessment.build.requires_reconsideration
        and assessment.evidence_digest == pinned.evidence_digest
        and assessment.evidence_version == pinned.evidence_version,
        "permissions_match": isinstance(listed, list)
        and all(isinstance(value, str) for value in listed)
        and sorted(str(value) for value in listed) == permissions,
        "independent_review": None,
        "mandatory_tests": None,
        "security_review": None,
        "dependency_review": None,
        "safe_runtime": False,
        "no_blocking_findings": None,
    }
    binding = reviewed_draft(db, version)
    if binding is not None:
        checks.update(release_checks(db, settings, skill, version, review, publishing=True))
    blockers = [name for name, passed in checks.items() if passed is not True]
    history = decision_history(db, record.id) if detail else []
    return PublicationView(
        id=review.id,
        project_slug=record.project_slug,
        proposal_id=record.id,
        tool_id=skill.tool_id,
        version_id=version.id,
        version=version.version,
        name=str(version.manifest.get("name", skill.tool_id)),
        status=review.status,
        development_status=build.status,
        requirements_revision=pinned.revision,
        evidence_version=pinned.evidence_version,
        evidence_digest=pinned.evidence_digest,
        package_digest=review.package_digest,
        created_at=review.created_at,
        last_decision_id=review.last_decision_id,
        pipeline_id=binding[0].id if binding else None,
        test_run_id=review.test_run_id,
        checks=checks,
        blockers=blockers,
        history=[entry for entry in history if entry.publication_id == review.id],
        approved_requirements=Requirements.model_validate(pinned.details) if detail else None,
        revision=latest_revision(db, record.id, review.id) if detail else None,
    )


def decide_publication(
    db: Session, actor: User, identity: UUID, body: PublicationDecisionInput, settings: Settings
) -> ApprovalDecision:
    initial = publication(db, actor.id, identity)
    lock_scope(db, actor.id, initial.proposal.project_slug)
    lock_owned_tool(db, actor.id, initial.skill.id)
    db.expire_all()
    item = publication(db, actor.id, identity)
    view = public_view(db, item, settings)
    payload = body.model_dump(mode="json", exclude={"request_key"})
    if payload["requirements"] is None:
        payload.pop("requirements")
    request_digest = digest([str(identity), payload])
    if prior := prior_decision(db, view.proposal_id, body.request_key, request_digest):
        return prior
    if (view.version_id, view.package_digest) != (body.version_id, body.package_digest):
        raise ApiError(
            409, "approval_package_changed", "Reload the exact draft version and package digest."
        )
    if view.last_decision_id != body.expected_decision_id:
        raise ApiError(409, "approval_decision_changed", "Reload the draft review.")
    binding = None
    if body.action == "publish":
        locked_actor = db.get(
            User, actor.id, with_for_update={"read": True}, populate_existing=True
        )
        if (
            locked_actor is None
            or not locked_actor.is_active
            or locked_actor.role_name not in {"admin", "reviewer"}
        ):
            raise ApiError(403, "forbidden", "Publication permission is no longer valid.")
        binding = reviewed_draft(db, item.version)
        checks = release_checks(
            db, settings, item.skill, item.version, item.review, publishing=True, lock=True
        )
        if binding is None or view.blockers or not all(value is True for value in checks.values()):
            raise ApiError(
                409, "publication_blocked", "This version has outstanding publication checks."
            )
    if body.action in {"rerun_review", "rerun_tests"}:
        raise ApiError(
            409, "approval_checks_unavailable", "Independent review and testing are unavailable."
        )
    if item.review.status != "pending" or item.build.status != "awaiting_publication":
        raise ApiError(
            409, "approval_transition_conflict", "The draft is no longer awaiting a decision."
        )
    target = {"publish": "published", "reject": "rejected"}.get(body.action, "revision_requested")
    revision = None
    if body.action == "request_revision":
        revision = request_revision(
            db,
            item.proposal.id,
            view.evidence_version,
            view.evidence_digest,
            body.reason,
            body.comment,
            body.requirements,
            item.review.id,
        )
    elif body.requirements is not None:
        raise ApiError(
            422, "approval_unexpected_requirements", "This action does not accept requirements."
        )
    result = ApprovalDecision(
        id=uuid4(),
        proposal_id=item.proposal.id,
        publication_id=identity,
        request_key=body.request_key,
        request_digest=request_digest,
        actor_id=actor.id,
        actor_role=actor.role_name,
        owner_id=actor.id,
        project_slug=item.proposal.project_slug,
        stage="publication",
        evidence_version=view.evidence_version,
        evidence_digest=view.evidence_digest,
        version_id=view.version_id,
        package_digest=view.package_digest,
        action=body.action,
        reason=body.reason,
        comment=body.comment,
        previous_status=item.review.status,
        new_status=target,
        checks={**view.checks, "requirements_revision": revision},
    )
    item.review.status = target
    item.review.last_decision_id = result.id
    if binding is not None and body.action == "publish":
        pipeline, _ = binding
        item.version.status = "published"
        active = db.get(SkillActive, item.skill.id)
        if active is None:
            db.add(SkillActive(skill_id=item.skill.id, version_id=item.version.id))
        else:
            active.version_id = item.version.id
        transition(db, pipeline, "published")
    else:
        item.build.status = "cancelled" if target == "rejected" else "revision_requested"
    db.add(result)
    db.add(
        AuditLog(
            actor_id=actor.id,
            action=f"approval.publication.{body.action}",
            details={
                "publication_id": str(identity),
                "decision_id": str(result.id),
                "project": view.project_slug,
            },
        )
    )
    db.flush()
    return result
