import json
import re
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from hashlib import sha256
from typing import Annotated, Literal
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from agentcore.api.errors import ApiError
from agentcore.db.models import Agent, AuditLog, Event

KNOWN_SECRET = re.compile(
    r"(?:sk-[A-Za-z0-9_-]{20,}|gh[pousr]_[A-Za-z0-9]{28,}|"
    r"github_pat_[A-Za-z0-9_]{28,}|AKIA[A-Z0-9]{16}|"
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----|Bearer\s+[A-Za-z0-9._-]{16,})"
)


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
        if KNOWN_SECRET.search(self.model_dump_json()):
            raise ValueError("Event metadata resembles a secret.")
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
    model_call_id: str | None = Field(default=None, max_length=128, pattern=r"^[A-Za-z0-9._:-]+$")
    usage_source: str | None = Field(default=None, max_length=96, pattern=r"^[A-Za-z0-9._:-]+$")
    retries: int | None = Field(default=None, ge=0, le=100)
    input_type: Literal["csv", "xlsx", "json", "text", "none", "other"] | None = None
    output_type: Literal["csv", "xlsx", "json", "text", "none", "other"] | None = None
    error_code: Literal["invalid_input", "runtime_error", "timeout", "other"] | None = None

    @model_validator(mode="after")
    def check_call_reference(self):
        if (self.model_call_id is None) != (self.usage_source is None):
            raise ValueError("Both model call and usage source are required.")
        return self


class ToolSearched(Contract):
    category: str | None = Field(default=None, max_length=64, pattern=r"^[A-Za-z0-9._:-]+$")
    result_count: int | None = Field(default=None, ge=0, le=100)


class ToolExecuted(Contract):
    tool_id: str = Field(min_length=1, max_length=96, pattern=r"^[A-Za-z0-9._:-]+$")
    version: str = Field(min_length=1, max_length=48, pattern=r"^[A-Za-z0-9._+-]+$")
    status: Literal["succeeded", "failed", "timed_out", "cancelled"]
    duration_ms: int | None = Field(default=None, ge=0, le=86_400_000)


class UsageDetails(Contract):
    input_tokens: int | None = Field(default=None, ge=0, le=1_000_000_000_000)
    output_tokens: int | None = Field(default=None, ge=0, le=1_000_000_000_000)
    total_tokens: int | None = Field(default=None, ge=0, le=1_000_000_000_000)
    cached_input_tokens: int | None = Field(default=None, ge=0, le=1_000_000_000_000)
    reasoning_tokens: int | None = Field(default=None, ge=0, le=1_000_000_000_000)
    cached_input_semantics: Literal["included_in_input", "additional", "unknown"] = "unknown"
    reasoning_semantics: Literal["included_in_output", "additional", "unknown"] = "unknown"
    usage_status: Literal["actual", "estimated", "unknown"]
    usage_source: str = Field(min_length=1, max_length=96, pattern=r"^[A-Za-z0-9._:-]+$")
    cost_status: Literal["billed", "estimated", "unknown"] = "unknown"
    cost_amount: Decimal | None = Field(default=None, ge=0, max_digits=18, decimal_places=6)
    currency: str | None = Field(default=None, min_length=3, max_length=3, pattern=r"^[A-Z]{3}$")
    duration_ms: int | None = Field(default=None, ge=0, le=86_400_000)

    @model_validator(mode="after")
    def validate_cost(self):
        counts = (
            self.input_tokens,
            self.output_tokens,
            self.total_tokens,
            self.cached_input_tokens,
            self.reasoning_tokens,
        )
        if self.usage_status == "unknown" and any(value is not None for value in counts):
            raise ValueError("Unknown usage must have null token counts.")
        if self.usage_status != "unknown" and all(value is None for value in counts):
            raise ValueError("Known usage needs at least one token count.")
        if self.cost_status == "unknown":
            if self.cost_amount is not None or self.currency is not None:
                raise ValueError("Unknown cost must have null amount and currency.")
        elif self.cost_amount is None or self.currency is None:
            raise ValueError("Known cost needs amount and currency.")
        return self


class ModelUsage(UsageDetails):
    model_call_id: str = Field(min_length=1, max_length=128, pattern=r"^[A-Za-z0-9._:-]+$")
    provider: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9._:-]+$")
    model: str = Field(min_length=1, max_length=128, pattern=r"^[A-Za-z0-9._:-]+$")
    model_version: str | None = Field(default=None, max_length=80, pattern=r"^[A-Za-z0-9._+-]+$")
    call_status: Literal["succeeded", "failed"] | None = None
    phase: (
        Literal[
            "search", "selection", "parameters", "script_generation", "result_processing", "service"
        ]
        | None
    ) = None
    retry_count: int | None = Field(default=None, ge=0, le=100)

    def observation_fields(self) -> dict:
        # Preserve event fingerprints for events written before these fields existed.
        return {
            key: value
            for key, value in self.model_dump(
                mode="json", include={"call_status", "phase", "retry_count"}
            ).items()
            if value is not None
        }


class SessionUsage(UsageDetails):
    session_id: str = Field(min_length=1, max_length=128, pattern=r"^[A-Za-z0-9._:-]+$")
    generation: int = Field(ge=0, le=2_147_483_647)
    snapshot_sequence: int = Field(ge=0, le=2_147_483_647)
    provider: str | None = Field(default=None, max_length=64, pattern=r"^[A-Za-z0-9._:-]+$")
    model: str | None = Field(default=None, max_length=128, pattern=r"^[A-Za-z0-9._:-]+$")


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


class SessionUsageEvent(EventBase):
    type: Literal["model.session_usage"]
    payload: SessionUsage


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
    | SessionUsageEvent
    | ConnectorErrorEvent,
    Field(discriminator="type"),
]


def store_event(db: Session, *, agent: Agent, event: EventContract) -> tuple[Event, bool]:
    normalized = event.model_dump(mode="json")
    if isinstance(event, ModelUsageEvent):
        normalized["payload"] = (
            event.payload.model_dump(mode="json", exclude={"call_status", "phase", "retry_count"})
            | event.payload.observation_fields()
        )
    if isinstance(event, ScriptCompletedEvent):
        for field in (
            "model_call_id",
            "usage_source",
            "retries",
            "input_type",
            "output_type",
            "error_code",
        ):
            if normalized["payload"][field] is None:
                del normalized["payload"][field]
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
