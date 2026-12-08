from dataclasses import replace
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from test_compute_api import PROJECT, path_for, request_for
from test_compute_api import compute as compute
from test_compute_worker import csrf, queue, target
from test_scripts_api import enroll

from agentcore.compute import working
from agentcore.jobs.worker import run_one
from agentcore.main import create_app
from agentcore.registry.packages import package_digest

CASES = (
    (
        "aggregate_table",
        {
            "rows": [{"zone": "S", "qty": 9}, {"zone": "S", "qty": -2}],
            "group_by": ["zone"],
            "value_column": "qty",
            "operation": "sum",
        },
        {"groups": [{"keys": {"zone": "S"}, "value": "7.00", "count": 2}]},
    ),
    (
        "compare_columns",
        {
            "left": [{"id": "A", "qty": 14.05}],
            "right": [{"id": "A", "qty": 14}],
            "keys": ["id"],
            "left_value": "qty",
            "right_value": "qty",
            "tolerance": 0.05,
        },
        {
            "comparisons": [
                {"keys": ["A"], "status": "match", "left": 14.05, "right": 14, "difference": "0.05"}
            ]
        },
    ),
    (
        "merge_tables",
        {
            "left": [{"id": "A", "qty": 2}, {"id": "B", "qty": 9}],
            "right": [{"id": "A", "price": 10}, {"id": "C", "price": 3}],
            "left_keys": ["id"],
            "right_keys": ["id"],
            "how": "full",
        },
        {
            "rows": [
                {"left": {"id": "A", "qty": 2}, "right": {"id": "A", "price": 10}},
                {"left": {"id": "B", "qty": 9}, "right": None},
                {"left": None, "right": {"id": "C", "price": 3}},
            ]
        },
    ),
)


@pytest.mark.parametrize(("tool_id", "parameters", "expected"), CASES, ids=[x[0] for x in CASES])
def test_search_exact_version_execute_and_history_against_independent_oracle(
    compute, tool_id, parameters, expected
):
    client, database, settings, _ = compute
    agent = enroll(client, PROJECT, ["tools:search", "tools:execute"])
    search = client.post("/api/v1/tools/search", json={"query": tool_id}, headers=agent)
    assert search.status_code == 200
    hit = search.json()["items"][0]
    assert hit["tool_id"] == tool_id and hit["version"] == "1.0.0"
    prefix = f"/api/v1/tools/{hit['id']}/versions/{hit['version']}"
    exact = client.get(prefix, headers=agent)
    assert exact.status_code == 200
    assert exact.json()["digest"] == hit["package_digest"]
    request = {
        "task_id": str(uuid4()),
        "idempotency_key": str(uuid4()),
        "parameters": parameters,
        "expected_digest": hit["package_digest"],
    }
    invalid = client.post(prefix + "/execute", headers=agent, json={**request, "parameters": {}})
    assert invalid.status_code == 422 and invalid.json()["code"] == "invalid_parameters"
    response = client.post(prefix + "/execute", headers=agent, json=request)
    assert response.status_code == 202
    assert response.json()["status"] == "queued" and response.json()["attempts"] == 0
    assert run_one(database, settings)
    execution = client.get(response.headers["Location"], headers=agent).json()
    assert execution["status"] == "succeeded", execution
    assert execution["result"] == expected
    assert execution["output_validated"] is True and execution["attempts"] == 1
    assert execution["related_model_call_ids"] is None
    history = client.get("/api/v1/executions", params={"tool_id": tool_id}, headers=agent).json()
    assert history == {"items": [execution], "total": 1}


def test_draft_revocation_and_queue_revalidation(compute, monkeypatch):
    client, database, settings, packages = compute
    package = packages[0]
    draft_files = {
        **package.files,
        "manifest.json": package.manifest.model_copy(update={"version": "2.0.0"}).model_dump_json(
            by_alias=True
        ),
    }
    draft_digest = package_digest(draft_files)
    draft = client.post(
        "/api/v1/admin/tools/drafts",
        json={"project": PROJECT, "digest": draft_digest, "files": draft_files},
        headers=csrf(client),
    )
    assert draft.status_code == 201, draft.text
    request = request_for(package)
    prefix = f"/api/v1/tools/{draft.json()['id']}/versions"
    issued = client.post(
        prefix + "/2.0.0/execute",
        headers=csrf(client),
        json={**request, "expected_digest": draft_digest},
    )
    assert issued.status_code == 404 and issued.json()["code"] == "tool_unavailable"
    record = queue(client, package)
    lifecycle = f"/api/v1/admin/tools/{draft.json()['id']}/versions/{record['version']}"
    assert client.post(lifecycle + "/revoke", headers=csrf(client)).status_code == 204
    assert client.post(path_for(package), headers=csrf(client), json=request).status_code == 404

    def unexpected_runner(*args, **kwargs):
        pytest.fail("A revoked version reached the runner.")

    monkeypatch.setattr(working, "run_fixture", unexpected_runner)
    assert run_one(database, settings)
    revoked = client.get(target(record)).json()
    assert revoked["status"] == "failed"
    assert revoked["error"]["code"] == "tool_unavailable"
    assert revoked["started_at"] is None and revoked["duration_ms"] is None


@pytest.mark.parametrize(
    ("source", "status", "code", "validated"),
    [
        ("def run(parameters):\n    return {'extra': []}\n", "failed", "invalid_output", False),
        (
            "import time\ndef run(parameters):\n    time.sleep(8)\n",
            "timed_out",
            "execution_timeout",
            None,
        ),
    ],
    ids=["output-schema", "timeout"],
)
def test_safe_worker_diagnostic(compute, monkeypatch, tmp_path, source, status, code, validated):
    client, database, settings, packages = compute
    record = queue(client, packages[0])
    actual = working.run_fixture

    def diagnostic(invocation, **kwargs):
        return actual(
            replace(invocation, source=source, timeout_ms=500), work_root=tmp_path, **kwargs
        )

    monkeypatch.setattr(working, "run_fixture", diagnostic)
    assert run_one(database, settings)
    got = client.get(target(record)).json()
    assert got["status"] == status and got["error"]["code"] == code
    assert got["result"] is None and got["output_validated"] is validated
    assert got["duration_ms"] is not None
    assert not list(tmp_path.iterdir())


def test_actor_and_project_queue_limits_preserve_idempotent_replays(compute):
    client, _, settings, packages = compute
    agents = [enroll(client, PROJECT, ["tools:execute"]) for _ in range(3)]
    config = settings.model_copy(update={"execution_agent_queue": 1, "execution_project_queue": 2})
    package = packages[0]
    path, body = path_for(package), request_for(package)
    with TestClient(create_app(config)) as limited:
        first = limited.post(path, headers=agents[0], json=body)
        assert first.status_code == 202
        own_limit = limited.post(path, headers=agents[0], json=request_for(package))
        assert own_limit.status_code == 429 and own_limit.json()["code"] == "queue_full"
        second = limited.post(path, headers=agents[1], json=body)
        assert second.status_code == 202
        assert second.json()["execution_id"] != first.json()["execution_id"]
        third = limited.post(path, headers=agents[2], json=body)
        assert third.status_code == 429 and third.json()["code"] == "queue_full"
        repeat = limited.post(path, headers=agents[0], json=body)
        assert repeat.status_code == 200 and repeat.json() == first.json()
