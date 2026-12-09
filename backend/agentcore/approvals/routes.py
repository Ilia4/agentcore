from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request
from pydantic import AwareDatetime
from sqlalchemy import func, select

from agentcore.api.errors import ApiError
from agentcore.approvals.filters import ApprovalFilters
from agentcore.approvals.models import ApprovalDecision
from agentcore.approvals.proposals import decide_proposal, proposal_ids, view_proposal
from agentcore.approvals.schemas import (
    DecisionPage,
    DecisionView,
    ProposalDecisionInput,
    ProposalPage,
    ProposalView,
)
from agentcore.db.dependencies import DbSession
from agentcore.gateway.limits import rate_limit
from agentcore.identity.sessions import Authenticated, CsrfProtected, Principal

router = APIRouter(prefix="/api/v1/approvals", tags=["approvals"])


def writable(actor: Principal, db: DbSession) -> None:
    if actor.user.role_name not in {"admin", "reviewer"}:
        raise ApiError(403, "forbidden", "You do not have permission.")
    rate_limit(db, subject=str(actor.user.id), action="approval_decisions", maximum=60)


@router.get("")
def list_approvals(
    actor: Authenticated,
    db: DbSession,
    request: Request,
    filters: Annotated[ApprovalFilters, Depends()],
    stage: Literal["proposal"] = "proposal",
    project: Annotated[str | None, Query(max_length=64)] = None,
    status: Literal[
        "pending", "approved", "rejected", "deferred", "changes_requested", "merged", "stale"
    ]
    | None = None,
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
    offset: Annotated[int, Query(ge=0, le=10_000)] = 0,
) -> ProposalPage:
    settings = request.app.state.settings
    items = []
    total = 0
    for identity in proposal_ids(db, actor.user.id, project):
        try:
            view = view_proposal(db, actor.user.id, identity, settings)
        except ApiError as exc:
            if exc.status != 404:
                raise
            continue
        if status is not None and view.status != status:
            continue
        if not filters.matches(db, view):
            continue
        if filters.sort != "newest" or offset <= total < offset + limit:
            items.append(view)
        total += 1
    if filters.sort != "newest":
        items.sort(key=filters.sort_key)
        items = items[offset : offset + limit]
    return ProposalPage(items=items, total=total)


@router.get("/history")
def approval_history(
    actor: Authenticated,
    db: DbSession,
    project: Annotated[str | None, Query(max_length=64)] = None,
    since: AwareDatetime | None = None,
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
    offset: Annotated[int, Query(ge=0, le=10_000)] = 0,
) -> DecisionPage:
    query = select(ApprovalDecision).where(ApprovalDecision.owner_id == actor.user.id)
    if project:
        query = query.where(ApprovalDecision.project_slug == project)
    if since is not None:
        query = query.where(ApprovalDecision.created_at >= since)
    total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
    rows = db.scalars(
        query.order_by(
            ApprovalDecision.created_at.desc(),
            ApprovalDecision.id,
        )
        .limit(limit)
        .offset(offset)
    )
    return DecisionPage(total=total, items=[DecisionView.model_validate(row) for row in rows])


@router.get("/{approval_id}")
def get_approval(
    approval_id: UUID,
    actor: Authenticated,
    db: DbSession,
    request: Request,
) -> ProposalView:
    return view_proposal(db, actor.user.id, approval_id, request.app.state.settings, detail=True)


@router.post("/{approval_id}/decisions")
def post_decision(
    approval_id: UUID,
    body: ProposalDecisionInput,
    actor: CsrfProtected,
    db: DbSession,
    request: Request,
) -> DecisionView:
    writable(actor, db)
    decision = decide_proposal(db, actor.user, approval_id, body, request.app.state.settings)
    result = DecisionView.model_validate(decision)
    db.commit()
    return result
