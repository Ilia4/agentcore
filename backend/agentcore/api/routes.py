from collections.abc import Callable
from typing import Literal

from fastapi import APIRouter
from pydantic import BaseModel

from agentcore.api.errors import ApiError, ErrorBody


class Health(BaseModel):
    status: Literal["live", "ready"]


class ServiceInfo(BaseModel):
    service: Literal["AgentCore"] = "AgentCore"
    api_version: Literal["v1"] = "v1"


def health_routes(is_ready: Callable[[], bool] | None) -> APIRouter:
    router = APIRouter(prefix="/health", tags=["health"])

    @router.get("/live")
    def live() -> Health:
        return Health(status="live")

    @router.get("/ready", responses={503: {"model": ErrorBody}})
    def ready() -> Health:
        if is_ready is None or not is_ready():
            raise ApiError(503, "not_ready", "Service is not ready.")
        return Health(status="ready")

    return router


api_v1 = APIRouter(prefix="/api/v1")


@api_v1.get("")
def service_info() -> ServiceInfo:
    return ServiceInfo()
