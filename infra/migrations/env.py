from alembic import context
from sqlalchemy import create_engine, pool
from sqlalchemy.engine import URL

from agentcore.config import Settings
from agentcore.db.connection import postgres_url
from agentcore.db.models import Base


def database_url() -> URL:
    if override := context.config.attributes.get("database_url"):
        return override
    configured = Settings().database_url
    if configured is None:
        raise RuntimeError("Set AGENTCORE_DATABASE_URL before running migrations.")
    return postgres_url(configured)


if context.is_offline_mode():
    context.configure(url=database_url(), target_metadata=Base.metadata, literal_binds=True)
    with context.begin_transaction():
        context.run_migrations()
else:
    engine = create_engine(database_url(), poolclass=pool.NullPool, hide_parameters=True)
    try:
        with engine.connect() as connection:
            context.configure(connection=connection, target_metadata=Base.metadata)
            with context.begin_transaction():
                context.run_migrations()
    finally:
        engine.dispose()
