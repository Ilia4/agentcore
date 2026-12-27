import hashlib
import json
from datetime import datetime, timedelta
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Request
from pydantic import BaseModel
from sqlalchemy import func, or_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from agentcore.ai.bridge_provider import HEARTBEAT_TTL
from agentcore.ai.models import AgentBridge, RoleAssignment
from agentcore.analytics.aggregation import UsageFilter
from agentcore.approvals.models import ApprovalProposal, PublicationReview
from agentcore.approvals.publications import scoped_publications
from agentcore.config import Settings
from agentcore.db.dependencies import DbSession
from agentcore.db.models import Agent, AuditLog, Setting
from agentcore.evaluation.models import EvaluationExperiment
from agentcore.identity.accounts import require_owner
from agentcore.identity.models import User
from agentcore.identity.sessions import Authenticated, CsrfProtected
from agentcore.patterns.models import ScriptGroup, SkillCandidate
from agentcore.pipeline.models import PIPELINE_GROUPS, PipelineRun
from agentcore.registry.native import NativeSubmission
from agentcore.workspace.activity import project_predicate
from agentcore.workspace.routes import Project
from agentcore.workspace.service_health import heartbeats

router = APIRouter(prefix="/api/v1/workspace", tags=["workspace"])
PREFERENCE_KEY = "workspace.notifications.preference"
DELIVERY_KEY = "workspace.notifications.delivery"
NotificationKind = Literal[
    "candidate_review",
    "publication_review",
    "native_approval",
    "pipeline_stopped",
    "budget_exhausted",
    "bridge_unavailable",
    "experiment_finished",
    "component_stale",
]


class WorkspaceNotice(BaseModel):
    kind: NotificationKind
    count: int
    last_observed_at: datetime | None


class WorkspaceNotices(BaseModel):
    items: list[WorkspaceNotice]
    tls_expiry: None = None


class WorkspaceNoticePreference(BaseModel):
    telegram: bool = False


def notice_groups(
    db: Session,
    owner: UUID,
    scope: UsageFilter,
    settings: Settings,
    *,
    system: bool,
) -> list[WorkspaceNotice]:
    latest = scope.date_to - timedelta(hours=24)
    items = []

    def add(kind: NotificationKind, query) -> None:
        count, at = db.execute(query).one()
        if count:
            items.append(WorkspaceNotice(kind=kind, count=count, last_observed_at=at))

    add(
        "candidate_review",
        select(func.count(), func.max(ScriptGroup.created_at))
        .join(SkillCandidate, SkillCandidate.group_id == ScriptGroup.id)
        .outerjoin(ApprovalProposal, ApprovalProposal.id == SkillCandidate.id)
        .where(
            ScriptGroup.owner_id == owner,
            project_predicate(ScriptGroup.project_slug, scope),
            SkillCandidate.status.in_(("review", "ready", "extension")),
            or_(ApprovalProposal.id.is_(None), ApprovalProposal.status == "pending"),
        ),
    )
    add(
        "native_approval",
        select(func.count(), func.max(NativeSubmission.created_at))
        .join(Agent, Agent.id == NativeSubmission.agent_id)
        .where(
            Agent.owner_id == owner,
            Agent.status == "active",
            project_predicate(Agent.project_slug, scope),
            NativeSubmission.status == "awaiting_approval",
        ),
    )
    reviews = (
        scoped_publications(owner)
        .where(
            PublicationReview.status == "pending",
            project_predicate(ApprovalProposal.project_slug, scope),
        )
        .subquery()
    )
    add("publication_review", select(func.count(), func.max(reviews.c.created_at)))
    pipeline = select(func.count(), func.max(PipelineRun.updated_at)).where(
        PipelineRun.owner_id == owner,
        project_predicate(PipelineRun.project_slug, scope),
        PipelineRun.updated_at >= latest,
    )
    add(
        "pipeline_stopped",
        pipeline.where(
            PipelineRun.status.in_(
                (
                    *PIPELINE_GROUPS["blocked"],
                    *PIPELINE_GROUPS["failed"],
                    *PIPELINE_GROUPS["cancelled"],
                )
            )
        ),
    )
    add(
        "budget_exhausted",
        pipeline.where(
            PipelineRun.error.in_(
                ("token_budget_exceeded", "monetary_budget_exceeded", "job_budget_exceeded")
            )
        ),
    )
    add(
        "bridge_unavailable",
        select(func.count(func.distinct(AgentBridge.id)), func.max(AgentBridge.last_heartbeat))
        .select_from(RoleAssignment)
        .join(AgentBridge, AgentBridge.id == RoleAssignment.bridge_id)
        .join(Agent, Agent.id == AgentBridge.agent_id)
        .where(
            RoleAssignment.owner_id == owner,
            Agent.owner_id == owner,
            project_predicate(RoleAssignment.project_slug, scope),
            or_(
                ~AgentBridge.enabled,
                Agent.status != "active",
                AgentBridge.last_heartbeat <= scope.date_to - HEARTBEAT_TTL,
            ),
        ),
    )
    add(
        "experiment_finished",
        select(func.count(), func.max(EvaluationExperiment.finished_at)).where(
            EvaluationExperiment.owner_id == owner,
            project_predicate(EvaluationExperiment.project_slug, scope),
            EvaluationExperiment.finished_at >= latest,
        ),
    )
    if system and scope.project is None and not scope.synthetic:
        states = heartbeats(db, telegram_enabled=settings.telegram_enabled)
        stale = sum(value == "stale" for value in states.values())
        if stale:
            items.append(
                WorkspaceNotice(kind="component_stale", count=stale, last_observed_at=None)
            )
    return items


def preference(db: Session) -> WorkspaceNoticePreference:
    record = db.get(Setting, PREFERENCE_KEY)
    return WorkspaceNoticePreference.model_validate(record.value if record else {})


@router.get("/notifications")
def notifications(
    actor: Authenticated,
    db: DbSession,
    request: Request,
    project: Project = None,
    synthetic: bool = False,
) -> WorkspaceNotices:
    scope = UsageFilter(
        project=project, synthetic=project.startswith("synthetic-") if project else synthetic
    )
    return WorkspaceNotices(
        items=notice_groups(
            db,
            actor.user.id,
            scope,
            request.app.state.settings,
            system=actor.user.is_platform_owner,
        )
    )


@router.get("/notifications/preferences")
def notice_preference(actor: Authenticated, db: DbSession) -> WorkspaceNoticePreference:
    require_owner(actor)
    return preference(db)


@router.put("/notifications/preferences")
def set_notice_preference(
    data: WorkspaceNoticePreference,
    actor: CsrfProtected,
    db: DbSession,
) -> WorkspaceNoticePreference:
    require_owner(actor)
    db.execute(
        insert(Setting)
        .values(key=PREFERENCE_KEY, value={"telegram": False})
        .on_conflict_do_nothing(index_elements=[Setting.key])
    )
    row = db.scalar(select(Setting).where(Setting.key == PREFERENCE_KEY).with_for_update())
    assert row is not None
    previous = row.value
    row.value = data.model_dump()
    db.add(
        AuditLog(
            actor_id=actor.user.id,
            action="workspace.notifications.changed",
            details={
                "object": PREFERENCE_KEY,
                "previous": previous,
                "new": row.value,
                "result": "success",
            },
        )
    )
    db.commit()
    return data


def claim_digest(db: Session, settings: Settings, now: datetime) -> list[WorkspaceNotice]:
    """Runs only under the existing Telegram worker polling lock."""
    if not preference(db).telegram:
        return []
    previous = db.get(Setting, DELIVERY_KEY)
    saved = previous.value if previous else {}
    sent_at = saved.get("attempted_at")
    if isinstance(sent_at, str) and datetime.fromisoformat(sent_at) + timedelta(minutes=10) > now:
        return []
    owner = db.scalar(
        select(User.id).where(User.is_platform_owner.is_(True), User.is_active.is_(True))
    )
    if owner is None:
        return []
    items = notice_groups(
        db,
        owner,
        UsageFilter(date_from=now - timedelta(days=1), date_to=now),
        settings,
        system=True,
    )
    fingerprint = hashlib.sha256(
        json.dumps(
            [item.model_dump(mode="json") for item in items],
            sort_keys=True,
        ).encode()
    ).hexdigest()
    if fingerprint == saved.get("fingerprint"):
        return []
    value = {"attempted_at": now.isoformat(), "fingerprint": fingerprint}
    db.execute(
        insert(Setting)
        .values(key=DELIVERY_KEY, value=value)
        .on_conflict_do_update(
            index_elements=[Setting.key],
            set_={"value": value},
        )
    )
    return items
