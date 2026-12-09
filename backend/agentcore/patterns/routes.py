from datetime import datetime
from itertools import combinations
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Query, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import Float, false, func, or_, select
from sqlalchemy.orm import aliased

from agentcore.api.errors import ApiError
from agentcore.db.dependencies import DbSession
from agentcore.db.models import AuditLog
from agentcore.gateway.limits import rate_limit
from agentcore.identity.sessions import Authenticated, CsrfProtected, Principal
from agentcore.jobs.models import Job
from agentcore.patterns.candidates import CandidateView, candidate_query, candidate_view
from agentcore.patterns.evidence import confirmed_tasks, demand, members
from agentcore.patterns.grouping import enqueue_analysis
from agentcore.patterns.manual import Decision, apply_decision, owned_group
from agentcore.patterns.models import (
    AnalysisRun,
    GroupMember,
    ScriptFingerprint,
    ScriptGroup,
    SimilarityResult,
    SkillCandidate,
)
from agentcore.patterns.similarity import ALGORITHM, compare
from agentcore.scripts.models import Script

router = APIRouter(prefix="/api/v1/patterns", tags=["patterns"])
Project = Annotated[str, Field(min_length=1, max_length=64, pattern=r"^[a-z][a-z0-9-]*$")]
PageSize = Annotated[int, Query(ge=1, le=50)]
PageOffset = Annotated[int, Query(ge=0, le=100_000)]
TITLES = {
    "join": "Объединение таблиц",
    "sum": "Суммирование значений",
    "group": "Группировка строк",
    "count": "Подсчёт строк",
    "median": "Медиана",
    "mean": "Среднее значение",
    "round": "Округление",
    "deduplicate": "Удаление дублей",
    "strip": "Очистка текста",
    "null_fill": "Заполнение пропусков",
    "null_drop": "Удаление пропусков",
    "parse_date": "Обработка дат",
    "compare": "Сверка данных",
}


class AnalyzeInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    project: Project
    idempotency_key: UUID
    refresh: bool = False


class AnalysisView(BaseModel):
    id: UUID
    job_id: UUID
    project: str
    status: str
    algorithm: str
    threshold: float
    min_tasks: int
    examined: int | None
    failed: int | None
    remaining: int | None
    created_at: datetime
    finished_at: datetime | None


class PairView(BaseModel):
    left_id: UUID
    right_id: UUID
    score: float
    components: dict[str, float | None]
    available: dict[str, bool]
    match: str
    conflicts: list[str]


class GroupView(BaseModel):
    id: UUID
    project: str
    name: str
    purpose: str
    status: str
    algorithm: str
    created_at: datetime
    analyzed_at: datetime
    first_script_at: datetime
    last_script_at: datetime
    script_count: int
    unique_sources: int
    agent_count: int
    task_count: int
    run_count: int
    mean_similarity: float | None
    min_similarity: float | None
    operations: list[str]
    conflicts: list[str]
    explanation: list[str]


class GroupPage(BaseModel):
    items: list[GroupView]
    total: int


class MemberView(BaseModel):
    id: UUID
    name: str
    agent_id: UUID
    created_at: datetime
    sha256: str
    normalized: str | None
    structural: str
    operations: list[str]
    libraries: list[str]
    parameters: list[str]
    nodes: dict[str, int]
    depth: int
    bindings: int


class ChangeView(BaseModel):
    id: UUID
    action: str
    reason: str
    occurred_at: datetime


class GroupDetail(GroupView):
    scripts: list[MemberView]
    pairs: list[PairView]
    history: list[ChangeView]
    candidate: CandidateView | None


class Overview(BaseModel):
    eligible_scripts: int
    analyzed_scripts: int
    errors: int
    groups: int
    candidates: int
    existing_coverage: int
    algorithm: str
    last_analysis: AnalysisView | None


def writable(actor: Principal, db: DbSession) -> None:
    if actor.user.role_name not in {"admin", "reviewer"}:
        raise ApiError(
            403, "forbidden", "Pattern changes require administrator or reviewer access."
        )
    rate_limit(db, subject=str(actor.user.id), action="patterns", maximum=30)


def analysis_view(run: AnalysisRun, job: Job) -> AnalysisView:
    return AnalysisView(
        id=run.id,
        job_id=job.id,
        project=run.project_slug,
        status=job.status,
        algorithm=run.algorithm,
        threshold=run.threshold,
        min_tasks=run.min_tasks,
        examined=run.examined,
        failed=run.failed,
        remaining=run.remaining,
        created_at=run.created_at,
        finished_at=run.finished_at,
    )


@router.post("/analyses", status_code=202)
def start(
    body: AnalyzeInput, actor: CsrfProtected, db: DbSession, request: Request
) -> AnalysisView:
    writable(actor, db)
    run = enqueue_analysis(
        db,
        actor.user.id,
        body.project,
        body.idempotency_key,
        request.app.state.settings,
        refresh=body.refresh,
    )
    job = db.get_one(Job, run.job_id)
    db.commit()
    return analysis_view(run, job)


@router.get("/analyses/{analysis_id}")
def analysis_status(analysis_id: UUID, actor: Authenticated, db: DbSession) -> AnalysisView:
    row = db.execute(
        select(AnalysisRun, Job)
        .join(Job)
        .where(AnalysisRun.id == analysis_id, AnalysisRun.owner_id == actor.user.id)
    ).one_or_none()
    if row is None:
        raise ApiError(404, "pattern_analysis_not_found", "Analysis was not found.")
    return analysis_view(*row)


def _group_parts(db, group, min_tasks):
    live = members(db, group.owner_id, group.project_slug, group=group.id)
    if not live:
        raise ApiError(404, "pattern_group_not_found", "Pattern group was not found.")
    comparisons = [
        PairView(left_id=a.id, right_id=b.id, **compare(a.evidence, b.evidence).as_dict())
        for a, b in combinations(live, 2)
    ]
    tasks, runs = demand(db, group)
    scores = [item.score for item in comparisons]
    operations = sorted({op for item in live for op in item.evidence.features["operations"]})
    conflicts = sorted({conflict for item in comparisons for conflict in item.conflicts})
    title = next((TITLES[op] for op in operations if op in TITLES), "Похожая структура Python")
    status = (
        "review" if conflicts or group.locked else "repeated" if tasks >= min_tasks else "observed"
    )
    dates = [item.created_at for item in live]
    summary = GroupView(
        id=group.id,
        project=group.project_slug,
        name=title,
        purpose=title,
        status=status,
        algorithm=group.algorithm,
        created_at=group.created_at,
        analyzed_at=group.analyzed_at,
        first_script_at=min(dates),
        last_script_at=max(dates),
        script_count=len(live),
        unique_sources=len({item.evidence.sha256 for item in live}),
        agent_count=len({item.agent_id for item in live}),
        task_count=tasks,
        run_count=runs,
        mean_similarity=round(sum(scores) / len(scores), 6) if scores else None,
        min_similarity=min(scores) if scores else None,
        operations=operations,
        conflicts=conflicts,
        explanation=sorted({item.match for item in comparisons}),
    )
    return summary, live, comparisons


@router.get("/overview")
def overview(
    actor: Authenticated,
    db: DbSession,
    project: Annotated[str | None, Query(max_length=64)] = None,
) -> Overview:
    base = select(Script.id).where(
        Script.owner_id == actor.user.id,
        Script.expires_at > func.now(),
        Script.review_status == "passed",
    )
    latest = select(AnalysisRun, Job).join(Job).where(AnalysisRun.owner_id == actor.user.id)
    if project:
        base = base.where(Script.project_slug == project)
        latest = latest.where(AnalysisRun.project_slug == project)
    source = base.subquery()
    total = db.scalar(select(func.count()).select_from(source)) or 0
    analyzed, errors = db.execute(
        select(
            func.count().filter(ScriptFingerprint.status == "analyzed"),
            func.count().filter(ScriptFingerprint.status != "analyzed"),
        ).where(ScriptFingerprint.script_id.in_(select(source.c.id)))
    ).one()
    groups = (
        db.scalar(
            select(func.count(func.distinct(GroupMember.group_id))).where(
                GroupMember.script_id.in_(select(source.c.id))
            )
        )
        or 0
    )
    candidate_totals = (
        select(
            func.count().filter(SkillCandidate.status != "existing_tool"),
            func.count().filter(SkillCandidate.status == "existing_tool"),
        )
        .select_from(ScriptGroup)
        .join(SkillCandidate)
        .where(ScriptGroup.owner_id == actor.user.id, candidate_query().exists())
    )
    if project:
        candidate_totals = candidate_totals.where(ScriptGroup.project_slug == project)
    candidates, covered = db.execute(candidate_totals).one()
    last = db.execute(
        latest.order_by(AnalysisRun.created_at.desc(), AnalysisRun.id).limit(1)
    ).first()
    return Overview(
        eligible_scripts=total,
        analyzed_scripts=analyzed,
        errors=errors,
        groups=groups,
        candidates=candidates,
        existing_coverage=covered,
        algorithm=ALGORITHM,
        last_analysis=analysis_view(*last) if last else None,
    )


@router.get("/groups")
def list_groups(
    actor: Authenticated,
    db: DbSession,
    request: Request,
    q: Annotated[str, Query(max_length=120)] = "",
    project: Annotated[str | None, Query(max_length=64)] = None,
    agent: UUID | None = None,
    operation: Annotated[str | None, Query(max_length=40)] = None,
    min_tasks: Annotated[int | None, Query(ge=0, le=1_000_000)] = None,
    since: datetime | None = None,
    similarity: Annotated[float | None, Query(ge=0, le=1)] = None,
    status: Literal["observed", "repeated", "review"] | None = None,
    has_candidate: bool | None = None,
    has_tool: bool | None = None,
    sort: Literal["newest", "tasks", "similarity"] = "newest",
    limit: PageSize = 20,
    offset: PageOffset = 0,
) -> GroupPage:
    member = aliased(Script)
    group = ScriptGroup
    required = request.app.state.settings.pattern_min_tasks
    live = (
        select(GroupMember.group_id, member.id)
        .join(member, member.id == GroupMember.script_id)
        .where(
            GroupMember.group_id == group.id,
            member.expires_at > func.now(),
            member.review_status == "passed",
            member.owner_id == actor.user.id,
        )
    )
    tasks = (
        confirmed_tasks()
        .join(group, group.id == GroupMember.group_id)
        .where(group.owner_id == actor.user.id)
        .subquery()
    )
    demand_counts = (
        select(tasks.c.group_id, func.count().label("tasks")).group_by(tasks.c.group_id).subquery()
    )
    quantity = func.coalesce(demand_counts.c.tasks, 0)
    left, right = aliased(GroupMember), aliased(GroupMember)
    score = SimilarityResult.details["score"].astext.cast(Float)
    pair_source = (
        select(func.min(score))
        .join(left, left.script_id == SimilarityResult.left_id)
        .join(right, right.script_id == SimilarityResult.right_id)
        .where(
            left.group_id == group.id,
            right.group_id == group.id,
            SimilarityResult.algorithm == ALGORITHM,
            left.script_id.in_(live.with_only_columns(member.id)),
            right.script_id.in_(live.with_only_columns(member.id)),
        )
        .correlate(group)
        .scalar_subquery()
    )
    query = (
        select(group)
        .outerjoin(demand_counts, demand_counts.c.group_id == group.id)
        .where(
            group.owner_id == actor.user.id,
            live.exists(),
        )
    )
    if project:
        query = query.where(group.project_slug == project)
    if agent:
        query = query.where(live.where(member.agent_id == agent).exists())
    if since:
        query = query.where(live.where(member.created_at >= since).exists())
    if operation:
        query = query.where(
            live.join(ScriptFingerprint, ScriptFingerprint.script_id == member.id)
            .where(ScriptFingerprint.features["operations"].contains([operation]))
            .exists()
        )
    if q:
        named = [op for op, title in TITLES.items() if q.casefold() in title.casefold()]
        query = query.where(
            or_(
                live.where(member.name.icontains(q, autoescape=True)).exists(),
                group.project_slug.icontains(q, autoescape=True),
                live.join(ScriptFingerprint, ScriptFingerprint.script_id == member.id)
                .where(
                    or_(
                        *(ScriptFingerprint.features["operations"].contains([op]) for op in named),
                        false(),
                    )
                )
                .exists(),
            )
        )
    if min_tasks is not None:
        query = query.where(quantity >= min_tasks)
    if similarity is not None:
        query = query.where(pair_source >= similarity)
    if has_candidate is not None:
        condition = candidate_query().where(SkillCandidate.status != "existing_tool").exists()
        query = query.where(condition if has_candidate else ~condition)
    if has_tool is not None:
        condition = (
            candidate_query()
            .where(SkillCandidate.status.in_(("existing_tool", "extension")))
            .exists()
        )
        query = query.where(condition if has_tool else ~condition)
    if status == "review":
        query = query.where(group.locked.is_(True))
    elif status:
        query = query.where(
            group.locked.is_(False),
            quantity >= required if status == "repeated" else quantity < required,
        )
    total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
    ordering = {
        "tasks": quantity.desc(),
        "similarity": pair_source.desc().nulls_last(),
        "newest": group.created_at.desc(),
    }
    items = db.scalars(query.order_by(ordering[sort], group.id).limit(limit).offset(offset)).all()
    return GroupPage(total=total, items=[_group_parts(db, item, required)[0] for item in items])


@router.get("/groups/{group_id}")
def group_detail(
    group_id: UUID, actor: Authenticated, db: DbSession, request: Request
) -> GroupDetail:
    group = owned_group(db, actor.user.id, group_id)
    summary, live, pairs = _group_parts(db, group, request.app.state.settings.pattern_min_tasks)
    audited = db.scalars(
        select(AuditLog)
        .where(
            AuditLog.actor_id == actor.user.id,
            AuditLog.action.startswith("pattern."),
            AuditLog.details["group_id"].astext == str(group.id),
        )
        .order_by(AuditLog.created_at.desc(), AuditLog.id)
        .limit(50)
    )
    return GroupDetail(
        **summary.model_dump(),
        pairs=pairs,
        candidate=candidate_view(db, group, request.app.state.settings),
        history=[
            ChangeView(
                id=item.id,
                action=item.action,
                reason=item.details["reason"],
                occurred_at=item.created_at,
            )
            for item in audited
        ],
        scripts=[
            MemberView(
                id=item.id,
                name=item.name,
                agent_id=item.agent_id,
                created_at=item.created_at,
                sha256=item.evidence.sha256,
                normalized=item.evidence.normalized,
                **{
                    name: item.evidence.features[name]
                    for name in (
                        "structural",
                        "operations",
                        "libraries",
                        "parameters",
                        "nodes",
                        "depth",
                        "bindings",
                    )
                },
            )
            for item in live
        ],
    )


@router.get("/groups/{group_id}/candidate")
def get_candidate(
    group_id: UUID,
    actor: Authenticated,
    db: DbSession,
    request: Request,
) -> CandidateView | None:
    return candidate_view(db, owned_group(db, actor.user.id, group_id), request.app.state.settings)


@router.post("/groups/{group_id}/decisions")
def decide(group_id: UUID, body: Decision, actor: CsrfProtected, db: DbSession) -> dict[str, UUID]:
    writable(actor, db)
    group = apply_decision(db, actor.user.id, group_id, body)
    db.commit()
    return {"id": group.id}
