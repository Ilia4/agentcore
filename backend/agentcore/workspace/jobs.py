import re
from datetime import UTC, datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Query
from pydantic import AwareDatetime, BaseModel
from sqlalchemy import func, select

from agentcore.api.errors import ApiError
from agentcore.db.dependencies import DbSession
from agentcore.gateway.limits import rate_limit
from agentcore.identity.sessions import Authenticated
from agentcore.pipeline.models import PipelineStage
from agentcore.workspace.job_index import job_index
from agentcore.workspace.routes import Project

router = APIRouter(prefix="/api/v1/jobs", tags=["jobs"])
SAFE_CODE = re.compile(r"[a-z][a-z0-9_]{0,63}")


class WorkspaceJob(BaseModel):
    id: UUID
    kind: str
    status: str
    source: str
    reference_id: UUID
    project_slug: str
    agent_id: UUID | None
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    duration_ms: int | None
    attempts: int | None
    max_attempts: int | None
    deadline_at: datetime | None
    error: str | None
    bridge_id: UUID | None
    lease_state: Literal["valid", "expired"] | None
    cancel_requested: bool


class WorkspaceJobsPage(BaseModel):
    items: list[WorkspaceJob]
    total: int


class WorkspaceJobTransition(BaseModel):
    state: str
    observed_at: datetime
    reason: str | None = None


class WorkspaceJobDetail(BaseModel):
    job: WorkspaceJob
    observations: list[WorkspaceJobTransition]
    wait_reason: str | None


def safe_code(value) -> str | None:
    return value if isinstance(value, str) and SAFE_CODE.fullmatch(value) else None


def shape(row, now: datetime) -> WorkspaceJob:
    values = dict(row)
    expiry = values.pop("lease_expires_at")
    values["lease_state"] = ("valid" if expiry > now else "expired") if expiry else None
    values["error"] = safe_code(values["error"])
    if values["duration_ms"] is None and values["started_at"] and values["finished_at"]:
        elapsed = values["finished_at"] - values["started_at"]
        if elapsed.total_seconds() >= 0:
            values["duration_ms"] = int(elapsed.total_seconds() * 1000)
    return WorkspaceJob.model_validate(values)


@router.get("")
def list_jobs(
    actor: Authenticated,
    db: DbSession,
    project: Project = None,
    kind: Annotated[str | None, Query(min_length=1, max_length=64)] = None,
    status: Annotated[str | None, Query(min_length=1, max_length=32)] = None,
    agent_id: UUID | None = None,
    synthetic: bool | None = None,
    since: AwareDatetime | None = None,
    before: AwareDatetime | None = None,
    sort: Literal["newest", "oldest"] = "newest",
    limit: Annotated[int, Query(ge=1, le=50)] = 25,
    offset: Annotated[int, Query(ge=0, le=10_000)] = 0,
) -> WorkspaceJobsPage:
    owner = actor.user.id
    rate_limit(db, subject=str(owner), action="jobs_read", maximum=60)
    if since and before and since >= before:
        raise ApiError(422, "invalid_range", "The end must follow the start.")
    rows = job_index(owner, project)
    query = select(rows)
    for column, value in (
        (rows.c.kind, kind),
        (rows.c.status, status),
        (rows.c.agent_id, agent_id),
    ):
        if value is not None:
            query = query.where(column == value)
    if synthetic is not None:
        cohort = rows.c.project_slug.startswith("synthetic-")
        query = query.where(cohort if synthetic else ~cohort)
    if since:
        query = query.where(rows.c.created_at >= since)
    if before:
        query = query.where(rows.c.created_at < before)
    total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
    ordered = rows.c.created_at.desc() if sort == "newest" else rows.c.created_at.asc()
    now = datetime.now(UTC)
    records = db.execute(query.order_by(ordered, rows.c.id).limit(limit).offset(offset)).mappings()
    return WorkspaceJobsPage(total=total, items=[shape(row, now) for row in records])


@router.get("/{identity}")
def job_detail(
    identity: UUID,
    actor: Authenticated,
    db: DbSession,
    project: Project = None,
) -> WorkspaceJobDetail:
    owner = actor.user.id
    rate_limit(db, subject=str(owner), action="jobs_read", maximum=60)
    rows = job_index(owner, project)
    row = db.execute(select(rows).where(rows.c.id == identity)).mappings().one_or_none()
    if row is None:
        raise ApiError(404, "job_not_found", "Job was not found.")
    job = shape(row, datetime.now(UTC))
    observed = [WorkspaceJobTransition(state="created", observed_at=job.created_at)]
    if job.source == "bridge":
        stages = db.execute(
            select(PipelineStage.state, PipelineStage.created_at, PipelineStage.reason)
            .where(PipelineStage.job_id == job.id, PipelineStage.pipeline_id == job.reference_id)
            .order_by(PipelineStage.created_at.desc(), PipelineStage.id)
            .limit(25)
        )
        observed.extend(
            WorkspaceJobTransition(state=state, observed_at=at, reason=safe_code(reason))
            for state, at, reason in stages
        )
    if job.started_at:
        observed.append(WorkspaceJobTransition(state="started", observed_at=job.started_at))
    if job.finished_at:
        observed.append(
            WorkspaceJobTransition(state=job.status, observed_at=job.finished_at, reason=job.error)
        )
    return WorkspaceJobDetail(
        job=job,
        observations=sorted(observed, key=lambda value: value.observed_at),
        wait_reason=("awaiting_bridge" if job.source == "bridge" else "queued")
        if job.status == "queued"
        else None,
    )
