from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Literal
from uuid import UUID, uuid4

from sqlalchemy import ColumnElement, case, func, or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from agentcore.jobs.models import Job

Outcome = Literal["succeeded", "failed", "timed_out"]


@dataclass(frozen=True)
class Lease:
    job_id: UUID
    token: UUID
    kind: str
    payload: dict[str, Any]
    timeout_seconds: int
    deadline_at: datetime


def enqueue(
    db: Session,
    *,
    kind: str,
    payload: dict[str, Any],
    idempotency_key: str,
    deadline_at: datetime,
    max_attempts: int = 3,
    timeout_seconds: int = 30,
    owner_scope: str = "platform",
) -> UUID:
    if not 1 <= len(kind) <= 64 or not 1 <= len(idempotency_key) <= 128:
        raise ValueError("Invalid job kind or idempotency key.")
    if not 1 <= max_attempts <= 10 or not 1 <= timeout_seconds <= 300:
        raise ValueError("Job limits are outside their supported range.")
    if not 1 <= len(owner_scope) <= 128:
        raise ValueError("Job owner scope is invalid.")
    if deadline_at.utcoffset() is None:
        raise ValueError("Use a timezone-aware job deadline.")

    candidate = insert(Job).values(
        kind=kind,
        payload=payload,
        idempotency_key=idempotency_key,
        owner_scope=owner_scope,
        deadline_at=deadline_at,
        max_attempts=max_attempts,
        timeout_seconds=timeout_seconds,
    )
    new_id = db.scalar(
        candidate.on_conflict_do_nothing(
            index_elements=["owner_scope", "idempotency_key"]
        ).returning(Job.id)
    )
    if new_id is not None:
        return new_id
    existing = db.scalar(
        select(Job).where(Job.owner_scope == owner_scope, Job.idempotency_key == idempotency_key)
    )
    if existing is None or (
        existing.kind,
        existing.payload,
        existing.deadline_at,
        existing.max_attempts,
        existing.timeout_seconds,
    ) != (kind, payload, deadline_at, max_attempts, timeout_seconds):
        raise ValueError("Idempotency key is already associated with a different job.")
    return existing.id


def recover(db: Session) -> None:
    db.execute(
        update(Job)
        .where(Job.status.in_(("queued", "running")), Job.deadline_at <= func.now())
        .values(status="timed_out", lease_token=None, lease_expires_at=None)
    )
    db.execute(
        update(Job)
        .where(
            Job.status == "running",
            or_(Job.lease_expires_at.is_(None), Job.lease_expires_at <= func.now()),
        )
        .values(
            status=case((Job.attempts < Job.max_attempts, "queued"), else_="failed"),
            lease_token=None,
            lease_expires_at=None,
        )
    )


def claim(db: Session, *, exclude_kind: str | None = None) -> Lease | None:
    recover(db)
    eligible: tuple[ColumnElement[bool], ...] = (
        Job.status == "queued",
        Job.attempts < Job.max_attempts,
        Job.deadline_at > func.now(),
    )
    if exclude_kind is not None:
        eligible += (Job.kind != exclude_kind,)
    job = db.scalar(
        select(Job)
        .where(*eligible)
        .order_by(Job.created_at, Job.id)
        .limit(1)
        .with_for_update(skip_locked=True)
    )
    if job is None:
        return None
    now = db.scalar(select(func.now()))
    assert now is not None
    token = uuid4()
    job.status = "running"
    job.attempts += 1
    job.lease_token = token
    job.lease_expires_at = min(job.deadline_at, now + timedelta(seconds=job.timeout_seconds + 5))
    return Lease(job.id, token, job.kind, job.payload, job.timeout_seconds, job.deadline_at)


def lease_matches(lease: Lease) -> ColumnElement[bool]:
    return (
        (Job.id == lease.job_id)
        & (Job.status == "running")
        & (Job.lease_token == lease.token)
        & (Job.lease_expires_at > func.now())
    )


def still_owned(db: Session, lease: Lease) -> bool:
    return db.scalar(select(Job.id).where(lease_matches(lease))) is not None


def finish(db: Session, lease: Lease, outcome: Outcome) -> bool:
    status = (
        case((Job.attempts < Job.max_attempts, "queued"), else_="failed")
        if outcome == "failed"
        else outcome
    )
    statement = (
        update(Job)
        .where(lease_matches(lease))
        .values(status=status, lease_token=None, lease_expires_at=None)
        .returning(Job.id)
    )
    return db.scalar(statement) is not None


def cancel(db: Session, job_id: UUID) -> bool:
    statement = (
        update(Job)
        .where(Job.id == job_id, Job.status.in_(("queued", "running")))
        .values(status="cancelled", lease_token=None, lease_expires_at=None)
        .returning(Job.id)
    )
    return db.scalar(statement) is not None
