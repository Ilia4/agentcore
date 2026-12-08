import json
import logging
from collections.abc import Awaitable, Callable
from time import perf_counter
from uuid import uuid4

from fastapi import FastAPI, Request, Response

from agentcore.api.errors import error_response

REQUEST_ID_HEADER = "X-Request-ID"
HTTP_METHODS = frozenset({"GET", "HEAD", "OPTIONS", "POST", "PUT", "DELETE", "PATCH"})


def install_observability(app: FastAPI, log_level: str) -> None:
    logger = logging.Logger("agentcore.http", level=log_level)
    logger.addHandler(logging.StreamHandler())

    @app.middleware("http")
    async def observe(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        request_id = str(uuid4())
        request.state.request_id = request_id
        started = perf_counter()
        try:
            response = await call_next(request)
        except Exception:
            response = error_response(request, 500, "internal_error", "Internal server error.")
        response.headers[REQUEST_ID_HEADER] = request_id
        event = {
            "event": "request.completed",
            "request_id": request_id,
            "method": request.method if request.method in HTTP_METHODS else "OTHER",
            "route": getattr(request.scope.get("route"), "path", None),
            "status": response.status_code,
            "duration_ms": round((perf_counter() - started) * 1000, 3),
        }
        level = logging.ERROR if response.status_code >= 500 else logging.INFO
        logger.log(level, json.dumps(event, separators=(",", ":")))
        return response
