from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy import delete, func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from agentcore.db.models import AuditLog, Event
from agentcore.gateway.limits import GatewayRate
from agentcore.scripts.models import Script, ScriptSubmission


def erase_script(db: Session, script: Script, *, actor_id: UUID | None) -> None:
    db.execute(
        update(ScriptSubmission)
        .where(ScriptSubmission.script_id == script.id)
        .values(erased_at=func.now())
    )
    db.execute(
        delete(Event).where(
            Event.agent_id == script.agent_id,
            Event.project_slug == script.project_slug,
            Event.event_type == "script.completed",
            Event.payload["script_ref"].astext == str(script.id),
        )
    )
    db.add(
        AuditLog(
            actor_id=actor_id,
            action="script.expired" if actor_id is None else "script.deleted",
            details={"script_id": str(script.id)},
        )
    )
    db.delete(script)


def purge_scripts(db: Session, limit: int) -> int:
    scripts = list(
        db.scalars(
            select(Script)
            .where(Script.expires_at <= func.now())
            .order_by(Script.expires_at, Script.id)
            .limit(limit)
            .with_for_update(skip_locked=True)
        )
    )
    removed = 0
    for script in scripts:
        try:
            with db.begin_nested():
                erase_script(db, script, actor_id=None)
                db.flush()
        except IntegrityError as error:
            if getattr(error.orig, "sqlstate", None) != "23503":
                raise
        else:
            removed += 1
    return removed


def purge_old_counters(db: Session, limit: int) -> int:
    old = (
        select(GatewayRate.subject, GatewayRate.action, GatewayRate.minute)
        .where(GatewayRate.minute < datetime.now(UTC) - timedelta(days=1))
        .order_by(GatewayRate.minute)
        .limit(limit)
        .with_for_update(skip_locked=True)
        .cte()
    )
    return len(
        db.scalars(
            delete(GatewayRate)
            .where(
                GatewayRate.subject == old.c.subject,
                GatewayRate.action == old.c.action,
                GatewayRate.minute == old.c.minute,
            )
            .returning(GatewayRate.minute)
        ).all()
    )


def purge_old_receipts(db: Session, limit: int) -> int:
    old = (
        select(ScriptSubmission.agent_id, ScriptSubmission.client_submission_id)
        .where(
            ScriptSubmission.script_id.is_(None),
            ScriptSubmission.erased_at < datetime.now(UTC) - timedelta(days=30),
        )
        .order_by(ScriptSubmission.erased_at)
        .limit(limit)
        .with_for_update(skip_locked=True)
        .cte()
    )
    return len(
        db.scalars(
            delete(ScriptSubmission)
            .where(
                ScriptSubmission.agent_id == old.c.agent_id,
                ScriptSubmission.client_submission_id == old.c.client_submission_id,
            )
            .returning(ScriptSubmission.client_submission_id)
        ).all()
    )
