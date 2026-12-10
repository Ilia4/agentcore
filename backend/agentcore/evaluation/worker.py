from datetime import UTC, datetime
from typing import cast
from uuid import UUID

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from agentcore.api.errors import ApiError
from agentcore.config import Settings
from agentcore.db.connection import Database
from agentcore.evaluation.adapters import Provenance, TurnResult
from agentcore.evaluation.attribution import attribute_pair
from agentcore.evaluation.evaluator import evaluate
from agentcore.evaluation.experiments import active_evaluation_agent, make_turn, next_run
from agentcore.evaluation.models import (
    BenchmarkSuite,
    EvaluationExperiment,
    EvaluationResult,
    EvaluationRun,
)
from agentcore.evaluation.planning import ExperimentConfiguration, check_pins
from agentcore.gateway.events import KNOWN_SECRET
from agentcore.jobs.models import Job
from agentcore.jobs.queue import Lease, finish, still_owned
from agentcore.patterns.grouping import lock_scope
from agentcore.testing.specification import content_digest


def terminate(db: Session, experiment: EvaluationExperiment, status: str, reason: str) -> None:
    now = datetime.now(UTC)
    experiment.status, experiment.reason, experiment.finished_at = status, reason, now
    db.execute(
        update(EvaluationRun)
        .where(EvaluationRun.experiment_id == experiment.id, EvaluationRun.status == "pending")
        .values(status="not_evaluated", finished_at=now)
    )


def synchronize_evaluations(db: Session) -> None:
    expired = db.execute(
        select(EvaluationExperiment, EvaluationRun, Job.status)
        .join(EvaluationRun, EvaluationRun.experiment_id == EvaluationExperiment.id)
        .join(Job, Job.id == EvaluationRun.job_id)
        .where(
            EvaluationExperiment.status.in_(("running", "queued")),
            EvaluationRun.status.in_(("running", "queued")),
            Job.status.in_(("failed", "timed_out", "cancelled")),
        )
        .limit(50)
        .with_for_update(of=EvaluationExperiment, skip_locked=True)
    )
    for experiment, run, status in expired:
        run.status = "timeout" if status == "timed_out" else "infrastructure_error"
        run.finished_at = datetime.now(UTC)
        terminate(db, experiment, "partial", "run_outcome_unknown")


def execute_turn(database: Database, settings: Settings, lease: Lease) -> None:
    identity = UUID(lease.payload["run_id"])
    adapter = settings.evaluation_adapter
    with database.session.begin() as db:
        run = db.get_one(EvaluationRun, identity)
        experiment = db.get_one(EvaluationExperiment, run.experiment_id, with_for_update=True)
        if not still_owned(db, lease) or experiment.status not in {"queued", "running"}:
            return
        config = ExperimentConfiguration.model_validate(
            experiment.configuration["snapshot"], strict=False
        )
        suite = db.get_one(BenchmarkSuite, experiment.suite_id)
        try:
            ready = (
                adapter is not None
                and adapter.inspect() == config.profile
                and active_evaluation_agent(
                    db, config.profile, experiment.owner_id, experiment.project_slug
                )
            )
            check_pins(db, suite, config.tools)
        except (ApiError, ValueError, OSError):
            ready = False
        if (
            not ready
            or config.fingerprint != experiment.fingerprint
            or suite.digest != config.suite_digest
        ):
            finish(db, lease, "failed")
            run.status, run.finished_at = "not_evaluated", datetime.now(UTC)
            terminate(db, experiment, "blocked", "configuration_changed")
            return
        task, turn = make_turn(db, experiment, run)
        if turn.mode == "B":
            turn = turn.model_copy(
                update={
                    "tool_pins": {pin.tool: (pin.version, pin.digest) for pin in config.tools},
                }
            )
        run.status, run.started_at = "running", datetime.now(UTC)
        experiment.status = "running"
        provenance = cast(Provenance, config.profile.provenance)

    def cancelled() -> bool:
        with database.session() as db:
            return not still_owned(db, lease)

    assert adapter is not None
    try:
        result = adapter.run(turn, cancelled)
    except (ValueError, OSError, TimeoutError):
        result = TurnResult(outcome="model_error")
    if result.output is not None and KNOWN_SECRET.search(result.model_dump_json()):
        result = TurnResult(
            outcome="invalid_output",
            usage=result.usage,
            wall_ms=result.wall_ms,
            tool_trace=result.tool_trace,
        )
    assessment = evaluate(task, result).model_copy(update={"tool_trace": result.tool_trace})
    usage = result.usage
    coherent = usage is None or (
        usage.source == "synthetic"
        and usage.session_id is not None
        and usage.model == config.profile.model
        and usage.provider == config.profile.provider
        and (provenance != "fake" or usage.session_id == str(turn.session_id))
        and (
            usage.input_tokens is None
            or usage.output_tokens is None
            or usage.total_tokens is None
            or usage.input_tokens + usage.output_tokens == usage.total_tokens
        )
    )
    exceeded = bool(
        usage is not None
        and (
            (usage.total_tokens is not None and usage.total_tokens > turn.max_tokens)
            or (usage.observed_calls is not None and usage.observed_calls > turn.max_model_calls)
        )
    )
    with database.session.begin() as db:
        run = db.get_one(EvaluationRun, identity)
        experiment = db.get_one(EvaluationExperiment, run.experiment_id)
        if provenance == "hermes_loopback":
            lock_scope(db, experiment.owner_id, experiment.project_slug)
        db.refresh(experiment, with_for_update=True)
        if not finish(db, lease, "succeeded"):
            return
        db.add(
            EvaluationResult(
                run_id=identity,
                assessment=assessment.model_dump(mode="json"),
                output=result.output,
                usage=usage.model_dump(mode="json") if usage is not None and coherent else None,
                wall_ms=result.wall_ms,
                digest=content_digest(result.model_dump(mode="json")),
            )
        )
        run.status, run.finished_at = assessment.status, datetime.now(UTC)
        if exceeded:
            terminate(db, experiment, "budget_exceeded", "observed_use_exceeded_reservation")
        elif not coherent or (usage is None and result.outcome in {"timeout", "model_error"}):
            terminate(db, experiment, "partial", "usage_unconfirmed")
        else:
            db.flush()
            attribute_pair(db, experiment, run, config, run.finished_at)
            next_run(db, experiment, run.finished_at)
