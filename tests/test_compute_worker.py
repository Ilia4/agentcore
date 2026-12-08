from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from threading import Barrier, Event
from time import monotonic, sleep
from uuid import UUID

import pytest
from sqlalchemy import update
from test_compute_api import compute as compute
from test_compute_api import path_for, request_for

from agentcore.compute import working
from agentcore.jobs.models import Job
from agentcore.jobs.queue import claim
from agentcore.jobs.worker import run_one


def csrf(client):
    return {"X-CSRF-Token": client.cookies["agentcore_csrf"]}


def queue(client, package):
    response = client.post(path_for(package), headers=csrf(client), json=request_for(package))
    assert response.status_code == 202, response.text
    return response.json()


def target(record):
    return "/api/v1/executions/" + record["execution_id"]


def test_concurrent_submission_and_worker_returns_exact_result(compute):
    client, database, settings, packages = compute
    package = packages[0]
    barrier = Barrier(2, timeout=5)
    body = request_for(package)

    def send():
        barrier.wait()
        return client.post(path_for(package), headers=csrf(client), json=body)

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(send) for _ in range(2)]
        results = [future.result(timeout=10) for future in futures]
    assert sorted(result.status_code for result in results) == [200, 202]
    record = results[0].json()
    assert record["execution_id"] == results[1].json()["execution_id"]
    assert run_one(database, settings)
    got = client.get(target(record)).json()
    assert got["status"] == "succeeded", got
    assert got["result"] == package.manifest.examples[0].output
    assert got["attempts"] == 1 and got["output_validated"] is True
    assert got["started_at"] and got["finished_at"] and got["cpu_ms"] is not None
    assert not run_one(database, settings)


def test_disable_after_queue_and_worker_loss_are_terminal(compute):
    client, database, settings, packages = compute
    removed = queue(client, packages[0])
    tool = client.get(f"/api/v1/tools/{removed['tool_id']}").json()
    assert (
        client.post(f"/api/v1/admin/tools/{tool['id']}/disable", headers=csrf(client)).status_code
        == 204
    )
    assert run_one(database, settings)
    result = client.get(target(removed)).json()
    assert result["status"] == "failed" and result["error"]["code"] == "tool_unavailable"
    assert result["started_at"] is None
    abandoned = queue(client, packages[1])
    with database.session.begin() as db:
        lease = claim(db)
        assert lease is not None and lease.job_id == UUID(abandoned["job_id"])
    with database.session.begin() as db:
        db.execute(
            update(Job)
            .where(Job.id == lease.job_id)
            .values(
                lease_expires_at=datetime.now(UTC) - timedelta(seconds=1),
            )
        )
    assert not run_one(database, settings)
    recovered = client.get(target(abandoned)).json()
    assert recovered["status"] == "failed" and recovered["attempts"] == 1
    working.run_execution(database, settings, lease)
    assert client.get(target(abandoned)).json() == recovered


@pytest.mark.parametrize("reason", ["cancel", "revoke"])
def test_running_execution_stops_after_cancel_or_revocation(compute, monkeypatch, tmp_path, reason):
    client, database, settings, packages = compute
    record = queue(client, packages[0])
    actual = working.run_fixture
    started = Event()

    def slow(invocation, **kwargs):
        # Replace only the selected invocation with a trusted diagnostic.
        started.set()
        invocation = replace(
            invocation, source="import time\ndef run(parameters):\n    time.sleep(8)\n"
        )
        return actual(invocation, work_root=tmp_path, **kwargs)

    monkeypatch.setattr(working, "run_fixture", slow)
    no_second_slot = settings.model_copy(update={"execution_parallel": 1})
    with ThreadPoolExecutor(max_workers=1) as pool:
        execution = pool.submit(run_one, database, no_second_slot)
        assert started.wait(5)
        assert client.get(target(record)).json()["status"] == "running"
        _next = queue(client, packages[1])
        assert not run_one(database, no_second_slot)
        if reason == "cancel":
            assert client.post(target(record) + "/cancel", headers=csrf(client)).status_code == 200
        else:
            tool = client.get(f"/api/v1/tools/{record['tool_id']}").json()
            path = f"/api/v1/admin/tools/{tool['id']}/versions/{record['version']}/revoke"
            assert client.post(path, headers=csrf(client)).status_code == 204
        assert execution.result(timeout=10)
    got = client.get(target(record)).json()
    assert got["status"] == "cancelled" and got["result"] is None
    assert list(tmp_path.iterdir()) == []


def test_running_worker_loses_lease_and_cannot_persist_result(compute, monkeypatch, tmp_path):
    client, database, settings, packages = compute
    record = queue(client, packages[0])
    actual = working.run_fixture

    def diagnostic(invocation, **kwargs):
        source = (
            "from pathlib import Path\nimport time\n"
            "def run(parameters):\n"
            "    Path('started').touch()\n"
            "    time.sleep(8)\n"
            "    return {'groups': []}\n"
        )
        return actual(
            replace(invocation, source=source, timeout_ms=10000), work_root=tmp_path, **kwargs
        )

    monkeypatch.setattr(working, "run_fixture", diagnostic)
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(run_one, database, settings)
        deadline = monotonic() + 5
        while not list(tmp_path.glob("agentcore-tool-*/started")):
            assert monotonic() < deadline
            sleep(0.02)
        with database.session.begin() as db:
            db.execute(
                update(Job)
                .where(Job.id == UUID(record["job_id"]))
                .values(lease_expires_at=datetime.now(UTC) - timedelta(seconds=1))
            )
        assert future.result(timeout=5)
    assert not run_one(database, settings)
    got = client.get(target(record)).json()
    assert got["status"] == "failed" and got["result"] is None
    assert got["started_at"] and got["duration_ms"] is None and got["attempts"] == 1
    assert list(tmp_path.iterdir()) == []
