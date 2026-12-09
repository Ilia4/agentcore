from datetime import UTC, datetime, timedelta
from time import monotonic
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from agentcore.api.errors import ApiError
from agentcore.approvals.publications import register_publication
from agentcore.builder.models import BuildArtifact
from agentcore.config import Settings
from agentcore.db.connection import Database
from agentcore.identity.models import User
from agentcore.jobs.models import Job
from agentcore.jobs.queue import Lease, Outcome, enqueue, finish, still_owned
from agentcore.patterns.grouping import lock_scope
from agentcore.pipeline.models import PipelineRun, TesterRequest
from agentcore.pipeline.service import revision, schedule_tick, tester_input, transition
from agentcore.registry.lifecycle import checked_package
from agentcore.registry.models import SkillVersion
from agentcore.testing.admission import admitted_environment
from agentcore.testing.harness import HARNESS_VERSION, CaseResult, all_mandatory_passed, run_suite
from agentcore.testing.harness import Outcome as TestOutcome
from agentcore.testing.models import RunRecord, SuiteRecord
from agentcore.testing.regression import revision_feedback
from agentcore.testing.sandbox import SandboxBackend, unavailable_reason
from agentcore.testing.specification import TestSuite
from agentcore.testing.storage import (
    audit_testing,
    complete_run,
    latest_suite,
    load_suite,
    oracle_valid,
    report_digest,
)

JOB_KIND = "testing.run"


def current_suite(
    db: Session,
    record: SuiteRecord,
    request: TesterRequest,
    pipeline: PipelineRun,
    settings: Settings,
) -> TestSuite:
    lock_scope(db, pipeline.owner_id, pipeline.project_slug)
    latest = latest_suite(db, request.id)
    handoff = tester_input(db, pipeline, settings)
    if latest is None or latest.id != record.id or handoff is None or handoff[0].id != request.id:
        raise ApiError(409, "test_suite_obsolete", "The suite or its approved inputs have changed.")
    suite = load_suite(db, record)
    if (
        suite.package_digest != request.digest
        or suite.evidence_digest != pipeline.evidence_digest
        or suite.requirements_revision != pipeline.requirements_revision
    ):
        raise ApiError(409, "test_suite_obsolete", "The suite binding has changed.")
    return suite


def enqueue_run(
    db: Session,
    record: SuiteRecord,
    request: TesterRequest,
    pipeline: PipelineRun,
    user: UUID,
    request_key: str,
    expected_digest: str,
    settings: Settings,
) -> RunRecord:
    lock_scope(db, pipeline.owner_id, pipeline.project_slug)
    if expected_digest != record.digest:
        raise ApiError(409, "test_suite_integrity_failed", "Reload the exact suite digest.")
    prior = db.scalar(
        select(RunRecord).where(
            RunRecord.suite_id == record.id, RunRecord.request_key == request_key
        )
    )
    if prior is not None:
        return prior
    suite = current_suite(db, record, request, pipeline, settings)
    if db.scalar(
        select(RunRecord.id)
        .where(RunRecord.suite_id == record.id, RunRecord.status.in_(("queued", "running")))
        .limit(1)
    ):
        raise ApiError(409, "test_run_in_progress", "This suite has an unfinished run.")
    identity = uuid4()
    job = enqueue(
        db,
        kind=JOB_KIND,
        payload={"run_id": str(identity)},
        idempotency_key=str(identity),
        owner_scope=f"testing:{pipeline.owner_id}:{pipeline.project_slug}",
        max_attempts=1,
        timeout_seconds=30,
        deadline_at=datetime.now(UTC) + timedelta(minutes=5),
    )
    run = RunRecord(
        id=identity,
        suite_id=record.id,
        user_id=user,
        job_id=job,
        request_key=request_key,
        suite_digest=suite.digest,
        package_digest=suite.package_digest,
        requirements_revision=suite.requirements_revision,
        review_id=request.review_id,
        static_run_id=request.static_run_id,
        harness_version=HARNESS_VERSION,
        total=len(suite.cases),
        status="queued",
    )
    db.add(run)
    audit_testing(db, user, "run_queued", pipeline, identity)
    db.flush()
    return run


def run_tick(database: Database, lease: Lease, settings: Settings) -> None:
    backend = settings.sandbox_backend
    if backend is not None and run_isolated(database, lease, settings, backend):
        return
    with database.session.begin() as db:
        run = db.get(RunRecord, UUID(lease.payload["run_id"]))
        if run is None:
            finish(db, lease, "failed")
            return
        record = db.get_one(SuiteRecord, run.suite_id)
        request = db.get_one(TesterRequest, record.request_id)
        pipeline = db.get_one(PipelineRun, request.pipeline_id)
        lock_scope(db, pipeline.owner_id, pipeline.project_slug)
        db.refresh(run)
        if run.status != "queued" or run.job_id != lease.job_id or not still_owned(db, lease):
            return
        with db.begin_nested() as savepoint:
            outcome: Outcome = "failed"
            try:
                with db.begin_nested():
                    process_run(db, run, record, request, pipeline, settings)
                outcome = "succeeded"
            except ApiError as exc:
                # The worker may record a safe terminal diagnostic, never a partial success.
                run.status, run.reason, run.finished_at = (
                    "infrastructure_error",
                    exc.code,
                    datetime.now(UTC),
                )
            if not finish(db, lease, outcome):
                savepoint.rollback()


def run_isolated(
    database: Database, lease: Lease, settings: Settings, backend: SandboxBackend
) -> bool:
    run_id = UUID(lease.payload["run_id"])
    with database.session.begin() as db:
        run = db.get(RunRecord, run_id)
        if run is None:
            return False
        record = db.get_one(SuiteRecord, run.suite_id)
        request = db.get_one(TesterRequest, record.request_id)
        pipeline = db.get_one(PipelineRun, request.pipeline_id)
        lock_scope(db, pipeline.owner_id, pipeline.project_slug)
        db.refresh(run)
        if run.status != "queued" or run.job_id != lease.job_id or not still_owned(db, lease):
            return True
        try:
            suite, version = run_input(db, run, record, request, pipeline, settings)
        except ApiError:
            return False  # The ordinary path persists the safe diagnostic.
        admission = admitted_environment(
            db, settings, pipeline.owner_id, pipeline.project_slug, lock=True
        )
        if suite.unverified_mandatory or admission is None or suite.digest != run.suite_digest:
            return False
        stored, verification = admission
        owner, project, verify_id, pipeline_id = (
            pipeline.owner_id,
            pipeline.project_slug,
            stored.id,
            pipeline.id,
        )
        version_id = version.id
        package = checked_package(db, version)
        run.status, run.started_at = "running", datetime.now(UTC)
        run.verification_id, run.environment = (
            verify_id,
            verification.environment.model_dump(mode="json"),
        )
        transition(db, pipeline, "testing")

    def stop() -> bool:
        with database.session() as db:
            if not still_owned(db, lease):
                return True
            live = admitted_environment(db, settings, owner, project)
            pipeline = db.get_one(PipelineRun, pipeline_id)
            accepted = tester_input(db, pipeline, settings)
            return live is None or live[0].id != verify_id or accepted is None

    started = monotonic()
    try:
        results = run_suite(
            suite,
            suite.digest,
            package.files,
            mode="isolated",
            backend=backend,
            verification=verification,
            stop=stop,
        )
    except ApiError:
        results = [
            CaseResult(
                test_id=case.test_id, status="infrastructure_error", error="test_integrity_failed"
            )
            for case in suite.cases
        ]

    with database.session.begin() as db:
        lock_scope(db, owner, project)
        if not still_owned(db, lease):
            return True
        run = db.get_one(RunRecord, run_id)
        if run.status != "running":
            return True
        pipeline = db.get_one(PipelineRun, pipeline_id)
        record = db.get_one(SuiteRecord, run.suite_id)
        request = db.get_one(TesterRequest, record.request_id)
        try:
            run_input(db, run, record, request, pipeline, settings)
            live = admitted_environment(db, settings, owner, project, lock=True)
            if live is None or live[0].id != verify_id:
                raise ApiError(409, "sandbox_admission_changed", "The Sandbox admission changed.")
        except ApiError as exc:
            results = [CaseResult(test_id=case.test_id, status="not_run") for case in suite.cases]
            complete_run(db, run, record, suite, results, "infrastructure_error", exc.code)
            transition(db, pipeline, "publication_blocked", exc.code)
            finish(db, lease, "failed")
            return True
        status: TestOutcome = "passed" if all_mandatory_passed(suite, results) else "failed"
        run.duration_ms = round((monotonic() - started) * 1000)
        complete_run(
            db,
            run,
            record,
            suite,
            results,
            status,
            None if status == "passed" else "mandatory_test_failed",
        )
        audit_testing(db, run.user_id, "run_completed", pipeline, run.id)
        if status == "passed":
            transition(db, pipeline, "awaiting_publication")
            register_publication(
                db, owner, pipeline.build_request_id, version_id, test_run_id=run.id
            )
        elif not revise_after_failure(db, run, record, request, pipeline, results, settings):
            if pipeline.status == "testing":
                transition(db, pipeline, "publication_blocked", "test_run_blocked")
        if not finish(db, lease, "succeeded"):
            db.rollback()
    return True


def run_input(
    db: Session,
    run: RunRecord,
    record: SuiteRecord,
    request: TesterRequest,
    pipeline: PipelineRun,
    settings: Settings,
) -> tuple[TestSuite, SkillVersion]:
    user = db.get(User, run.user_id)
    if (
        user is None
        or not user.is_active
        or user.role_name not in {"admin", "reviewer"}
        or user.id != pipeline.owner_id
    ):
        raise ApiError(403, "permission_denied", "Test execution authorization changed.")
    suite = current_suite(db, record, request, pipeline, settings)
    if any(
        case.oracle_status == "verified" and not oracle_valid(db, record, case)
        for case in suite.cases
    ):
        raise ApiError(
            409, "test_oracle_integrity_failed", "Independent oracle evidence was changed."
        )
    artifact = db.get_one(BuildArtifact, request.artifact_id)
    return suite, db.get_one(SkillVersion, artifact.version_id)


def process_run(
    db: Session,
    run: RunRecord,
    record: SuiteRecord,
    request: TesterRequest,
    pipeline: PipelineRun,
    settings: Settings,
) -> None:
    suite, version = run_input(db, run, record, request, pipeline, settings)
    package = checked_package(db, version)
    if suite.unverified_mandatory:
        results = [
            CaseResult(
                test_id=case.test_id,
                status="unverified_oracle" if case.oracle_status == "unverified" else "not_run",
            )
            for case in suite.cases
        ]
        complete_run(
            db, run, record, suite, results, "unverified_oracle", "oracle_confirmation_required"
        )
    else:
        results = run_suite(suite, run.suite_digest, package.files, mode=settings.execution_mode)
        complete_run(
            db,
            run,
            record,
            suite,
            results,
            "sandbox_unavailable",
            unavailable_reason(settings.execution_mode),
        )
        transition(db, pipeline, "waiting_for_sandbox", "sandbox_unavailable")
    audit_testing(db, run.user_id, "run_completed", pipeline, run.id)


def synchronize_runs(db: Session) -> None:
    for run in db.scalars(
        select(RunRecord)
        .join(Job, Job.id == RunRecord.job_id)
        .where(
            RunRecord.status.in_(("queued", "running")),
            Job.status.in_(("failed", "timed_out", "cancelled")),
        )
        .limit(50)
        .with_for_update(of=RunRecord, skip_locked=True)
    ):
        run.status, run.reason, run.finished_at = (
            "infrastructure_error",
            "test_lease_lost",
            datetime.now(UTC),
        )


def revise_after_failure(
    db: Session,
    run: RunRecord,
    record: SuiteRecord,
    request: TesterRequest,
    pipeline: PipelineRun,
    results: list[CaseResult],
    settings: Settings,
) -> bool:
    suite = current_suite(db, record, request, pipeline, settings)
    if (
        run.status != "failed"
        or run.verification_id is None
        or run.environment is None
        or run.report_digest != report_digest(run, results)
        or any(
            result.status
            in {
                "infrastructure_error",
                "sandbox_unavailable",
                "cancelled",
                "timeout",
                "resource_limit",
            }
            for result in results
        )
        or any(not oracle_valid(db, record, case) for case in suite.cases if case.mandatory)
    ):
        return False
    feedback = revision_feedback(suite, results)
    if not feedback:
        return False
    transition(db, pipeline, "tests_failed", "mandatory_test_failed")
    if pipeline.deadline <= datetime.now(UTC):
        transition(db, pipeline, "needs_revision", "deadline_exceeded")
        return False
    pipeline.feedback = feedback
    revision(db, pipeline, "mandatory_test_failed")
    if pipeline.status == "revision":
        schedule_tick(db, pipeline, "test-revision-" + str(run.id))
        return True
    return False
