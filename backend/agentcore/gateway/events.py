import json
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from typing import Annotated, Literal
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from agentcore.api.errors import ApiError
from agentcore.db.models import Agent, AuditLog, Event


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid")


class EventBase(Contract):
    schema_version: Literal[1]
    event_id: UUID
    type: str
    occurred_at: datetime
    task_id: UUID | None = None
    run_id: str | None = Field(
        default=None, min_length=1, max_length=128, pattern=r"^[A-Za-z0-9._:-]+$"
    )
    trace_id: UUID | None = None
    parent_id: UUID | None = None

    @model_validator(mode="after")
    def validate_envelope(self):
        now = datetime.now(UTC)
        if self.occurred_at.tzinfo is None or self.occurred_at.utcoffset() != timedelta(0):
            raise ValueError("Event time must be UTC.")
        if not now - timedelta(days=7) <= self.occurred_at <= now + timedelta(minutes=5):
            raise ValueError("Event time is outside the accepted window.")
        if self.parent_id == self.event_id:
            raise ValueError("Event cannot be its own parent.")
        return self


class TaskStarted(Contract):
    source: Literal["manual", "wrapper", "hook"]


class TaskCompleted(Contract):
    status: Literal["succeeded", "failed", "cancelled"]
    duration_ms: int | None = Field(default=None, ge=0, le=86_400_000)


class ScriptCompleted(Contract):
    status: Literal["generated", "succeeded", "failed", "unknown"]
    source: Literal["manual", "wrapper", "hook"]
    language: Literal["python", "javascript", "bash", "other"]
    script_ref: UUID | None = None
    sha256: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")
    duration_ms: int | None = Field(default=None, ge=0, le=86_400_000)


class ToolSearched(Contract):
    category: str | None = Field(default=None, max_length=64, pattern=r"^[A-Za-z0-9._:-]+$")
    result_count: int | None = Field(default=None, ge=0, le=100)


class ToolExecuted(Contract):
    tool_id: str = Field(min_length=1, max_length=96, pattern=r"^[A-Za-z0-9._:-]+$")
    version: str = Field(min_length=1, max_length=48, pattern=r"^[A-Za-z0-9._+-]+$")
    status: Literal["succeeded", "failed", "timed_out", "cancelled"]
    duration_ms: int | None = Field(default=None, ge=0, le=86_400_000)


class ModelUsage(Contract):
    model_call_id: str = Field(min_length=1, max_length=128, pattern=r"^[A-Za-z0-9._:-]+$")
    provider: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9._:-]+$")
    model: str = Field(min_length=1, max_length=128, pattern=r"^[A-Za-z0-9._:-]+$")
    input_tokens: int | None = Field(default=None, ge=0)
    output_tokens: int | None = Field(default=None, ge=0)
    total_tokens: int | None = Field(default=None, ge=0)


class ConnectorError(Contract):
    code: Literal[
        "api_unavailable", "schema_rejected", "local_queue_full", "telemetry_unavailable", "other"
    ]


class TaskStartedEvent(EventBase):
    type: Literal["task.started"]
    task_id: UUID
    payload: TaskStarted


class TaskCompletedEvent(EventBase):
    type: Literal["task.completed"]
    task_id: UUID
    payload: TaskCompleted


class ScriptCompletedEvent(EventBase):
    type: Literal["script.completed"]
    task_id: UUID | None = None
    payload: ScriptCompleted


class ToolSearchedEvent(EventBase):
    type: Literal["tool.searched"]
    payload: ToolSearched


class ToolExecutedEvent(EventBase):
    type: Literal["tool.executed"]
    payload: ToolExecuted


class ModelUsageEvent(EventBase):
    type: Literal["model.usage"]
    payload: ModelUsage


class ConnectorErrorEvent(EventBase):
    type: Literal["connector.error"]
    payload: ConnectorError


EventContract = Annotated[
    TaskStartedEvent
    | TaskCompletedEvent
    | ScriptCompletedEvent
    | ToolSearchedEvent
    | ToolExecutedEvent
    | ModelUsageEvent
    | ConnectorErrorEvent,
    Field(discriminator="type"),
]


def store_event(db: Session, *, agent: Agent, event: EventContract) -> tuple[Event, bool]:
    normalized = event.model_dump(mode="json")
    encoded = json.dumps(normalized, sort_keys=True, separators=(",", ":")).encode("utf-8")
    fingerprint = sha256(encoded).hexdigest()
    candidate = insert(Event).values(
        id=uuid4(),
        agent_id=agent.id,
        event_id=event.event_id,
        event_type=event.type,
        schema_version=event.schema_version,
        project_slug=agent.project_slug,
        task_id=event.task_id,
        run_id=event.run_id,
        trace_id=event.trace_id,
        parent_id=event.parent_id,
        payload=normalized["payload"],
        payload_sha256=fingerprint,
        occurred_at=event.occurred_at,
    )
    new_id = db.scalar(
        candidate.on_conflict_do_nothing(index_elements=["agent_id", "event_id"]).returning(
            Event.id
        )
    )
    if new_id is None:
        existing = db.scalar(
            select(Event).where(Event.agent_id == agent.id, Event.event_id == event.event_id)
        )
        if existing is None or existing.payload_sha256 != fingerprint:
            raise ApiError(409, "event_conflict", "Event ID is associated with different data.")
        return existing, False
    stored = db.get(Event, new_id)
    assert stored is not None
    agent.last_activity_at = datetime.now(UTC)
    db.add(
        AuditLog(
            actor_id=agent.owner_id,
            action="agent.event_accepted",
            details={
                "agent_id": str(agent.id),
                "event_id": str(event.event_id),
                "type": event.type,
                "project": agent.project_slug,
            },
        )
    )
    return stored, True
