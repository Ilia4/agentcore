from collections.abc import Callable

from fastapi import FastAPI

from agentcore.api.errors import install_error_handlers
from agentcore.api.observability import install_observability
from agentcore.api.routes import api_v1, health_routes
from agentcore.config import Settings


def create_app(
    settings: Settings | None = None, *, is_ready: Callable[[], bool] | None = None
) -> FastAPI:
    settings = settings if settings is not None else Settings()
    app = FastAPI(title="AgentCore")
    app.state.settings = settings
    install_observability(app, settings.log_level)
    install_error_handlers(app)
    app.include_router(health_routes(is_ready))
    app.include_router(api_v1)
    return app
