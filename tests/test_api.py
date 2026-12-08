import json
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from agentcore.config import Settings
from agentcore.main import create_app


def test_health_and_version() -> None:
    with TestClient(create_app(Settings(environment="test", database_url=None))) as client:
        assert client.get("/health/live").json() == {"status": "live"}
        response = client.get("/health/ready")
        assert response.status_code == 503
        assert response.json()["code"] == "not_ready"
        assert client.get("/api/v1").json() == {"service": "AgentCore", "api_version": "v1"}


def test_readiness_with_synthetic_probe() -> None:
    settings = Settings(environment="test", database_url=None)
    with TestClient(create_app(settings, is_ready=lambda: True)) as client:
        assert client.get("/health/ready").json() == {"status": "ready"}


def test_errors_and_logs_exclude_request_data(capsys: pytest.CaptureFixture[str]) -> None:
    app = create_app(Settings(environment="test", database_url=None))

    @app.post("/fixture/{item_id}")
    def fixture_route(item_id: int) -> None:
        raise RuntimeError(f"synthetic-sensitive-error-{item_id}")

    with TestClient(app) as client:
        missing = client.get("/synthetic-sensitive-path?code=synthetic-sensitive-query")
        invalid = client.post("/fixture/synthetic-sensitive-path")
        failing = client.post(
            "/fixture/1",
            json={"value": "synthetic-sensitive-body"},
            headers={"Authorization": "synthetic-sensitive-header", "X-Request-ID": "external"},
        )
        disallowed = client.get("/fixture/1")

    ids = set()
    for response, status, code in [
        (missing, 404, "not_found"),
        (invalid, 422, "validation_error"),
        (failing, 500, "internal_error"),
        (disallowed, 405, "method_not_allowed"),
    ]:
        assert response.status_code == status
        assert response.json()["code"] == code
        request_id = response.headers["X-Request-ID"]
        assert str(UUID(request_id)) == response.json()["request_id"]
        ids.add(request_id)
        assert "synthetic-sensitive" not in response.text

    output = capsys.readouterr().err
    assert "synthetic-sensitive" not in output
    events = [json.loads(line) for line in output.splitlines()]
    assert len(events) == 4
    assert ids == {event["request_id"] for event in events}
    assert events[0]["route"] is None
    assert events[1]["route"] == "/fixture/{item_id}"


def test_environment_config(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AGENTCORE_ENVIRONMENT", "test")
    monkeypatch.setenv("AGENTCORE_DATABASE_URL", "")
    assert Settings().environment == "test"
    assert Settings().database_url is None

    monkeypatch.setenv("AGENTCORE_LOG_LEVEL", "verbose")
    with pytest.raises(ValidationError):
        Settings()
