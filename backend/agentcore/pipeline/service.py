from datetime import UTC, datetime, timedelta
from typing import cast
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from agentcore.ai.bridge_provider import HEARTBEAT_TTL, AgentBridgeProvider, expire_job, permit
from agentcore.ai.budget import limits_for, reserve, settle
from agentcore.ai.contracts import BridgeDeclaration, Role
from agentcore.ai.models import AgentBridge, AIJob, RoleAssignment
from agentcore.ai.provider import JobSpec
from agentcore.ai.scopes import BRIDGE_CLAIM
from agentcore.api.errors import ApiError
from agentcore.approvals.handoff import ApprovedBuildInput, approved_build_input
from agentcore.approvals.models import ApprovalProposal, BuildRequest
from agentcore.builder.context import builder_payload, prepare_builder, safe_text
from agentcore.builder.contracts import Clarification, parse_builder
from agentcore.builder.models import BuildArtifact
from agentcore.builder.packages import store_draft, validate_package
from agentcore.config import Settings
from agentcore.db.connection import Database
from agentcore.db.models import Agent
from agentcore.gateway.models import AgentKey
from agentcore.jobs.queue import Lease, enqueue, finish, still_owned
from agentcore.patterns.grouping import lock_scope
from agentcore.pipeline.models import PipelineRun, PipelineStage, TesterRequest
from agentcore.reviewer.models import ReviewResult
from agentcore.reviewer.service import reviewer_payload, store_review
from agentcore.static_analysis.models import StaticRun
from agentcore.static_analysis.service import (
    ANALYZER_VERSION,
    POLICY_VERSION,
    analyze_draft,
    static_summary,
)
from agentcore.testing.regression import include_regressions
from agentcore.testing.storage import store_suite
from agentcore.testing.tester import collect_suite, reviewed_manifest, tester_payload

JOB_KIND = "ai.pipeline"
TERMINAL = frozenset(
    {"failed", "cancelled", "requires_reconsideration", "needs_revision", "published"}
)
TESTER_PENDING = frozenset({"awaiting_testing", "waiting_for_tester", "generating_tests"})
TESTER_IDLE = {
    "awaiting_oracle_confirmation",
    "waiting_for_sandbox",
    "testing",
    "awaiting_publication",
    "publication_blocked",
}
TESTER_HANDOFF = TESTER_PENDING | TESTER_IDLE | {"validating_tests"}
ACTIVE_STAGE = {"builder": "building", "reviewer": "reviewing", "tester": "generating_tests"}
BUILD_STATES = {
    "queued": "queued",
    "waiting_for_agent": "queued",
    "building": "building",
    "validating": "building",
    "static_analysis": "building",
    "revision": "building",
    "reviewing": "reviewing",
    "awaiting_testing": "awaiting_testing",
    "tests_failed": "awaiting_testing",
    "awaiting_publication": "awaiting_publication",
    "published": "published",
    "requires_reconsideration": "revision_requested",
    "needs_revision": "revision_requested",
    "failed": "failed",
    "cancelled": "cancelled",
}


def transition(
    db: Session,
    run: PipelineRun,
    state: str,
    reason: str | None = None,
    *,
    assigned: bool = False,
) -> None:
    if run.status == state and run.error == reason and not assigned:
        return
    now = datetime.now(UTC)
    run.status, run.error, run.updated_at = state, reason, now
    run.finished_at = now if state in TERMINAL else None
    if state in BUILD_STATES:
        build = db.get_one(BuildRequest, run.build_request_id)
        if build.requirements_revision == run.requirements_revision:
            build.status = BUILD_STATES[state]
    db.add(PipelineStage(pipeline_id=run.id, state=state, reason=reason, job_id=run.active_job_id))
    db.flush()


def schedule_tick(db: Session, run: PipelineRun, event: str) -> None:
    if run.deadline <= datetime.now(UTC):
        return
    enqueue(
        db,
        kind=JOB_KIND,
        payload={"pipeline_id": str(run.id)},
        idempotency_key=f"{run.id}:{event}",
        owner_scope=f"ai-pipeline:{run.owner_id}:{run.project_slug}",
        max_attempts=2,
        timeout_seconds=90,
        deadline_at=run.deadline,
    )


def start(
    db: Session,
    owner: UUID,
    build_id: UUID,
    settings: Settings,
    *,
    allow_synthetic_transfer: bool,
) -> PipelineRun:
    row = db.execute(
        select(BuildRequest, ApprovalProposal)
        .join(
            ApprovalProposal,
            ApprovalProposal.id == BuildRequest.proposal_id,
        )
        .where(BuildRequest.id == build_id, ApprovalProposal.owner_id == owner)
    ).one_or_none()
    if row is None:
        raise ApiError(404, "approval_build_not_found", "Build request was not found.")
    build, proposal = row
    if not allow_synthetic_transfer:
        raise ApiError(
            403, "ai_transfer_denied", "Explicit synthetic transfer approval is required."
        )
    permit(settings, proposal.project_slug)
    lock_scope(db, owner, proposal.project_slug)
    db.refresh(build)
    previous = db.scalar(
        select(PipelineRun).where(
            PipelineRun.build_request_id == build_id,
            PipelineRun.requirements_revision == build.requirements_revision,
        )
    )
    if previous is not None:
        return previous
    accepted, _ = prepare_builder(db, owner, build_id, settings, allow_synthetic_transfer=True)
    limits = limits_for(db, owner, proposal.project_slug)
    run = PipelineRun(
        id=uuid4(),
        build_request_id=build_id,
        owner_id=owner,
        project_slug=accepted.project_slug,
        proposal_id=accepted.proposal_id,
        requirements_revision=accepted.requirements_revision,
        title=accepted.title,
        category=accepted.category,
        purpose=accepted.purpose,
        source_count=len(accepted.source_ids),
        evidence_version=accepted.evidence_version,
        evidence_digest=accepted.evidence_digest,
        transfer_allowed=True,
        status="awaiting_builder",
        deadline=datetime.now(UTC) + timedelta(seconds=limits.max_seconds),
    )
    db.add(run)
    db.flush()
    db.add(PipelineStage(pipeline_id=run.id, state=run.status))
    transition(db, run, "queued")
    schedule_tick(db, run, "start")
    return run


def current_input(db: Session, run: PipelineRun, settings: Settings) -> ApprovedBuildInput:
    if not run.transfer_allowed:
        raise ApiError(403, "ai_transfer_denied", "Transfer permission was revoked.")
    permit(settings, run.project_slug)
    accepted = approved_build_input(
        db, run.owner_id, run.build_request_id, settings, for_pipeline=True
    )
    if (
        accepted.requirements_revision != run.requirements_revision
        or accepted.evidence_digest != run.evidence_digest
        or accepted.evidence_version != run.evidence_version
    ):
        raise ApiError(409, "pipeline_evidence_changed", "Approval or evidence changed.")
    return accepted


def tester_input(
    db: Session,
    run: PipelineRun,
    settings: Settings,
) -> tuple[TesterRequest, ApprovedBuildInput] | None:
    """Resolve the current reviewed draft and live approval under the project lock."""
    lock_scope(db, run.owner_id, run.project_slug)
    db.refresh(run)
    if run.status not in TESTER_HANDOFF:
        return None
    try:
        accepted = current_input(db, run, settings)
    except ApiError:
        return None
    row = db.execute(
        select(TesterRequest)
        .join(
            BuildArtifact,
            BuildArtifact.id == TesterRequest.artifact_id,
        )
        .join(ReviewResult, ReviewResult.id == TesterRequest.review_id)
        .join(
            StaticRun,
            StaticRun.id == TesterRequest.static_run_id,
        )
        .where(
            TesterRequest.pipeline_id == run.id,
            BuildArtifact.id == run.artifact_id,
            BuildArtifact.digest == TesterRequest.digest,
            BuildArtifact.pipeline_id == run.id,
            ReviewResult.verdict == "passed",
            ReviewResult.artifact_id == BuildArtifact.id,
            ReviewResult.digest == TesterRequest.digest,
            StaticRun.status == "clear",
            StaticRun.policy_version == POLICY_VERSION,
            StaticRun.analyzer_version == ANALYZER_VERSION,
            StaticRun.artifact_id == BuildArtifact.id,
            StaticRun.digest == TesterRequest.digest,
        )
    ).scalar_one_or_none()
    if row is None:
        return None
    try:
        reviewed_manifest(db, accepted, row)
    except ApiError:
        return None
    return row, accepted


def active_job(db: Session, run: PipelineRun) -> AIJob | None:
    return db.get(AIJob, run.active_job_id, with_for_update=True) if run.active_job_id else None


def halt_job(db: Session, run: PipelineRun) -> None:
    job = active_job(db, run)
    if job is None:
        return
    job.payload, job.result = {}, None
    if job.status in ("queued", "running"):
        job.cancel_requested = True
        if job.status == "queued":
            job.status, job.error, job.finished_at = "cancelled", "cancelled", datetime.now(UTC)
    settle(db, job)


def authorized_claim(db: Session, job: AIJob, settings: Settings) -> bool:
    run = db.get(PipelineRun, job.pipeline_id)
    if (
        run is None
        or run.active_job_id != job.id
        or run.owner_id != job.owner_id
        or run.project_slug != job.project_slug
    ):
        job.status, job.error, job.payload = "unknown", "pipeline_unavailable", {}
        settle(db, job)
        return False
    if run.status in TERMINAL:
        halt_job(db, run)
        return False
    try:
        if job.role == "tester":
            handoff = tester_input(db, run, settings)
            assigned = db.get(RoleAssignment, (run.owner_id, run.project_slug, "tester"))
            if (
                handoff is None
                or handoff[0].tester_job_id != job.id
                or assigned is None
                or assigned.bridge_id != job.bridge_id
            ):
                raise ApiError(409, "tester_input_changed", "Tester handoff is no longer current.")
        else:
            current_input(db, run, settings)
    except ApiError as exc:
        halt_job(db, run)
        transition(db, run, "requires_reconsideration", exc.code)
        return False
    return True


def job_claimed(db: Session, pipeline_id: UUID, role: str) -> None:
    run = db.get_one(PipelineRun, pipeline_id)
    transition(db, run, ACTIVE_STAGE[role])


def notify_result(db: Session, job: AIJob) -> None:
    run = db.get(PipelineRun, job.pipeline_id)
    if run is not None and run.active_job_id == job.id and job.status not in {"queued", "running"}:
        schedule_tick(db, run, str(job.id))


def selected_bridge(db: Session, run: PipelineRun) -> AgentBridge | None:
    now = datetime.now(UTC)
    bridge = db.scalar(
        select(AgentBridge)
        .join(RoleAssignment)
        .join(Agent)
        .where(
            RoleAssignment.owner_id == run.owner_id,
            RoleAssignment.project_slug == run.project_slug,
            RoleAssignment.role == run.next_role,
            Agent.owner_id == run.owner_id,
            Agent.project_slug == run.project_slug,
            Agent.status == "active",
            AgentBridge.enabled,
            AgentBridge.last_heartbeat > now - HEARTBEAT_TTL,
            select(AgentKey.id)
            .where(
                AgentKey.agent_id == Agent.id,
                AgentKey.revoked_at.is_(None),
                AgentKey.expires_at > now,
                AgentKey.scopes.contains([BRIDGE_CLAIM, f"ai:role:{run.next_role}"]),
            )
            .exists(),
        )
    )
    if bridge is not None:
        info = BridgeDeclaration.model_validate(bridge.declaration)
        if (
            run.next_role in info.roles
            and info.restricted_profile
            and info.independent_sessions
            and info.structured_output
        ):
            return bridge
    return None


def queue_stage(
    db: Session, run: PipelineRun, accepted: ApprovedBuildInput, settings: Settings
) -> None:
    bridge = selected_bridge(db, run)
    if bridge is None:
        state = "waiting_for_tester" if run.next_role == "tester" else "waiting_for_agent"
        transition(db, run, state, "agent_unavailable")
        return
    limits = limits_for(db, run.owner_id, run.project_slug)
    handoff = None
    if run.next_role == "builder":
        if run.attempts > limits.max_revisions:
            transition(db, run, "needs_revision", "revision_limit_exceeded")
            return
        payload = builder_payload(db, accepted, settings, run.feedback, attempt=run.attempts + 1)
        quote = min(8000, limits.max_tokens)
    elif run.next_role == "reviewer":
        artifact = db.get_one(BuildArtifact, run.artifact_id)
        static = analyze_draft(db, artifact)
        if static.status != "clear":
            transition(db, run, "failed", "static_check_blocked")
            return
        payload = reviewer_payload(db, accepted, artifact, static_summary(static), settings)
        quote = min(6000, limits.max_tokens)
    else:
        value = tester_input(db, run, settings)
        if value is None or value[0].tester_job_id is not None:
            transition(db, run, "requires_reconsideration", "tester_input_changed")
            return
        handoff, accepted = value
        payload = tester_payload(db, accepted, handoff)
        quote = min(6000, limits.max_tokens)
    with db.begin_nested():
        job = AgentBridgeProvider().create_job(
            db,
            JobSpec(
                run.owner_id,
                run.project_slug,
                run.id,
                run.build_request_id,
                bridge.id,
                cast(Role, run.next_role),
                run.deadline,
                payload,
            ),
        )
        reserve(db, job, tokens=quote, calls=1)
    run.active_job_id = job.id
    run.attempts += int(run.next_role == "builder")
    if handoff is not None:
        handoff.tester_job_id = job.id
    transition(db, run, "waiting_for_tester" if handoff else "queued", assigned=True)


def revision(db: Session, run: PipelineRun, reason: str) -> None:
    limits = limits_for(db, run.owner_id, run.project_slug)
    run.next_role = "builder"
    if run.attempts > limits.max_revisions:
        transition(db, run, "needs_revision", "revision_limit_exceeded")
    else:
        transition(db, run, "revision", reason)


def handle_result(
    db: Session,
    run: PipelineRun,
    job: AIJob,
    accepted: ApprovedBuildInput,
    settings: Settings,
) -> None:
    if job.status != "completed" or job.result is None:
        transition(db, run, "failed", job.error or "ai_result_missing")
        return
    if job.role == "tester":
        if not authorized_claim(db, job, settings):
            return
        handoff = tester_input(db, run, settings)
        if handoff is None or handoff[0].tester_job_id != job.id:
            transition(db, run, "requires_reconsideration", "tester_input_changed")
            return
        request, accepted = handoff
        transition(db, run, "validating_tests")
        suite = include_regressions(
            db, request, accepted, collect_suite(db, job, accepted, request)
        )
        request.proposed_suite = suite.model_dump(mode="json")
        store_suite(db, request, suite)
        transition(db, run, "awaiting_oracle_confirmation")
        return
    if job.role == "builder":
        transition(db, run, "validating")
        try:
            answer = parse_builder(job.result)
            if isinstance(answer, Clarification):
                for message in answer.questions:
                    safe_text(message)
                run.feedback = [{"question": message} for message in answer.questions]
                transition(db, run, "needs_revision", "builder_clarification")
                return
            limits = limits_for(db, run.owner_id, run.project_slug)
            package = validate_package(
                answer, accepted, attempt=run.attempts, max_bytes=limits.max_package_bytes
            )
        except ApiError as exc:
            if exc.code in {
                "builder_version_mismatch",
                "builder_parameters_conflict",
                "builder_result_invalid",
                "builder_edge_cases_missing",
            }:
                run.feedback = [{"code": exc.code}]
                revision(db, run, exc.code)
                return
            raise
        artifact, inserted = store_draft(db, job, accepted, package)
        if not inserted:
            transition(db, run, "needs_revision", "revision_unchanged")
            return
        run.artifact_id = artifact.id
        transition(db, run, "static_analysis")
        static = analyze_draft(db, artifact)
        if static.status != "clear":
            if static.status == "blocked" and all(
                str(item.get("code")) in {"F821", "F822", "F823"} for item in static.findings
            ):
                run.feedback = static.findings
                revision(db, run, "static_revision_required")
            else:
                transition(db, run, "failed", "static_check_blocked")
            return
        run.next_role = "reviewer"
        transition(db, run, "queued")
        return

    artifact = db.get_one(BuildArtifact, run.artifact_id)
    report = store_review(db, artifact, job)
    if report.verdict == "changes_required":
        run.feedback = cast(list[dict], report.details["findings"])
        revision(db, run, "review_changes_required")
    elif report.verdict != "passed":
        transition(db, run, "needs_revision", f"review_{report.verdict}")
    else:
        static = analyze_draft(db, artifact)
        if static.status != "clear" or static.digest != report.digest:
            transition(db, run, "failed", "static_check_blocked")
            return
        db.add(
            TesterRequest(
                pipeline_id=run.id,
                artifact_id=artifact.id,
                review_id=report.id,
                static_run_id=static.id,
                digest=artifact.digest,
            )
        )
        run.next_role = "tester"
        transition(db, run, "awaiting_testing")


def drive(db: Session, run: PipelineRun, settings: Settings) -> bool:
    lock_scope(db, run.owner_id, run.project_slug)
    db.refresh(run)
    before = run.status, run.active_job_id, run.attempts, run.error
    now = datetime.now(UTC)
    if run.status in TERMINAL:
        return False
    run.next_probe_at = now + timedelta(seconds=5 if run.status in TESTER_HANDOFF else 1)
    try:
        accepted = current_input(db, run, settings)
    except ApiError as exc:
        halt_job(db, run)
        transition(db, run, "requires_reconsideration", exc.code)
        return True
    if run.status in TESTER_IDLE:
        return False
    if run.status == "awaiting_testing" and selected_bridge(db, run) is None:
        return False
    if run.deadline <= now:
        halt_job(db, run)
        transition(db, run, "failed", "deadline_exceeded")
        return True
    job = active_job(db, run)
    if job is not None:
        expire_job(job, now)
        settle(db, job)
        if job.status == "queued":
            selected = selected_bridge(db, run)
            if selected is None or selected.id != job.bridge_id:
                state = "waiting_for_tester" if job.role == "tester" else "waiting_for_agent"
                transition(db, run, state, "agent_unavailable")
            return False
        if job.status == "running":
            transition(db, run, ACTIVE_STAGE[job.role])
            return before[0] != run.status
        try:
            with db.begin_nested():
                handle_result(db, run, job, accepted, settings)
        except ApiError as exc:
            state = (
                "requires_reconsideration"
                if exc.code == "regression_contract_conflict"
                else "failed"
            )
            transition(db, run, state, exc.code)
        job.result = None
        run.active_job_id = None
        if run.status in TERMINAL or run.status == "awaiting_oracle_confirmation":
            return True
        if run.status == "awaiting_testing" and selected_bridge(db, run) is None:
            return True
    try:
        queue_stage(db, run, accepted, settings)
    except ApiError as exc:
        state = (
            "needs_revision" if exc.code == "generalization_clarification_required" else "failed"
        )
        if exc.code == "agent_unavailable":
            state = "waiting_for_tester" if run.next_role == "tester" else "waiting_for_agent"
        transition(db, run, state, exc.code)
    return before != (run.status, run.active_job_id, run.attempts, run.error)


def run_tick(database: Database, lease: Lease, settings: Settings) -> None:
    with database.session.begin() as db:
        item = db.get(PipelineRun, UUID(lease.payload["pipeline_id"]))
        if not still_owned(db, lease):
            return
        with db.begin_nested() as savepoint:
            if item is not None:
                drive(db, item, settings)
            if not finish(db, lease, "succeeded"):
                savepoint.rollback()


def recover_pipeline(database: Database, settings: Settings) -> bool:
    if not settings.ai_synthetic_mode or settings.environment not in {"development", "test"}:
        return False
    now = datetime.now(UTC)
    with database.session.begin() as db:
        orphan = db.scalar(
            select(AIJob)
            .where(
                AIJob.status == "running",
                AIJob.cancel_requested,
                AIJob.lease_expires_at <= now,
            )
            .order_by(AIJob.lease_expires_at)
            .limit(1)
            .with_for_update(skip_locked=True)
        )
        if orphan is not None:
            expire_job(orphan, now)
            settle(db, orphan)
    with database.session.begin() as db:
        item = db.scalar(
            select(PipelineRun)
            .where(
                PipelineRun.status.not_in(TERMINAL),
                PipelineRun.next_probe_at <= now,
            )
            .order_by(PipelineRun.next_probe_at, PipelineRun.id)
            .limit(1)
        )
        return drive(db, item, settings) if item is not None else orphan is not None
