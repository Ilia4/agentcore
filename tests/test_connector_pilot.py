"""Synthetic fixture driver against real HTTP, PostgreSQL, worker and Connector IPC."""

import json
import socket
from collections import Counter
from collections.abc import Iterator
from contextlib import ExitStack, contextmanager
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path
from socketserver import TCPServer
from threading import Thread
from time import monotonic, sleep
from uuid import uuid4

import pytest
import uvicorn
from connector.common.helper import Configuration, Helper, _handler, save_credential
from connector.common.http import ConnectorError
from connector.hermes.agentcore.client import ask
from connector.hermes.observations import Binding, HermesObserver, session_snapshot
from sqlalchemy import select
from test_compute_api import compute as compute

from agentcore.db.models import Event, ModelCall
from agentcore.gateway.usage_models import SessionUsageSnapshot
from agentcore.jobs.worker import run_one
from agentcore.main import create_app

ROOT = Path(__file__).resolve().parents[1]


def wait_until(check):
    deadline = monotonic() + 8
    while not check():
        assert monotonic() < deadline
        sleep(0.025)


@contextmanager
def serve_api(settings) -> Iterator[str]:
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        server = uvicorn.Server(
            uvicorn.Config(
                create_app(settings),
                log_config=None,
                access_log=False,
            )
        )
        thread = Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
        thread.start()
        try:
            wait_until(lambda: server.started)
            yield f"http://127.0.0.1:{listener.getsockname()[1]}"
        finally:
            server.should_exit = True
            thread.join(10)
            assert not thread.is_alive()


@contextmanager
def serve_helper(helper, monkeypatch) -> Iterator[None]:
    with TCPServer(("127.0.0.1", 0), _handler(helper)) as server:
        monkeypatch.setenv("AGENTCORE_CONNECTOR_PILOT_PORT", str(server.server_address[1]))
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield
        finally:
            server.shutdown()
            thread.join(5)


def checked(operation, **data):
    response = ask(operation, data)
    assert "result" in response, response
    return response["result"]


def approval(root, code: str) -> tuple[str, str]:
    identity = str(uuid4())
    name = f"synthetic-{identity}.py"
    digest = sha256(code.encode()).hexdigest()
    (root / "staging" / name).write_bytes(code.encode())
    (root / "approvals" / f"{identity}.json").write_text(
        json.dumps(
            {
                "file": name,
                "name": "Synthetic row counter",
                "description": "Count synthetic rows",
                "sha256": digest,
                "approved_at": datetime.now(UTC).isoformat(),
                "permission": "owner_approved",
            }
        ),
        encoding="utf-8",
    )
    return identity, digest


def test_synthetic_driver_scenarios_a_through_f(compute, tmp_path, monkeypatch):
    browser, database, settings, _ = compute
    csrf = {"X-CSRF-Token": browser.cookies["agentcore_csrf"]}
    owner = browser.post(
        "/api/v1/admin/agent-invitations",
        headers=csrf,
        json={
            "project_slug": "synthetic-compute",
            "scopes": ["tools:search", "tools:execute", "scripts:submit", "events:write"],
        },
    ).json()
    config_file = tmp_path / "pilot.json"
    scopes = owner["scopes"]
    assert len(scopes) == 4
    (tmp_path / "staging").mkdir()
    (tmp_path / "approvals").mkdir()

    with ExitStack() as stack:
        network = stack.enter_context(serve_api(settings))
        config_file.write_text(
            json.dumps(
                {
                    "origin": network,
                    "synthetic_loopback_port": 17984,
                    "collection_mode": "manual",
                    "telemetry_enabled": True,
                }
            ),
            encoding="utf-8",
        )
        helper = Helper(Configuration.load(config_file))
        registration = helper.client.enroll(
            owner["token"],
            name="Synthetic fixture adapter",
            runtime="hermes",
            runtime_version="synthetic",
            save_key=lambda key: save_credential(helper.config.credential, key),
        )
        helper.start_buffer(registration["agent"]["id"])
        stack.enter_context(serve_helper(helper, monkeypatch))
        assert checked("get_agent_info")["project_slug"] == "synthetic-compute"
        helper.client.heartbeat(
            {
                "connector_version": "0.1.0",
                "collection_mode": "manual",
                "telemetry_enabled": True,
            }
        )
        agent_id = registration["agent"]["id"]
        observed = browser.get(f"/api/v1/admin/agents/{agent_id}/monitoring").json()
        assert observed["reported_at"] and observed["collection_mode"] == "manual"

        # A: exact search, SHA, execute and poll the real worker outcome.
        [hit] = checked("search_tools", query="aggregate_table", top_k=1)["items"]
        assert {"input_schema", "output_schema", "example"}.isdisjoint(hit)
        tool = checked("get_tool_version", tool_id=hit["id"], version=hit["version"])
        assert tool["digest"] == hit["package_digest"]
        task = uuid4()
        request = {
            "tool_id": hit["id"],
            "version": hit["version"],
            "task_id": str(task),
            "idempotency_key": str(uuid4()),
            "expected_digest": tool["digest"],
            "parameters": {
                "rows": [{"zone": "A", "quantity": 2}, {"zone": "A", "quantity": 3}],
                "value_column": "quantity",
                "group_by": ["zone"],
                "operation": "sum",
            },
        }
        receipt = checked("execute_tool", **request)
        replay = checked("execute_tool", **request)
        assert replay == receipt and receipt["status"] == "queued"
        mismatch = ask(
            "execute_tool",
            {**request, "expected_digest": "0" * 64, "idempotency_key": str(uuid4())},
        )
        assert mismatch["error"] == {"code": "integrity_failed", "status": 409}
        assert run_one(database, settings)
        result = checked("get_execution", execution_id=receipt["execution_id"])
        assert result["result"] == {
            "groups": [{"keys": {"zone": "A"}, "value": "5.00", "count": 2}]
        }
        another = checked(
            "execute_tool",
            **{
                **request,
                "task_id": str(uuid4()),
                "idempotency_key": str(uuid4()),
                "parameters": {
                    **request["parameters"],
                    "rows": [{"zone": "B", "quantity": 7}, {"zone": "B", "quantity": 11}],
                },
            },
        )
        assert another["execution_id"] != receipt["execution_id"]
        assert run_one(database, settings)
        next_result = checked("get_execution", execution_id=another["execution_id"])
        assert next_result["result"] == {
            "groups": [{"keys": {"zone": "B"}, "value": "18.00", "count": 2}]
        }
        print(
            json.dumps(
                {
                    "synthetic": True,
                    "tool": "aggregate_table",
                    "version": hit["version"],
                    "digest": tool["digest"],
                    "execution_ids": [receipt["execution_id"], another["execution_id"]],
                }
            )
        )

        # B and D: select one approved fixture. Do not execute it.
        assert checked("search_tools", query="orbital graph colouring")["items"] == []
        allowed, digest = approval(tmp_path, "def count_rows(rows):\n    return len(rows)\n")
        accepted = checked("submit_script", approval_ref=allowed)
        assert checked("submit_script", approval_ref=allowed) == accepted
        row = browser.get("/api/v1/scripts/" + accepted["script_id"]).json()
        assert row["sha256"] == digest and row["review_status"] == "passed"
        forbidden, _ = approval(tmp_path, 'password = "synthetic-blocked-marker"\n')
        assert ask("submit_script", {"approval_ref": forbidden}) == {
            "error": {"code": "script_blocked", "status": None},
        }
        assert browser.get("/api/v1/scripts").json()["total"] == 1

        # E: typed metadata over the same local IPC. No full response leaves the adapter.
        observer = HermesObserver(
            lambda event: checked("report_observation", **event),
            lambda *_: Binding(task, "result_processing"),
        )
        now = datetime.now(UTC)
        native = {
            "session_id": "synthetic-session",
            "turn_id": "synthetic-turn",
            "api_request_id": "probe-1",
            "ended_at": now.timestamp(),
            "provider": "synthetic",
            "model": "synthetic",
            "assistant_message": {"content": "synthetic-private"},
            "usage": {"prompt_tokens": 10, "output_tokens": 4, "total_tokens": 14},
        }
        observer.post(**native)
        observer.post(**native)
        observer.post(**{**native, "api_request_id": "probe-2", "usage": None})
        snapshot = session_snapshot(
            session_id="synthetic-session",
            generation=0,
            sequence=0,
            captured_at=now,
            counts={"total_tokens": 20},
        )
        checked("report_observation", **snapshot)
        checked("report_observation", **snapshot)
        assert helper.outbox is not None
        for _ in range(7):
            assert helper.outbox.drain_one(helper.client.report_event) == "delivered"
        assert helper.outbox.drain_one(helper.client.report_event) == "empty"
        with database.session() as db:
            calls = db.scalars(select(ModelCall)).all()
            assert sorted(c.total_tokens for c in calls if c.total_tokens is not None) == [14]
            assert len(calls) == 2 and all(str(c.task_id) == str(task) for c in calls)
            [record] = db.scalars(select(SessionUsageSnapshot)).all()
            assert record.payload["total_tokens"] == 20 and record.task_id is None
            events = db.scalars(select(Event)).all()
            counts = Counter(row.event_type for row in events)
            assert counts["tool.searched"] == counts["tool.executed"] == 2
            assert not any("synthetic-private" in json.dumps(row.payload) for row in events)

        # A second credential with search-only scope proves separation before revocation.
        limited = browser.post(
            "/api/v1/admin/agent-invitations",
            headers=csrf,
            json={
                "project_slug": "synthetic-compute",
                "scopes": ["tools:search"],
            },
        ).json()
        keys = []
        helper.client.enroll(
            limited["token"], name="Synthetic restricted", runtime="hermes", save_key=keys.append
        )
        with pytest.raises(ConnectorError) as declined:
            helper.make_client(keys[0]).execute_tool(**request)
        assert declined.value.status == 403

    # C: the loopback API is shut down, with the helper still able to report a safe fallback.
    with serve_helper(helper, monkeypatch):
        assert (
            ask("search_tools", {"query": "aggregate_table"})["error"]["code"] == "api_unavailable"
        )

    # F: use the same installed credential against the restarted synthetic Gateway.
    with serve_api(settings) as restarted:
        config_file.write_text(
            json.dumps(
                {
                    "origin": restarted,
                    "synthetic_loopback_port": 17984,
                }
            ),
            encoding="utf-8",
        )
        restarted_helper = Helper(Configuration.load(config_file))
        revoke = (
            f"/api/v1/admin/agents/{registration['agent']['id']}/keys/{registration['key']['id']}"
        )
        assert browser.delete(revoke, headers=csrf).status_code == 204
        with serve_helper(restarted_helper, monkeypatch):
            assert ask("search_tools", {"query": "aggregate_table"})["error"]["status"] == 401

    skill = tmp_path / "profile" / "skills" / "agentcore" / "SKILL.md"
    skill.parent.mkdir(parents=True)
    skill.write_bytes((ROOT / "connector/hermes/agentcore/SKILL.md").read_bytes())
    assert skill.exists()
    skill.unlink()
    assert not list((tmp_path / "profile" / "skills").rglob("SKILL.md"))
