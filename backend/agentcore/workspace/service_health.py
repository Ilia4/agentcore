from datetime import UTC, datetime, timedelta
from typing import Literal

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from agentcore.db.models import Setting

Service = Literal["worker", "telegram"]
HeartbeatState = Literal["healthy", "stale", "unknown", "disabled"]
PREFIX = "system.heartbeat."


def write_heartbeat(db: Session, service: Service, now: datetime) -> None:
    value = {"at": now.isoformat()}
    db.execute(
        insert(Setting)
        .values(key=PREFIX + service, value=value)
        .on_conflict_do_update(index_elements=[Setting.key], set_={"value": value})
    )


def heartbeats(db: Session, *, telegram_enabled: bool) -> dict[str, HeartbeatState]:
    limit = datetime.now(UTC) - timedelta(minutes=2)
    states: dict[str, HeartbeatState] = {"worker": "unknown", "telegram": "unknown"}
    records = db.scalars(select(Setting).where(Setting.key.in_([PREFIX + name for name in states])))
    for record in records:
        timestamp = record.value.get("at")
        if not isinstance(timestamp, str):
            continue
        try:
            observed = datetime.fromisoformat(timestamp)
        except ValueError:
            continue
        if observed.tzinfo is not None:
            states[record.key.removeprefix(PREFIX)] = "healthy" if observed > limit else "stale"
    if not telegram_enabled:
        states["telegram"] = "disabled"
    return states
