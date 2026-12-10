import argparse
import json
import multiprocessing
import sys
from datetime import UTC, datetime
from multiprocessing.connection import Connection
from time import monotonic, sleep
from typing import Any

from sqlalchemy.exc import SQLAlchemyError

from agentcore.compute.service import JOB_KIND
from agentcore.compute.working import execution_slot, run_execution, synchronize_recovered
from agentcore.config import Settings
from agentcore.db.connection import Database
from agentcore.evaluation.experiments import JOB_KIND as EVALUATION_JOB
from agentcore.evaluation.worker import execute_turn, synchronize_evaluations
from agentcore.jobs.queue import Lease, Outcome, claim, finish, still_owned
from agentcore.patterns.grouping import JOB_KIND as PATTERN_JOB
from agentcore.patterns.grouping import run_pattern_job
from agentcore.pipeline.service import JOB_KIND as PIPELINE_JOB
from agentcore.pipeline.service import recover_pipeline, run_tick
from agentcore.testing.runs import JOB_KIND as TESTING_JOB
from agentcore.testing.runs import run_tick as run_testing
from agentcore.testing.runs import synchronize_runs
from agentcore.workspace.service_health import write_heartbeat


def _run_supported_job(kind: str, payload: dict[str, Any], reply: Connection) -> None:
    with reply:
        reply.send(kind == "system.noop" and payload == {})


def _execute(database: Database, lease: Lease) -> Outcome | None:
    remaining = (lease.deadline_at - datetime.now(UTC)).total_seconds()
    if remaining <= 0:
        return "timed_out"
    until = monotonic() + min(lease.timeout_seconds, remaining)
    context = multiprocessing.get_context("spawn")
    recv, send = context.Pipe(duplex=False)
    with recv, send:
        process = context.Process(
            target=_run_supported_job, args=(lease.kind, lease.payload, send), daemon=True
        )
        process.start()
        send.close()
        try:
            while (remaining := until - monotonic()) > 0:
                if recv.poll(min(0.25, remaining)):
                    try:
                        return "succeeded" if recv.recv() is True else "failed"
                    except EOFError:
                        return "failed"
                if not process.is_alive():
                    return "failed"
                with database.session() as db:
                    if not still_owned(db, lease):
                        return None
            return "timed_out"
        finally:
            process.join(0.1)
            if process.is_alive():
                process.terminate()
                process.join(1)
            if process.is_alive():
                process.kill()
                process.join()
            process.close()


def run_one(database: Database, settings: Settings | None = None) -> bool:
    config = settings or Settings()
    with execution_slot(database, config.execution_parallel) as slot:
        with database.session.begin() as db:
            lease = claim(db, exclude_kind=None if slot else JOB_KIND)
            synchronize_recovered(db)
            synchronize_runs(db)
            synchronize_evaluations(db)
        if lease is None:
            return recover_pipeline(database, config)
        if lease.kind == JOB_KIND:
            run_execution(database, config, lease)
            return True
        if lease.kind == PATTERN_JOB:
            run_pattern_job(database, lease, config)
            return True
        if lease.kind == PIPELINE_JOB:
            run_tick(database, lease, config)
            return True
        if lease.kind == TESTING_JOB:
            run_testing(database, lease, config)
            return True
        if lease.kind == EVALUATION_JOB:
            execute_turn(database, config, lease)
            return True
    if (outcome := _execute(database, lease)) is not None:
        with database.session.begin() as db:
            finish(db, lease, outcome)
    return True


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the AgentCore background worker.")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--once", action="store_true", help="Claim at most one job and exit.")
    mode.add_argument(
        "--healthcheck", action="store_true", help="Check the database without claiming a job."
    )
    args = parser.parse_args()
    settings = Settings()
    configured = settings.database_url
    if configured is None:
        parser.exit(2, "Set AGENTCORE_DATABASE_URL.\n")
    database = Database(configured)
    try:
        if args.healthcheck:
            raise SystemExit(0 if database.is_ready() else 1)
        next_heartbeat = 0.0
        while True:
            try:
                worked = run_one(database, settings)
                if not args.once and monotonic() >= next_heartbeat:
                    with database.session.begin() as db:
                        write_heartbeat(db, "worker", datetime.now(UTC))
                    next_heartbeat = monotonic() + 30
            except SQLAlchemyError:
                print(json.dumps({"event": "worker.database_unavailable"}), file=sys.stderr)
                if args.once:
                    raise SystemExit(1) from None
                sleep(2)
                continue
            if args.once:
                return
            if not worked:
                sleep(0.5)
    except KeyboardInterrupt:
        pass
    finally:
        database.engine.dispose()


if __name__ == "__main__":
    main()
