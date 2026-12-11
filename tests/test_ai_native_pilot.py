"""Opt-in Hermes 0.21.5 acceptance run with loopback-only, prewritten responses."""

import json
import os
import socket
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from time import monotonic, sleep

import pytest
import uvicorn
from connector.common.bridge_client import BridgeClient
from connector.hermes.bridge.adapter import HermesAdapter
from connector.hermes.bridge.worker import deliver
from test_ai_bridge import connect_bridge
from test_ai_pipeline import API, draft, launch, prepare, tick
from test_ai_reviewer import synthetic_review
from test_independent_tester import synthetic_answer
from test_scripts_api import catalog as catalog


@contextmanager
def serve_app(app):
    server = uvicorn.Server(
        uvicorn.Config(app, access_log=False, lifespan="off", log_level="error")
    )
    with socket.socket() as binding:
        binding.bind(("127.0.0.1", 0))
        binding.listen()
        thread = Thread(target=server.run, kwargs={"sockets": [binding]}, daemon=True)
        thread.start()
        try:
            until = monotonic() + 5
            while not server.started and monotonic() < until:
                sleep(0.02)
            assert server.started
            yield f"http://127.0.0.1:{binding.getsockname()[1]}"
        finally:
            server.should_exit = True
            thread.join(6)


def pipeline_pilot(
    client, database, python, checkout, stop, *, text_cleanup, separate_agents, with_tester=False
):
    requests = []

    class LocalProvider(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_POST(self):
            value = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            messages = value["messages"]
            sent = json.loads(messages[-1]["content"])
            role = sent["role"]
            revised = bool(sent.get("review_findings"))
            system = "\n".join(item["content"] for item in messages if item["role"] == "system")
            requests.append(
                (
                    role,
                    len([item for item in messages if item["role"] == "user"]),
                    bool(value.get("tools")),
                    system,
                )
            )
            if role == "builder":
                result = draft(sent, changed=revised, text_cleanup=text_cleanup)
            elif role == "tester":
                assert not {"sources", "package", "review_findings"} & sent.keys()
                result = synthetic_answer(sent["package_digest"], text_cleanup=text_cleanup)
            else:
                verdict = (
                    "changes_required" if len(requests) == 2 and not text_cleanup else "passed"
                )
                result = synthetic_review(sent["package_digest"], verdict)
            message = {"role": "assistant", "content": json.dumps(result, ensure_ascii=True)}
            chunk = value.get("stream")
            response = {
                "id": "synthetic-bridge-completion",
                "created": 1,
                "model": "synthetic-bridge",
                "object": "chat.completion.chunk" if chunk else "chat.completion",
                "choices": [
                    {"index": 0, "delta" if chunk else "message": message, "finish_reason": "stop"}
                ],
                "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
            }
            encoded = json.dumps(response)
            reply = ("data: " + encoded + "\n\ndata: [DONE]\n\n" if chunk else encoded).encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream" if chunk else "application/json")
            self.send_header("Content-Length", str(len(reply)))
            self.end_headers()
            self.wfile.write(reply)

    project = "synthetic-native-cleanup" if text_cleanup else "synthetic-native-median"
    args = (
        {
            "code": "def cleanup(rows):\n    return [row.strip() for row in rows]\n",
            "description": "clean whitespace in text rows",
        }
        if text_cleanup
        else {}
    )
    _, approval = prepare(client, database, project=project, **args)
    roles = (
        ["builder"]
        if separate_agents
        else ["builder", "reviewer"] + (["tester"] if with_tester else [])
    )
    bridge = connect_bridge(client, project, roles)
    reviewer = connect_bridge(client, project, ["reviewer"]) if separate_agents else bridge
    tester = (
        connect_bridge(client, project, ["tester"]) if with_tester and separate_agents else bridge
    )
    launched = launch(client, approval)
    assert launched.status_code == 201, launched.text
    url = f"{API}/{launched.json()['id']}"
    with (
        ThreadingHTTPServer(("127.0.0.1", 0), LocalProvider) as provider,
        serve_app(client.app) as origin,
    ):
        thread = Thread(target=provider.serve_forever, daemon=True)
        thread.start()
        try:
            runtime = HermesAdapter(python, checkout, f"http://127.0.0.1:{provider.server_port}")
            sequence = [bridge, reviewer] if text_cleanup else [bridge, reviewer, bridge, reviewer]
            if with_tester:
                sequence.append(tester)
            for agent in sequence:
                binding, headers = agent
                transport = BridgeClient(origin, headers["Authorization"].split()[1], local=True)
                transport.heartbeat(binding["id"])
                if with_tester and agent is reviewer and tester is not reviewer:
                    tester_transport = BridgeClient(
                        origin, tester[1]["Authorization"].split()[1], local=True
                    )
                    tester_transport.heartbeat(tester[0]["id"])
                assert tick(client, database)
                job = transport.claim(binding["id"])
                assert job is not None, client.get(url).json()
                deliver(transport, runtime, job, stop)
        finally:
            provider.shutdown()
            thread.join(3)
    assert tick(client, database)
    run = client.get(url).json()
    assert run["status"] == (
        "awaiting_oracle_confirmation" if with_tester else "awaiting_testing"
    ), run
    observed = client.get(url + "/usage").json()
    sessions = {meter["usage"]["session_id"] for meter in observed["meters"]}
    assert len(sessions) == len(sequence) == len(requests)
    assert observed["observed_tokens"] == 15 * len(sequence)
    assert all(users == 1 and not tools for _, users, tools, _ in requests)
    assert requests[0][3] and requests[1][3] and requests[0][3] != requests[1][3]
    if with_tester:
        assert requests[-1][0] == "tester" and requests[-1][3] not in {
            requests[0][3],
            requests[1][3],
        }
        assert observed["tester_dispatched"] is True
    reviews = client.get(url + "/reviews").json()
    assert [row["verdict"] for row in reviews] == (
        ["passed"] if text_cleanup else ["changes_required", "passed"]
    )
    return {
        "pipeline_id": run["id"],
        "proposal_id": run["proposal_id"],
        "build_request_id": run["build_request_id"],
        "artifact_id": run["artifact_id"],
        "evidence_digest": run["evidence_digest"],
        "review_ids": [row["id"] for row in reviews],
        "synthetic_turns": len(sequence),
        "tokens": observed["observed_tokens"],
        "tester_tokens": next(
            (row["usage"]["total_tokens"] for row in observed["meters"] if row["role"] == "tester"),
            None,
        ),
    }


@pytest.mark.parametrize("text_cleanup,separate_agents", [(False, True), (True, False)])
def test_hermes_native_pipeline(catalog, tmp_path, text_cleanup, separate_agents):
    python = os.environ.get("AGENTCORE_NATIVE_HERMES_PYTHON")
    checkout = os.environ.get("AGENTCORE_NATIVE_HERMES_SOURCE")
    if not python or not checkout:
        pytest.skip("Point the opt-in pilot to a verified local Hermes 0.21.5 installation")
    client, database = catalog
    result = pipeline_pilot(
        client,
        database,
        Path(python),
        Path(checkout),
        tmp_path / "never-created.stop",
        text_cleanup=text_cleanup,
        separate_agents=separate_agents,
    )
    print(json.dumps(result))
