from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Query, Request
from sqlalchemy import func, select

from agentcore.approvals.models import ApprovalProposal, PublicationReview
from agentcore.approvals.publications import (
    Publication,
    decide_publication,
    public_view,
    publication,
    scoped_publications,
)
from agentcore.approvals.routes import writable
from agentcore.approvals.schemas import (
    DecisionView,
    PublicationDecisionInput,
    PublicationPage,
    PublicationView,
)
from agentcore.db.dependencies import DbSession
from agentcore.identity.sessions import Authenticated, CsrfProtected

router = APIRouter(prefix="/api/v1/approvals/publications", tags=["approvals"])


@router.get("")
def list_publications(
    actor: Authenticated,
    db: DbSession,
    request: Request,
    project: Annotated[str | None, Query(max_length=64)] = None,
    status: Literal["pending", "rejected", "revision_requested", "published"] | None = None,
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
    offset: Annotated[int, Query(ge=0, le=10_000)] = 0,
) -> PublicationPage:
    query = scoped_publications(actor.user.id)
    if project:
        query = query.where(ApprovalProposal.project_slug == project)
    if status:
        query = query.where(PublicationReview.status == status)
    total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
    items = db.execute(
        query.order_by(PublicationReview.created_at.desc(), PublicationReview.id)
        .limit(limit)
        .offset(offset)
    )
    return PublicationPage(
        total=total,
        items=[public_view(db, Publication(*row), request.app.state.settings) for row in items],
    )


@router.get("/{publication_id}")
def get_publication(
    publication_id: UUID, actor: Authenticated, db: DbSession, request: Request
) -> PublicationView:
    return public_view(
        db, publication(db, actor.user.id, publication_id), request.app.state.settings, detail=True
    )


@router.post("/{publication_id}/decisions")
def post_publication_decision(
    publication_id: UUID,
    body: PublicationDecisionInput,
    actor: CsrfProtected,
    db: DbSession,
    request: Request,
) -> DecisionView:
    writable(actor, db)
    record = decide_publication(db, actor.user, publication_id, body, request.app.state.settings)
    result = DecisionView.model_validate(record)
    db.commit()
    return result
