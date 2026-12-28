import os
import subprocess
import tarfile
from hashlib import sha256
from pathlib import Path

import pytest
import test_patterns_groups
from alembic import command
from conftest import migration_config
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import create_engine, text
from test_ai_pipeline import prepare
from tests.test_d01_access import SESSION, login
from tests.test_d01_telegram import PASSWORD, register_pending

from agentcore.artifacts.routes import ArtifactInfo
from agentcore.config import Settings
from agentcore.jobs.queue import claim
from agentcore.main import create_app
from agentcore.patterns.grouping import JOB_KIND, run_pattern_job
from agentcore.registry.seed import fixture_packages, seed_catalog


def test_restore_d01_snapshot_before_upgrading_to_m13(empty_schema, tmp_path, monkeypatch):
    pg_bin = os.environ.get("AGENTCORE_TEST_PG_BIN")
    if pg_bin is None:
        pytest.skip("Set AGENTCORE_TEST_PG_BIN to the PostgreSQL 18 client directory")
    url = empty_schema
    assert url.host in {"127.0.0.1", "::1", "localhost"}
    schema = url.query["options"].removeprefix("-csearch_path=")
    scoped_url = SecretStr(url.render_as_string(hide_password=False))
    config = migration_config(url)
    snapshot = tmp_path / "synthetic-d01.dump"
    archive = tmp_path / "synthetic-artifacts.tar.gz"
    source = tmp_path / "source"
    restored = tmp_path / "restored"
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

    command.upgrade(config, "head")
    database = register_pending(scoped_url)
    engine = create_engine(url)
    try:
        settings = Settings(
            database_url=scoped_url,
            environment="test",
            artifacts_dir=source,
            registry_fixture_mode=True,
        )
        fixtures = fixture_packages(Path(__file__).resolve().parents[1] / "tools" / "fixtures")
        seed_catalog(settings, "synthetic-owner", "synthetic-recovery", fixtures)
        app = create_app(settings)
        content = b"sku,quantity\nsynthetic-widget,42\n"

        def run_d01_analysis(db):
            # The current worker polls Evaluation Lab tables added after 0037.
            with db.session.begin() as session:
                lease = claim(session)
                assert lease is not None and lease.kind == JOB_KIND
            run_pattern_job(db, lease, settings)
            return True

        with TestClient(app) as client:
            assert login(client, "synthetic-owner", PASSWORD).status_code == 200
            with monkeypatch.context() as old_worker:
                old_worker.setattr(test_patterns_groups, "run_one", run_d01_analysis)
                prepare(client, database, project="synthetic-recovery")
            upload = client.post(
                "/api/v1/artifacts",
                content=content,
                headers={
                    "Content-Type": "text/csv",
                    "X-CSRF-Token": client.cookies["agentcore_csrf"],
                },
            )
            assert upload.status_code == 201
            metadata = ArtifactInfo.model_validate(upload.json())
            download = upload.headers["Location"] + "/content"
            cookies = dict(client.cookies)
        # Use the current API to seed compatible rows, then take a D01-schema snapshot.
        command.downgrade(config, "0037")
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
                "(SELECT value FROM settings WHERE key='telegram_registration_cursor'), "
                "(SELECT array_agg(id ORDER BY id) FROM approval_decisions), "
                "(SELECT array_agg(id ORDER BY id) FROM skill_versions), "
                "(SELECT array_agg(sha256 ORDER BY id) FROM artifacts)"
            )
            before = conn.execute(state_query).one()
            assert len(before[0]) == 2 and len(before[1]) == len(before[2]) == 1
            assert len(before[4]) == 1 and len(before[5]) == 3
            assert before[6] == [sha256(content).hexdigest()]
        run_pg("pg_dump", "--format=custom", "--no-owner", "--schema", schema, "-f", snapshot)
        with tarfile.open(archive, "w:gz") as packed:
            packed.add(source, arcname=".")
        checksums = {file: sha256(file.read_bytes()).digest() for file in (snapshot, archive)}
        with engine.begin() as conn:
            conn.execute(text(f"DROP SCHEMA {schema} CASCADE"))
        assert all(
            sha256(file.read_bytes()).digest() == digest for file, digest in checksums.items()
        )
        with tarfile.open(archive, "r:gz") as packed:
            packed.extractall(restored, filter="data")
        run_pg(
            "pg_restore", "--dbname", url.database, "--single-transaction", "--no-owner", snapshot
        )
        for revision in (
            "0037",
            "0038",
            "0039",
            "0040",
            "0041",
            "0042",
            "0043",
            "0044",
            "0045",
            "0046",
            "0047",
        ):
            command.upgrade(config, revision)
            with engine.connect() as conn:
                assert conn.scalar(text("SELECT version_num FROM alembic_version")) == revision
                assert conn.execute(state_query).one() == before
        command.check(config)
        restored_settings = Settings(database_url=scoped_url, artifacts_dir=restored)
        with TestClient(create_app(restored_settings), cookies=cookies) as client:
            assert client.get(SESSION).status_code == 200
            response = client.get(download)
            assert response.status_code == 200 and response.content == content
            assert ArtifactInfo.model_validate(client.get(upload.headers["Location"]).json()) == (
                metadata
            )
    finally:
        with engine.begin() as conn:
            conn.execute(text(f"CREATE SCHEMA IF NOT EXISTS {schema}"))
        database.engine.dispose()
        engine.dispose()
        snapshot.unlink(missing_ok=True)
        archive.unlink(missing_ok=True)
