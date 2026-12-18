import json
from collections.abc import Iterator
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from uuid import uuid4

import pytest
from connector.common import api_client
from connector.common.api_client import AgentCoreClient
from connector.common.contracts import extract_contracts
from connector.common.http import MAX_RESPONSE, ConnectorError, Endpoint, exchange
from test_compute_api import compute as compute
from test_scripts_api import event, submission

from agentcore.jobs.worker import run_one

ROOT = Path(__file__).resolve().parents[1]
TOKEN = "S" * 43


def test_sdk_snapshot_tracks_the_server_contract():
    expected = json.loads((ROOT / "docs" / "openapi-m06.json").read_text(encoding="utf-8"))
    exchange = json.loads((ROOT / "docs/openapi-m15.json").read_text(encoding="utf-8"))
    expected["paths"].update(exchange["paths"])
    expected["components"]["schemas"].update(exchange["components"]["schemas"])
    actual = json.loads((ROOT / "connector/common/api-contracts.json").read_text(encoding="utf-8"))
    assert actual == extract_contracts(expected)


@pytest.mark.parametrize(
    "endpoint",
    [
        "http://example.test",
        "http://localhost",
        "https://example.test/path",
        "https://synthetic-user@example.test",
        "https://example.test#fragment",
        "https://example.test\n",
        "https://example.test:0",
    ],
)
def test_bad_endpoint_cannot_receive_credentials(endpoint):
    with pytest.raises(ConnectorError):
        Endpoint.parse(endpoint, allow_local_http=True)


@contextmanager
def http_fixture(reply) -> Iterator[tuple[str, list]]:
    received = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            self.serve()

        def do_POST(self):
            self.serve()

        def serve(self):
            body = self.rfile.read(int(self.headers.get("Content-Length", "0")))
            received.append((self.command, self.path, self.headers.get("Authorization"), body))
            status, content, headers = reply(len(received), self.path)
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(content)))
            for key, value in headers.items():
                self.send_header(key, value)
            self.end_headers()
            try:
                self.wfile.write(content)
            except OSError:
                pass

        def log_message(self, *_):
            pass

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        server.daemon_threads = True
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}", received
        finally:
            server.shutdown()
            thread.join(3)


@pytest.mark.parametrize(
    ("status", "data", "headers", "code"),
    [
        (307, b"{}", {"Location": "https://other.invalid"}, "redirect_blocked"),
        (200, b"X" * (MAX_RESPONSE + 1), {}, "response_too_large"),
        (200, b'{"value":1,"value":2}', {}, "invalid_response"),
        (200, b'{"value":1e9999}', {}, "invalid_response"),
        (
            401,
            b'{"code":"invalid_agent_key","message":"synthetic-sensitive-text"}',
            {},
            "invalid_agent_key",
        ),
    ],
)
def test_http_rejects_bad_wire_safely(status, data, headers, code):
    with http_fixture(lambda *_: (status, data, headers)) as (origin, calls):
        with pytest.raises(ConnectorError, match=code) as error:
            exchange(Endpoint.parse(origin, allow_local_http=True), "GET", "/test", None, TOKEN, 2)
        assert len(calls) == 1
        assert "synthetic-sensitive-text" not in str(error.value)
        assert TOKEN not in str(error.value)


def test_retries_reuse_identical_envelope_and_service_check_has_no_key():
    event_id = str(uuid4())
    data = event("tool.searched", {"category": "tables", "result_count": 1})
    data["event_id"] = event_id

    def reply(index, path):
        if path == "/api/v1":
            return 200, b'{"service":"AgentCore","api_version":"v1"}', {}
        if index == 2:
            return 503, b"{}", {}
        return (
            200,
            json.dumps(
                {
                    "event_id": event_id,
                    "duplicate": True,
                    "id": str(uuid4()),
                    "received_at": data["occurred_at"],
                }
            ).encode(),
            {},
        )

    with http_fixture(reply) as (origin, calls):
        sdk = AgentCoreClient(origin, allow_local_http=True, key=lambda: TOKEN)
        assert sdk.report_event(data)["duplicate"]
        assert calls[0][2] is None
        assert calls[1] == calls[2]
        assert calls[1][2] == f"Bearer {TOKEN}"


def test_enroll_does_not_retry_lost_receipt_and_reports_incompatible_api():
    def reply(_, path):
        if path == "/api/v1":
            return 200, b'{"service":"AgentCore","api_version":"v1"}', {}
        return 503, b"{}", {}

    with http_fixture(reply) as (origin, calls):
        sdk = AgentCoreClient(origin, allow_local_http=True)
        with pytest.raises(ConnectorError) as error:
            sdk.enroll(TOKEN, name="Synthetic only", runtime="hermes", save_key=lambda _: None)
        assert error.value.status == 503
        assert len(calls) == 2
        assert all(call[2] is None for call in calls)
    with http_fixture(lambda *_: (200, b'{"service":"AgentCore","api_version":"v2"}', {})) as (
        origin,
        calls,
    ):
        sdk = AgentCoreClient(origin, allow_local_http=True, key=lambda: TOKEN)
        with pytest.raises(ConnectorError, match="incompatible_api"):
            sdk.get_agent_info()
        assert len(calls) == 1


def test_every_sdk_operation_against_real_gateway_contract(compute, monkeypatch):
    browser, database, settings, _ = compute

    def send(_, method, path, body, key, timeout):
        headers = {"Authorization": f"Bearer {key}"} if key else {}
        response = browser.request(
            method, path, headers=headers, json=json.loads(body) if body else None
        )
        result = response.json()
        if response.status_code >= 400:
            raise ConnectorError(result["code"], status=response.status_code)
        return response.status_code, result

    monkeypatch.setattr(api_client, "exchange", send)
    csrf = {"X-CSRF-Token": browser.cookies["agentcore_csrf"]}
    invitation = browser.post(
        "/api/v1/admin/agent-invitations",
        headers=csrf,
        json={
            "project_slug": "synthetic-compute",
            "scopes": ["tools:search", "tools:execute", "events:write", "scripts:submit"],
        },
    ).json()
    credentials = []
    sdk = AgentCoreClient("https://agentcore.example", key=lambda: next(iter(credentials), None))
    enrollment = sdk.enroll(
        invitation["token"],
        name="Synthetic SDK",
        runtime="hermes",
        save_key=credentials.append,
        runtime_version="synthetic",
    )
    assert len(credentials) == 1 and credentials[0] not in json.dumps(enrollment)
    assert sdk.get_agent_info()["id"] == enrollment["agent"]["id"]
    assert sdk.heartbeat()["last_heartbeat_at"]
    [hit] = sdk.search_tools("aggregate_table", top_k=1)["items"]
    exact = sdk.get_tool_version(hit["id"], hit["version"])
    assert exact["digest"] == hit["package_digest"]
    args = {
        "task_id": str(uuid4()),
        "idempotency_key": str(uuid4()),
        "parameters": hit["example"]["input"],
        "expected_digest": exact["digest"],
    }
    receipt = sdk.execute_tool(hit["id"], exact["version"], **args)
    assert receipt["status"] == "queued"
    assert sdk.execute_tool(hit["id"], exact["version"], **args) == receipt
    assert run_one(database, settings)
    assert sdk.get_execution(receipt["execution_id"])["result"] == hit["example"]["output"]
    pending = sdk.execute_tool(
        hit["id"], exact["version"], **{**args, "idempotency_key": str(uuid4())}
    )
    assert sdk.cancel_execution(pending["execution_id"])["status"] == "cancelled"
    started = event("task.started", {"source": "manual"}, task_id=args["task_id"])
    assert not sdk.report_event(started)["duplicate"]
    assert sdk.report_event(started)["duplicate"]
    saved = sdk.submit_script(submission())
    assert saved["review_status"] == "passed"
    usage = {"usage_source": "synthetic", "usage_status": "unknown", "total_tokens": None}
    reported = event(
        "model.usage",
        {
            **usage,
            "model": "synthetic",
            "provider": "synthetic",
            "model_call_id": "sdk-call",
        },
        task_id=args["task_id"],
    )
    assert sdk.report_usage(reported)["usage_duplicate"] is False
    snapshot = event(
        "model.session_usage",
        {
            **usage,
            "session_id": "sdk-session",
            "generation": 0,
            "snapshot_sequence": 1,
        },
    )
    assert sdk.report_session_usage(snapshot)["usage_duplicate"] is False
    revoke = f"/api/v1/admin/agents/{enrollment['agent']['id']}/keys/{enrollment['key']['id']}"
    assert browser.delete(revoke, headers=csrf).status_code == 204
    with pytest.raises(ConnectorError, match="invalid_agent_key"):
        sdk.get_agent_info()
