from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query
from sqlalchemy import func, select

from agentcore.api.errors import ApiError
from agentcore.db.dependencies import DbSession
from agentcore.evaluation.contracts import (
    BenchmarkSuitePage,
    BenchmarkSuiteView,
    BenchmarkTaskView,
    ProjectSlug,
    SuiteCreate,
    SuiteInput,
    TaskDetails,
)
from agentcore.evaluation.models import BenchmarkSuite, BenchmarkTask
from agentcore.evaluation.registry import (
    audit,
    checked_tasks,
    insert_suite,
    owned_suite,
    task_contract,
    task_view,
    tasks,
    view,
)
from agentcore.gateway.limits import rate_limit
from agentcore.gateway.routes import AdminRead, AdminWrite
from agentcore.identity.sessions import Authenticated

router = APIRouter(prefix="/api/v1/evaluation", tags=["evaluation"])


@router.get("/suites")
def list_suites(
    actor: Authenticated,
    db: DbSession,
    project: ProjectSlug | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
    offset: Annotated[int, Query(ge=0, le=10000)] = 0,
) -> BenchmarkSuitePage:
    query = select(BenchmarkSuite).where(BenchmarkSuite.owner_id == actor.user.id)
    if project is not None:
        query = query.where(BenchmarkSuite.project_slug == project)
    total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
    rows = db.scalars(
        query.order_by(BenchmarkSuite.created_at.desc(), BenchmarkSuite.id)
        .offset(offset)
        .limit(limit)
    )
    return BenchmarkSuitePage(items=[view(row) for row in rows], total=total)


@router.post("/suites", status_code=201)
def create_suite(actor: AdminWrite, db: DbSession, body: SuiteCreate) -> BenchmarkSuiteView:
    rate_limit(db, subject=f"evaluation:{actor.user.id}", action="benchmark-write", maximum=12)
    row = insert_suite(db, actor.user.id, body.project_slug, body)
    db.commit()
    return view(row)


@router.get("/suites/{identity}")
def get_suite(identity: UUID, actor: Authenticated, db: DbSession) -> BenchmarkSuiteView:
    return view(owned_suite(db, actor.user.id, identity))


@router.post("/suites/{identity}/revisions", status_code=201)
def revise_suite(
    identity: UUID, actor: AdminWrite, db: DbSession, body: SuiteInput
) -> BenchmarkSuiteView:
    rate_limit(db, subject=f"evaluation:{actor.user.id}", action="benchmark-write", maximum=12)
    previous = owned_suite(db, actor.user.id, identity)
    row = insert_suite(db, actor.user.id, previous.project_slug, body, previous=previous)
    db.commit()
    return view(row)


@router.post("/suites/{identity}/freeze")
def freeze_suite(identity: UUID, actor: AdminWrite, db: DbSession) -> BenchmarkSuiteView:
    row = owned_suite(db, actor.user.id, identity, lock=True)
    if row.status == "archived":
        raise ApiError(409, "benchmark_archived", "An archived benchmark cannot be frozen.")
    if row.status == "draft":
        checked_tasks(db, row)
        row.status = "frozen"
        audit(db, row, "suite_frozen")
    db.commit()
    return view(row)


@router.post("/suites/{identity}/archive")
def archive_suite(identity: UUID, actor: AdminWrite, db: DbSession) -> BenchmarkSuiteView:
    row = owned_suite(db, actor.user.id, identity, lock=True)
    if row.status != "archived":
        row.status = "archived"
        audit(db, row, "suite_archived")
    db.commit()
    return view(row)


@router.get("/tasks")
def list_tasks(suite: UUID, actor: Authenticated, db: DbSession) -> list[BenchmarkTaskView]:
    row = owned_suite(db, actor.user.id, suite)
    return [task_view(item, row.version) for item in tasks(db, suite)]


@router.get("/tasks/{identity}")
def get_task(identity: UUID, actor: AdminRead, db: DbSession) -> TaskDetails:
    result = db.execute(
        select(BenchmarkTask, BenchmarkSuite.version)
        .join(BenchmarkSuite, BenchmarkTask.suite_id == BenchmarkSuite.id)
        .where(BenchmarkTask.id == identity, BenchmarkSuite.owner_id == actor.user.id)
    ).one_or_none()
    if result is None:
        raise ApiError(404, "not_found", "Benchmark task not found.")
    row, version = result
    body = task_contract(row)
    return TaskDetails(
        **task_view(row, version).model_dump(),
        prompt=body.prompt,
        input=body.input,
        output_schema=body.output_schema,
        timeout_seconds=body.timeout_seconds,
    )
