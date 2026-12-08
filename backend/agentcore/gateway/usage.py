import json
from hashlib import sha256
from uuid import uuid4

from sqlalchemy import ColumnElement, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from agentcore.api.errors import ApiError
from agentcore.db.models import Agent, Event
from agentcore.gateway.events import ModelUsageEvent, SessionUsageEvent
from agentcore.gateway.usage_models import ModelCall, SessionUsageSnapshot

type UsageEvent = ModelUsageEvent | SessionUsageEvent


def store_usage(db: Session, *, agent: Agent, event: UsageEvent, row: Event) -> bool:
    payload = event.payload.model_dump(mode="json", exclude={"call_status", "phase", "retry_count"})
    observations = event.payload.observation_fields() if isinstance(event, ModelUsageEvent) else {}
    compared = {
        "type": event.type,
        "task_id": str(event.task_id) if event.task_id else None,
        "run_id": event.run_id,
        "occurred_at": event.occurred_at.isoformat(),
        "payload": payload | observations,
    }
    fingerprint = sha256(
        json.dumps(compared, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    common = dict(
        id=uuid4(),
        event_row_id=row.id,
        agent_id=agent.id,
        project_slug=agent.project_slug,
        task_id=event.task_id,
        run_id=event.run_id,
        usage_source=event.payload.usage_source,
        occurred_at=event.occurred_at,
        usage_sha256=fingerprint,
    )
    model: type[ModelCall] | type[SessionUsageSnapshot]
    key: tuple[ColumnElement[bool], ...]
    if isinstance(event, ModelUsageEvent):
        model = ModelCall
        key = (
            ModelCall.agent_id == agent.id,
            ModelCall.usage_source == event.payload.usage_source,
            ModelCall.model_call_id == event.payload.model_call_id,
        )
        candidate = insert(ModelCall).values({**common, **payload})
        index = ["agent_id", "usage_source", "model_call_id"]
    else:
        model = SessionUsageSnapshot
        key = (
            SessionUsageSnapshot.agent_id == agent.id,
            SessionUsageSnapshot.usage_source == event.payload.usage_source,
            SessionUsageSnapshot.session_id == event.payload.session_id,
            SessionUsageSnapshot.generation == event.payload.generation,
            SessionUsageSnapshot.snapshot_sequence == event.payload.snapshot_sequence,
        )
        candidate = insert(SessionUsageSnapshot).values(
            {
                **common,
                "session_id": event.payload.session_id,
                "generation": event.payload.generation,
                "snapshot_sequence": event.payload.snapshot_sequence,
                "payload": payload,
            }
        )
        index = ["agent_id", "usage_source", "session_id", "generation", "snapshot_sequence"]
    new_id = db.scalar(candidate.on_conflict_do_nothing(index_elements=index).returning(model.id))
    if new_id is not None:
        return True
    existing_hash = (
        db.scalar(select(ModelCall.usage_sha256).where(*key))
        if isinstance(event, ModelUsageEvent)
        else db.scalar(select(SessionUsageSnapshot.usage_sha256).where(*key))
    )
    if existing_hash != fingerprint:
        raise ApiError(409, "usage_conflict", "Usage identity is associated with different data.")
    return False
