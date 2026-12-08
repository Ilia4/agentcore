from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from agentcore.compute.models import ToolExecution
from agentcore.db.models import Event
from agentcore.gateway.events import ConnectorError
from agentcore.gateway.models import AgentConnection, AgentKey
from agentcore.gateway.usage_models import ModelCall, SessionUsageSnapshot
from agentcore.scripts.models import Script

CollectionMode = Literal["disabled", "manual", "wrapper", "hook"]


class LegacyHeartbeat(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ConnectionMetadata(BaseModel):
    model_config = ConfigDict(extra="forbid")
    connector_version: str = Field(
        pattern=r"^[0-9]+\.[0-9]+\.[0-9]+(?:[+-][A-Za-z0-9.-]+)?$", max_length=48
    )
    collection_mode: CollectionMode
    telemetry_enabled: bool


class AgentMonitoring(BaseModel):
    connector_version: str | None
    collection_mode: str | None
    telemetry_enabled: bool | None
    reported_at: datetime | None
    last_event_at: datetime | None
    last_connection_error: str | None
    last_connection_error_at: datetime | None
    scripts_accepted: int
    confirmed_executions: int
    observed_calls: int
    known_calls: int
    session_snapshots: int
    telemetry_coverage: float | None = None
    key_status: Literal["active", "expired", "revoked", "missing"]
    scopes: list[str]


def record_connection(
    db: Session, agent_id: UUID, metadata: ConnectionMetadata, now: datetime
) -> None:
    values = metadata.model_dump() | {"reported_at": now}
    db.execute(
        insert(AgentConnection)
        .values(agent_id=agent_id, **values)
        .on_conflict_do_update(
            index_elements=[AgentConnection.agent_id],
            set_=values,
            where=AgentConnection.reported_at <= now,
        )
    )


def summarize_connection(db: Session, agent_id: UUID, now: datetime) -> AgentMonitoring:
    connection = db.get(AgentConnection, agent_id)
    all_keys = db.scalars(select(AgentKey).where(AgentKey.agent_id == agent_id)).all()
    active = [key for key in all_keys if key.revoked_at is None and key.expires_at > now]
    key_status: Literal["active", "expired", "revoked", "missing"]
    if active:
        key_status = "active"
    elif any(key.revoked_at is None for key in all_keys):
        key_status = "expired"
    else:
        key_status = "revoked" if all_keys else "missing"

    last_event = db.scalar(select(func.max(Event.received_at)).where(Event.agent_id == agent_id))
    last_error = db.scalar(
        select(Event)
        .where(Event.agent_id == agent_id, Event.event_type == "connector.error")
        .order_by(Event.received_at.desc(), Event.id)
        .limit(1)
    )
    scripts = db.scalar(
        select(func.count(Script.id)).where(Script.agent_id == agent_id, Script.expires_at > now)
    )
    executions = db.scalar(
        select(func.count(ToolExecution.id)).where(
            ToolExecution.agent_id == agent_id, ToolExecution.duration_ms.is_not(None)
        )
    )
    calls, known = db.execute(
        select(
            func.count(ModelCall.id),
            func.count(ModelCall.id).filter(ModelCall.usage_status != "unknown"),
        ).where(ModelCall.agent_id == agent_id)
    ).one()
    snapshots = db.scalar(
        select(func.count(SessionUsageSnapshot.id)).where(SessionUsageSnapshot.agent_id == agent_id)
    )
    return AgentMonitoring(
        connector_version=connection.connector_version if connection else None,
        collection_mode=connection.collection_mode if connection else None,
        telemetry_enabled=connection.telemetry_enabled if connection else None,
        reported_at=connection.reported_at if connection else None,
        last_event_at=last_event,
        last_connection_error=ConnectorError.model_validate(last_error.payload).code
        if last_error
        else None,
        last_connection_error_at=last_error.received_at if last_error else None,
        scripts_accepted=scripts or 0,
        confirmed_executions=executions or 0,
        observed_calls=calls,
        known_calls=known,
        session_snapshots=snapshots or 0,
        key_status=key_status,
        scopes=sorted({scope for key in active for scope in key.scopes}),
    )
