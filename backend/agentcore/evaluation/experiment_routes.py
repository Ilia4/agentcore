import csv
from datetime import UTC, datetime, timedelta
from io import StringIO
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query, Request
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse, Response
from pydantic import JsonValue
from sqlalchemy import func, select

from agentcore.analytics.routes import csv_value
from agentcore.api.errors import ApiError
from agentcore.db.dependencies import DbSession
from agentcore.evaluation.adapters import EvaluationProfile
from agentcore.evaluation.contracts import ProjectSlug
from agentcore.evaluation.evaluator import Assessment, ReviewInput
from agentcore.evaluation.experiments import (
    ACTIVE,
    ExperimentInput,
    Preflight,
    active_evaluation_agent,
    adapter_profile,
    create_experiment,
    next_run,
    owned_experiment,
    prepare,
)
from agentcore.evaluation.metrics import evaluation_metrics
from agentcore.evaluation.models import (
    BenchmarkSuite,
    BenchmarkTask,
    EvaluationExperiment,
    EvaluationPairRecord,
    EvaluationResult,
    EvaluationReview,
    EvaluationRun,
)
from agentcore.evaluation.planning import ExperimentConfiguration, ToolPin, available_pins
from agentcore.evaluation.registry import owned_suite, task_contract
from agentcore.evaluation.worker import terminate
from agentcore.gateway.events import KNOWN_SECRET
from agentcore.gateway.limits import rate_limit
from agentcore.gateway.routes import AdminWrite
from agentcore.identity.sessions import Authenticated
from agentcore.jobs.queue import cancel
from agentcore.patterns.grouping import lock_scope
from agentcore.registry.manifest import StrictModel

router = APIRouter(prefix="/api/v1/evaluation", tags=["evaluation"])


class EvaluationExperimentView(StrictModel):
    id: UUID
    name: str
    suite_id: UUID
    project_slug: str
    status: str
    fingerprint: str
    provenance: str
    reason: str | None
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None


class EvaluationRunView(StrictModel):
    id: UUID
    pair_id: UUID
    mode: str
    position: int
    status: str
    started_at: datetime | None
    finished_at: datetime | None
    assessment: Assessment | None = None
    usage: dict[str, JsonValue] | None = None
    wall_ms: int | None = None
    output: dict[str, JsonValue] | None = None
    task: dict[str, JsonValue] | None = None


class EvaluationPairView(StrictModel):
    id: UUID
    task_id: UUID
    repetition: int
    position: int
    first_mode: str


class EvaluationDashboard(StrictModel):
    experiments: int
    active_experiments: int
    completed_runs: int
    evaluated_runs: int
    correctness: float | None
    observed_token_saving: int | None = None


class EvaluationOptions(StrictModel):
    profile: EvaluationProfile | None
    tools: list[ToolPin]


def experiment_view(row: EvaluationExperiment) -> EvaluationExperimentView:
    configuration = ExperimentConfiguration.model_validate(
        row.configuration["snapshot"], strict=False
    )
    return EvaluationExperimentView(
        id=row.id,
        name=row.name,
        suite_id=row.suite_id,
        project_slug=row.project_slug,
        status=row.status,
        fingerprint=row.fingerprint,
        provenance=configuration.profile.provenance,
        reason=row.reason,
        created_at=row.created_at,
        started_at=row.started_at,
        finished_at=row.finished_at,
    )


def run_view(
    run: EvaluationRun, result: EvaluationResult | None, *, detail: bool = False
) -> EvaluationRunView:
    return EvaluationRunView(
        id=run.id,
        pair_id=run.pair_id,
        mode=run.mode,
        position=run.position,
        status=run.status,
        started_at=run.started_at,
        finished_at=run.finished_at,
        assessment=Assessment.model_validate(result.assessment) if result else None,
        usage=result.usage if result else None,
        wall_ms=result.wall_ms if result else None,
        output=result.output if detail and result else None,
    )


@router.get("/summary")
def evaluation_dashboard(
    actor: Authenticated, db: DbSession, project: ProjectSlug | None = None
) -> dict[str, EvaluationDashboard]:
    scoped = (
        select(EvaluationExperiment.id)
        .join(BenchmarkSuite, BenchmarkSuite.id == EvaluationExperiment.suite_id)
        .where(
            EvaluationExperiment.owner_id == actor.user.id,
        )
    )
    if project is not None:
        scoped = scoped.where(EvaluationExperiment.project_slug == project)
    dashboard = {}
    for source in ("approved", "synthetic"):
        subset = scoped.where(BenchmarkSuite.source == source)
        experiments, running = db.execute(
            select(
                func.count(), func.count().filter(EvaluationExperiment.status.in_(ACTIVE[:2]))
            ).where(EvaluationExperiment.id.in_(subset))
        ).one()
        terminal = db.execute(
            select(EvaluationRun.status, func.count())
            .where(EvaluationRun.experiment_id.in_(subset))
            .group_by(EvaluationRun.status)
        ).all()
        counts = {status: count for status, count in terminal}
        evaluated = sum(counts.get(status, 0) for status in ("correct", "incorrect", "partial"))
        finished = sum(
            count
            for status, count in counts.items()
            if status not in {"pending", "queued", "running"}
        )
        dashboard[source] = EvaluationDashboard(
            experiments=experiments,
            active_experiments=running,
            completed_runs=finished,
            evaluated_runs=evaluated,
            correctness=counts.get("correct", 0) / evaluated if evaluated else None,
        )
    return dashboard


@router.get("/suites/{identity}/options")
def evaluation_options(
    identity: UUID, actor: Authenticated, db: DbSession, request: Request
) -> EvaluationOptions:
    suite = owned_suite(db, actor.user.id, identity)
    profile = adapter_profile(request.app.state.settings) if suite.source == "synthetic" else None
    if profile is not None and not active_evaluation_agent(
        db, profile, suite.owner_id, suite.project_slug
    ):
        profile = None
    return EvaluationOptions(
        profile=profile, tools=available_pins(db, suite) if profile is not None else []
    )


@router.get("/experiments")
def list_experiments(
    actor: Authenticated,
    db: DbSession,
    project: ProjectSlug | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
    offset: Annotated[int, Query(ge=0, le=10000)] = 0,
) -> list[EvaluationExperimentView]:
    query = select(EvaluationExperiment).where(EvaluationExperiment.owner_id == actor.user.id)
    if project is not None:
        query = query.where(EvaluationExperiment.project_slug == project)
    return [
        experiment_view(row)
        for row in db.scalars(
            query.order_by(EvaluationExperiment.created_at.desc(), EvaluationExperiment.id)
            .offset(offset)
            .limit(limit)
        )
    ]


@router.post("/experiments/preflight")
def preflight(
    body: ExperimentInput, actor: AdminWrite, db: DbSession, request: Request
) -> Preflight:
    rate_limit(db, subject=f"evaluation:{actor.user.id}", action="evaluation-preflight", maximum=20)
    return prepare(db, request.app.state.settings, actor.user.id, body, UUID(int=0))[0]


@router.post("/experiments", status_code=201)
def new_experiment(
    body: ExperimentInput, actor: AdminWrite, db: DbSession, request: Request
) -> EvaluationExperimentView:
    rate_limit(db, subject=f"evaluation:{actor.user.id}", action="evaluation-write", maximum=12)
    row = create_experiment(db, request.app.state.settings, actor.user.id, body)
    db.commit()
    return experiment_view(row)


@router.get("/experiments/{identity}")
def get_experiment(identity: UUID, actor: Authenticated, db: DbSession) -> EvaluationExperimentView:
    return experiment_view(owned_experiment(db, actor.user.id, identity))


@router.get("/experiments/{identity}/metrics")
def metrics(identity: UUID, actor: Authenticated, db: DbSession) -> dict:
    return evaluation_metrics(db, owned_experiment(db, actor.user.id, identity))


@router.get("/experiments/{identity}/export")
def export_evaluation(
    identity: UUID,
    actor: Authenticated,
    db: DbSession,
    format: Annotated[str, Query(pattern="^(json|csv)$")] = "json",
) -> Response:
    row = owned_experiment(db, actor.user.id, identity)
    report = evaluation_metrics(db, row)
    headers = {
        "Content-Disposition": f'attachment; filename="evaluation-{row.id}.{format}"',
        "Cache-Control": "no-store",
    }
    if format == "json":
        return JSONResponse(jsonable_encoder(report), headers=headers)
    buffer = StringIO(newline="")
    writer = csv.writer(buffer)
    writer.writerow(
        [
            "experiment",
            "provenance",
            "configuration_sha",
            "task",
            "pair",
            "category",
            "repetition",
            "status_a",
            "status_b",
            "tokens_a",
            "tokens_b",
            "token_delta_a_minus_b",
            "wall_ms_a",
            "wall_ms_b",
            "known_token_pairs",
            "planned_pairs",
        ]
    )
    for pair in report["pairs"]:
        a, b = pair["A"], pair["B"]
        writer.writerow(
            csv_value(value)
            for value in (
                str(row.id),
                report["provenance"],
                row.fingerprint,
                pair["task_id"],
                pair["id"],
                pair["category"],
                pair["repetition"],
                a["status"],
                b["status"],
                a["total_tokens"],
                b["total_tokens"],
                pair["difference"]["total_tokens"],
                a["wall_ms"],
                b["wall_ms"],
                report["token_differences"]["known"],
                report["pairs_total"],
            )
        )
    return Response(buffer.getvalue(), media_type="text/csv", headers=headers)


@router.post("/experiments/{identity}/start")
def start_experiment(
    identity: UUID, actor: AdminWrite, db: DbSession, request: Request
) -> EvaluationExperimentView:
    row = owned_experiment(db, actor.user.id, identity)
    lock_scope(db, row.owner_id, row.project_slug)
    db.refresh(row, with_for_update=True)
    if row.status in {"queued", "running", "completed"}:
        return experiment_view(row)
    if row.status != "paused":
        raise ApiError(
            409, "evaluation_not_startable", "Create a separate experiment for a new run."
        )
    existing = db.scalar(
        select(EvaluationExperiment.id)
        .where(
            EvaluationExperiment.owner_id == row.owner_id,
            EvaluationExperiment.project_slug == row.project_slug,
            EvaluationExperiment.status.in_(ACTIVE[:2]),
            EvaluationExperiment.id != row.id,
        )
        .limit(1)
    )
    if existing is not None:
        raise ApiError(
            409, "evaluation_project_busy", "This project already has an active experiment."
        )
    body = ExperimentInput.model_validate(row.configuration["request"])
    report, current, _ = prepare(db, request.app.state.settings, actor.user.id, body, row.id)
    if not report.ready or current is None or current.fingerprint != row.fingerprint:
        raise ApiError(
            409,
            "evaluation_preflight_blocked",
            ", ".join(report.blockers or ["configuration_changed"]),
        )
    now = datetime.now(UTC)
    row.started_at, row.status = now, "queued"
    row.deadline = now + timedelta(seconds=body.limits.duration_seconds)
    next_run(db, row, now)
    db.commit()
    return experiment_view(row)


@router.post("/experiments/{identity}/cancel")
def cancel_experiment(identity: UUID, actor: AdminWrite, db: DbSession) -> EvaluationExperimentView:
    row = owned_experiment(db, actor.user.id, identity, lock=True)
    if row.status in ACTIVE:
        for run in db.scalars(
            select(EvaluationRun)
            .where(
                EvaluationRun.experiment_id == row.id,
                EvaluationRun.status.in_(("queued", "running")),
            )
            .with_for_update()
        ):
            if run.job_id is not None:
                cancel(db, run.job_id)
            run.status, run.finished_at = "cancelled", datetime.now(UTC)
        terminate(db, row, "cancelled", "cancelled_by_owner")
        db.commit()
    return experiment_view(row)


@router.get("/experiments/{identity}/runs")
def list_runs(
    identity: UUID,
    actor: Authenticated,
    db: DbSession,
    offset: Annotated[int, Query(ge=0, le=600)] = 0,
) -> list[EvaluationRunView]:
    owned_experiment(db, actor.user.id, identity)
    query = select(EvaluationRun, EvaluationResult).outerjoin(
        EvaluationResult, EvaluationResult.run_id == EvaluationRun.id
    )
    return [
        run_view(item, result)
        for item, result in db.execute(
            query.where(EvaluationRun.experiment_id == identity)
            .order_by(EvaluationRun.position)
            .offset(offset)
            .limit(100)
        )
    ]


@router.get("/experiments/{identity}/pairs")
def list_pairs(
    identity: UUID,
    actor: Authenticated,
    db: DbSession,
    offset: Annotated[int, Query(ge=0, le=300)] = 0,
) -> list[EvaluationPairView]:
    owned_experiment(db, actor.user.id, identity)
    query = (
        select(EvaluationPairRecord)
        .where(EvaluationPairRecord.experiment_id == identity)
        .order_by(EvaluationPairRecord.position)
        .offset(offset)
        .limit(100)
    )
    return [
        EvaluationPairView.model_validate(pair, from_attributes=True) for pair in db.scalars(query)
    ]


def owned_run(db: DbSession, owner: UUID, identity: UUID) -> EvaluationRun:
    run = db.scalar(
        select(EvaluationRun)
        .join(EvaluationExperiment, EvaluationExperiment.id == EvaluationRun.experiment_id)
        .where(EvaluationRun.id == identity, EvaluationExperiment.owner_id == owner)
    )
    if run is None:
        raise ApiError(404, "not_found", "Evaluation run not found.")
    return run


@router.get("/runs/{identity}")
def get_run(identity: UUID, actor: Authenticated, db: DbSession) -> EvaluationRunView:
    run = owned_run(db, actor.user.id, identity)
    row = db.get(EvaluationResult, identity)
    allowed = row is not None and actor.user.role_name == "admin"
    reply = run_view(run, row, detail=allowed)
    if allowed:
        pair = db.get_one(EvaluationPairRecord, run.pair_id)
        task = task_contract(db.get_one(BenchmarkTask, pair.task_id))
        reply.task = {
            "prompt": task.prompt,
            "input": task.input,
            "assertion": task.assertion.model_dump(mode="json"),
        }
    return reply


@router.post("/runs/{identity}/review", status_code=201)
def review_run(
    identity: UUID, body: ReviewInput, actor: AdminWrite, db: DbSession
) -> dict[str, str]:
    run = owned_run(db, actor.user.id, identity)
    db.refresh(run, with_for_update=True)
    if db.get(EvaluationResult, identity) is None or body.rubric_version != "evaluation-v1":
        raise ApiError(
            409, "evaluation_review_unavailable", "The run needs a result and the frozen rubric."
        )
    if KNOWN_SECRET.search(body.comment):
        raise ApiError(422, "sensitive_review", "Do not include credentials in a review.")
    already = db.scalar(
        select(EvaluationReview).where(
            EvaluationReview.run_id == identity,
            EvaluationReview.reviewer_id == actor.user.id,
            EvaluationReview.rubric_version == body.rubric_version,
        )
    )
    if already is not None:
        if (already.outcome, already.comment) != (body.status, body.comment):
            raise ApiError(409, "evaluation_review_exists", "This rubric already has a decision.")
        return {"id": str(already.id)}
    review = EvaluationReview(
        run_id=identity,
        reviewer_id=actor.user.id,
        rubric_version=body.rubric_version,
        outcome=body.status,
        comment=body.comment,
    )
    db.add(review)
    db.flush()
    result = {"id": str(review.id)}
    db.commit()
    return result
