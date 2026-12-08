from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta

import pytest
from pydantic import SecretStr
from sqlalchemy import update
from sqlalchemy.orm import Session

from agentcore.db.connection import Database
from agentcore.jobs.models import Job
from agentcore.jobs.queue import cancel, claim, enqueue, finish
from agentcore.jobs.worker import run_one


def _fixture_job(db: Session, key: str, deadline: datetime) -> None:
    job_id = enqueue(db, kind="system.noop", payload={}, idempotency_key=key, deadline_at=deadline)
    assert job_id == enqueue(
        db, kind="system.noop", payload={}, idempotency_key=key, deadline_at=deadline
    )
    with pytest.raises(ValueError, match="different job"):
        enqueue(db, kind="other", payload={}, idempotency_key=key, deadline_at=deadline)


def test_concurrent_claim_recovery_and_fencing(migrated_db: SecretStr) -> None:
    database = Database(migrated_db)
    now = datetime.now(UTC)
    with database.session.begin() as db:
        _fixture_job(db, "synthetic-lease", now + timedelta(minutes=2))

    def claim_once():
        with database.session.begin() as db:
            return claim(db)

    with ThreadPoolExecutor(max_workers=2) as workers:
        leases = [lease for lease in workers.map(lambda _: claim_once(), range(2)) if lease]
    assert len(leases) == 1
    old = leases[0]
    with database.session.begin() as db:
        db.execute(
            update(Job)
            .where(Job.id == old.job_id)
            .values(lease_expires_at=now - timedelta(seconds=1))
        )
        new = claim(db)
        assert new is not None and new.job_id == old.job_id and new.token != old.token
        assert not finish(db, old, "succeeded")
        assert cancel(db, new.job_id)
        assert not finish(db, new, "succeeded")
    with database.session() as db:
        job = db.get(Job, old.job_id)
        assert job is not None and job.status == "cancelled" and job.attempts == 2
    database.engine.dispose()


def test_worker_and_deadline(migrated_db: SecretStr) -> None:
    database = Database(migrated_db)
    now = datetime.now(UTC)
    with database.session.begin() as db:
        live = enqueue(
            db,
            kind="system.noop",
            payload={},
            idempotency_key="synthetic-live",
            deadline_at=now + timedelta(minutes=2),
        )
        expired = enqueue(
            db,
            kind="system.noop",
            payload={},
            idempotency_key="synthetic-expired",
            deadline_at=now - timedelta(seconds=1),
        )
        failing = enqueue(
            db,
            kind="synthetic-unknown",
            payload={},
            idempotency_key="synthetic-fail",
            deadline_at=now + timedelta(minutes=2),
            max_attempts=2,
        )
    assert run_one(database)
    assert run_one(database)
    assert run_one(database)
    assert not run_one(database)
    with database.session() as db:
        assert (live_job := db.get(Job, live)) is not None and live_job.status == "succeeded"
        assert (late_job := db.get(Job, expired)) is not None and late_job.status == "timed_out"
        assert (bad_job := db.get(Job, failing)) is not None and bad_job.status == "failed"
        assert bad_job.attempts == 2 and late_job.attempts == 0
    database.engine.dispose()


def test_same_idempotency_key_isolated_by_owner(migrated_db: SecretStr) -> None:
    database = Database(migrated_db)
    deadline = datetime.now(UTC) + timedelta(minutes=2)
    with database.session.begin() as db:
        first = enqueue(
            db,
            kind="system.noop",
            payload={},
            idempotency_key="same",
            deadline_at=deadline,
            owner_scope="agent:first",
        )
        second = enqueue(
            db,
            kind="system.noop",
            payload={},
            idempotency_key="same",
            deadline_at=deadline,
            owner_scope="agent:second",
        )
        assert first != second
        assert (
            enqueue(
                db,
                kind="system.noop",
                payload={},
                idempotency_key="same",
                deadline_at=deadline,
                owner_scope="agent:first",
            )
            == first
        )
    database.engine.dispose()
