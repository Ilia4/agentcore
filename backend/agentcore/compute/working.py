from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from time import monotonic

from sqlalchemy import case, func, select, update
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from agentcore.api.errors import ApiError
from agentcore.compute.contracts import ERROR_MESSAGES
from agentcore.compute.models import ToolExecution
from agentcore.compute.policy import permission_valid, prepare
from agentcore.compute.runner import RunnerResult, run_fixture
from agentcore.compute.service import JOB_KIND, execution_enabled
from agentcore.config import Settings
from agentcore.db.connection import Database
from agentcore.jobs.models import Job
from agentcore.jobs.queue import Lease, Outcome, cancel, finish, lease_matches
from agentcore.registry.models import Skill, SkillActive, SkillVersion

SLOT_NAMESPACE = 1094927181


@contextmanager
def execution_slot(database: Database, slots: int) -> Iterator[bool]:
    # Separate advisory session lock survives commit and covers real process lifetime,
    # including the small interval after API cancellation while the runner is reaped.
    with database.engine.connect() as connection:
        slot = None
        try:
            for index in range(slots):
                if connection.scalar(select(func.pg_try_advisory_lock(SLOT_NAMESPACE, index))):
                    slot = index
                    break
            connection.commit()
            yield slot is not None
        finally:
            if slot is not None:
                try:
                    connection.rollback()
                    connection.execute(select(func.pg_advisory_unlock(SLOT_NAMESPACE, slot)))
                    connection.commit()
                except SQLAlchemyError:
                    connection.invalidate()
                    raise


def synchronize_recovered(db: Session) -> None:
    db.execute(
        update(ToolExecution)
        .where(
            ToolExecution.job_id == Job.id,
            Job.kind == JOB_KIND,
            Job.status.in_(("failed", "timed_out", "cancelled")),
            ToolExecution.finished_at.is_(None),
        )
        .values(
            finished_at=func.now(),
            error_code=case(
                (Job.status == "timed_out", "execution_timeout"),
                (Job.status == "cancelled", "cancelled"),
                else_="execution_failed",
            ),
        )
    )


def current_allowed(db: Session, settings: Settings, item: ToolExecution, *, lock=False) -> bool:
    lookup = select(Skill).where(Skill.id == item.skill_id)
    if lock:
        lookup = lookup.with_for_update(read=True)
    skill = db.scalar(lookup)
    version = db.get(SkillVersion, item.version_id)
    active = db.get(SkillActive, item.skill_id)
    return bool(
        execution_enabled(settings)
        and permission_valid(db, item)
        and skill
        and skill.enabled
        and skill.owner_id == item.owner_id
        and skill.project_slug == item.project_slug
        and active
        and active.version_id == item.version_id
        and version
        and version.status == "published"
        and version.origin == "trusted_fixture"
    )


def leased_job(db: Session, lease: Lease) -> Job | None:
    return db.scalar(select(Job).where(lease_matches(lease)).with_for_update())


def run_execution(database: Database, settings: Settings, lease: Lease) -> None:
    invocation = None
    duration_ms = None
    outcome = RunnerResult(error="execution_failed")
    with database.session.begin() as db:
        if leased_job(db, lease) is None:
            return
        execution = db.scalar(select(ToolExecution).where(ToolExecution.job_id == lease.job_id))
        if execution is None:
            finish(db, lease, "failed")
            return
        identity = execution.id
        try:
            invocation = prepare(db, settings, execution)
        except ApiError as error:
            code = error.code if error.code in ERROR_MESSAGES else "integrity_failed"
            outcome = RunnerResult(error=code)
        else:
            execution.started_at = datetime.now(UTC)

    if invocation is not None:
        next_check = 0.0

        def stop() -> str | None:
            nonlocal next_check
            now = monotonic()
            if now < next_check:
                return None
            next_check = now + 0.15
            with database.session() as db:
                if db.scalar(select(Job.id).where(lease_matches(lease))) is None:
                    return "cancelled"
                current = db.get_one(ToolExecution, identity)
                return None if current_allowed(db, settings, current) else "cancelled"

        remaining = (lease.deadline_at - datetime.now(UTC)).total_seconds()
        started = monotonic()
        outcome = run_fixture(invocation, seconds=min(remaining, lease.timeout_seconds), stop=stop)
        duration_ms = round((monotonic() - started) * 1000)

    with database.session.begin() as db:
        if leased_job(db, lease) is None:
            return
        execution = db.get_one(ToolExecution, identity)
        if invocation is not None and (
            outcome.error == "cancelled" or not current_allowed(db, settings, execution, lock=True)
        ):
            outcome = RunnerResult(error="cancelled")
        if outcome.error == "cancelled":
            cancel(db, lease.job_id)
        else:
            status: Outcome
            if outcome.error is None:
                status = "succeeded"
            elif outcome.error == "execution_timeout":
                status = "timed_out"
            else:
                status = "failed"
            if not finish(db, lease, status):
                return
        execution.finished_at = datetime.now(UTC)
        execution.result = outcome.result
        execution.error_code = outcome.error
        execution.output_validated = outcome.output_validated
        execution.duration_ms = duration_ms
        execution.cpu_ms = outcome.cpu_ms
