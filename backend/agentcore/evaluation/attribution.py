from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from agentcore.ai.contracts import Usage
from agentcore.analytics.economics import (
    EvaluationObservation,
    EvaluationPair,
    register_evaluation_pair,
)
from agentcore.compute.models import ToolExecution
from agentcore.evaluation.models import (
    BenchmarkTask,
    EvaluationExperiment,
    EvaluationPairRecord,
    EvaluationResult,
    EvaluationRun,
)
from agentcore.evaluation.planning import ExperimentConfiguration
from agentcore.evaluation.registry import task_contract
from agentcore.jobs.models import Job


def attribute_pair(
    db: Session,
    experiment: EvaluationExperiment,
    run: EvaluationRun,
    config: ExperimentConfiguration,
    now: datetime,
) -> None:
    profile = config.profile
    agent = profile.agent_id
    if (
        profile.provenance != "hermes_loopback"
        or agent is None
        or not (profile.model and profile.provider and profile.connector_version)
    ):
        return
    evidence = db.execute(
        select(EvaluationRun, EvaluationResult)
        .join(EvaluationResult, EvaluationResult.run_id == EvaluationRun.id)
        .where(EvaluationRun.pair_id == run.pair_id, EvaluationRun.status == "correct")
    ).all()
    if len(evidence) != 2:
        return
    sides = {item.mode: (item, result) for item, result in evidence}
    executions = db.execute(
        select(ToolExecution, Job.status)
        .join(Job, Job.id == ToolExecution.job_id)
        .where(
            ToolExecution.owner_id == experiment.owner_id,
            ToolExecution.project_slug == experiment.project_slug,
            ToolExecution.agent_id == agent,
            ToolExecution.task_id.in_((sides["A"][0].id, sides["B"][0].id)),
        )
    ).all()
    if len(executions) != 1:
        return
    execution, status = executions[0]
    if (
        execution.task_id != sides["B"][0].id
        or status != "succeeded"
        or not execution.output_validated
        or not any(
            (pin.tool, pin.version, pin.digest)
            == (execution.tool_id, execution.version, execution.package_digest)
            for pin in config.tools
        )
    ):
        return
    pair = db.get_one(EvaluationPairRecord, run.pair_id)
    task = db.get_one(BenchmarkTask, pair.task_id)
    oracle = task_contract(task)
    observations = {}
    for mode, (side, result) in sides.items():
        if not result.usage:
            return
        usage = Usage.model_validate(result.usage)
        if (
            usage.source != "synthetic"
            or usage.model != profile.model
            or usage.provider != profile.provider
        ):
            return
        observations[mode] = EvaluationObservation(
            run_id=side.id,
            agent_id=agent,
            provider=profile.provider,
            model=profile.model,
            model_version=profile.model_version,
            configuration_digest=experiment.fingerprint,
            input_digest=task.input_digest,
            expected_revision=oracle.oracle_version,
            cache=config.cache,
            correctness="correct",
            coverage="partial" if usage.total_tokens is not None else "unknown",
            input_tokens=usage.input_tokens,
            output_tokens=usage.output_tokens,
            total_tokens=usage.total_tokens,
            wall_ms=result.wall_ms,
        )
    register_evaluation_pair(
        db,
        experiment.owner_id,
        experiment.project_slug,
        EvaluationPair(
            experiment_id=experiment.id,
            benchmark_task_id=task.id,
            pair_id=pair.id,
            skill_version_id=execution.version_id,
            package_digest=execution.package_digest,
            connector_version=profile.connector_version,
            repetition=pair.repetition,
            occurred_at=now,
            source="synthetic_fixture",
            baseline=observations["A"],
            agentcore=observations["B"],
        ),
    )
