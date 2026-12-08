from uuid import uuid4

from alembic import command
from conftest import migration_config
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.engine import URL

from agentcore.config import Settings
from agentcore.main import create_app

INITIAL_TABLES = {"roles", "users", "agents", "events", "jobs", "audit_logs", "settings"}


def test_migrations_and_readiness(empty_schema: URL) -> None:
    config = migration_config(empty_schema)
    settings = Settings(database_url=SecretStr(empty_schema.render_as_string(hide_password=False)))
    engine = create_engine(empty_schema)

    with TestClient(create_app(settings)) as client:
        assert client.get("/health/live").status_code == 200
        assert client.get("/health/ready").status_code == 503
        command.upgrade(config, "0001")
        previous_job = uuid4()
        with engine.begin() as conn:
            conn.execute(
                text("INSERT INTO jobs (id, kind) VALUES (:id, 'system.noop')"),
                {"id": previous_job},
            )
        command.upgrade(config, "head")
        assert client.get("/health/ready").status_code == 200
        assert INITIAL_TABLES <= set(inspect(engine).get_table_names())
        with engine.connect() as conn:
            assert set(conn.execute(text("SELECT name FROM roles")).scalars()) == {
                "admin",
                "reviewer",
                "viewer",
            }
            assert (
                conn.scalar(
                    text("SELECT idempotency_key FROM jobs WHERE id = :id"), {"id": previous_job}
                )
                == f"legacy-{previous_job}"
            )
        command.check(config)
        command.downgrade(config, "base")
        assert client.get("/health/ready").status_code == 503
        command.upgrade(config, "head")
        assert client.get("/health/ready").status_code == 200
    engine.dispose()
