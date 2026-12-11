import os
import subprocess
from pathlib import Path

import pytest
from alembic import command
from conftest import migration_config
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import create_engine, text
from tests.test_d01_access import SESSION, login
from tests.test_d01_telegram import PASSWORD, register_pending

from agentcore.config import Settings
from agentcore.main import create_app


def test_restore_d01_snapshot_before_upgrading_to_m13(empty_schema, tmp_path):
    pg_bin = os.environ.get("AGENTCORE_TEST_PG_BIN")
    if pg_bin is None:
        pytest.skip("Set AGENTCORE_TEST_PG_BIN to the PostgreSQL 18 client directory")
    url = empty_schema
    assert url.host in {"127.0.0.1", "::1", "localhost"}
    schema = url.query["options"].removeprefix("-csearch_path=")
    scoped_url = SecretStr(url.render_as_string(hide_password=False))
    config = migration_config(url)
    snapshot = tmp_path / "synthetic-d01.dump"
    env = {
        **{key: value for key, value in os.environ.items() if not key.startswith("PG")},
        "PGHOST": url.host,
        "PGPORT": str(url.port or 5432),
        "PGUSER": url.username,
        "PGDATABASE": url.database,
        "PGPASSWORD": url.password or "",
        "PGCONNECT_TIMEOUT": "5",
    }

    def run_pg(name, *args):
        executable = Path(pg_bin) / (name + (".exe" if os.name == "nt" else ""))
        subprocess.run(
            [str(executable), "--no-password", *map(str, args)],
            env=env,
            check=True,
            capture_output=True,
            timeout=30,
        )

    command.upgrade(config, "0037")
    database = register_pending(scoped_url)
    database.engine.dispose()
    engine = create_engine(url)
    try:
        app = create_app(Settings(database_url=scoped_url))
        with TestClient(app) as client:
            assert login(client, "synthetic-owner", PASSWORD).status_code == 200
            cookies = dict(client.cookies)
        with engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO settings (key, value) VALUES "
                    "('telegram_registration_cursor', "
                    '\'{"offset": 101, "received_at": "2026-01-01T00:00:00+00:00"}\')'
                )
            )
            state_query = text(
                "SELECT (SELECT array_agg(id ORDER BY username) FROM users), "
                "(SELECT array_agg(token_hash ORDER BY token_hash) FROM ui_sessions), "
                "(SELECT array_agg(user_id ORDER BY user_id) FROM registration_notices), "
                "(SELECT value FROM settings WHERE key='telegram_registration_cursor')"
            )
            before = conn.execute(state_query).one()
            assert len(before[0]) == 2 and len(before[1]) == len(before[2]) == 1
        run_pg("pg_dump", "--format=custom", "--no-owner", "--schema", schema, "-f", snapshot)
        with engine.begin() as conn:
            conn.execute(text(f"DROP SCHEMA {schema} CASCADE"))
        run_pg(
            "pg_restore", "--dbname", url.database, "--single-transaction", "--no-owner", snapshot
        )
        for revision in ("0037", "0038", "0039"):
            command.upgrade(config, revision)
            with engine.connect() as conn:
                assert conn.scalar(text("SELECT version_num FROM alembic_version")) == revision
                assert conn.execute(state_query).one() == before
        command.check(config)
        with TestClient(create_app(Settings(database_url=scoped_url)), cookies=cookies) as client:
            assert client.get(SESSION).status_code == 200
    finally:
        with engine.begin() as conn:
            conn.execute(text(f"CREATE SCHEMA IF NOT EXISTS {schema}"))
        engine.dispose()
        snapshot.unlink(missing_ok=True)
