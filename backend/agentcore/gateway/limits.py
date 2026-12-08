from collections.abc import Awaitable, Callable
from datetime import UTC, datetime

from fastapi import FastAPI, Request, Response
from sqlalchemy import DateTime, Integer, String
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Mapped, Session, mapped_column

from agentcore.api.errors import ApiError, error_response
from agentcore.db.base import Base

GATEWAY_BODY_LIMIT = 16384


class GatewayRate(Base):
    __tablename__ = "gateway_rates"

    subject: Mapped[str] = mapped_column(String(128), primary_key=True)
    action: Mapped[str] = mapped_column(String(48), primary_key=True)
    minute: Mapped[datetime] = mapped_column(DateTime(timezone=True), primary_key=True)
    count: Mapped[int] = mapped_column(Integer)


def rate_limit(db: Session, *, subject: str, action: str, maximum: int) -> None:
    minute = datetime.now(UTC).replace(second=0, microsecond=0)
    statement = insert(GatewayRate).values(subject=subject, action=action, minute=minute, count=1)
    count = db.scalar(
        statement.on_conflict_do_update(
            index_elements=["subject", "action", "minute"],
            set_={"count": GatewayRate.count + 1},
        ).returning(GatewayRate.count)
    )
    if count is not None and count > maximum:
        db.rollback()
        raise ApiError(429, "rate_limited", "Request rate limit exceeded.")
    db.commit()


def install_gateway_body_limit(app: FastAPI) -> None:
    @app.middleware("http")
    async def limit_body(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        if request.method == "POST" and request.url.path in {
            "/api/v1/agents/enroll",
            "/api/v1/agents/heartbeat",
            "/api/v1/events",
        }:
            body = bytearray()
            async for chunk in request.stream():
                body.extend(chunk)
                if len(body) > GATEWAY_BODY_LIMIT:
                    return error_response(
                        request, 413, "payload_too_large", "Gateway payload limit exceeded."
                    )
            request._body = bytes(body)
        return await call_next(request)
