from uuid import UUID, uuid4, uuid5

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from agentcore.api.errors import ApiError
from agentcore.db.models import AuditLog
from agentcore.evaluation.contracts import (
    BenchmarkSuiteView,
    BenchmarkTaskView,
    SuiteInput,
    TaskInput,
)
from agentcore.evaluation.models import BenchmarkSuite, BenchmarkTask
from agentcore.testing.specification import content_digest


def owned_suite(db: Session, owner: UUID, identity: UUID, *, lock: bool = False) -> BenchmarkSuite:
    query = select(BenchmarkSuite).where(
        BenchmarkSuite.id == identity, BenchmarkSuite.owner_id == owner
    )
    if lock:
        query = query.with_for_update()
    row = db.scalar(query)
    if row is None:
        raise ApiError(404, "not_found", "Benchmark suite not found.")
    return row


def tasks(db: Session, suite: UUID) -> list[BenchmarkTask]:
    return list(
        db.scalars(
            select(BenchmarkTask)
            .where(BenchmarkTask.suite_id == suite)
            .order_by(BenchmarkTask.task_key)
        )
    )


def task_contract(record: BenchmarkTask) -> TaskInput:
    body = TaskInput.model_validate(record.specification)
    if record.digest != content_digest(
        body.model_dump(mode="json")
    ) or record.input_digest != content_digest(body.input):
        raise ApiError(409, "benchmark_integrity", "Benchmark task content has changed.")
    return body


def view(row: BenchmarkSuite) -> BenchmarkSuiteView:
    return BenchmarkSuiteView.model_validate(
        {
            **row.definition,
            "id": row.id,
            "series_id": row.series_id,
            "owner_id": row.owner_id,
            "author_id": row.author_id,
            "project_slug": row.project_slug,
            "name": row.name,
            "purpose": row.purpose,
            "source": row.source,
            "status": row.status,
            "version": row.version,
            "task_count": row.task_count,
            "digest": row.digest,
            "created_at": row.created_at,
        }
    )


def task_view(row: BenchmarkTask, version: int) -> BenchmarkTaskView:
    body = task_contract(row)
    return BenchmarkTaskView(
        id=row.id,
        suite_id=row.suite_id,
        version=version,
        task_key=row.task_key,
        name=body.name,
        category=body.category,
        family=body.family,
        difficulty=body.difficulty,
        coverage=body.coverage,
        source=body.source,
        input_digest=row.input_digest,
        digest=row.digest,
    )


def insert_suite(
    db: Session,
    owner: UUID,
    project: str,
    body: SuiteInput,
    *,
    previous: BenchmarkSuite | None = None,
) -> BenchmarkSuite:
    snapshot = suite_snapshot(body)
    digest = content_digest(snapshot)
    version = previous.version + 1 if previous is not None else 1
    if previous is None:
        identity = uuid5(owner, f"benchmark:{project}:{digest}")
        series = identity
        db.execute(
            select(
                func.pg_advisory_xact_lock(int.from_bytes(identity.bytes[:8], "big", signed=True))
            )
        )
        if (existing := db.get(BenchmarkSuite, identity)) is not None:
            return existing
    else:
        series = previous.series_id
        owned_suite(db, owner, series, lock=True)
        latest = db.scalar(
            select(BenchmarkSuite)
            .where(BenchmarkSuite.series_id == series)
            .order_by(BenchmarkSuite.version.desc())
            .limit(1)
        )
        if latest is not None and latest.version != previous.version:
            replay = db.scalar(
                select(BenchmarkSuite).where(
                    BenchmarkSuite.series_id == series, BenchmarkSuite.version == version
                )
            )
            if replay is not None and replay.digest == digest:
                return replay
            raise ApiError(
                409, "benchmark_revision_conflict", "Revise the latest benchmark version."
            )
        if (body.source, body.purpose) != (previous.source, previous.purpose):
            raise ApiError(
                422, "benchmark_cohort_changed", "A revision must keep the original cohort."
            )
        identity = uuid4()
    row = BenchmarkSuite(
        id=identity,
        series_id=series,
        owner_id=owner,
        author_id=owner,
        project_slug=project,
        name=body.name,
        purpose=body.purpose,
        source=body.source,
        status="draft",
        version=version,
        task_count=len(body.tasks),
        digest=digest,
        definition={
            "description": body.description,
            "constraints": body.constraints,
            "categories": sorted({task.category for task in body.tasks}),
        },
    )
    db.add(row)
    db.flush()
    db.add_all(
        BenchmarkTask(
            suite_id=row.id,
            task_key=task.task_key,
            input_digest=content_digest(task.input),
            digest=content_digest(task.model_dump(mode="json")),
            specification=task.model_dump(mode="json"),
        )
        for task in body.tasks
    )
    audit(db, row, "suite_created")
    return row


def suite_snapshot(body: SuiteInput) -> dict:
    return body.model_copy(
        update={"tasks": sorted(body.tasks, key=lambda task: task.task_key)}
    ).model_dump(mode="json", exclude={"project_slug"})


def checked_tasks(db: Session, row: BenchmarkSuite) -> list[BenchmarkTask]:
    records = tasks(db, row.id)
    if len(records) != row.task_count:
        raise ApiError(409, "benchmark_integrity", "Benchmark task count has changed.")
    snapshot = SuiteInput.model_validate(
        {
            "name": row.name,
            "description": row.definition["description"],
            "purpose": row.purpose,
            "source": row.source,
            "constraints": row.definition["constraints"],
            "tasks": [task_contract(record) for record in records],
        }
    )
    if content_digest(suite_snapshot(snapshot)) != row.digest:
        raise ApiError(409, "benchmark_integrity", "Benchmark suite content has changed.")
    return records


def audit(db: Session, row: BenchmarkSuite, action: str) -> None:
    db.add(
        AuditLog(
            actor_id=row.author_id,
            action=f"evaluation.{action}",
            details={
                "suite_id": str(row.id),
                "version": row.version,
                "digest": row.digest,
            },
        )
    )
