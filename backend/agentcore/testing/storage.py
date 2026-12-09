from datetime import UTC, datetime
from uuid import UUID

from pydantic import JsonValue, ValidationError
from sqlalchemy import Select, select
from sqlalchemy.orm import Session

from agentcore.api.errors import ApiError
from agentcore.db.models import AuditLog
from agentcore.pipeline.models import PipelineRun, TesterRequest
from agentcore.testing.harness import CaseResult, Outcome, all_mandatory_passed
from agentcore.testing.models import (
    CaseRecord,
    OracleEvidence,
    ResultRecord,
    RunRecord,
    SuiteRecord,
)
from agentcore.testing.specification import TestCase, TestSuite, content_digest


def owned_suites(owner: UUID) -> Select:
    return (
        select(SuiteRecord, TesterRequest, PipelineRun)
        .join(TesterRequest, TesterRequest.id == SuiteRecord.request_id)
        .join(PipelineRun, PipelineRun.id == TesterRequest.pipeline_id)
        .where(PipelineRun.owner_id == owner)
    )


def latest_suite(db: Session, request_id: UUID) -> SuiteRecord | None:
    return db.scalar(
        select(SuiteRecord)
        .where(SuiteRecord.request_id == request_id)
        .order_by(SuiteRecord.version.desc())
        .limit(1)
    )


def cases_for(db: Session, record: SuiteRecord) -> list[CaseRecord]:
    return list(
        db.scalars(
            select(CaseRecord).where(CaseRecord.suite_id == record.id).order_by(CaseRecord.position)
        )
    )


def store_suite(db: Session, request: TesterRequest, suite: TestSuite) -> SuiteRecord:
    previous = latest_suite(db, request.id)
    if (
        suite.suite_id != str(request.id)
        or suite.package_digest != request.digest
        or suite.version != (previous.version + 1 if previous else 1)
        or suite.predecessor != (previous.digest if previous else None)
    ):
        raise ApiError(
            409, "test_suite_revision_conflict", "Test suite revision or binding changed."
        )
    entry = SuiteRecord(
        request_id=request.id,
        version=suite.version,
        digest=suite.digest,
        header=suite.model_dump(mode="json", exclude={"cases"}),
    )
    db.add(entry)
    db.flush()
    db.add_all(
        CaseRecord(
            suite_id=entry.id,
            test_id=case.test_id,
            position=index,
            definition=case.model_dump(mode="json"),
        )
        for index, case in enumerate(suite.cases)
    )
    db.flush()
    return entry


def load_suite(db: Session, record: SuiteRecord) -> TestSuite:
    try:
        suite = TestSuite.model_validate(
            {**record.header, "cases": [case.definition for case in cases_for(db, record)]}
        )
        if (
            suite.digest == record.digest
            and suite.version == record.version
            and suite.suite_id == str(record.request_id)
        ):
            return suite
    except (ValidationError, ValueError):
        pass
    raise ApiError(
        409, "test_suite_integrity_failed", "The stored test suite no longer matches its digest."
    )


def oracle_subject(case: TestCase) -> str:
    return content_digest(
        case.model_dump(mode="json", exclude={"oracle_evidence", "oracle_status"})
    )


def oracle_valid(db: Session, record: SuiteRecord, case: TestCase) -> bool:
    if case.oracle_status != "verified" or case.oracle_evidence is None:
        return False
    row = db.get(OracleEvidence, case.oracle_evidence)
    return bool(
        row
        and row.request_id == record.request_id
        and row.details.get("subject") == oracle_subject(case)
        and row.details.get("actor_id") == str(row.actor_id)
        and content_digest(row.details) == row.digest
    )


def verify_oracle(
    db: Session, record: SuiteRecord, case: TestCase, actor_id: UUID, rationale: str
) -> TestCase:
    if case.source == "builder":
        raise ApiError(
            409,
            "test_oracle_not_independent",
            "Builder scenarios do not certify independent oracles.",
        )
    details: dict[str, JsonValue] = {
        "actor_id": str(actor_id),
        "subject": oracle_subject(case),
        "method": "human_confirmation",
        "rationale": rationale,
    }
    digest = content_digest(details)
    if db.get(OracleEvidence, digest) is None:
        db.add(
            OracleEvidence(
                digest=digest, request_id=record.request_id, actor_id=actor_id, details=details
            )
        )
    return TestCase.model_validate(
        {**case.model_dump(mode="json"), "oracle_status": "verified", "oracle_evidence": digest}
    )


def audit_testing(
    db: Session, actor_id: UUID, action: str, run: PipelineRun, identity: UUID
) -> None:
    db.add(
        AuditLog(
            actor_id=actor_id,
            action=f"testing.{action}",
            details={
                "pipeline_id": str(run.id),
                "project": run.project_slug,
                "record_id": str(identity),
            },
        )
    )


def report_digest(run: RunRecord, results: list[CaseResult]) -> str:
    return content_digest(
        {
            "run": str(run.id),
            "suite": run.suite_digest,
            "package": run.package_digest,
            "review": str(run.review_id),
            "static": str(run.static_run_id),
            "requirements_revision": run.requirements_revision,
            "harness": run.harness_version,
            "verification": str(run.verification_id) if run.verification_id else None,
            "environment": run.environment,
            "status": run.status,
            "results": list[JsonValue](line.model_dump(mode="json") for line in results),
        }
    )


def complete_run(
    db: Session,
    run: RunRecord,
    record: SuiteRecord,
    suite: TestSuite,
    results: list[CaseResult],
    status: Outcome,
    reason: str | None,
) -> None:
    cases = cases_for(db, record)
    if (
        run.status not in {"queued", "running"}
        or run.suite_id != record.id
        or run.suite_digest != suite.digest
        or run.package_digest != suite.package_digest
        or [case.test_id for case in cases] != [result.test_id for result in results]
        or (
            status == "passed"
            and (
                run.verification_id is None
                or run.environment is None
                or not all_mandatory_passed(suite, results)
                or not all(oracle_valid(db, record, case) for case in suite.cases if case.mandatory)
            )
        )
    ):
        raise ApiError(409, "test_report_rejected", "The report does not match an active test run.")
    run.status = status
    run.reason = reason
    run.passed = sum(result.status == "passed" for result in results)
    run.failed = sum(
        result.status in {"failed", "timeout", "resource_limit", "infrastructure_error"}
        for result in results
    )
    run.skipped = len(results) - run.passed - run.failed
    run.finished_at = datetime.now(UTC)
    run.report_digest = report_digest(run, results)
    db.add_all(
        ResultRecord(run_id=run.id, case_id=case.id, observation=result.model_dump(mode="json"))
        for case, result in zip(cases, results, strict=True)
    )
    db.flush()
