import os
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import text, update

from agentcore.artifacts.models import Artifact
from agentcore.artifacts.storage import ArtifactStore, lock_upload
from agentcore.config import Settings
from agentcore.db.connection import Database
from agentcore.identity.models import User
from agentcore.identity.passwords import password_hasher
from agentcore.identity.sessions import CSRF_COOKIE
from agentcore.main import create_app

URL = "/api/v1/artifacts"
SYNTHETIC_PASSWORD = "synthetic-only artifact fixture"


def _sign_in(client: TestClient, username: str) -> dict[str, str]:
    result = client.post(
        "/api/v1/auth/session",
        headers={"X-AgentCore-Request": "1"},
        json={"username": username, "password": SYNTHETIC_PASSWORD},
    )
    assert result.status_code == 200
    csrf = client.cookies.get(CSRF_COOKIE)
    assert csrf is not None
    return {"X-CSRF-Token": csrf, "Content-Type": "text/csv"}


def test_artifact_limits_owner_and_retention(migrated_db: SecretStr, tmp_path: Path) -> None:
    database = Database(migrated_db)
    with database.session.begin() as db:
        for user, role in (
            ("synthetic-owner", "reviewer"),
            ("synthetic-other", "admin"),
            ("synthetic-viewer", "viewer"),
        ):
            db.add(
                User(
                    username=user,
                    role_name=role,
                    password_hash=password_hasher.hash(SYNTHETIC_PASSWORD),
                )
            )
    app = create_app(
        Settings(
            database_url=migrated_db,
            environment="test",
            artifacts_dir=tmp_path,
            artifact_max_bytes=16,
        )
    )
    content = b"sku,qty\nA,2\n"
    with TestClient(app) as owner:
        assert owner.post(URL, content=content).status_code == 401
        headers = _sign_in(owner, "synthetic-owner")
        assert owner.post(URL, content=content).status_code == 403
        assert owner.post(URL, content=b"x" * 17, headers=headers).status_code == 413
        streamed = owner.post(URL, content=iter((b"x" * 9, b"y" * 9)), headers=headers)
        assert streamed.status_code == 413
        assert not list(tmp_path.iterdir())
        response = owner.post(URL, content=content, headers=headers)
        assert response.status_code == 201
        metadata = response.json()
        artifact_id = UUID(metadata["id"])
        assert metadata["sha256"] == sha256(content).hexdigest()
        assert metadata["size_bytes"] == len(content)
        metadata_url = response.headers["Location"]
        download_url = f"{metadata_url}/content"
        downloaded = owner.get(download_url)
        assert downloaded.content == content
        assert "attachment" in downloaded.headers["Content-Disposition"]
        assert owner.get(f"{URL}/not-a-uuid").status_code == 422
        with TestClient(app) as other:
            other_headers = _sign_in(other, "synthetic-other")
            assert other.get(metadata_url).status_code == 404
            assert other.get(download_url).status_code == 404
            assert other.delete(metadata_url, headers=other_headers).status_code == 404
        with TestClient(app) as viewer:
            viewer_headers = _sign_in(viewer, "synthetic-viewer")
            assert viewer.post(URL, content=content, headers=viewer_headers).status_code == 403

        with database.session.begin() as db:
            db.execute(
                update(Artifact)
                .where(Artifact.id == artifact_id)
                .values(expires_at=datetime.now(UTC) - timedelta(seconds=1))
            )
        assert owner.get(download_url).status_code == 404
        assert owner.delete(metadata_url).status_code == 403
        with database.session.begin() as db:
            db.execute(
                text("CREATE TABLE synthetic_ref (artifact_id uuid REFERENCES artifacts(id))")
            )
            db.execute(text("INSERT INTO synthetic_ref VALUES (:id)"), {"id": artifact_id})
            assert ArtifactStore(tmp_path).purge_expired(db, limit=1) == 0
        assert owner.delete(metadata_url, headers=headers).status_code == 409
        with database.session.begin() as db:
            db.execute(text("DELETE FROM synthetic_ref"))
        assert owner.delete(metadata_url, headers=headers).status_code == 204
        with database.session.begin() as db:
            assert ArtifactStore(tmp_path).purge_expired(db, limit=1) == 0
        assert list(tmp_path.iterdir())
        old = (datetime.now(UTC) - timedelta(hours=2)).timestamp()
        os.utime(ArtifactStore(tmp_path).path(artifact_id), (old, old))
        with database.session() as db:
            assert ArtifactStore(tmp_path).reconcile(db, grace_hours=1, limit=1) == 1
        assert not list(tmp_path.iterdir())
    database.engine.dispose()


@pytest.mark.parametrize("committed", [False, True])
def test_reconcile_commit_failure_and_active_upload(migrated_db, tmp_path, monkeypatch, committed):
    database = Database(migrated_db)
    store = ArtifactStore(tmp_path)
    with database.session.begin() as db:
        owner = User(username="synthetic-owner", password_hash="fixture-only", role_name="reviewer")
        db.add(owner)
    artifact_id = uuid4()
    now = datetime.now(UTC)
    old = (now - timedelta(hours=2)).timestamp()
    temporary = tmp_path / f".upload-{artifact_id.hex}-fixture"
    temporary.write_bytes(b"synthetic content")
    os.utime(temporary, (old, old))
    with database.session() as db:
        lock_upload(db, artifact_id)
        with database.session() as cleanup:
            assert store.reconcile(cleanup, grace_hours=1, limit=10) == 0
        real_commit = db.commit

        def disconnected():
            if committed:
                real_commit()
            raise ConnectionError("synthetic commit acknowledgement lost")

        with monkeypatch.context() as patch:
            patch.setattr(db, "commit", disconnected)
            with pytest.raises(ConnectionError):
                store.publish(
                    db,
                    Artifact(
                        id=artifact_id,
                        owner_id=owner.id,
                        expires_at=now + timedelta(days=1),
                        sha256=sha256(b"synthetic content").hexdigest(),
                        size_bytes=17,
                        content_type="text/plain",
                    ),
                    temporary,
                )
    assert store.path(artifact_id).exists()
    with database.session() as cleanup:
        assert store.reconcile(cleanup, grace_hours=1, limit=10) == (0 if committed else 1)
        assert store.reconcile(cleanup, grace_hours=1, limit=10) == 0
        assert store.path(artifact_id).exists() is committed
        abandoned = tmp_path / f".upload-{uuid4().hex}-fixture"
        abandoned.write_bytes(b"temporary fixture")
        os.utime(abandoned, (old, old))
        assert store.reconcile(cleanup, grace_hours=1, limit=10) == 1
        assert not abandoned.exists()
        if committed:
            store.path(artifact_id).write_bytes(b"x" * 17)
            inspection = store.inspect(cleanup, limit=10, offset=0, verify_digest=True)
            assert inspection["corrupt_file_ids"] == [str(artifact_id)]
            store.path(artifact_id).unlink()
            inspection = store.inspect(cleanup, limit=10, offset=0, verify_digest=True)
            assert inspection["missing_file_ids"] == [str(artifact_id)]
    database.engine.dispose()
