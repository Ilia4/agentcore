from datetime import datetime
from decimal import Decimal
from typing import Annotated, Literal, cast
from uuid import UUID

from fastapi import APIRouter, Query, Request, Response
from pydantic import AwareDatetime, ConfigDict, JsonValue
from sqlalchemy import func, or_, select

from agentcore.ai.budget import BudgetLimits, balance, limits_for
from agentcore.ai.contracts import Role, Usage, WireModel
from agentcore.ai.models import AIJob, BudgetReservation, ModelPrice
from agentcore.api.errors import ApiError
from agentcore.approvals.models import ApprovalRequirement
from agentcore.approvals.routes import writable
from agentcore.approvals.schemas import Requirements
from agentcore.builder.context import approved_sources
from agentcore.builder.models import BuildArtifact
from agentcore.builder.packages import bounded_diff
from agentcore.db.dependencies import DbSession
from agentcore.identity.sessions import Authenticated, CsrfProtected
from agentcore.patterns.grouping import lock_scope
from agentcore.pipeline.models import PipelineRun, PipelineStage
from agentcore.pipeline.service import (
    TERMINAL,
    current_input,
    halt_job,
    start,
    tester_input,
    transition,
)
from agentcore.registry.models import SkillPackage, SkillVersion
from agentcore.reviewer.models import ReviewResult
from agentcore.static_analysis.models import StaticRun

router = APIRouter(prefix="/api/v1/pipelines", tags=["build-pipeline"])


class PipelineStart(WireModel):
    build_request_id: UUID
    allow_synthetic_transfer: bool


class PipelineView(WireModel):
    model_config = ConfigDict(from_attributes=True, extra="forbid")

    id: UUID
    build_request_id: UUID
    proposal_id: UUID
    project_slug: str
    title: str
    category: str
    purpose: str
    source_count: int
    requirements_revision: int
    evidence_version: int
    evidence_digest: str
    status: str
    next_role: Role
    attempts: int
    error: str | None
    artifact_id: UUID | None
    active_job_id: UUID | None
    created_at: datetime
    updated_at: datetime
    finished_at: datetime | None
    deadline: datetime
    synthetic: Literal[True] = True


class PipelineSummary(PipelineView):
    observed_tokens: int | None
    charged_tokens: int
    max_tokens: int
    held_tokens: int
    estimated_ceiling: Decimal | None
    observed_cost: Literal[None] = None


class PipelinePage(WireModel):
    items: list[PipelineSummary]
    total: int


class PipelineTesterRequest(WireModel):
    model_config = ConfigDict(from_attributes=True, extra="forbid")

    id: UUID
    artifact_id: UUID
    review_id: UUID
    static_run_id: UUID
    digest: str
    created_at: datetime
    independent_execution: Literal[False] = False


class PipelineDetail(PipelineView):
    requirements: Requirements
    tester_request: PipelineTesterRequest | None
    feedback: list[dict[str, JsonValue]]


class PipelineStageView(WireModel):
    model_config = ConfigDict(from_attributes=True, extra="forbid")

    id: UUID
    state: str
    reason: str | None
    job_id: UUID | None
    created_at: datetime


class PipelineAttempt(WireModel):
    model_config = ConfigDict(from_attributes=True, extra="forbid")

    id: UUID
    attempt_id: UUID
    bridge_id: UUID
    role: Role
    status: str
    error: str | None
    created_at: datetime
    lease_expires_at: datetime | None
    finished_at: datetime | None


class PipelineMeter(WireModel):
    job_id: UUID
    bridge_id: UUID
    role: Role
    usage: Usage | None
    reserved_tokens: int
    reserved_calls: int
    budget_status: str
    price_version: str | None
    currency: str | None
    estimated_ceiling: Decimal | None
    observed_cost: Literal[None] = None
    created_at: datetime


class PipelineBudget(WireModel):
    limits: BudgetLimits
    meters: list[PipelineMeter]
    charged_tokens: int
    held_tokens: int
    observed_tokens: int | None
    attempts_with_tokens: int
    attempted_jobs: int
    tester_dispatched: Literal[False] = False


class PipelineReview(WireModel):
    model_config = ConfigDict(from_attributes=True, extra="forbid")

    id: UUID
    job_id: UUID
    artifact_id: UUID
    digest: str
    agent_id: UUID
    model: str | None
    prompt_version: str
    verdict: str
    details: dict[str, JsonValue]
    created_at: datetime


class PipelineStaticReport(WireModel):
    model_config = ConfigDict(from_attributes=True, extra="forbid")

    id: UUID
    digest: str
    status: str
    policy_version: str
    analyzer_version: str
    duration_ms: int
    findings: list[dict[str, JsonValue]]


class PipelinePackage(WireModel):
    id: UUID
    version_id: UUID
    version: str
    digest: str
    status: str
    created_at: datetime


class PipelinePackageDetail(PipelinePackage):
    files: dict[str, str]
    compare_files: dict[str, str] | None
    diff: list[str]
    diff_truncated: bool
    static_reports: list[PipelineStaticReport]


def get_run(db: DbSession, owner: UUID, identity: UUID) -> PipelineRun:
    run = db.get(PipelineRun, identity)
    if run is None or run.owner_id != owner:
        raise ApiError(404, "pipeline_not_found", "Build pipeline was not found.")
    return run


def metered_rows(
    db: DbSession, run: PipelineRun
) -> list[tuple[AIJob, BudgetReservation, ModelPrice | None]]:
    rows = db.execute(
        select(AIJob, BudgetReservation, ModelPrice)
        .join(BudgetReservation, BudgetReservation.job_id == AIJob.id)
        .outerjoin(ModelPrice, ModelPrice.id == BudgetReservation.price_id)
        .where(
            AIJob.pipeline_id == run.id,
            AIJob.owner_id == run.owner_id,
            AIJob.project_slug == run.project_slug,
        )
        .order_by(AIJob.created_at, AIJob.id)
    )
    return [(job, budget, price) for job, budget, price in rows]


@router.get("")
def list_pipelines(
    actor: Authenticated,
    db: DbSession,
    project: Annotated[str | None, Query(max_length=64)] = None,
    status: Annotated[str | None, Query(max_length=32)] = None,
    search: Annotated[str | None, Query(max_length=100)] = None,
    bridge_id: UUID | None = None,
    role: Role | None = None,
    model: Annotated[str | None, Query(max_length=128)] = None,
    since: AwareDatetime | None = None,
    before: AwareDatetime | None = None,
    category: Annotated[str | None, Query(max_length=64)] = None,
    min_tokens: Annotated[int | None, Query(ge=0)] = None,
    min_attempts: Annotated[int | None, Query(ge=0)] = None,
    sort: Literal["newest", "oldest", "tokens", "attempts"] = "newest",
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
    offset: Annotated[int, Query(ge=0, le=10_000)] = 0,
) -> PipelinePage:
    observed = (
        select(func.sum(BudgetReservation.observed_tokens))
        .join(AIJob)
        .where(
            AIJob.pipeline_id == PipelineRun.id,
            AIJob.owner_id == PipelineRun.owner_id,
            AIJob.project_slug == PipelineRun.project_slug,
        )
        .scalar_subquery()
    )
    query = select(PipelineRun).where(PipelineRun.owner_id == actor.user.id)
    if project:
        query = query.where(PipelineRun.project_slug == project)
    if status:
        query = query.where(PipelineRun.status == status)
    if search:
        query = query.where(
            or_(
                PipelineRun.title.icontains(search, autoescape=True),
                PipelineRun.purpose.icontains(search, autoescape=True),
            )
        )
    if since is not None:
        query = query.where(PipelineRun.created_at >= since)
    if before is not None:
        query = query.where(PipelineRun.created_at < before)
    if category:
        query = query.where(PipelineRun.category == category)
    if min_tokens is not None:
        query = query.where(observed >= min_tokens)
    if min_attempts is not None:
        query = query.where(PipelineRun.attempts >= min_attempts)
    if bridge_id is not None or role is not None or model is not None:
        jobs = select(AIJob.id).where(
            AIJob.pipeline_id == PipelineRun.id,
            AIJob.owner_id == PipelineRun.owner_id,
            AIJob.project_slug == PipelineRun.project_slug,
        )
        if bridge_id is not None:
            jobs = jobs.where(AIJob.bridge_id == bridge_id)
        if role:
            jobs = jobs.where(AIJob.role == role)
        if model:
            jobs = jobs.where(AIJob.usage["model"].astext == model)
        query = query.where(jobs.exists())
    total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
    ordering = {
        "newest": PipelineRun.created_at.desc(),
        "oldest": PipelineRun.created_at.asc(),
        "tokens": observed.desc().nulls_last(),
        "attempts": PipelineRun.attempts.desc(),
    }
    items = []
    for run in db.scalars(
        query.order_by(ordering[sort], PipelineRun.id).limit(limit).offset(offset)
    ):
        budgets = [budget for _, budget, _ in metered_rows(db, run)]
        known = [row.observed_tokens for row in budgets if row.observed_tokens is not None]
        quotes = [row.estimated_ceiling for row in budgets if row.status != "released"]
        items.append(
            PipelineSummary(
                **PipelineView.model_validate(run).model_dump(),
                observed_tokens=sum(known) if known else None,
                charged_tokens=sum(balance(row, "tokens") for row in budgets),
                max_tokens=limits_for(db, run.owner_id, run.project_slug).max_tokens,
                held_tokens=sum(
                    row.tokens for row in budgets if row.status in {"held", "reserved"}
                ),
                estimated_ceiling=sum((q for q in quotes if q is not None), Decimal(0))
                if quotes and all(q is not None for q in quotes)
                else None,
            )
        )
    return PipelinePage(items=items, total=total)


@router.post("", status_code=201)
def start_pipeline(
    body: PipelineStart, actor: CsrfProtected, db: DbSession, request: Request
) -> PipelineView:
    writable(actor, db)
    run = start(
        db,
        actor.user.id,
        body.build_request_id,
        request.app.state.settings,
        allow_synthetic_transfer=body.allow_synthetic_transfer,
    )
    value = PipelineView.model_validate(run)
    db.commit()
    return value


@router.get("/{identity}")
def inspect_pipeline(
    identity: UUID, actor: Authenticated, db: DbSession, request: Request
) -> PipelineDetail:
    run = get_run(db, actor.user.id, identity)
    requirements = db.get_one(ApprovalRequirement, (run.proposal_id, run.requirements_revision))
    handoff = (
        tester_input(db, run, request.app.state.settings)
        if run.status == "awaiting_testing"
        else None
    )
    return PipelineDetail(
        **PipelineView.model_validate(run).model_dump(),
        requirements=Requirements.model_validate(requirements.details),
        tester_request=PipelineTesterRequest.model_validate(handoff[0]) if handoff else None,
        feedback=run.feedback,
    )


@router.get("/{identity}/stages")
def stages(identity: UUID, actor: Authenticated, db: DbSession) -> list[PipelineStageView]:
    run = get_run(db, actor.user.id, identity)
    return [
        PipelineStageView.model_validate(row)
        for row in db.scalars(
            select(PipelineStage)
            .where(PipelineStage.pipeline_id == run.id)
            .order_by(PipelineStage.created_at, PipelineStage.id)
        )
    ]


@router.get("/{identity}/attempts")
def attempts(identity: UUID, actor: Authenticated, db: DbSession) -> list[PipelineAttempt]:
    run = get_run(db, actor.user.id, identity)
    return [PipelineAttempt.model_validate(job) for job, _, _ in metered_rows(db, run)]


@router.get("/{identity}/usage")
def usage(identity: UUID, actor: Authenticated, db: DbSession) -> PipelineBudget:
    run = get_run(db, actor.user.id, identity)
    rows = metered_rows(db, run)
    values = [
        PipelineMeter(
            job_id=job.id,
            bridge_id=job.bridge_id,
            role=cast(Role, job.role),
            usage=Usage.model_validate(job.usage) if job.usage is not None else None,
            reserved_tokens=reservation.tokens,
            reserved_calls=reservation.calls,
            budget_status=reservation.status,
            estimated_ceiling=reservation.estimated_ceiling,
            price_version=price.version if price else None,
            currency=price.currency if price else None,
            created_at=job.created_at,
        )
        for job, reservation, price in rows
    ]
    known = [
        item.usage.total_tokens
        for item in values
        if item.usage is not None and item.usage.total_tokens is not None
    ]
    return PipelineBudget(
        limits=limits_for(db, run.owner_id, run.project_slug),
        meters=values,
        charged_tokens=sum(balance(reservation, "tokens") for _, reservation, _ in rows),
        held_tokens=sum(
            reservation.tokens
            for _, reservation, _ in rows
            if reservation.status in {"held", "reserved"}
        ),
        observed_tokens=sum(known) if known else None,
        attempts_with_tokens=len(known),
        attempted_jobs=sum(job.lease_hash is not None for job, _, _ in rows),
    )


@router.get("/{identity}/reviews")
def reviews(identity: UUID, actor: Authenticated, db: DbSession) -> list[PipelineReview]:
    run = get_run(db, actor.user.id, identity)
    return [
        PipelineReview.model_validate(row)
        for row in db.scalars(
            select(ReviewResult)
            .join(BuildArtifact)
            .where(BuildArtifact.pipeline_id == run.id)
            .order_by(ReviewResult.created_at, ReviewResult.id)
        )
    ]


def package_view(artifact: BuildArtifact, version: SkillVersion) -> PipelinePackage:
    return PipelinePackage(
        id=artifact.id,
        version_id=version.id,
        version=version.version,
        digest=artifact.digest,
        status=version.status,
        created_at=artifact.created_at,
    )


@router.get("/{identity}/packages")
def packages(identity: UUID, actor: Authenticated, db: DbSession) -> list[PipelinePackage]:
    run = get_run(db, actor.user.id, identity)
    rows = db.execute(
        select(BuildArtifact, SkillVersion)
        .join(SkillVersion)
        .where(
            BuildArtifact.pipeline_id == run.id,
        )
        .order_by(BuildArtifact.created_at, BuildArtifact.id)
    )
    return [package_view(artifact, version) for artifact, version in rows]


def package_files(
    db: DbSession,
    run: PipelineRun,
    artifact_id: UUID,
) -> tuple[BuildArtifact, SkillVersion, SkillPackage]:
    row = db.execute(
        select(BuildArtifact, SkillVersion, SkillPackage)
        .join(SkillVersion, SkillVersion.id == BuildArtifact.version_id)
        .join(SkillPackage, SkillPackage.id == SkillVersion.package_id)
        .where(BuildArtifact.pipeline_id == run.id, BuildArtifact.id == artifact_id)
    ).one_or_none()
    if row is None:
        raise ApiError(404, "pipeline_package_not_found", "Build package was not found.")
    return row[0], row[1], row[2]


@router.get("/{identity}/packages/{artifact_id}")
def inspect_package(
    identity: UUID,
    artifact_id: UUID,
    actor: Authenticated,
    db: DbSession,
    response: Response,
    compare: UUID | None = None,
) -> PipelinePackageDetail:
    run = get_run(db, actor.user.id, identity)
    artifact, version, package = package_files(db, run, artifact_id)
    previous = package_files(db, run, compare) if compare is not None else None
    reports = db.scalars(
        select(StaticRun).where(StaticRun.artifact_id == artifact.id).order_by(StaticRun.created_at)
    )
    compare_files = previous[2].files if previous else None
    diff: list[str] = []
    truncated = False
    if previous is not None and compare_files is not None:
        diff, truncated = bounded_diff(
            compare_files.get("main.py", ""),
            package.files.get("main.py", ""),
            previous[1].version,
            version.version,
        )
    response.headers["Cache-Control"] = "no-store"
    return PipelinePackageDetail(
        **package_view(artifact, version).model_dump(),
        files=package.files,
        compare_files=compare_files,
        diff=diff,
        diff_truncated=truncated,
        static_reports=[PipelineStaticReport.model_validate(row) for row in reports],
    )


@router.get("/{identity}/sources")
def sources(
    identity: UUID,
    actor: Authenticated,
    db: DbSession,
    request: Request,
    response: Response,
) -> list[dict[str, JsonValue]]:
    run = get_run(db, actor.user.id, identity)
    accepted = current_input(db, run, request.app.state.settings)
    response.headers["Cache-Control"] = "no-store"
    return approved_sources(db, accepted)


@router.post("/{identity}/cancel")
def cancel_pipeline(identity: UUID, actor: CsrfProtected, db: DbSession) -> PipelineView:
    writable(actor, db)
    run = get_run(db, actor.user.id, identity)
    lock_scope(db, run.owner_id, run.project_slug)
    db.refresh(run)
    if run.status not in TERMINAL:
        halt_job(db, run)
        transition(db, run, "cancelled", "cancelled")
    value = PipelineView.model_validate(run)
    db.commit()
    return value
