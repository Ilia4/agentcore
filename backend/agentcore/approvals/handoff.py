from uuid import UUID

from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from agentcore.api.errors import ApiError
from agentcore.approvals.models import ApprovalProposal, ApprovalRequirement, BuildRequest
from agentcore.approvals.modes import require_manual
from agentcore.approvals.proposals import live_candidate, lock_sources, view_proposal
from agentcore.approvals.schemas import Requirements
from agentcore.config import Settings
from agentcore.patterns.grouping import lock_scope


class ApprovedBuildInput(BaseModel):
    request_id: UUID
    proposal_id: UUID
    owner_id: UUID
    project_slug: str
    requirements_revision: int
    evidence_version: int
    evidence_digest: str
    requirements: Requirements
    source_ids: list[UUID]
    proposal_kind: str
    related_tool_ids: list[str]
    title: str
    category: str
    purpose: str


def approved_build_input(
    db: Session,
    owner: UUID,
    request_id: UUID,
    settings: Settings,
    *,
    for_pipeline: bool = False,
) -> ApprovedBuildInput:
    """Resolve the approved input inside the caller's claim transaction."""
    row = db.execute(
        select(BuildRequest, ApprovalProposal)
        .join(ApprovalProposal, ApprovalProposal.id == BuildRequest.proposal_id)
        .where(BuildRequest.id == request_id, ApprovalProposal.owner_id == owner)
    ).one_or_none()
    if row is None:
        raise ApiError(404, "approval_build_not_found", "Build request was not found.")
    build, record = row
    lock_scope(db, owner, record.project_slug)
    db.refresh(record)
    db.refresh(build)
    require_manual(db, owner, record.project_slug)
    view = view_proposal(db, owner, record.id, settings)
    allowed = (
        {
            "awaiting_builder",
            "queued",
            "building",
            "reviewing",
            "awaiting_testing",
            "awaiting_publication",
        }
        if for_pipeline
        else {"awaiting_builder"}
    )
    if (
        build.status not in allowed
        or build.job_id is not None
        or view.build is None
        or view.build.requires_reconsideration
    ):
        raise ApiError(
            409, "approval_build_blocked", "The build request needs a new review or is in progress."
        )
    candidate = live_candidate(view)
    assert candidate.proposal is not None
    if candidate.proposal.conflicts or not lock_sources(db, view):
        raise ApiError(
            409, "approval_build_blocked", "The approved sources are no longer eligible."
        )
    pinned = db.get_one(ApprovalRequirement, (record.id, build.requirements_revision))
    requirements = Requirements.model_validate(pinned.details)
    if not requirements.rules_reviewed:
        raise ApiError(409, "approval_build_blocked", "Business rules need manual confirmation.")
    return ApprovedBuildInput(
        request_id=build.id,
        proposal_id=record.id,
        owner_id=owner,
        project_slug=record.project_slug,
        requirements_revision=pinned.revision,
        evidence_version=pinned.evidence_version,
        evidence_digest=pinned.evidence_digest,
        requirements=requirements,
        source_ids=candidate.source_ids,
        proposal_kind=candidate.proposal.proposal_kind,
        related_tool_ids=[value.tool_id for value in candidate.proposal.related_tools],
        title=candidate.proposal.name,
        category=candidate.proposal.category,
        purpose=candidate.proposal.purpose,
    )
