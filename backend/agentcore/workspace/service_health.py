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


def heartbeat_times(db: Session) -> dict[str, datetime | None]:
    times: dict[str, datetime | None] = {"worker": None, "telegram": None}
    records = db.scalars(select(Setting).where(Setting.key.in_([PREFIX + name for name in times])))
    for record in records:
        timestamp = record.value.get("at")
        if not isinstance(timestamp, str):
            continue
        try:
            observed = datetime.fromisoformat(timestamp)
        except ValueError:
            continue
        if observed.tzinfo is not None:
            times[record.key.removeprefix(PREFIX)] = observed
    return times


def heartbeats(
    db: Session, *, telegram_enabled: bool, times: dict[str, datetime | None] | None = None
) -> dict[str, HeartbeatState]:
    now = datetime.now(UTC)
    limit = now - timedelta(minutes=2)
    states: dict[str, HeartbeatState] = {}
    for service, observed in (times if times is not None else heartbeat_times(db)).items():
        if observed is None or observed > now:
            states[service] = "unknown"
        else:
            states[service] = "healthy" if observed > limit else "stale"
    if not telegram_enabled:
        states["telegram"] = "disabled"
    return states
