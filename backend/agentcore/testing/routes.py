from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Query, Request
from pydantic import JsonValue
from sqlalchemy import func, select
from sqlalchemy.orm import aliased

from agentcore.ai.contracts import WireModel
from agentcore.api.errors import ApiError
from agentcore.approvals.routes import writable
from agentcore.builder.context import safe_text
from agentcore.config import Settings
from agentcore.db.dependencies import DbSession
from agentcore.gateway.routes import AdminRead
from agentcore.identity.sessions import Authenticated, CsrfProtected
from agentcore.jobs.queue import cancel
from agentcore.patterns.grouping import lock_scope
from agentcore.pipeline.models import PipelineRun, TesterRequest
from agentcore.pipeline.service import tester_input
from agentcore.testing.admission import admitted_environment
from agentcore.testing.harness import CaseResult
from agentcore.testing.models import (
    CaseRecord,
    ResultRecord,
    RunRecord,
    SandboxRecord,
    SandboxVerification,
    SuiteRecord,
)
from agentcore.testing.runs import current_suite, enqueue_run
from agentcore.testing.sandbox import REQUIRED_DIAGNOSTICS, Mode, unavailable_reason
from agentcore.testing.specification import (
    Description,
    Digest,
    Identifier,
    ProposedCase,
    TestCase,
    TestSuite,
)
from agentcore.testing.storage import (
    audit_testing,
    cases_for,
    complete_run,
    load_suite,
    owned_suites,
    store_suite,
    verify_oracle,
)
from agentcore.testing.tester import reviewed_manifest, validate_case

router = APIRouter(prefix="/api/v1/testing", tags=["testing"])
sandbox_router = APIRouter(prefix="/api/v1/admin/sandbox", tags=["sandbox"])


class SuiteSummary(WireModel):
    id: UUID
    pipeline_id: UUID
    project: str
    title: str
    pipeline_status: str
    digest: str
    package_digest: str
    version: int
    tool_version: str
    mandatory_count: int
    unverified_count: int
    created_at: datetime


class SuiteView(SuiteSummary):
    suite: TestSuite
    case_ids: dict[str, UUID]


class SuitePage(WireModel):
    items: list[SuiteSummary]
    total: int


class ConfirmOracle(WireModel):
    expected_suite_digest: Digest
    rationale: Description


class AddCase(WireModel):
    expected_suite_digest: Digest
    case: ProposedCase
    visibility: Literal["control", "diagnostic"] = "control"


class QueueRun(WireModel):
    suite_id: UUID
    expected_suite_digest: Digest
    request_key: Identifier


class TestRunView(WireModel):
    id: UUID
    suite_id: UUID
    suite_digest: str
    package_digest: str
    status: str
    reason: str | None
    harness_version: str
    environment: dict[str, JsonValue] | None
    total: int
    passed: int
    failed: int
    skipped: int
    duration_ms: int | None
    cpu_ms: int | None
    peak_memory_bytes: int | None
    line_coverage: float | None
    branch_coverage: float | None
    report_digest: str | None
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None


class TestRunPage(WireModel):
    items: list[TestRunView]
    total: int


class SandboxStatus(WireModel):
    mode: Mode
    available: bool
    reason: str
    unverified_checks: list[str]
    backends: list[dict[str, JsonValue]]
    queued: int
    active: int


def owned_suite(
    db: DbSession, owner: UUID, identity: UUID
) -> tuple[SuiteRecord, TesterRequest, PipelineRun]:
    row = db.execute(owned_suites(owner).where(SuiteRecord.id == identity)).one_or_none()
    if row is None:
        raise ApiError(404, "test_suite_not_found", "Test suite was not found.")
    return row[0], row[1], row[2]


def summary(record: SuiteRecord, pipeline: PipelineRun, spec: TestSuite) -> SuiteSummary:
    return SuiteSummary(
        id=record.id,
        pipeline_id=pipeline.id,
        project=pipeline.project_slug,
        title=pipeline.title,
        pipeline_status=pipeline.status,
        digest=record.digest,
        package_digest=spec.package_digest,
        version=record.version,
        tool_version=spec.tool_version,
        mandatory_count=sum(case.mandatory for case in spec.cases),
        unverified_count=len(spec.unverified_mandatory),
        created_at=record.created_at,
    )


def detail(
    db: DbSession, record: SuiteRecord, pipeline: PipelineRun, suite: TestSuite
) -> SuiteView:
    return SuiteView(
        **summary(record, pipeline, suite).model_dump(),
        suite=suite,
        case_ids={case.test_id: case.id for case in cases_for(db, record)},
    )


@router.get("/suites")
def suites(
    actor: Authenticated,
    db: DbSession,
    project: Annotated[str | None, Query(max_length=64)] = None,
    search: Annotated[str | None, Query(max_length=128)] = None,
    pipeline_id: UUID | None = None,
    status: Annotated[str | None, Query(max_length=32)] = None,
    sort: Literal["newest", "oldest"] = "newest",
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
    offset: Annotated[int, Query(ge=0, le=10_000)] = 0,
) -> SuitePage:
    newer = aliased(SuiteRecord)
    query = owned_suites(actor.user.id).where(
        ~select(newer.id)
        .where(newer.request_id == SuiteRecord.request_id, newer.version > SuiteRecord.version)
        .exists()
    )
    if project:
        query = query.where(PipelineRun.project_slug == project)
    if search:
        query = query.where(PipelineRun.title.icontains(search, autoescape=True))
    if pipeline_id:
        query = query.where(PipelineRun.id == pipeline_id)
    if status:
        query = query.where(PipelineRun.status == status)
    total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
    order = SuiteRecord.created_at.desc() if sort == "newest" else SuiteRecord.created_at.asc()
    rows = db.execute(query.order_by(order, SuiteRecord.id).limit(limit).offset(offset))
    return SuitePage(
        items=[summary(record, pipeline, load_suite(db, record)) for record, _, pipeline in rows],
        total=total,
    )


@router.get("/suites/{identity}")
def get_suite(identity: UUID, actor: Authenticated, db: DbSession) -> SuiteView:
    record, _, pipeline = owned_suite(db, actor.user.id, identity)
    return detail(db, record, pipeline, load_suite(db, record))


def revision(
    db: DbSession,
    pipeline: PipelineRun,
    handoff: TesterRequest,
    suite: TestSuite,
    cases: list[TestCase],
) -> SuiteView:
    payload = {
        **suite.model_dump(mode="json"),
        "version": suite.version + 1,
        "predecessor": suite.digest,
        "cases": [case.model_dump(mode="json") for case in cases],
    }
    changed = TestSuite.model_validate(payload)
    record = store_suite(db, handoff, changed)
    audit_testing(db, pipeline.owner_id, "suite_revised", pipeline, record.id)
    result = detail(db, record, pipeline, changed)
    db.commit()
    return result


@router.post("/suites/{identity}/revisions", status_code=201)
def add_case(
    identity: UUID, body: AddCase, actor: CsrfProtected, db: DbSession, request: Request
) -> SuiteView:
    writable(actor, db)
    record, handoff, pipeline = owned_suite(db, actor.user.id, identity)
    settings = request.app.state.settings
    suite = current_suite(db, record, handoff, pipeline, settings)
    if suite.digest != body.expected_suite_digest:
        raise ApiError(409, "test_suite_obsolete", "Reload the exact suite digest.")
    if len(suite.cases) >= 32 or any(case.test_id == body.case.test_id for case in suite.cases):
        raise ApiError(
            409, "test_case_conflict", "The suite is full or this case ID already exists."
        )
    accepted = tester_input(db, pipeline, settings)
    if accepted is None:
        raise ApiError(409, "test_suite_obsolete", "The inputs have changed.")
    safe_text(body.case.model_dump_json())
    try:
        validate_case(body.case, reviewed_manifest(db, accepted[1], handoff))
    except ValueError:
        raise ApiError(
            422, "test_case_invalid", "The test case does not match the manifest."
        ) from None
    case = TestCase.model_validate(
        {
            **body.case.model_dump(mode="json"),
            "source": "human",
            "visibility": body.visibility,
            "suite_id": suite.suite_id,
            "tool_version": suite.tool_version,
            "package_digest": suite.package_digest,
        }
    )
    return revision(db, pipeline, handoff, suite, [*suite.cases, case])


@router.post("/cases/{identity}/confirm-oracle", status_code=201)
def confirm_oracle(
    identity: UUID, body: ConfirmOracle, actor: CsrfProtected, db: DbSession, request: Request
) -> SuiteView:
    writable(actor, db)
    case_record = db.get(CaseRecord, identity)
    if case_record is None:
        raise ApiError(404, "test_case_not_found", "Test case was not found.")
    record, handoff, pipeline = owned_suite(db, actor.user.id, case_record.suite_id)
    suite = current_suite(db, record, handoff, pipeline, request.app.state.settings)
    if suite.digest != body.expected_suite_digest:
        raise ApiError(409, "test_suite_obsolete", "Reload the exact suite digest.")
    safe_text(body.rationale)
    original = next(case for case in suite.cases if case.test_id == case_record.test_id)
    if original.oracle_status == "verified":
        raise ApiError(
            409, "test_oracle_already_confirmed", "This oracle has already been confirmed."
        )
    amended = verify_oracle(db, record, original, actor.user.id, body.rationale)
    return revision(
        db,
        pipeline,
        handoff,
        suite,
        [amended if case.test_id == amended.test_id else case for case in suite.cases],
    )


def owned_run(
    db: DbSession, owner: UUID, identity: UUID
) -> tuple[RunRecord, SuiteRecord, PipelineRun]:
    row = db.execute(
        owned_suites(owner)
        .add_columns(RunRecord)
        .join(RunRecord, RunRecord.suite_id == SuiteRecord.id)
        .where(RunRecord.id == identity)
    ).one_or_none()
    if row is None:
        raise ApiError(404, "test_run_not_found", "Test run was not found.")
    return row[3], row[0], row[2]


@router.get("/runs")
def test_runs(
    actor: Authenticated,
    db: DbSession,
    suite_id: UUID | None = None,
    status: Annotated[str | None, Query(max_length=24)] = None,
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
    offset: Annotated[int, Query(ge=0, le=10_000)] = 0,
) -> TestRunPage:
    query = (
        owned_suites(actor.user.id)
        .add_columns(RunRecord)
        .join(RunRecord, RunRecord.suite_id == SuiteRecord.id)
    )
    if suite_id:
        query = query.where(RunRecord.suite_id == suite_id)
    if status:
        query = query.where(RunRecord.status == status)
    total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
    rows = db.execute(
        query.order_by(RunRecord.created_at.desc(), RunRecord.id).limit(limit).offset(offset)
    )
    return TestRunPage(
        items=[TestRunView.model_validate(run, from_attributes=True) for _, _, _, run in rows],
        total=total,
    )


@router.get("/runs/{identity}")
def get_run(identity: UUID, actor: Authenticated, db: DbSession) -> TestRunView:
    return TestRunView.model_validate(
        owned_run(db, actor.user.id, identity)[0], from_attributes=True
    )


@router.post("/runs", status_code=202)
def start_run(body: QueueRun, actor: CsrfProtected, db: DbSession, request: Request) -> TestRunView:
    writable(actor, db)
    record, handoff, pipeline = owned_suite(db, actor.user.id, body.suite_id)
    run = enqueue_run(
        db,
        record,
        handoff,
        pipeline,
        actor.user.id,
        body.request_key,
        body.expected_suite_digest,
        request.app.state.settings,
    )
    result = TestRunView.model_validate(run, from_attributes=True)
    db.commit()
    return result


@router.post("/runs/{identity}/cancel")
def cancel_run(identity: UUID, actor: CsrfProtected, db: DbSession) -> TestRunView:
    writable(actor, db)
    run, record, pipeline = owned_run(db, actor.user.id, identity)
    lock_scope(db, pipeline.owner_id, pipeline.project_slug)
    db.refresh(run)
    if run.status in {"queued", "running"}:
        if run.job_id is not None:
            cancel(db, run.job_id)
        suite = load_suite(db, record)
        complete_run(
            db,
            run,
            record,
            suite,
            [CaseResult(test_id=case.test_id, status="cancelled") for case in suite.cases],
            "cancelled",
            "cancelled",
        )
        audit_testing(db, actor.user.id, "run_cancelled", pipeline, run.id)
    result = TestRunView.model_validate(run, from_attributes=True)
    db.commit()
    return result


@router.get("/runs/{identity}/results")
def run_results(identity: UUID, actor: Authenticated, db: DbSession) -> list[CaseResult]:
    owned_run(db, actor.user.id, identity)
    rows = db.scalars(
        select(ResultRecord)
        .join(CaseRecord)
        .where(ResultRecord.run_id == identity)
        .order_by(CaseRecord.position)
    )
    return [CaseResult.model_validate(row.observation) for row in rows]


@sandbox_router.get("/backends")
def sandbox_status(actor: AdminRead, db: DbSession, request: Request) -> SandboxStatus:
    rows = list(
        db.scalars(
            select(SandboxRecord)
            .where(SandboxRecord.owner_id == actor.user.id)
            .order_by(SandboxRecord.identity)
            .limit(50)
        )
    )
    return sandbox_view(db, request.app.state.settings, actor.user.id, rows)


@sandbox_router.get("/backends/{identity}")
def get_sandbox(identity: UUID, actor: AdminRead, db: DbSession, request: Request) -> SandboxStatus:
    row = db.scalar(
        select(SandboxRecord).where(
            SandboxRecord.id == identity, SandboxRecord.owner_id == actor.user.id
        )
    )
    if row is None:
        raise ApiError(404, "sandbox_not_found", "Sandbox backend was not found.")
    return sandbox_view(db, request.app.state.settings, actor.user.id, [row])


def sandbox_view(
    db: DbSession, settings: Settings, owner: UUID, rows: list[SandboxRecord]
) -> SandboxStatus:
    backends: list[dict[str, JsonValue]] = []
    for row in rows:
        admission = admitted_environment(db, settings, owner, row.project_slug)
        verification = admission[1] if admission and admission[0].sandbox_id == row.id else None
        backends.append(
            {
                "id": str(row.id),
                "project": row.project_slug,
                "environment": row.environment,
                "verification": verification.model_dump(mode="json") if verification else None,
            }
        )
    available = any(backend["verification"] is not None for backend in backends)
    counts = {
        status: count
        for status, count in db.execute(
            select(RunRecord.status, func.count())
            .join(SuiteRecord)
            .join(TesterRequest)
            .join(PipelineRun)
            .where(PipelineRun.owner_id == owner, RunRecord.status.in_(("queued", "running")))
            .group_by(RunRecord.status)
        )
    }
    return SandboxStatus(
        mode=settings.execution_mode,
        available=available,
        reason="active_admission" if available else unavailable_reason(settings.execution_mode),
        unverified_checks=[] if available else sorted(REQUIRED_DIAGNOSTICS),
        backends=backends,
        queued=counts.get("queued", 0),
        active=counts.get("running", 0),
    )


@sandbox_router.get("/verifications")
def sandbox_verifications(actor: AdminRead, db: DbSession) -> list[dict[str, JsonValue]]:
    rows = db.scalars(
        select(SandboxVerification)
        .join(SandboxRecord)
        .where(SandboxRecord.owner_id == actor.user.id)
        .order_by(SandboxVerification.verified_at.desc())
        .limit(50)
    )
    return [
        {"id": str(row.id), "digest": row.digest, "attestation": row.attestation} for row in rows
    ]
