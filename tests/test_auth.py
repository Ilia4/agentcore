from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Annotated

import pytest
from fastapi import Depends
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import select, update

from agentcore.artifacts.cleanup import main as run_cleanup
from agentcore.config import Settings
from agentcore.db.connection import Database
from agentcore.db.models import AuditLog
from agentcore.identity.bootstrap import bootstrap_admin
from agentcore.identity.models import UiSession, User
from agentcore.identity.passwords import password_hasher
from agentcore.identity.sessions import CSRF_COOKIE, SESSION_COOKIE, Principal, require_roles
from agentcore.jobs.healthcheck import healthy
from agentcore.main import create_app

SYNTHETIC_PASSWORD = "synthetic-only fixture password"
SESSION_URL = "/api/v1/auth/session"


def test_bootstrap_cookie_csrf_and_logout(migrated_db: SecretStr) -> None:
    database = Database(migrated_db)
    bootstrap_admin(database, "synthetic-admin", SYNTHETIC_PASSWORD)
    with pytest.raises(ValueError, match="already exists"):
        bootstrap_admin(database, "synthetic-another", SYNTHETIC_PASSWORD)
    with database.session() as db:
        assert db.scalar(select(AuditLog.action)) == "identity.admin_bootstrapped"
        assert db.scalar(select(User.password_hash)).startswith("$argon2id$")
    database.engine.dispose()

    app = create_app(Settings(database_url=migrated_db, environment="production"))
    credentials = {"username": "synthetic-admin", "password": SYNTHETIC_PASSWORD}
    with TestClient(app, base_url="https://testserver") as client:
        for path in ("/docs", "/redoc", "/openapi.json"):
            assert client.get(path).status_code == 404
        assert client.get(SESSION_URL).status_code == 401
        assert client.post(SESSION_URL, json=credentials).status_code == 403
        response = client.post(SESSION_URL, json=credentials, headers={"X-AgentCore-Request": "1"})
        assert response.status_code == 200
        assert response.json()["role"] == "admin"
        cookie = response.headers.get_list("set-cookie")[0]
        assert "HttpOnly" in cookie and "Secure" in cookie and "SameSite=strict" in cookie
        assert client.get(SESSION_URL).json()["username"] == "synthetic-admin"
        assert client.delete(SESSION_URL).status_code == 403
        session_token = client.cookies.get(SESSION_COOKIE)
        csrf = client.cookies.get(CSRF_COOKIE)
        result = client.delete(SESSION_URL, headers={"X-CSRF-Token": csrf})
        assert result.status_code == 204 and result.content == b""
        assert (
            client.get(
                SESSION_URL, headers={"Cookie": f"{SESSION_COOKIE}={session_token}"}
            ).status_code
            == 401
        )


def test_role_and_session_expiry(
    migrated_db: SecretStr, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    database = Database(migrated_db)
    with database.session.begin() as db:
        db.add(
            User(
                username="synthetic-viewer",
                password_hash=password_hasher.hash(SYNTHETIC_PASSWORD),
                role_name="viewer",
            )
        )

    app = create_app(Settings(database_url=migrated_db, environment="test"))

    @app.get("/synthetic-admin-only")
    def restricted(principal: Annotated[Principal, Depends(require_roles("admin"))]) -> str:
        return principal.user.username

    headers = {"X-AgentCore-Request": "1"}
    with TestClient(app) as client:
        assert client.get("/synthetic-admin-only").status_code == 401
        invalid = client.post(
            SESSION_URL, json={"username": "synthetic-viewer", "password": "bad"}, headers=headers
        )
        assert invalid.status_code == 401
        assert (
            client.post(
                SESSION_URL,
                json={"username": "synthetic-viewer", "password": SYNTHETIC_PASSWORD},
                headers=headers,
            ).status_code
            == 200
        )
        assert client.get("/synthetic-admin-only").status_code == 403
        with database.session.begin() as db:
            db.execute(
                update(UiSession).values(expires_at=datetime.now(UTC) - timedelta(seconds=1))
            )
        assert client.get(SESSION_URL).status_code == 401
    monkeypatch.setenv("AGENTCORE_DATABASE_URL", migrated_db.get_secret_value())
    assert healthy()
    monkeypatch.setenv("AGENTCORE_ARTIFACTS_DIR", str(tmp_path))
    monkeypatch.setattr("sys.argv", ["cleanup"])
    run_cleanup()
    with database.session() as db:
        assert db.scalars(select(UiSession)).all() == []
    database.engine.dispose()
    monkeypatch.delenv("AGENTCORE_DATABASE_URL")
    assert not healthy()
