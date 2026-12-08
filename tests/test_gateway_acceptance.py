from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from threading import Barrier
from uuid import uuid4

from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import func, select

from agentcore.config import Settings
from agentcore.db.connection import Database
from agentcore.db.models import Event
from agentcore.identity.bootstrap import bootstrap_admin
from agentcore.main import create_app

SYNTHETIC_PASSWORD = "synthetic-only fixture password"


def _register(client: TestClient, project: str, runtime: str, scopes: list[str]) -> dict:
    invitation = client.post(
        "/api/v1/admin/agent-invitations",
        json={"project_slug": project, "scopes": scopes},
        headers={"X-CSRF-Token": client.cookies["agentcore_csrf"]},
    )
    assert invitation.status_code == 201
    enrolled = client.post(
        "/api/v1/agents/enroll",
        json={
            "invitation_token": invitation.json()["token"],
            "name": f"synthetic-{runtime}",
            "runtime": runtime,
            "runtime_version": "synthetic-test",
            "capabilities": ["synthetic.telemetry"],
        },
    )
    assert enrolled.status_code == 201, enrolled.text
    return enrolled.json()


def test_two_synthetic_clients_and_concurrent_delivery(migrated_db: SecretStr) -> None:
    database = Database(migrated_db)
    bootstrap_admin(database, "synthetic-admin", SYNTHETIC_PASSWORD)
    database.engine.dispose()
    settings = Settings(database_url=migrated_db)
    with TestClient(create_app(settings)) as admin:
        assert (
            admin.post(
                "/api/v1/auth/session",
                json={"username": "synthetic-admin", "password": SYNTHETIC_PASSWORD},
                headers={"X-AgentCore-Request": "1"},
            ).status_code
            == 200
        )
        hermes = _register(admin, "alpha", "hermes", ["events:write"])
        openclaw = _register(admin, "beta", "openclaw", ["events:write"])
        search_only = _register(admin, "gamma", "other", ["tools:search"])
        assert {x["agent"]["project_slug"] for x in (hermes, openclaw, search_only)} == {
            "alpha",
            "beta",
            "gamma",
        }
        base = {
            "schema_version": 1,
            "occurred_at": datetime.now(UTC).isoformat(),
            "task_id": str(uuid4()),
        }
        started = {
            **base,
            "event_id": str(uuid4()),
            "type": "task.started",
            "payload": {"source": "manual"},
        }
        barrier = Barrier(2)

        def send_once(_: int) -> int:
            with TestClient(create_app(settings)) as client:
                barrier.wait()
                return client.post(
                    "/api/v1/events",
                    json=started,
                    headers={"Authorization": f"Bearer {hermes['key']['token']}"},
                ).status_code

        with ThreadPoolExecutor(max_workers=2) as pool:
            assert sorted(pool.map(send_once, range(2))) == [200, 201]
        with (
            TestClient(create_app(settings)) as hermes_client,
            TestClient(create_app(settings)) as openclaw_client,
        ):
            hermes_headers = {"Authorization": f"Bearer {hermes['key']['token']}"}
            openclaw_headers = {"Authorization": f"Bearer {openclaw['key']['token']}"}
            denied_headers = {"Authorization": f"Bearer {search_only['key']['token']}"}
            assert (
                hermes_client.post(
                    "/api/v1/events", json=started, headers=denied_headers
                ).status_code
                == 403
            )
            assert (
                hermes_client.get("/api/v1/admin/agents", headers=hermes_headers).status_code == 401
            )
            variants = [
                ("task.completed", {"status": "succeeded", "duration_ms": 10}),
                (
                    "script.completed",
                    {"status": "generated", "source": "manual", "language": "python"},
                ),
                ("tool.searched", {"category": "synthetic", "result_count": 0}),
                (
                    "tool.executed",
                    {"tool_id": "synthetic.tool", "version": "1.0", "status": "succeeded"},
                ),
                ("connector.error", {"code": "telemetry_unavailable"}),
            ]
            for kind, payload in variants:
                event = {**base, "event_id": str(uuid4()), "type": kind, "payload": payload}
                assert (
                    hermes_client.post(
                        "/api/v1/events", json=event, headers=hermes_headers
                    ).status_code
                    == 201
                )
            # Identical event ID is independent for another authorized project.
            assert (
                openclaw_client.post(
                    "/api/v1/events", json=started, headers=openclaw_headers
                ).status_code
                == 201
            )
            for field in ("agent_id", "project_slug"):
                forged = {
                    **started,
                    "event_id": str(uuid4()),
                    field: openclaw["agent"]["id"] if field == "agent_id" else "beta",
                }
                assert (
                    hermes_client.post(
                        "/api/v1/events", json=forged, headers=hermes_headers
                    ).status_code
                    == 422
                )
            for forbidden in ("prompt", "conversation", "raw_tool_result", "secret"):
                injected = {
                    **started,
                    "event_id": str(uuid4()),
                    "payload": {"source": "manual", forbidden: "synthetic-only"},
                }
                assert (
                    hermes_client.post(
                        "/api/v1/events", json=injected, headers=hermes_headers
                    ).status_code
                    == 422
                )
            suspicious = {
                **started,
                "event_id": str(uuid4()),
                "run_id": "sk-" + "syntheticplaceholdervalue123456789",
            }
            assert (
                hermes_client.post(
                    "/api/v1/events", json=suspicious, headers=hermes_headers
                ).status_code
                == 422
            )
            assert (
                hermes_client.post(
                    "/api/v1/events", content="x" * 17000, headers=hermes_headers
                ).status_code
                == 413
            )
            assert (
                hermes_client.post(
                    "/api/v1/agents/heartbeat", json={}, headers=hermes_headers
                ).status_code
                == 200
            )
            page = admin.get("/api/v1/admin/agents?project=alpha")
            assert page.status_code == 200 and page.json()["total"] == 1
            assert page.json()["items"][0]["last_activity_at"] is not None
            assert page.json()["items"][0]["last_heartbeat_at"] is not None
            key_page = admin.get(f"/api/v1/admin/agents/{hermes['agent']['id']}/keys")
            assert key_page.status_code == 200 and key_page.json()["total"] == 1
            assert key_page.json()["items"][0]["id"] == hermes["key"]["id"]
            assert "token" not in key_page.text and "token_hash" not in key_page.text
            key_id = hermes["key"]["id"]
            agent_id = hermes["agent"]["id"]
            assert (
                admin.delete(
                    f"/api/v1/admin/agents/{agent_id}/keys/{key_id}",
                    headers={"X-CSRF-Token": admin.cookies["agentcore_csrf"]},
                ).status_code
                == 204
            )
            assert (
                hermes_client.post(
                    "/api/v1/events",
                    json={**started, "event_id": str(uuid4())},
                    headers=hermes_headers,
                ).status_code
                == 401
            )
    database = Database(migrated_db)
    with database.session() as db:
        assert (
            db.scalar(select(func.count()).select_from(Event).where(Event.project_slug == "alpha"))
            == 6
        )
        assert (
            db.scalar(select(func.count()).select_from(Event).where(Event.project_slug == "beta"))
            == 1
        )
        assert (
            db.scalar(select(func.count()).select_from(Event).where(Event.project_slug == "gamma"))
            == 0
        )
    database.engine.dispose()
