from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager

from fastapi import FastAPI

from agentcore.ai.budget_routes import router as ai_budgets_router
from agentcore.ai.routes import admin_router as ai_admin_router
from agentcore.ai.routes import router as ai_router
from agentcore.analytics.routes import router as analytics_router
from agentcore.api.errors import install_error_handlers
from agentcore.api.observability import install_observability
from agentcore.api.routes import api_v1, health_routes
from agentcore.approvals.mode_routes import router as approval_modes_router
from agentcore.approvals.publication_routes import router as publications_router
from agentcore.approvals.routes import router as approvals_router
from agentcore.artifacts.routes import router as artifact_router
from agentcore.artifacts.storage import ArtifactStore
from agentcore.compute.routes import router as compute_router
from agentcore.config import Settings
from agentcore.db.connection import Database
from agentcore.evaluation.experiment_routes import router as experiment_router
from agentcore.evaluation.routes import router as evaluation_router
from agentcore.gateway.installations import router as installations_router
from agentcore.gateway.limits import install_gateway_body_limit
from agentcore.gateway.releases import router as connector_releases_router
from agentcore.gateway.routes import router as gateway_router
from agentcore.identity.access_routes import router as access_router
from agentcore.identity.management import router as management_router
from agentcore.identity.routes import router as auth_router
from agentcore.patterns.routes import router as patterns_router
from agentcore.pipeline.routes import router as pipeline_router
from agentcore.registry.native_publication import router as exchange_router
from agentcore.registry.routes import router as registry_router
from agentcore.registry.search import router as registry_search_router
from agentcore.scripts.routes import router as script_router
from agentcore.testing.routes import router as testing_router
from agentcore.testing.routes import sandbox_router
from agentcore.workspace.agents import router as agents_workspace_router
from agentcore.workspace.jobs import router as jobs_workspace_router
from agentcore.workspace.notifications import router as notices_workspace_router
from agentcore.workspace.overview import router as overview_router
from agentcore.workspace.routes import router as workspace_router
from agentcore.workspace.settings import router as settings_workspace_router
from agentcore.workspace.trends import router as trends_router


def create_app(
    settings: Settings | None = None, *, is_ready: Callable[[], bool] | None = None
) -> FastAPI:
    settings = settings if settings is not None else Settings()
    database = Database(settings.database_url) if settings.database_url is not None else None

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        try:
            yield
        finally:
            if database is not None:
                database.engine.dispose()

    app = FastAPI(
        title="AgentCore",
        lifespan=lifespan,
        openapi_url=None if settings.environment == "production" else "/openapi.json",
    )
    app.state.settings = settings
    app.state.database = database
    app.state.artifacts = ArtifactStore(settings.artifacts_dir)
    install_gateway_body_limit(app)
    install_observability(app, settings.log_level)
    install_error_handlers(app)
    if is_ready is None and database is not None:
        is_ready = database.is_ready
    app.include_router(health_routes(is_ready))
    app.include_router(api_v1)
    app.include_router(auth_router)
    app.include_router(access_router)
    app.include_router(management_router)
    app.include_router(artifact_router)
    app.include_router(gateway_router)
    app.include_router(installations_router)
    app.include_router(connector_releases_router)
    app.include_router(script_router)
    app.include_router(registry_search_router)
    app.include_router(registry_router)
    app.include_router(exchange_router)
    app.include_router(compute_router)
    app.include_router(patterns_router)
    app.include_router(publications_router)
    app.include_router(approval_modes_router)
    app.include_router(approvals_router)
    app.include_router(ai_router)
    app.include_router(ai_admin_router)
    app.include_router(ai_budgets_router)
    app.include_router(analytics_router)
    app.include_router(evaluation_router)
    app.include_router(experiment_router)
    app.include_router(workspace_router)
    app.include_router(agents_workspace_router)
    app.include_router(jobs_workspace_router)
    app.include_router(notices_workspace_router)
    app.include_router(settings_workspace_router)
    app.include_router(overview_router)
    app.include_router(trends_router)
    app.include_router(pipeline_router)
    app.include_router(testing_router)
    app.include_router(sandbox_router)
    return app
