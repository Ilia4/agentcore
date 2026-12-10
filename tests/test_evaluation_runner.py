from datetime import UTC, datetime, timedelta
from uuid import UUID

from fastapi.testclient import TestClient
from sqlalchemy import select
from tests.evaluation_benchmarks import packs
from tests.test_evaluation_registry import API, PASSWORD, authenticate

from agentcore.ai.contracts import Usage
from agentcore.config import Settings
from agentcore.db.connection import Database
from agentcore.evaluation.adapters import FakeEvaluationAdapter, TurnResult
from agentcore.evaluation.models import BenchmarkTask
from agentcore.identity.bootstrap import bootstrap_admin
from agentcore.jobs.models import Job
from agentcore.jobs.queue import claim
from agentcore.jobs.worker import run_one
from agentcore.main import create_app


def stage_suite(client, db, headers):
    pack = packs()[0]
    body = pack.model_dump(mode="json")
    body.update(project_slug="synthetic-evaluation", tasks=body["tasks"][:1])
    response = client.post(API + "/suites", headers=headers, json=body)
    assert response.status_code == 201, response.text
    suite_id = response.json()["id"]
    assert client.post(f"{API}/suites/{suite_id}/freeze", headers=headers).status_code == 200
    with db.session() as session:
        task_id = session.scalar(
            select(BenchmarkTask.id).where(BenchmarkTask.suite_id == UUID(suite_id))
        )
    payload = {
        "suite_id": suite_id,
        "name": "Synthetic evaluation",
        "request_key": "synthetic-one",
        "seed": 13,
        "limits": {"token_budget": 10000, "call_budget": 4},
    }
    return payload, task_id, pack.tasks[0].assertion.expected


def test_evaluation_queue_binds_results_to_independent_runs(migrated_db):
    database = Database(migrated_db)
    bootstrap_admin(database, "synthetic-evaluator", PASSWORD)
    settings = Settings(database_url=migrated_db, ai_synthetic_mode=True, environment="test")
    with TestClient(create_app(settings)) as client:
        headers = authenticate(client, "synthetic-evaluator")
        request, task_id, expected = stage_suite(client, database, headers)
        endpoint = API + "/experiments"
        blocked = client.post(endpoint + "/preflight", headers=headers, json=request).json()
        assert blocked["blockers"] == ["evaluation_adapter_unavailable"]
        settings._evaluation_adapter = FakeEvaluationAdapter(
            {
                (task_id, "A"): TurnResult(
                    outcome="completed",
                    output=expected,
                    usage=Usage(total_tokens=90, observed_calls=1),
                    wall_ms=70,
                ),
                (task_id, "B"): TurnResult(
                    outcome="completed",
                    output=expected,
                    usage=Usage(total_tokens=54, observed_calls=1),
                    wall_ms=50,
                ),
            }
        )
        before = client.post(endpoint + "/preflight", headers=headers, json=request).json()
        assert before["ready"] and before["pairs"] == 1 and before["max_model_calls"] == 2
        response = client.post(endpoint, headers=headers, json=request)
        assert response.status_code == 201, response.text
        experiment = response.json()
        target = endpoint + "/" + experiment["id"]
        assert client.post(endpoint, headers=headers, json=request).json()["id"] == experiment["id"]
        assert (
            client.post(endpoint, headers=headers, json={**request, "seed": 14}).status_code == 409
        )
        assert client.post(target + "/start", json={}).status_code == 403
        assert client.post(target + "/start", headers=headers).json()["status"] == "queued"
        assert run_one(database, settings)
        assert run_one(database, settings)
        assert client.get(target).json()["status"] == "completed"
        runs = {run["mode"]: run for run in client.get(target + "/runs").json()}
        assert runs["A"]["usage"]["total_tokens"] == 90
        assert runs["B"]["usage"]["total_tokens"] == 54
        assert runs["A"]["usage"]["session_id"] != runs["B"]["usage"]["session_id"]
        assert all(run["status"] == "correct" and run["output"] is None for run in runs.values())
        report = client.get(target + "/metrics").json()
        assert report["pairs_total"] == report["both_correct"] == report["independent_tasks"] == 1
        assert report["correct_pair_token_delta"] == 36
        assert report["pairs"][0]["difference"]["wall_ms"] == 20
        assert report["modes"]["A"]["input_tokens"]["total"] is None
        assert report["token_difference_ci95_by_task"] is None
        csv_export = client.get(target + "/export?format=csv")
        assert csv_export.status_code == 200 and "90,54,36,70,50" in csv_export.text
        assert "output" not in csv_export.text
        run_path = API + "/runs/" + runs["A"]["id"]
        assert client.get(run_path).json()["output"] == expected
        review = {
            "rubric_version": "evaluation-v1",
            "status": "correct",
            "comment": "Checked synthetic evidence.",
        }
        assert client.post(run_path + "/review", headers=headers, json=review).status_code == 201
        queued = client.post(
            endpoint, headers=headers, json={**request, "request_key": "synthetic-two"}
        ).json()
        second = endpoint + "/" + queued["id"]
        assert client.post(second + "/start", headers=headers).json()["status"] == "queued"
        assert client.post(second + "/cancel", headers=headers).json()["status"] == "cancelled"
        assert {run["status"] for run in client.get(second + "/runs").json()} == {
            "cancelled",
            "not_evaluated",
        }
    database.engine.dispose()


def test_production_and_low_budgets_are_blocked(migrated_db):
    database = Database(migrated_db)
    bootstrap_admin(database, "synthetic-evaluator", PASSWORD)
    settings = Settings(database_url=migrated_db, ai_synthetic_mode=True)
    settings._evaluation_adapter = FakeEvaluationAdapter({})
    with TestClient(create_app(settings)) as client:
        headers = authenticate(client, "synthetic-evaluator")
        body, _, _ = stage_suite(client, database, headers)
        endpoint = API + "/experiments/preflight"
        body["limits"]["token_budget"] = 1
        assert (
            "evaluation_budget_exceeded"
            in client.post(endpoint, headers=headers, json=body).json()["blockers"]
        )
        settings.environment = "production"
        assert (
            "evaluation_adapter_unavailable"
            in client.post(endpoint, headers=headers, json=body).json()["blockers"]
        )
    database.engine.dispose()


def test_lost_lease_is_partial_and_excess_use_stops_remaining_turns(migrated_db):
    database = Database(migrated_db)
    bootstrap_admin(database, "synthetic-evaluator", PASSWORD)
    settings = Settings(database_url=migrated_db, ai_synthetic_mode=True, environment="test")
    with TestClient(create_app(settings)) as client:
        headers = authenticate(client, "synthetic-evaluator")
        body, task_id, expected = stage_suite(client, database, headers)
        observed = TurnResult(outcome="completed", output=expected, usage=Usage(total_tokens=3010))
        settings._evaluation_adapter = FakeEvaluationAdapter(
            {(task_id, mode): observed for mode in ("A", "B")}
        )
        endpoint = API + "/experiments"

        def experiment(data):
            created = client.post(endpoint, headers=headers, json=data)
            assert created.status_code == 201, created.text
            target = endpoint + "/" + created.json()["id"]
            assert client.post(target + "/start", headers=headers).status_code == 200
            return target

        first = experiment(body)
        with database.session.begin() as db:
            leased = claim(db)
            assert leased is not None
            job = db.get_one(Job, leased.job_id)
            job.lease_expires_at = datetime.now(UTC) - timedelta(seconds=2)
        assert not run_one(database, settings)
        assert client.get(first).json()["reason"] == "run_outcome_unknown"
        assert client.get(first).json()["status"] == "partial"
        assert all(run["usage"] is None for run in client.get(first + "/runs").json())
        second = experiment({**body, "request_key": "synthetic-over-limit"})
        assert run_one(database, settings)
        assert client.get(second).json()["status"] == "budget_exceeded"
        runs = client.get(second + "/runs").json()
        assert {run["status"] for run in runs} == {"correct", "not_evaluated"}
        assert (
            next(run for run in runs if run["usage"] is not None)["usage"]["total_tokens"] == 3010
        )
        assert not run_one(database, settings)
    database.engine.dispose()
