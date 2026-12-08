from datetime import UTC, datetime, timedelta
from hashlib import sha256
from pathlib import Path
from uuid import UUID

from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import update

from agentcore.artifacts.models import Artifact
from agentcore.artifacts.storage import ArtifactStore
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
            _sign_in(other, "synthetic-other")
            assert other.get(metadata_url).status_code == 404
            assert other.get(download_url).status_code == 404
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
        with database.session.begin() as db:
            assert ArtifactStore(tmp_path).purge_expired(db, limit=1) == 1
        assert not list(tmp_path.iterdir())
    database.engine.dispose()
