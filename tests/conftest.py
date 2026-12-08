import os
from collections.abc import Iterator
from pathlib import Path
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from pydantic import SecretStr
from sqlalchemy import create_engine, text
from sqlalchemy.engine import URL

from agentcore.db.connection import postgres_url

ROOT = Path(__file__).resolve().parents[1]


def migration_config(url: URL) -> Config:
    config = Config(str(ROOT / "alembic.ini"))
    config.attributes["database_url"] = url
    return config


@pytest.fixture
def empty_schema() -> Iterator[URL]:
    configured = os.environ.get("AGENTCORE_TEST_DATABASE_URL")
    if not configured:
        pytest.skip("Set AGENTCORE_TEST_DATABASE_URL to use a real PostgreSQL test database")
    url = postgres_url(SecretStr(configured))
    if url.database is None or not url.database.endswith("_test"):
        pytest.fail("Use a dedicated PostgreSQL database with a name ending in _test")

    schema = f"synthetic_test_{uuid4().hex}"
    engine = create_engine(url)
    with engine.begin() as conn:
        conn.execute(text(f"CREATE SCHEMA {schema}"))
    try:
        yield url.update_query_dict({"options": f"-csearch_path={schema}"})
    finally:
        with engine.begin() as conn:
            conn.execute(text(f"DROP SCHEMA {schema} CASCADE"))
        engine.dispose()


@pytest.fixture
def migrated_db(empty_schema: URL) -> SecretStr:
    command.upgrade(migration_config(empty_schema), "head")
    return SecretStr(empty_schema.render_as_string(hide_password=False))
