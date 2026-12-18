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
        path = request.url.path.rstrip("/")
        scripts = path == "/api/v1/scripts"
        native = path == "/api/v1/exchange/submissions"
        package = path == "/api/v1/admin/tools/drafts"
        execution = path.startswith("/api/v1/tools/") and path.endswith("/execute")
        if request.method == "POST" and (
            scripts
            or native
            or execution
            or path.startswith("/api/v1/auth/")
            or path.startswith("/api/v1/admin/tools/")
            or path.startswith("/api/v1/patterns/")
            or path.startswith("/api/v1/approvals/")
            or path.startswith("/api/v1/ai/")
            or path.startswith("/api/v1/admin/ai/")
            or path == "/api/v1/pipelines"
            or path.startswith("/api/v1/pipelines/")
            or path.startswith("/api/v1/testing/")
            or path.startswith("/api/v1/evaluation/")
            or path == "/api/v1/analytics/economics/simulation"
            or path
            in {
                "/api/v1/agents/enroll",
                "/api/v1/agents/heartbeat",
                "/api/v1/events",
                "/api/v1/tools/search",
            }
        ):
            limit = (
                1280 * 1024
                if package
                else 640 * 1024
                if native
                else 256 * 1024
                if path.startswith("/api/v1/ai/jobs/") and path.endswith("/complete")
                else 800 * 1024
                if execution
                else 256 * 1024
                if path.startswith("/api/v1/evaluation/suites")
                else 128 * 1024
                if scripts
                else GATEWAY_BODY_LIMIT
            )
            if (scripts or native or package or execution) and request.headers.get(
                "content-type", ""
            ).split(";")[0].strip().lower() != "application/json":
                return error_response(
                    request, 415, "unsupported_media_type", "Use application/json."
                )
            body = bytearray()
            async for chunk in request.stream():
                if len(body) + len(chunk) > limit:
                    return error_response(
                        request, 413, "payload_too_large", "Gateway payload limit exceeded."
                    )
                body.extend(chunk)
            if scripts or package or execution:
                try:
                    body.decode("utf-8")
                except UnicodeError:
                    return error_response(request, 422, "invalid_encoding", "Use UTF-8 JSON.")
            request._body = bytes(body)
        return await call_next(request)
