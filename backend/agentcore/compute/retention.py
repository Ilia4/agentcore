from sqlalchemy import func, or_, select, update
from sqlalchemy.orm import Session

from agentcore.compute.models import ToolExecution
from agentcore.jobs.models import Job


def purge_execution_payloads(db: Session, limit: int) -> int:
    batch = (
        select(ToolExecution.id)
        .join(Job, Job.id == ToolExecution.job_id)
        .where(
            ToolExecution.payload_expires_at <= func.now(),
            Job.status.in_(("succeeded", "failed", "timed_out", "cancelled")),
            or_(ToolExecution.parameters.is_not(None), ToolExecution.result.is_not(None)),
        )
        .order_by(ToolExecution.payload_expires_at, ToolExecution.id)
        .limit(limit)
        .with_for_update(of=ToolExecution, skip_locked=True)
    )
    purged = db.scalars(
        update(ToolExecution)
        .where(ToolExecution.id.in_(batch))
        .values(parameters=None, result=None)
        .returning(ToolExecution.id)
    )
    return len(purged.all())
