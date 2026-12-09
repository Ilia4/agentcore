from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from sqlalchemy import String, cast, func, select
from sqlalchemy.orm import Session, aliased, defer

from agentcore.db.models import Event
from agentcore.patterns.exact import eligible
from agentcore.patterns.models import GroupMember, ScriptFingerprint, ScriptGroup
from agentcore.patterns.similarity import Evidence, description_tags, io_tags
from agentcore.scripts.models import Script, ScriptRun

MAX_GROUP = 12


@dataclass(frozen=True)
class Member:
    id: UUID
    name: str
    agent_id: UUID
    created_at: datetime
    evidence: Evidence


def members(
    db: Session,
    owner: UUID,
    project: str,
    *,
    group: UUID | None = None,
    identities: list[UUID] | None = None,
    limit: int = MAX_GROUP,
) -> list[Member]:
    query = (
        select(Script, ScriptFingerprint)
        .join(ScriptFingerprint)
        .where(*eligible(owner, project), ScriptFingerprint.status == "analyzed")
        .options(defer(Script.code))
    )
    if group is not None:
        query = query.join(GroupMember, GroupMember.script_id == Script.id).where(
            GroupMember.group_id == group
        )
    if identities is not None:
        query = query.where(Script.id.in_(identities))
    rows = db.execute(query.order_by(Script.created_at.desc(), Script.id).limit(limit)).all()
    ids = [row[0].id for row in rows]
    io = {
        row.script_id: io_tags(row.input_type, row.output_type)
        for row in db.execute(
            select(ScriptRun.script_id, ScriptRun.input_type, ScriptRun.output_type)
            .where(ScriptRun.script_id.in_(ids))
            .distinct(ScriptRun.script_id)
            .order_by(ScriptRun.script_id, ScriptRun.occurred_at.desc(), ScriptRun.id)
        )
    }
    return [
        Member(
            script.id,
            script.name,
            script.agent_id,
            script.created_at,
            Evidence(
                fp.sha256,
                fp.normalized,
                fp.features or {},
                description_tags(script.name + " " + script.description),
                io.get(script.id, frozenset()),
            ),
        )
        for script, fp in rows
    ]


def confirmed_tasks():
    """Distinct demand, including traceable generation-only observations."""
    started = aliased(Event)
    return (
        select(GroupMember.group_id, Script.agent_id, Event.task_id)
        .select_from(GroupMember)
        .join(Script, Script.id == GroupMember.script_id)
        .join(
            Event, (Event.agent_id == Script.agent_id) & (Event.project_slug == Script.project_slug)
        )
        .where(
            Script.expires_at > func.now(),
            Script.review_status == "passed",
            Event.event_type == "script.completed",
            Event.task_id.is_not(None),
            Event.payload["script_ref"].astext == cast(Script.id, String),
            Event.payload["sha256"].astext == Script.sha256,
            select(started.id)
            .where(
                started.agent_id == Event.agent_id,
                started.project_slug == Event.project_slug,
                started.task_id == Event.task_id,
                started.event_type == "task.started",
            )
            .exists(),
        )
        .distinct()
    )


def demand(db: Session, group: ScriptGroup) -> tuple[int, int]:
    tasks = (
        db.scalar(
            select(func.count()).select_from(
                confirmed_tasks().where(GroupMember.group_id == group.id).subquery()
            )
        )
        or 0
    )
    runs = (
        db.scalar(
            select(func.count(ScriptRun.id))
            .join(Script, Script.id == ScriptRun.script_id)
            .join(GroupMember, GroupMember.script_id == ScriptRun.script_id)
            .where(GroupMember.group_id == group.id, *eligible(group.owner_id, group.project_slug))
        )
        or 0
    )
    return tasks, runs
