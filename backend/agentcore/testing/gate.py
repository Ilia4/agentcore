from uuid import UUID

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from agentcore.api.errors import ApiError
from agentcore.approvals.models import (
    ApprovalDecision,
    ApprovalProposal,
    BuildRequest,
    PublicationReview,
)
from agentcore.builder.models import BuildArtifact
from agentcore.config import Settings
from agentcore.db.models import Agent
from agentcore.pipeline.models import PipelineRun, TesterRequest
from agentcore.pipeline.service import tester_input
from agentcore.registry.lifecycle import checked_package
from agentcore.registry.models import Skill, SkillPermission, SkillVersion
from agentcore.registry.native import NativeReport, NativeSubmission
from agentcore.registry.packages import check_package
from agentcore.reviewer.models import ReviewResult
from agentcore.static_analysis.models import StaticRun
from agentcore.static_analysis.service import ANALYZER_VERSION, POLICY_VERSION
from agentcore.testing.admission import admitted_environment
from agentcore.testing.harness import HARNESS_VERSION, CaseResult, all_mandatory_passed
from agentcore.testing.models import CaseRecord, ResultRecord, RunRecord
from agentcore.testing.storage import latest_suite, load_suite, oracle_valid, report_digest


def reviewed_draft(db: Session, version: SkillVersion) -> tuple[PipelineRun, TesterRequest] | None:
    row = db.execute(
        select(PipelineRun, TesterRequest)
        .join(TesterRequest, TesterRequest.pipeline_id == PipelineRun.id)
        .join(BuildArtifact, BuildArtifact.id == TesterRequest.artifact_id)
        .where(BuildArtifact.version_id == version.id, BuildArtifact.id == PipelineRun.artifact_id)
    ).one_or_none()
    return (row[0], row[1]) if row else None


def verified_report(
    db: Session, request: TesterRequest, pipeline: PipelineRun, run: RunRecord
) -> bool:
    record = latest_suite(db, request.id)
    if (
        record is None
        or run.suite_id != record.id
        or run.suite_digest != record.digest
        or run.status != "passed"
        or run.harness_version != HARNESS_VERSION
        or run.started_at is None
        or run.finished_at is None
        or run.finished_at < run.started_at
        or run.review_id != request.review_id
        or run.static_run_id != request.static_run_id
        or run.package_digest != request.digest
        or run.requirements_revision != pipeline.requirements_revision
    ):
        return False
    latest = db.scalar(
        select(RunRecord.id)
        .where(RunRecord.suite_id == record.id)
        .order_by(RunRecord.created_at.desc(), RunRecord.id.desc())
        .limit(1)
    )
    if latest != run.id:
        return False
    try:
        suite = load_suite(db, record)
        results = [
            CaseResult.model_validate(value)
            for value in db.scalars(
                select(ResultRecord.observation)
                .join(CaseRecord, CaseRecord.id == ResultRecord.case_id)
                .where(ResultRecord.run_id == run.id, CaseRecord.suite_id == record.id)
                .order_by(CaseRecord.position)
            )
        ]
        return (
            suite.evidence_digest == pipeline.evidence_digest
            and suite.requirements_revision == pipeline.requirements_revision
            and suite.package_digest == request.digest
            and all_mandatory_passed(suite, results)
            and all(oracle_valid(db, record, case) for case in suite.cases if case.mandatory)
            and run.report_digest == report_digest(run, results)
        )
    except (ApiError, ValidationError, ValueError):
        return False


def release_checks(
    db: Session,
    settings: Settings,
    skill: Skill,
    version: SkillVersion,
    review: PublicationReview,
    *,
    publishing: bool,
    lock: bool = False,
) -> dict[str, bool | None]:
    checks: dict[str, bool | None] = {
        "manifest_validation": False,
        "dependency_review": False,
        "permissions_match": False,
        "safe_runtime": False,
        "independent_review": None,
        "no_blocking_findings": None,
        "security_review": None,
        "mandatory_tests": None,
        "verified_oracles": None,
    }
    binding = reviewed_draft(db, version)
    if binding is None:
        return checks
    pipeline, request = binding
    if (
        not skill.enabled
        or version.origin != "draft_upload"
        or version.skill_id != skill.id
        or pipeline.owner_id != skill.owner_id
        or pipeline.project_slug != skill.project_slug
        or pipeline.proposal_id != skill.candidate_ref
        or review.build_request_id != pipeline.build_request_id
        or review.version_id != version.id
        or review.package_digest != request.digest
        or pipeline.requirements_revision != review.requirements_revision
    ):
        return checks
    try:
        package = checked_package(db, version)
        manifest = check_package(package.files, request.digest).manifest
        checks["manifest_validation"] = (
            manifest.model_dump(mode="json") == version.manifest
            and manifest.version == version.version
        )
        checks["dependency_review"] = not manifest.dependencies
        checks["permissions_match"] = (
            not manifest.required_permissions
            and db.scalar(
                select(SkillPermission.permission)
                .where(SkillPermission.version_id == version.id)
                .limit(1)
            )
            is None
        )
    except ApiError:
        return checks
    report, static = (
        db.get(ReviewResult, request.review_id),
        db.get(StaticRun, request.static_run_id),
    )
    checks["independent_review"] = bool(
        report
        and report.verdict == "passed"
        and report.digest == request.digest
        and report.artifact_id == request.artifact_id
    )
    findings = report.details.get("findings") if report else None
    checks["no_blocking_findings"] = isinstance(findings, list) and all(
        isinstance(item, dict)
        and item.get("blocker") is False
        and item.get("severity") not in ("high", "critical")
        for item in findings
    )
    checks["security_review"] = bool(
        static
        and static.status == "clear"
        and static.digest == request.digest
        and static.artifact_id == request.artifact_id
        and static.policy_version == POLICY_VERSION
        and static.analyzer_version == ANALYZER_VERSION
        and all(item.get("blocker") is False for item in static.findings)
    )
    run = db.get(RunRecord, review.test_run_id) if review.test_run_id else None
    record = latest_suite(db, request.id)
    if record:
        try:
            suite = load_suite(db, record)
            checks["verified_oracles"] = all(
                oracle_valid(db, record, case) for case in suite.cases if case.mandatory
            )
        except ApiError:
            checks["verified_oracles"] = False
    if run:
        checks["mandatory_tests"] = verified_report(db, request, pipeline, run)
    admission = admitted_environment(db, settings, skill.owner_id, skill.project_slug, lock=lock)
    checks["safe_runtime"] = bool(
        admission
        and run
        and run.verification_id == admission[0].id
        and run.environment == admission[1].environment.model_dump(mode="json")
        and run.started_at
        and run.finished_at
        and admission[1].verified_at <= run.started_at <= run.finished_at < admission[1].expires_at
    )
    if publishing:
        checks["live_approval"] = tester_input(db, pipeline, settings) is not None
    return checks


def eligible_generated(
    db: Session, settings: Settings, skill: Skill, version: SkillVersion
) -> bool:
    if settings.sandbox_backend is None or version.status != "published" or not skill.enabled:
        return False
    review = db.scalar(
        select(PublicationReview).where(
            PublicationReview.version_id == version.id, PublicationReview.status == "published"
        )
    )
    if review is None or review.last_decision_id is None:
        return False
    decision = db.get(ApprovalDecision, review.last_decision_id)
    build = db.get(BuildRequest, review.build_request_id)
    proposal = db.get(ApprovalProposal, build.proposal_id) if build else None
    if not (
        build
        and proposal
        and proposal.status == "approved"
        and build.status == "published"
        and build.requirements_revision == review.requirements_revision
        and decision
        and decision.action == "publish"
        and decision.version_id == version.id
        and decision.actor_id == skill.owner_id
        and decision.project_slug == skill.project_slug
        and decision.package_digest == review.package_digest
        and decision.publication_id == review.id
        and decision.evidence_digest == proposal.evidence_digest
    ):
        return False
    return all(
        value is True
        for value in release_checks(db, settings, skill, version, review, publishing=False).values()
    )


def generated_ids(
    db: Session, settings: Settings, owner: UUID | None, project: str | None
) -> tuple[UUID, ...]:
    if settings.sandbox_backend is None or owner is None or project is None:
        return ()
    rows = db.execute(
        select(Skill, SkillVersion)
        .join(SkillVersion)
        .join(PublicationReview, PublicationReview.version_id == SkillVersion.id)
        .where(
            Skill.owner_id == owner,
            Skill.project_slug == project,
            Skill.enabled,
            SkillVersion.status == "published",
            PublicationReview.status == "published",
        )
    )
    return tuple(
        version.id for skill, version in rows if eligible_generated(db, settings, skill, version)
    )


def native_admission(
    db: Session, item: NativeSubmission, author: Agent, report: NativeReport
) -> bool:
    """Distinct native policy. Generated executable releases still require all M10 checks."""
    from agentcore.testing.native_gate import instruction_checks

    return instruction_checks(db, item, author, report)
