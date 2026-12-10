import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from socketserver import ThreadingTCPServer
from threading import Thread
from uuid import UUID

import pytest
from connector.common.helper import Configuration, Helper, _handler, save_credential
from connector.hermes.bridge.adapter import HermesAdapter
from fastapi.testclient import TestClient
from sqlalchemy import select
from tests.evaluation_benchmarks import packs
from tests.test_ai_native_pilot import serve_app
from tests.test_evaluation_acceptance import reference
from tests.test_evaluation_registry import API, PASSWORD, authenticate

from agentcore.analytics.economics import EvaluationPair, comparable
from agentcore.analytics.models import EconomicMeasurement
from agentcore.compute.models import ToolExecution
from agentcore.config import Settings
from agentcore.db.connection import Database
from agentcore.evaluation.adapters import HermesEvaluationAdapter
from agentcore.identity.bootstrap import bootstrap_admin
from agentcore.jobs.worker import run_one
from agentcore.main import create_app
from agentcore.registry.seed import fixture_packages, seed_catalog


def test_native_hermes_b_executes_with_the_real_pinned_connector(migrated_db, tmp_path):
    python, source = (
        os.environ.get(f"AGENTCORE_NATIVE_HERMES_{name}") for name in ("PYTHON", "SOURCE")
    )
    if not python or not source:
        pytest.skip("Set paths to the verified local Hermes 0.21.5 synthetic profile")
    database = Database(migrated_db)
    settings = Settings(
        database_url=migrated_db,
        environment="test",
        ai_synthetic_mode=True,
        registry_fixture_mode=True,
        execution_mode="trusted_fixture",
    )
    username, project = "synthetic-native-evaluator", "synthetic-native-evaluation"
    bootstrap_admin(database, username, PASSWORD)
    fixtures = fixture_packages(Path(__file__).resolve().parents[1] / "tools" / "fixtures")
    seed_catalog(settings, username, project, fixtures)
    sample = packs()[0].tasks[0]
    seen = []

    class LocalProvider(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            if "messages" not in body:
                self.send_error(404)
                return
            prompts = [
                json.loads(item["content"]) for item in body["messages"] if item["role"] == "user"
            ]
            tools = [item["function"]["name"] for item in (body.get("tools") or [])]
            replies = [item for item in body["messages"] if item["role"] == "tool"]
            step = len(replies)
            seen.append((prompts, tools, step))
            message = {"role": "assistant", "content": json.dumps(reference(sample))}
            reason = "stop"
            if tools and step < 3:
                if step == 0:
                    operation, data = "search_tools", {"query": "aggregate_table"}
                elif step == 1:
                    hits = json.loads(replies[-1]["content"])["result"]["items"]
                    assert [item["tool_id"] for item in hits] == ["aggregate_table"]
                    operation, data = (
                        "execute_tool",
                        {"tool_id": "aggregate_table", "parameters": sample.input},
                    )
                else:
                    result = json.loads(replies[-1]["content"])["result"]
                    operation, data = "get_execution", {"execution_id": result["execution_id"]}
                message = {
                    "role": "assistant",
                    "content": None,
                    "tool_calls": [
                        {
                            "index": 0,
                            "id": f"synthetic-tool-{step}",
                            "type": "function",
                            "function": {
                                "name": "agentcore_evaluation",
                                "arguments": json.dumps({"operation": operation, "data": data}),
                            },
                        }
                    ],
                }
                reason = "tool_calls"
            elif tools:
                result = json.loads(replies[-1]["content"])["result"]
                assert result["status"] == "succeeded" and result["output_validated"]
                message["content"] = json.dumps(result["result"])
            streaming = body.get("stream")
            response = {
                "id": "synthetic-native-eval",
                "created": 1,
                "model": "synthetic-bridge",
                "object": "chat.completion.chunk" if streaming else "chat.completion",
                "choices": [
                    {
                        "index": 0,
                        "delta" if streaming else "message": message,
                        "finish_reason": reason,
                    }
                ],
                "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
            }
            encoded = json.dumps(response)
            reply = ("data: " + encoded + "\n\ndata: [DONE]\n\n" if streaming else encoded).encode()
            self.send_response(200)
            self.send_header(
                "Content-Type", "text/event-stream" if streaming else "application/json"
            )
            self.send_header("Content-Length", str(len(reply)))
            self.end_headers()
            self.wfile.write(reply)

    app = create_app(settings)
    with TestClient(app) as client, serve_app(app) as origin:
        headers = authenticate(client, username)
        invite = client.post(
            "/api/v1/admin/agent-invitations",
            headers=headers,
            json={"project_slug": project, "scopes": ["tools:search", "tools:execute"]},
        )
        assert invite.status_code == 201
        config = Configuration(
            origin,
            tmp_path / "agent.credential",
            None,
            12345,
            tmp_path / "staging",
            tmp_path / "approvals",
            "disabled",
            False,
        )

        class FixtureHelper(Helper):
            def dispatch(self, operation, data):
                response = super().dispatch(operation, data)
                if operation == "execute_tool":
                    assert run_one(database, settings)
                return response

        helper = FixtureHelper(config)
        enrolled = helper.client.enroll(
            invite.json()["token"],
            name="Synthetic Hermes evaluation",
            runtime="hermes",
            runtime_version="0.21.5",
            capabilities=[],
            save_key=lambda value: save_credential(config.credential, value),
        )
        agent = UUID(enrolled["agent"]["id"])
        hit = helper.client.search_tools("aggregate_table")["items"][0]
        with (
            ThreadingHTTPServer(("127.0.0.1", 0), LocalProvider) as provider,
            ThreadingTCPServer(("127.0.0.1", 0), _handler(helper)) as connector,
        ):
            threads = [
                Thread(target=server.serve_forever, daemon=True) for server in (provider, connector)
            ]
            for thread in threads:
                thread.start()
            try:
                transport = HermesAdapter(
                    Path(python), Path(source), f"http://127.0.0.1:{provider.server_port}"
                )
                settings._evaluation_adapter = HermesEvaluationAdapter(
                    transport, connector.server_address[1], agent
                )
                body = packs()[0].model_dump(mode="json")
                task = sample.model_dump(mode="json")
                task.update(timeout_seconds=90, max_model_calls=6)
                body.update(project_slug=project, tasks=[task])
                suite = client.post(API + "/suites", headers=headers, json=body)
                assert suite.status_code == 201, suite.text
                suite_id = suite.json()["id"]
                options = client.get(f"{API}/suites/{suite_id}/options").json()
                assert options["profile"]["agent_id"] == str(agent)
                assert len(options["tools"]) == 3
                assert (
                    client.post(f"{API}/suites/{suite_id}/freeze", headers=headers).status_code
                    == 200
                )
                created = client.post(
                    API + "/experiments",
                    headers=headers,
                    json={
                        "suite_id": suite_id,
                        "name": "Synthetic native Hermes A/B",
                        "seed": 2,
                        "request_key": "synthetic-native-pair",
                        "limits": {"token_budget": 12000, "call_budget": 12},
                        "tools": [
                            {
                                "tool": "aggregate_table",
                                "version": hit["version"],
                                "digest": hit["package_digest"],
                            }
                        ],
                    },
                )
                assert created.status_code == 201, created.text
                experiment = API + "/experiments/" + created.json()["id"]
                assert client.post(experiment + "/start", headers=headers).status_code == 200
                assert run_one(database, settings)
                assert run_one(database, settings)
            finally:
                connector.shutdown()
                provider.shutdown()
                for thread in threads:
                    thread.join(3)
        assert client.get(experiment).json()["status"] == "completed"
        runs = {run["mode"]: run for run in client.get(experiment + "/runs").json()}
        a, b = runs["A"], runs["B"]
        assert a["status"] == b["status"] == "correct", runs
        assert a["usage"]["session_id"] != b["usage"]["session_id"]
        assert a["usage"]["total_tokens"] == 15 and b["usage"]["total_tokens"] == 60
        assert b["assessment"]["tool_trace"] == ["tool_hit", "tool_selected", "tool_executed"]
        measured = client.get(experiment + "/metrics").json()
        assert measured["modes"]["B"]["tool_calls"] == 1
        assert measured["modes"]["A"]["tool_calls"] == 0
        assert measured["modes"]["B"]["search_hits"] == 1
        print(f"Hermes loopback pair wall time: A={a['wall_ms']} ms B={b['wall_ms']} ms")
        assert seen[0][1] == []
        assert all(record[1] == ["agentcore_evaluation"] for record in seen[1:])
        assert all(record[0] == seen[0][0] for record in seen)
        with database.session() as db:
            tool = db.scalars(
                select(ToolExecution).where(ToolExecution.task_id == UUID(b["id"]))
            ).one()
            assert (
                tool.agent_id == agent
                and tool.output_validated
                and tool.package_digest == hit["package_digest"]
            )
            assert (
                db.scalars(
                    select(ToolExecution).where(ToolExecution.task_id == UUID(a["id"]))
                ).first()
                is None
            )
            measurement = db.scalars(select(EconomicMeasurement)).one()
            assert measurement.synthetic
            observed = EvaluationPair.model_validate(measurement.observation)
            assert observed.baseline.cache == "unknown" and observed.agentcore.model_version is None
            assert not comparable(observed)
    database.engine.dispose()
