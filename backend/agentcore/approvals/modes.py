from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from agentcore.api.errors import ApiError
from agentcore.approvals.models import ApprovalMode, ApprovalProposal
from agentcore.approvals.schemas import ModeView
from agentcore.db.models import Agent, AuditLog
from agentcore.patterns.grouping import lock_scope
from agentcore.patterns.models import ScriptGroup


def current_mode(db: Session, owner: UUID, project: str) -> str:
    entry = db.get(ApprovalMode, (owner, project))
    return entry.mode if entry is not None else "manual"


def require_manual(db: Session, owner: UUID, project: str) -> None:
    if current_mode(db, owner, project) != "manual":
        raise ApiError(
            409,
            "approval_mode_blocks_build",
            "The current mode does not allow authorizing or starting development.",
        )


def mode_view(db: Session, owner: UUID, project: str) -> ModeView:
    available = db.scalar(
        select(
            or_(
                select(Agent.id)
                .where(Agent.owner_id == owner, Agent.project_slug == project)
                .exists(),
                select(ScriptGroup.id)
                .where(ScriptGroup.owner_id == owner, ScriptGroup.project_slug == project)
                .exists(),
                select(ApprovalProposal.id)
                .where(ApprovalProposal.owner_id == owner, ApprovalProposal.project_slug == project)
                .exists(),
            )
        )
    )
    if not available:
        raise ApiError(404, "approval_project_not_found", "Approval project was not found.")
    entry = db.get(ApprovalMode, (owner, project))
    return ModeView(
        project_slug=project,
        mode=entry.mode if entry else "manual",
        updated_at=entry.updated_at if entry else None,
    )


def set_mode(db: Session, owner: UUID, project: str, mode: str) -> ModeView:
    lock_scope(db, owner, project)
    db.expire_all()
    before = mode_view(db, owner, project)
    if mode == "semi_auto":
        raise ApiError(
            409, "semi_auto_unavailable", "Semi-auto requires budget controls and technical checks."
        )
    if before.mode == mode:
        return before
    entry = db.get(ApprovalMode, (owner, project))
    now = datetime.now(UTC)
    if entry is None:
        db.add(ApprovalMode(owner_id=owner, project_slug=project, mode=mode, updated_at=now))
    else:
        entry.mode = mode
        entry.updated_at = now
    db.add(
        AuditLog(
            actor_id=owner,
            action="approval.mode_changed",
            details={
                "project": project,
                "previous_mode": before.mode,
                "new_mode": mode,
                "result": "success",
            },
        )
    )
    db.flush()
    return ModeView(project_slug=project, mode=mode, updated_at=now)
