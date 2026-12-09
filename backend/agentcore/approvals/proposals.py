from datetime import UTC, datetime
from typing import Literal
from uuid import UUID, uuid4

from sqlalchemy import func, select, union
from sqlalchemy.engine import ScalarResult
from sqlalchemy.orm import Session

from agentcore.api.errors import ApiError
from agentcore.approvals.models import (
    ApprovalDecision,
    ApprovalProposal,
    ApprovalRequirement,
    BuildRequest,
    RevisionRequest,
)
from agentcore.approvals.modes import current_mode, require_manual
from agentcore.approvals.schemas import (
    BuildView,
    DecisionView,
    EvidenceMatch,
    ProposalDecisionInput,
    ProposalView,
    Requirements,
    RevisionView,
)
from agentcore.approvals.workflow import proposal_transition
from agentcore.config import Settings
from agentcore.db.models import AuditLog
from agentcore.identity.models import User
from agentcore.patterns.ast_features import digest
from agentcore.patterns.candidates import CandidateView, candidate_view, sync_candidates
from agentcore.patterns.grouping import lock_scope
from agentcore.patterns.manual import Decision, apply_decision
from agentcore.patterns.models import ScriptGroup, SkillCandidate
from agentcore.scripts.models import Script


def candidate_group(db: Session, owner: UUID, identity: UUID) -> ScriptGroup | None:
    return db.scalar(
        select(ScriptGroup)
        .join(SkillCandidate)
        .where(ScriptGroup.owner_id == owner, SkillCandidate.id == identity)
    )


def decision_history(db: Session, proposal: UUID) -> list[DecisionView]:
    decisions = db.scalars(
        select(ApprovalDecision)
        .where(ApprovalDecision.proposal_id == proposal)
        .order_by(ApprovalDecision.created_at.desc(), ApprovalDecision.id)
        .limit(100)
    )
    return [DecisionView.model_validate(item) for item in decisions]


def latest_requirements(db: Session, identity: UUID) -> ApprovalRequirement | None:
    return db.scalar(
        select(ApprovalRequirement)
        .where(ApprovalRequirement.proposal_id == identity)
        .order_by(ApprovalRequirement.revision.desc())
        .limit(1)
    )


def latest_revision(
    db: Session,
    identity: UUID,
    publication_id: UUID | None = None,
) -> RevisionView | None:
    query = select(RevisionRequest).where(RevisionRequest.proposal_id == identity)
    if publication_id is not None:
        query = query.where(RevisionRequest.publication_id == publication_id)
    record = db.scalar(query.order_by(RevisionRequest.requirements_revision.desc()).limit(1))
    return RevisionView.model_validate(record) if record is not None else None


def view_proposal(
    db: Session, owner: UUID, identity: UUID, settings: Settings, *, detail: bool = False
) -> ProposalView:
    record = db.scalar(
        select(ApprovalProposal).where(
            ApprovalProposal.id == identity, ApprovalProposal.owner_id == owner
        )
    )
    group = candidate_group(db, owner, identity)
    if group is None and record is None:
        raise ApiError(404, "approval_not_found", "Approval was not found.")
    candidate = candidate_view(db, group, settings) if group is not None else None
    if record is None and (candidate is None or candidate.status == "existing_tool"):
        raise ApiError(404, "approval_not_found", "Approval was not found.")
    if candidate is not None:
        version, checksum = candidate.evidence_version, candidate.evidence_digest
    else:
        assert record is not None
        version, checksum = record.evidence_version, record.evidence_digest
    evidence_status: Literal["current", "changed", "stale"] = "current"
    if candidate is None or candidate.proposal is None or candidate.status == "stale":
        evidence_status = "stale"
    elif record is not None and (version, checksum) != (
        record.evidence_version,
        record.evidence_digest,
    ):
        evidence_status = "changed"
    decision = record.status if record else "pending"
    status = decision
    if decision == "rejected" and evidence_status == "changed":
        status = "pending"
    if status == "pending" and (
        evidence_status == "stale"
        or (candidate is not None and candidate.status == "existing_tool")
    ):
        status = "stale"
    request = (
        db.scalar(select(BuildRequest).where(BuildRequest.proposal_id == identity))
        if record
        else None
    )
    build = None
    if request is not None:
        pinned = db.get_one(ApprovalRequirement, (identity, request.requirements_revision))
        build = BuildView(
            id=request.id,
            status=request.status,
            requirements_revision=request.requirements_revision,
            requires_reconsideration=(
                evidence_status != "current"
                or decision != "approved"
                or request.status in ("revision_requested", "cancelled")
                or candidate is None
                or candidate.status == "existing_tool"
                or pinned.evidence_digest != checksum
                or pinned.evidence_version != version
            ),
        )
    latest = latest_requirements(db, identity) if detail and record else None
    if record is not None:
        project, updated = record.project_slug, record.updated_at
    else:
        assert group is not None
        project, updated = group.project_slug, group.analyzed_at
    return ProposalView(
        id=identity,
        project_slug=project,
        approval_mode=current_mode(db, owner, project),
        group_id=group.id if group else None,
        decision_status=decision,
        status=status,
        evidence_status=evidence_status,
        evidence_version=version,
        evidence_digest=checksum,
        last_decision_id=record.last_decision_id if record else None,
        updated_at=updated,
        candidate=candidate,
        build=build,
        requirements=Requirements.model_validate(latest.details) if latest else None,
        revision=latest_revision(db, identity) if detail and record else None,
        history=decision_history(db, identity) if detail else None,
    )


def proposal_ids(db: Session, owner: UUID, project: str | None) -> ScalarResult[UUID]:
    current = (
        select(SkillCandidate.id.label("id"), ScriptGroup.analyzed_at.label("updated"))
        .join(ScriptGroup)
        .where(
            ScriptGroup.owner_id == owner,
            SkillCandidate.status != "existing_tool",
            ~select(ApprovalProposal.id).where(ApprovalProposal.id == SkillCandidate.id).exists(),
        )
    )
    historic = select(ApprovalProposal.id, ApprovalProposal.updated_at).where(
        ApprovalProposal.owner_id == owner
    )
    if project:
        current = current.where(ScriptGroup.project_slug == project)
        historic = historic.where(ApprovalProposal.project_slug == project)
    related = union(current, historic).subquery()
    return db.scalars(select(related.c.id).order_by(related.c.updated.desc(), related.c.id))


def checked_snapshot(view: ProposalView, expected: EvidenceMatch) -> None:
    if (view.evidence_version, view.evidence_digest) != (
        expected.evidence_version,
        expected.evidence_digest,
    ):
        raise ApiError(
            409, "approval_evidence_changed", "Reload the proposal and review its evidence."
        )
    if view.last_decision_id != expected.expected_decision_id:
        raise ApiError(
            409, "approval_decision_changed", "Reload the proposal and review the latest decision."
        )


def lock_sources(db: Session, view: ProposalView) -> bool:
    candidate = view.candidate
    if candidate is None or not candidate.source_ids:
        return False
    locked = set(
        db.scalars(
            select(Script.id)
            .where(
                Script.id.in_(candidate.source_ids),
                Script.expires_at > func.clock_timestamp(),
                Script.review_status == "passed",
            )
            .order_by(Script.id)
            .with_for_update()
        )
    )
    return locked == set(candidate.source_ids)


def live_candidate(view: ProposalView) -> CandidateView:
    candidate = view.candidate
    if candidate is None or candidate.proposal is None or view.evidence_status == "stale":
        raise ApiError(409, "approval_evidence_stale", "Refresh the analysis before proceeding.")
    return candidate


def store_requirements(
    db: Session,
    identity: UUID,
    evidence_version: int,
    evidence_digest: str,
    requirements: Requirements,
) -> int:
    previous = latest_requirements(db, identity)
    revision = previous.revision + 1 if previous else 1
    details = dict(previous.details) if previous is not None else {}
    details.update(requirements.model_dump(mode="json", exclude_unset=True))
    db.add(
        ApprovalRequirement(
            proposal_id=identity,
            revision=revision,
            evidence_version=evidence_version,
            evidence_digest=evidence_digest,
            details=details,
        )
    )
    db.flush()
    return revision


def request_revision(
    db: Session,
    identity: UUID,
    evidence_version: int,
    evidence_digest: str,
    reason: str,
    comment: str | None,
    requirements: Requirements | None,
    publication_id: UUID | None = None,
) -> int:
    updates = (requirements or Requirements()).model_dump(
        exclude_unset=True, exclude={"rules_reviewed"}
    )
    if not comment and not any(value is not None for value in updates.values()):
        raise ApiError(422, "approval_revision_required", "Describe the requested changes.")
    changed = Requirements.model_validate(
        {**updates, "rules_reviewed": False, "operator_comment": comment}
    )
    revision = store_requirements(db, identity, evidence_version, evidence_digest, changed)
    db.add(
        RevisionRequest(
            proposal_id=identity,
            requirements_revision=revision,
            reason=reason,
            publication_id=publication_id,
        )
    )
    return revision


def prior_decision(
    db: Session, identity: UUID, key: UUID, request_digest: str
) -> ApprovalDecision | None:
    prior = db.scalar(
        select(ApprovalDecision).where(
            ApprovalDecision.proposal_id == identity, ApprovalDecision.request_key == key
        )
    )
    if prior is not None and prior.request_digest != request_digest:
        raise ApiError(
            409, "approval_idempotency_conflict", "This key already refers to another decision."
        )
    return prior


def approve(db: Session, view: ProposalView, body: ProposalDecisionInput) -> None:
    record = db.get_one(ApprovalProposal, view.id)
    require_manual(db, record.owner_id, view.project_slug)
    candidate = live_candidate(view)
    assert candidate.proposal is not None
    if candidate.status == "existing_tool":
        raise ApiError(409, "approval_already_covered", "An available tool covers this proposal.")
    if candidate.proposal.conflicts:
        raise ApiError(
            409, "approval_semantic_conflict", "Resolve the semantic conflicts before approval."
        )
    if body.requirements is None or not body.requirements.rules_reviewed:
        raise ApiError(
            422, "approval_rules_required", "Confirm the business rules before approval."
        )
    if not lock_sources(db, view):
        raise ApiError(
            409, "approval_evidence_stale", "One or more sources are no longer available."
        )
    revision = store_requirements(
        db,
        view.id,
        view.evidence_version,
        view.evidence_digest,
        body.requirements,
    )
    build = db.scalar(select(BuildRequest).where(BuildRequest.proposal_id == view.id))
    if build is None:
        db.add(BuildRequest(proposal_id=view.id, requirements_revision=revision))
    elif build.status in ("awaiting_builder", "revision_requested") and build.job_id is None:
        build.requirements_revision = revision
        build.status = "awaiting_builder"
    else:
        raise ApiError(
            409, "approval_build_started", "This request already has a development history."
        )


def merge(
    db: Session, owner: UUID, view: ProposalView, body: ProposalDecisionInput, settings: Settings
) -> UUID:
    target = body.target
    if target is None or target.candidate_id == view.id:
        raise ApiError(422, "approval_merge_target_required", "Choose another proposal.")
    other_group = candidate_group(db, owner, target.candidate_id)
    if other_group is None or other_group.project_slug != view.project_slug:
        raise ApiError(404, "approval_not_found", "Approval was not found.")
    other = view_proposal(db, owner, target.candidate_id, settings)
    checked_snapshot(other, target)
    live_candidate(other)
    live_candidate(view)
    if other.status not in {"pending", "deferred", "changes_requested"} or other.build is not None:
        raise ApiError(409, "approval_merge_target_conflict", "The target is not open for merging.")
    if view.group_id is None or not lock_sources(db, other) or not lock_sources(db, view):
        raise ApiError(
            409, "approval_evidence_stale", "One or more sources are no longer available."
        )
    apply_decision(
        db,
        owner,
        other_group.id,
        Decision(
            action="merge",
            other_group_id=view.group_id,
            reason="same_purpose",
        ),
    )
    sync_candidates(db, owner, view.project_slug, settings.pattern_min_tasks, settings)
    return other.id


def decide_proposal(
    db: Session, actor: User, identity: UUID, body: ProposalDecisionInput, settings: Settings
) -> ApprovalDecision:
    owner = actor.id
    initial = view_proposal(db, owner, identity, settings)
    lock_scope(db, owner, initial.project_slug)
    db.expire_all()
    view = view_proposal(db, owner, identity, settings)
    payload = body.model_dump(mode="json", exclude={"request_key"})
    if (
        payload["requirements"] is not None
        and payload["requirements"].get("operator_comment") is None
    ):
        payload["requirements"].pop("operator_comment")
    checksum = digest(payload)
    if prior := prior_decision(db, identity, body.request_key, checksum):
        return prior
    checked_snapshot(view, body)
    if body.target is not None and body.action != "merge":
        raise ApiError(422, "approval_unexpected_target", "Only merge accepts a target.")
    if body.requirements is not None and body.action not in {"approve", "request_changes"}:
        raise ApiError(
            422, "approval_unexpected_requirements", "This action does not accept requirements."
        )
    previous = view.decision_status
    effective = view.status if view.status != "stale" else previous
    target_status = proposal_transition(effective, body.action)
    record = db.get(ApprovalProposal, identity)
    if record is None:
        record = ApprovalProposal(
            id=identity,
            owner_id=owner,
            project_slug=view.project_slug,
            evidence_version=view.evidence_version,
            evidence_digest=view.evidence_digest,
        )
        db.add(record)
        db.flush()
    revision = None
    if body.action == "approve":
        approve(db, view, body)
    elif body.action == "request_changes":
        revision = request_revision(
            db,
            identity,
            view.evidence_version,
            view.evidence_digest,
            body.reason,
            body.comment,
            body.requirements,
        )
        build = db.scalar(select(BuildRequest).where(BuildRequest.proposal_id == identity))
        if build is not None and build.status in (
            "awaiting_builder",
            "queued",
            "building",
            "reviewing",
            "awaiting_testing",
            "awaiting_publication",
            "failed",
            "cancelled",
        ):
            build.status = "revision_requested"
    related = merge(db, owner, view, body, settings) if body.action == "merge" else None
    decision = ApprovalDecision(
        id=uuid4(),
        proposal_id=identity,
        request_key=body.request_key,
        request_digest=checksum,
        actor_id=owner,
        actor_role=actor.role_name,
        owner_id=owner,
        project_slug=view.project_slug,
        stage="proposal",
        action=body.action,
        reason=body.reason,
        comment=body.comment,
        evidence_version=view.evidence_version,
        evidence_digest=view.evidence_digest,
        previous_status=previous,
        new_status=target_status,
        checks={
            "current_evidence": view.evidence_status != "stale",
            "source_count": len(view.candidate.source_ids) if view.candidate is not None else 0,
            "registry_checked": body.action == "approve",
            "merged_into": str(related) if related else None,
            "requirements_revision": revision,
        },
    )
    db.add(decision)
    record.status = target_status
    record.evidence_version = view.evidence_version
    record.evidence_digest = view.evidence_digest
    record.last_decision_id = decision.id
    record.updated_at = datetime.now(UTC)
    db.add(
        AuditLog(
            actor_id=owner,
            action=f"approval.{body.action}",
            details={
                "proposal_id": str(identity),
                "decision_id": str(decision.id),
                "project": view.project_slug,
            },
        )
    )
    db.flush()
    return decision
