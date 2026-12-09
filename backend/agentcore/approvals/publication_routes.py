from difflib import unified_diff
from itertools import islice
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Query, Request
from pydantic import AwareDatetime
from sqlalchemy import func, select

from agentcore.api.errors import ApiError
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
    PublicationPackageView,
    PublicationPage,
    PublicationView,
)
from agentcore.db.dependencies import DbSession
from agentcore.identity.sessions import Authenticated, CsrfProtected
from agentcore.registry.lifecycle import checked_package
from agentcore.registry.manifest import Manifest
from agentcore.registry.models import SkillVersion
from agentcore.registry.packages import TEST_FILE

router = APIRouter(prefix="/api/v1/approvals/publications", tags=["approvals"])


@router.get("")
def list_publications(
    actor: Authenticated,
    db: DbSession,
    request: Request,
    project: Annotated[str | None, Query(max_length=64)] = None,
    since: AwareDatetime | None = None,
    status: Literal["pending", "rejected", "revision_requested", "published"] | None = None,
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
    offset: Annotated[int, Query(ge=0, le=10_000)] = 0,
) -> PublicationPage:
    query = scoped_publications(actor.user.id)
    if project:
        query = query.where(ApprovalProposal.project_slug == project)
    if since is not None:
        query = query.where(PublicationReview.created_at >= since)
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


@router.get("/{publication_id}/package")
def get_review_package(
    publication_id: UUID, actor: Authenticated, db: DbSession
) -> PublicationPackageView:
    if actor.user.role_name not in {"admin", "reviewer"}:
        raise ApiError(403, "forbidden", "You do not have permission.")
    item = publication(db, actor.user.id, publication_id)
    version = item.version
    package = checked_package(db, version)
    if package.digest != item.review.package_digest:
        raise ApiError(409, "approval_package_changed", "Reload the exact draft version.")
    previous = db.scalar(
        select(SkillVersion)
        .where(
            SkillVersion.skill_id == item.skill.id,
            SkillVersion.created_at < version.created_at,
        )
        .order_by(SkillVersion.created_at.desc(), SkillVersion.id)
        .limit(1)
    )
    source = package.files["main.py"]
    diff, truncated = [], False
    if previous is not None:
        before = checked_package(db, previous).files["main.py"].splitlines()
        after = source.splitlines()
        diff = list(
            islice(
                unified_diff(
                    before[:1500], after[:1500], previous.version, version.version, lineterm=""
                ),
                241,
            )
        )
        truncated = max(len(before), len(after)) > 1500 or len(diff) > 240
    return PublicationPackageView(
        digest=package.digest,
        version_id=version.id,
        created_at=version.created_at,
        manifest=Manifest.model_validate(version.manifest),
        source=source,
        previous_version=previous.version if previous else None,
        diff=diff[:240],
        diff_truncated=truncated,
        test_files=sorted(name for name in package.files if TEST_FILE.fullmatch(name)),
    )
