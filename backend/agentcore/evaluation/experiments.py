from datetime import datetime, timedelta
from typing import cast
from uuid import UUID, uuid4

from pydantic import Field
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from agentcore.ai.budget import limits_for
from agentcore.api.errors import ApiError
from agentcore.config import Settings
from agentcore.db.models import Agent
from agentcore.evaluation.adapters import EvaluationProfile, Mode
from agentcore.evaluation.models import (
    BenchmarkTask,
    EvaluationExperiment,
    EvaluationPairRecord,
    EvaluationRun,
)
from agentcore.evaluation.planning import (
    CacheState,
    ExperimentConfiguration,
    ExperimentLimits,
    PlannedPair,
    ToolPin,
    build_pairs,
    check_pins,
    turn_for,
)
from agentcore.evaluation.registry import checked_tasks, owned_suite, task_contract
from agentcore.jobs.queue import enqueue
from agentcore.patterns.grouping import lock_scope
from agentcore.registry.manifest import StrictModel
from agentcore.testing.specification import Identifier, Object, Title, content_digest

JOB_KIND = "evaluation.turn"
ACTIVE = ("queued", "running", "paused")


class ExperimentInput(StrictModel):
    suite_id: UUID = Field(strict=False)
    agent_id: UUID | None = Field(default=None, strict=False)
    name: Title
    request_key: Identifier
    limits: ExperimentLimits
    tools: tuple[ToolPin, ...] = Field(default=(), max_length=3, strict=False)
    cache: CacheState = "unknown"
    seed: int = Field(ge=0, le=2**32 - 1)


class Preflight(StrictModel):
    ready: bool
    blockers: list[str]
    tasks: int
    pairs: int
    runs: int
    reserved_tokens: int | None
    max_model_calls: int | None
    estimated_cost: None = None
    provenance: str | None


def adapter_profile(settings: Settings) -> EvaluationProfile | None:
    adapter = settings.evaluation_adapter
    if adapter is not None:
        try:
            return adapter.inspect()
        except (ValueError, OSError):
            pass
    return None


def active_evaluation_agent(
    db: Session, profile: EvaluationProfile, owner: UUID, project: str
) -> bool:
    if profile.provenance == "fake":
        return True
    agent = db.get(Agent, profile.agent_id) if profile.agent_id is not None else None
    return agent is not None and (
        agent.owner_id,
        agent.project_slug,
        agent.runtime,
        agent.runtime_version,
        agent.status,
    ) == (owner, project, "hermes", profile.runtime_version, "active")


def owned_experiment(
    db: Session, owner: UUID, identity: UUID, *, lock: bool = False
) -> EvaluationExperiment:
    query = select(EvaluationExperiment).where(
        EvaluationExperiment.id == identity, EvaluationExperiment.owner_id == owner
    )
    row = db.scalar(query.with_for_update() if lock else query)
    if row is None:
        raise ApiError(404, "not_found", "Evaluation experiment not found.")
    return row


def prepare(
    db: Session, settings: Settings, owner: UUID, body: ExperimentInput, identity: UUID
) -> tuple[Preflight, ExperimentConfiguration | None, list[PlannedPair]]:
    suite = owned_suite(db, owner, body.suite_id)
    blockers = []
    if suite.status != "frozen":
        blockers.append("suite_not_frozen")
    if suite.source != "synthetic":
        blockers.append("commercial_profile_not_authorized")
    if body.limits.task_limit > suite.task_count:
        blockers.append("insufficient_tasks")
    if body.limits.parallelism != 1:
        blockers.append("parallel_execution_unavailable")
    if body.limits.money_budget is not None:
        blockers.append("commercial_budget_unavailable")
    requests = body.limits.task_limit * body.limits.repetitions
    profile = adapter_profile(settings)
    if profile is None:
        blockers.append("evaluation_adapter_unavailable")
    elif not (
        profile.fresh_sessions
        and profile.isolated_profile
        and profile.cancellation
        and profile.usage
        and (
            profile.hard_budget_control
            or (
                profile.provenance == "hermes_loopback"
                and settings.execution_mode == "trusted_fixture"
                and settings.registry_fixture_mode
            )
        )
        and profile.connector_version
        and profile.model
        and profile.provider
    ):
        blockers.append("adapter_capabilities_unverified")
    elif profile.provenance not in {"fake", "hermes_loopback"}:
        blockers.append("commercial_profile_not_authorized")
    if profile is not None and not active_evaluation_agent(db, profile, owner, suite.project_slug):
        blockers.append("evaluation_agent_scope")
    if body.agent_id is not None and (profile is None or body.agent_id != profile.agent_id):
        blockers.append("evaluation_agent_scope")
    if len({pin.tool for pin in body.tools}) != len(body.tools):
        blockers.append("duplicate_tool_version")
    try:
        check_pins(db, suite, body.tools)
    except ApiError as error:
        blockers.append(error.code)
    if body.cache != "unknown" and (profile is None or profile.provenance != "fake"):
        blockers.append("cache_state_unverified")
    pairs: list[PlannedPair] = []
    configuration = None
    token_limit, call_limit = None, None
    if (
        profile is not None
        and body.limits.task_limit <= suite.task_count
        and "duplicate_tool_version" not in blockers
    ):
        environment: Object = {
            "profile": profile.model_dump(mode="json"),
            "protocol": "agentcore-evaluation-v1",
        }
        configuration = ExperimentConfiguration(
            profile=profile,
            suite_digest=suite.digest,
            tools=body.tools,
            cache=body.cache,
            seed=body.seed,
            environment_fingerprint=content_digest(environment),
            limits=body.limits,
        )
        pairs = build_pairs(identity, checked_tasks(db, suite), configuration)
        contracts = [task_contract(pair.task) for pair in pairs]
        token_limit = 2 * sum(task.max_tokens for task in contracts)
        call_limit = 2 * sum(task.max_model_calls for task in contracts)
        policy = limits_for(db, owner, suite.project_slug)
        if (
            token_limit
            > min(
                body.limits.token_budget,
                policy.daily_tokens,
                policy.monthly_tokens,
                policy.agent_daily_tokens,
            )
            or call_limit > body.limits.call_budget
        ):
            blockers.append("evaluation_budget_exceeded")
        if (
            any(
                task.max_tokens > policy.max_tokens or task.max_model_calls > policy.max_calls
                for task in contracts
            )
            or body.limits.duration_seconds > policy.max_seconds
        ):
            blockers.append("project_budget_exceeded")
        if policy.max_money is not None:
            blockers.append("commercial_budget_unavailable")
    preflight = Preflight(
        ready=not blockers,
        blockers=sorted(set(blockers)),
        tasks=body.limits.task_limit,
        pairs=requests,
        runs=2 * requests,
        reserved_tokens=token_limit,
        max_model_calls=call_limit if profile is not None and profile.hard_budget_control else None,
        provenance=profile.provenance if profile else None,
    )
    return preflight, configuration, pairs


def create_experiment(
    db: Session, settings: Settings, owner: UUID, body: ExperimentInput
) -> EvaluationExperiment:
    suite = owned_suite(db, owner, body.suite_id)
    lock_scope(db, owner, suite.project_slug)
    identity = uuid4()
    preflight, config, pairs = prepare(db, settings, owner, body, identity)
    key = content_digest({"key": body.request_key})
    existing = db.scalar(
        select(EvaluationExperiment).where(
            EvaluationExperiment.owner_id == owner,
            EvaluationExperiment.project_slug == suite.project_slug,
            EvaluationExperiment.request_key == key,
        )
    )
    if existing is not None:
        if existing.configuration.get("request_digest") != content_digest(
            body.model_dump(mode="json")
        ):
            raise ApiError(
                409, "idempotency_conflict", "The key already belongs to another request."
            )
        return existing
    if not preflight.ready or config is None:
        raise ApiError(409, "evaluation_preflight_blocked", ", ".join(preflight.blockers))
    row = EvaluationExperiment(
        id=identity,
        suite_id=suite.id,
        owner_id=owner,
        project_slug=suite.project_slug,
        name=body.name,
        request_key=key,
        status="paused",
        fingerprint=config.fingerprint,
        configuration={
            "snapshot": config.model_dump(mode="json"),
            "request": body.model_dump(mode="json"),
            "request_digest": content_digest(body.model_dump(mode="json")),
        },
    )
    db.add(row)
    db.flush()
    for pair in pairs:
        db.add(
            EvaluationPairRecord(
                id=pair.identity,
                experiment_id=identity,
                task_id=pair.task.id,
                repetition=pair.repetition,
                position=pair.position,
                first_mode=pair.order[0],
            )
        )
    db.flush()
    db.add_all(
        EvaluationRun(
            id=(turn := turn_for(identity, pair, mode)).run_id,
            pair_id=pair.identity,
            experiment_id=identity,
            session_id=turn.session_id,
            mode=mode,
            position=pair.position * 2 + order,
            status="pending",
        )
        for pair in pairs
        for order, mode in enumerate(pair.order)
    )
    return row


def next_run(db: Session, row: EvaluationExperiment, now: datetime) -> None:
    run = db.scalar(
        select(EvaluationRun)
        .where(EvaluationRun.experiment_id == row.id, EvaluationRun.status == "pending")
        .order_by(EvaluationRun.position)
        .limit(1)
    )
    if run is None:
        row.status, row.finished_at = "completed", now
        return
    pair = db.get_one(EvaluationPairRecord, run.pair_id)
    task = task_contract(db.get_one(BenchmarkTask, pair.task_id))
    assert row.deadline is not None
    if row.deadline <= now:
        row.status, row.finished_at, row.reason = "partial", now, "experiment_deadline"
        db.execute(
            update(EvaluationRun)
            .where(EvaluationRun.experiment_id == row.id, EvaluationRun.status == "pending")
            .values(status="not_evaluated", finished_at=now)
        )
        return
    run.job_id = enqueue(
        db,
        kind=JOB_KIND,
        payload={"run_id": str(run.id)},
        owner_scope=f"evaluation:{row.owner_id}",
        idempotency_key=str(run.id),
        deadline_at=min(row.deadline, now + timedelta(seconds=task.timeout_seconds + 60)),
        timeout_seconds=task.timeout_seconds,
        max_attempts=1,
    )
    run.status = "queued"


def make_turn(db: Session, row: EvaluationExperiment, run: EvaluationRun):
    pair = db.get_one(EvaluationPairRecord, run.pair_id)
    task = db.get_one(BenchmarkTask, pair.task_id)
    first = cast(Mode, pair.first_mode)
    modes: tuple[Mode, Mode] = ("A", "B") if first == "A" else ("B", "A")
    planned = PlannedPair(pair.id, task, pair.repetition, pair.position, modes)
    return task_contract(task), turn_for(row.id, planned, cast(Mode, run.mode))
