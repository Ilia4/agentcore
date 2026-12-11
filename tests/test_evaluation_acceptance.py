import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread

import pytest
from connector.hermes.bridge.adapter import HermesAdapter
from fastapi.testclient import TestClient
from sqlalchemy import select
from tests.evaluation_benchmarks import packs
from tests.test_evaluation_adapters import evaluation_turn
from tests.test_evaluation_registry import API, PASSWORD, authenticate

from agentcore.ai.contracts import Usage
from agentcore.config import Settings
from agentcore.db.connection import Database
from agentcore.evaluation.adapters import FakeEvaluationAdapter, HermesEvaluationAdapter, TurnResult
from agentcore.evaluation.evaluator import evaluate
from agentcore.evaluation.models import BenchmarkTask
from agentcore.evaluation.registry import task_contract
from agentcore.identity.bootstrap import bootstrap_admin
from agentcore.jobs.worker import run_one
from agentcore.main import create_app


def reference(task):
    oracle = task.assertion
    if oracle.comparison == "error":
        return {"error": oracle.expected_error}
    assert oracle.comparison == "exact"
    return oracle.expected


def replay_holdout(settings, database, client, headers):
    source = packs()[1]
    payload = {**source.model_dump(mode="json"), "project_slug": "synthetic-holdout"}
    create = client.post(API + "/suites", headers=headers, json=payload)
    assert create.status_code == 201, create.text
    suite = create.json()["id"]
    assert client.post(f"{API}/suites/{suite}/freeze", headers=headers).status_code == 200
    with database.session() as db:
        definitions = [(row.id, task_contract(row)) for row in db.scalars(select(BenchmarkTask))]

    incorrect_b = {"decimal-outside-threshold", "null-versus-zero"}
    replies = {}
    for identity, task in definitions:
        answer = reference(task)
        replies[(identity, "A")] = TurnResult(
            outcome="completed",
            output=answer,
            usage=Usage(total_tokens=100, observed_calls=1),
            wall_ms=100,
        )
        replies[(identity, "B")] = TurnResult(
            outcome="completed",
            output={} if task.task_key in incorrect_b else answer,
            usage=None
            if task.task_key == "same-names-keep-both"
            else Usage(total_tokens=60, observed_calls=1),
            wall_ms=140 if task.task_key == "full-three-memberships" else 80,
        )
    settings._evaluation_adapter = FakeEvaluationAdapter(replies)
    configuration = {
        "suite_id": suite,
        "name": "Synthetic holdout A/B",
        "request_key": "synthetic-holdout-1",
        "seed": 812,
        "limits": {"token_budget": 150000, "call_budget": 60, "task_limit": 24},
    }
    draft = client.post(API + "/experiments", headers=headers, json=configuration)
    assert draft.status_code == 201, draft.text
    url = API + "/experiments/" + draft.json()["id"]
    assert client.post(url + "/start", headers=headers).status_code == 200
    assert all(run_one(database, settings) for _ in range(48))
    assert client.get(url).json()["status"] == "completed"
    return url


def test_synthetic_holdout_verifies_quality_loss_and_incomplete_telemetry(migrated_db):
    database = Database(migrated_db)
    bootstrap_admin(database, "synthetic-m12-pilot", PASSWORD)
    settings = Settings(database_url=migrated_db, environment="test", ai_synthetic_mode=True)
    with TestClient(create_app(settings)) as client:
        headers = authenticate(client, "synthetic-m12-pilot")
        url = replay_holdout(settings, database, client, headers)
        result = client.get(url + "/metrics").json()
        assert result["provenance"] == "fake"
        assert result["independent_tasks"] == result["pairs_total"] == 24
        assert result["both_correct"] == 22 and result["correct_pairs_with_tokens"] == 21
        assert result["modes"]["A"]["total_tokens"]["total"] == 2400
        assert result["modes"]["B"]["total_tokens"]["total"] == 1380
        assert result["modes"]["B"]["total_tokens"]["missing"] == 1
        assert result["modes"]["A"]["correctness"] == 1
        assert result["modes"]["B"]["correctness"] == 22 / 24
        assert result["quality_threshold_met"] is False
        assert result["correct_pair_token_delta"] == 840
        assert result["token_difference_ci95_by_task"] == [40, 40]
        assert min(row["difference"]["wall_ms"] for row in result["pairs"]) == -40
        summary = client.get(API + "/summary").json()
        assert summary["approved"]["completed_runs"] == 0
        assert summary["synthetic"]["completed_runs"] == 48
        assert summary["synthetic"]["observed_token_saving"] is None
        trend_response = client.get(
            "/api/v1/workspace/trends",
            params={"project": "synthetic-holdout", "synthetic": True},
        )
        assert trend_response.status_code == 200, trend_response.text
        [trend] = trend_response.json()["evaluations"]
        assert trend["provenance"] == "fake"
        assert trend["evaluated_tasks"] == 24
        assert trend["modes"]["B"]["correctness"] == result["modes"]["B"]["correctness"]
        assert trend["modes"]["B"]["total_tokens"] == 1380
        assert trend["modes"]["B"]["known_token_runs"] == 23
        assert client.get("/api/v1/workspace/trends").json()["evaluations"] == []
        exported = client.get(url + "/export?format=json").text
        assert not {"prompt", "output", "assertion", "session_id"}.intersection(
            json.loads(exported)
        )
    database.engine.dispose()


def test_synthetic_uncovered_tasks_keep_fallbacks_separate(migrated_db):
    database = Database(migrated_db)
    bootstrap_admin(database, "synthetic-uncovered", PASSWORD)
    settings = Settings(database_url=migrated_db, environment="test", ai_synthetic_mode=True)
    with TestClient(create_app(settings)) as client:
        headers = authenticate(client, "synthetic-uncovered")
        payload = {**packs()[2].model_dump(mode="json"), "project_slug": "synthetic-uncovered"}
        response = client.post(API + "/suites", headers=headers, json=payload)
        assert response.status_code == 201
        suite = response.json()["id"]
        assert client.post(f"{API}/suites/{suite}/freeze", headers=headers).status_code == 200
        with database.session() as db:
            tasks = [(row.id, task_contract(row)) for row in db.scalars(select(BenchmarkTask))]
        assert len(tasks) == 6 and all(task.coverage is None for _, task in tasks)
        settings._evaluation_adapter = FakeEvaluationAdapter(
            {
                (identity, mode): TurnResult(
                    outcome="completed", output=reference(task), tool_trace=trace
                )
                for identity, task in tasks
                for mode, trace in (("A", ()), ("B", ("tool_miss", "fallback_used")))
            }
        )
        response = client.post(
            API + "/experiments",
            headers=headers,
            json={
                "suite_id": suite,
                "name": "Synthetic uncovered cases",
                "request_key": "synthetic-uncovered-1",
                "seed": 17,
                "limits": {"token_budget": 150000, "call_budget": 60, "task_limit": 6},
            },
        )
        assert response.status_code == 201
        target = f"{API}/experiments/{response.json()['id']}"
        assert client.post(target + "/start", headers=headers).status_code == 200
        assert all(run_one(database, settings) for _ in range(12))
        metrics = client.get(target + "/metrics").json()
        assert metrics["provenance"] == "fake" and metrics["both_correct"] == 6
        assert metrics["modes"]["B"]["search_misses"] == metrics["modes"]["B"]["fallback"] == 6
        assert metrics["modes"]["B"]["tool_calls"] == 0
        assert metrics["modes"]["B"]["total_tokens"]["total"] is None
    database.engine.dispose()


def test_native_hermes_loopback_uses_fresh_sessions_and_measured_transport():
    binary = os.environ.get("AGENTCORE_NATIVE_HERMES_PYTHON")
    checkout = os.environ.get("AGENTCORE_NATIVE_HERMES_SOURCE")
    if not binary or not checkout:
        pytest.skip("Set paths to the verified local Hermes 0.21.5 synthetic profile")
    sample = packs()[0].tasks[0]
    calls = []

    class SyntheticProvider(BaseHTTPRequestHandler):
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
            calls.append((prompts, body.get("tools")))
            streaming = body.get("stream")
            message = {"role": "assistant", "content": json.dumps(reference(sample))}
            response = {
                "id": "synthetic-evaluation",
                "created": 1,
                "model": "synthetic-bridge",
                "object": "chat.completion.chunk" if streaming else "chat.completion",
                "choices": [
                    {
                        "index": 0,
                        "delta" if streaming else "message": message,
                        "finish_reason": "stop",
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

    with ThreadingHTTPServer(("127.0.0.1", 0), SyntheticProvider) as provider:
        thread = Thread(target=provider.serve_forever, daemon=True)
        thread.start()
        try:
            native = HermesAdapter(
                Path(binary), Path(checkout), f"http://127.0.0.1:{provider.server_port}"
            )
            adapter = HermesEvaluationAdapter(native)
            turn = evaluation_turn().model_copy(
                update={
                    "prompt": sample.prompt,
                    "input": sample.input,
                    "timeout_seconds": 45,
                }
            )
            results = [adapter.run(turn, lambda: False) for _ in range(2)]
        finally:
            provider.shutdown()
            thread.join(3)
    assert all(evaluate(sample, result).status == "correct" for result in results)
    assert all(result.usage.total_tokens == 15 for result in results)
    assert len({result.usage.session_id for result in results}) == 2
    assert len(calls) == 2 and all(len(prompts) == 1 and not tools for prompts, tools in calls)
    assert all(
        set(prompts[0]) <= {"prompt", "input", "output_schema", "max_output_tokens"}
        for prompts, _ in calls
    )
