from collections import defaultdict
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from itertools import combinations
from uuid import UUID, uuid4

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from agentcore.api.errors import ApiError
from agentcore.config import Settings
from agentcore.db.connection import Database
from agentcore.db.models import AuditLog
from agentcore.jobs.models import Job
from agentcore.jobs.queue import Lease, enqueue, finish, lease_matches
from agentcore.patterns.candidates import sync_candidates
from agentcore.patterns.evidence import MAX_GROUP, Member, members
from agentcore.patterns.exact import eligible, fingerprint, record
from agentcore.patterns.models import (
    AnalysisRun,
    GroupMember,
    PatternExclusion,
    ScriptFingerprint,
    ScriptGroup,
    SimilarityResult,
)
from agentcore.patterns.similarity import ALGORITHM, Similarity, compare
from agentcore.patterns.static import inspect_source
from agentcore.scripts.models import Script

JOB_KIND = "pattern.analyze"
MAX_BATCH = 48
LOOKBACK = 512
MAX_CANDIDATES = 16


def lock_scope(db: Session, owner: UUID, project: str) -> None:
    key = sha256(f"patterns/{owner}/{project}".encode()).digest()[:8]
    db.execute(select(func.pg_advisory_xact_lock(int.from_bytes(key, "big", signed=True))))


def enqueue_analysis(
    db: Session,
    owner: UUID,
    project: str,
    request_key: UUID,
    settings: Settings,
    *,
    refresh: bool,
) -> AnalysisRun:
    scope = (AnalysisRun.owner_id == owner, AnalysisRun.project_slug == project)
    prior = select(AnalysisRun).where(*scope, AnalysisRun.request_key == request_key)
    pending = (
        select(AnalysisRun)
        .join(Job)
        .where(*scope, Job.status.in_(("queued", "running")), Job.deadline_at > func.now())
    )
    existing = db.scalar(prior) or db.scalar(pending)
    if existing is not None:
        if existing.request_key == request_key and existing.refresh != refresh:
            raise ApiError(409, "analysis_conflict", "This key already refers to another analysis.")
        return existing
    lock_scope(db, owner, project)
    existing = db.scalar(prior) or db.scalar(pending)
    if existing is not None:
        if existing.request_key == request_key and existing.refresh != refresh:
            raise ApiError(409, "analysis_conflict", "This key already refers to another analysis.")
        return existing
    if db.scalar(select(Script.id).where(*eligible(owner, project)).limit(1)) is None:
        raise ApiError(404, "pattern_project_empty", "No approved active scripts in this project.")
    identity = uuid4()
    job = enqueue(
        db,
        kind=JOB_KIND,
        payload={"analysis_id": str(identity)},
        idempotency_key=str(request_key),
        owner_scope=f"patterns:{owner}:{project}",
        max_attempts=1,
        timeout_seconds=150,
        deadline_at=datetime.now(UTC) + timedelta(minutes=10),
    )
    run = AnalysisRun(
        id=identity,
        owner_id=owner,
        project_slug=project,
        job_id=job,
        request_key=request_key,
        refresh=refresh,
        algorithm=ALGORITHM,
        threshold=settings.pattern_threshold,
        min_tasks=settings.pattern_min_tasks,
    )
    db.add(run)
    db.flush()
    return run


def replace_pair(db: Session, first: Member, second: Member, result: Similarity) -> None:
    left, right = sorted((first.id, second.id))
    statement = insert(SimilarityResult).values(
        left_id=left, right_id=right, algorithm=ALGORITHM, details=result.as_dict()
    )
    db.execute(
        statement.on_conflict_do_update(
            index_elements=[
                SimilarityResult.left_id,
                SimilarityResult.right_id,
                SimilarityResult.algorithm,
            ],
            set_={"details": statement.excluded.details},
        )
    )


def _keys(member: Member) -> tuple[str, ...]:
    evidence = member.evidence
    return (
        "digest:" + (evidence.normalized or evidence.sha256),
        "ast:" + evidence.features["structural"],
        *("op:" + value for value in evidence.features.get("operations", [])),
        *("purpose:" + value for value in sorted(evidence.purpose)),
    )


def audit(db: Session, actor: UUID, group: ScriptGroup, action: str, reason: str) -> None:
    db.add(
        AuditLog(
            actor_id=actor,
            action="pattern." + action,
            details={
                "group_id": str(group.id),
                "project": group.project_slug,
                "reason": reason,
            },
        )
    )


def _assign(db: Session, run: AnalysisRun, incoming: list[Member]) -> set[UUID]:
    lookup = {
        item.id: item
        for item in members(
            db,
            run.owner_id,
            run.project_slug,
            limit=LOOKBACK,
        )
    }
    lookup.update({item.id: item for item in incoming})
    relation = db.execute(
        select(GroupMember.script_id, ScriptGroup)
        .join(ScriptGroup)
        .where(
            ScriptGroup.owner_id == run.owner_id,
            ScriptGroup.project_slug == run.project_slug,
            GroupMember.script_id.in_(lookup),
        )
    )
    assigned = {}
    groups = {}
    roster: dict[UUID, list[Member]] = defaultdict(list)
    for script_id, group in relation:
        groups[group.id] = group
        assigned[script_id] = group
        roster[group.id].append(lookup[script_id])
    excluded = set(
        db.scalars(select(PatternExclusion.script_id).where(PatternExclusion.script_id.in_(lookup)))
    )
    index: dict[str, set[UUID]] = defaultdict(set)
    for identity, pool in roster.items():
        for item in pool:
            for key in _keys(item):
                index[key].add(identity)

    touched: set[UUID] = set()
    for item in reversed(incoming):
        if item.id in excluded:
            continue
        if prior := assigned.get(item.id):
            prior.analyzed_at = datetime.now(UTC)
            if run.refresh:
                prior.algorithm = ALGORITHM
                touched.add(prior.id)
            continue
        strengths: dict[UUID, int] = defaultdict(int)
        for key in _keys(item):
            for identity in index[key]:
                strengths[identity] += 20 if key.startswith("digest:") else 1
        ranked = sorted(strengths, key=lambda group: (-strengths[group], group))[:MAX_CANDIDATES]
        picked = None
        for identity in ranked:
            group = groups[identity]
            if group.locked or len(roster[identity]) >= MAX_GROUP:
                continue
            # The roster includes only a bounded lookback. Never join a partially loaded group.
            complete = members(db, run.owner_id, run.project_slug, group=identity)
            if len(complete) != len(roster[identity]):
                continue
            comparisons = [compare(item.evidence, other.evidence) for other in complete]
            for other, outcome in zip(complete, comparisons, strict=True):
                replace_pair(db, item, other, outcome)
            if complete and all(outcome.accepted(run.threshold) for outcome in comparisons):
                picked = group
                break
        if picked is None:
            picked = ScriptGroup(
                id=uuid4(),
                owner_id=run.owner_id,
                project_slug=run.project_slug,
                algorithm=ALGORITHM,
                locked=False,
            )
            groups[picked.id] = picked
            db.add(picked)
            db.flush()
        db.add(GroupMember(script_id=item.id, group_id=picked.id))
        db.flush()
        picked.analyzed_at = datetime.now(UTC)
        picked.algorithm = ALGORITHM
        roster[picked.id].append(item)
        assigned[item.id] = picked
        for key in _keys(item):
            index[key].add(picked.id)
        touched.add(picked.id)
    return touched


def analyze(db: Session, run: AnalysisRun) -> set[UUID]:
    scope = eligible(run.owner_id, run.project_slug)
    missing = ScriptFingerprint.script_id.is_(None)
    base = select(Script).outerjoin(ScriptFingerprint).where(*scope)
    fresh = list(
        db.scalars(base.where(missing).order_by(Script.created_at, Script.id).limit(MAX_BATCH))
    )
    if run.refresh and len(fresh) < MAX_BATCH:
        fresh.extend(
            db.scalars(
                base.where(~missing)
                .order_by(Script.created_at.desc(), Script.id)
                .limit(MAX_BATCH - len(fresh))
            )
        )
    failed = 0
    for script in fresh:
        exact = fingerprint(script.code, script.language)
        static = (
            inspect_source(script.code) if exact.status == "exact" else {"status": exact.status}
        )
        record(db, script, exact, static)
        failed += static["status"] != "analyzed"
    incoming = members(
        db, run.owner_id, run.project_slug, identities=[item.id for item in fresh], limit=MAX_BATCH
    )
    touched = _assign(db, run, incoming)
    for group_id in touched:
        group = db.get_one(ScriptGroup, group_id)
        if run.refresh:
            for left, right in combinations(
                members(db, run.owner_id, run.project_slug, group=group_id), 2
            ):
                replace_pair(db, left, right, compare(left.evidence, right.evidence))
        audit(db, run.owner_id, group, "analyzed", "batch")
    run.examined = len(fresh)
    run.failed = failed
    run.remaining = db.scalar(select(func.count()).select_from(base.where(missing).subquery())) or 0
    run.finished_at = datetime.now(UTC)
    return touched


class ObsoleteLease(Exception):
    pass


def run_pattern_job(database: Database, lease: Lease, settings: Settings) -> None:
    try:
        with database.session.begin() as db:
            run = db.scalar(select(AnalysisRun).where(AnalysisRun.job_id == lease.job_id))
            if run is None:
                finish(db, lease, "failed")
                return
            lock_scope(db, run.owner_id, run.project_slug)
            if db.scalar(select(Job.id).where(lease_matches(lease))) is None:
                return
            analyze(db, run)
            sync_candidates(db, run.owner_id, run.project_slug, run.min_tasks, settings)
            if not finish(db, lease, "succeeded"):
                raise ObsoleteLease
    except ObsoleteLease:
        return
