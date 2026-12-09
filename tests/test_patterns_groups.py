from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from sqlalchemy import select
from test_scripts_api import catalog as catalog
from test_scripts_api import enroll, event, submission

from agentcore.db.models import Script
from agentcore.jobs.worker import run_one
from agentcore.patterns.models import ScriptGroup

API = "/api/v1/patterns"
PROJECT = "synthetic-patterns"


def csrf(client):
    return {"X-CSRF-Token": client.cookies["agentcore_csrf"]}


def upload(client, headers, code, name="Synthetic sum", description="sum quantity"):
    reply = client.post(
        "/api/v1/scripts",
        headers=headers,
        json={
            **submission(code),
            "name": name,
            "description": description,
        },
    )
    assert reply.status_code == 201, reply.text
    return reply.json()


def observation(client, headers, script, task, *, run=True):
    started = event("task.started", {"source": "manual"}, task_id=str(task))
    assert client.post("/api/v1/events", headers=headers, json=started).status_code == 201
    completed = event(
        "script.completed",
        {
            "status": "succeeded" if run else "generated",
            "language": "python",
            "source": "manual",
            "script_ref": script["id"],
            "sha256": script["sha256"],
            "input_type": "csv",
            "output_type": "json",
        },
        task_id=str(task),
    )
    assert client.post("/api/v1/events", headers=headers, json=completed).status_code == 201
    assert client.post("/api/v1/events", headers=headers, json=completed).status_code == 200
    return completed


def request(client, *, project=PROJECT, refresh=False, key=None):
    return client.post(
        API + "/analyses",
        headers=csrf(client),
        json={
            "project": project,
            "refresh": refresh,
            "idempotency_key": str(key or uuid4()),
        },
    )


def analyze(client, database, *, project=PROJECT, refresh=False):
    reply = request(client, project=project, refresh=refresh)
    assert reply.status_code == 202, reply.text
    assert run_one(database)
    run = client.get(API + "/analyses/" + reply.json()["id"]).json()
    assert run["status"] == "succeeded"
    return run


def test_analysis_queue_retries_task_counts_and_manual_changes(catalog):
    client, database = catalog
    first = enroll(client, PROJECT, ["scripts:submit", "events:write"])
    second = enroll(client, PROJECT, ["scripts:submit", "events:write"])
    outsider = enroll(client, "synthetic-other", ["scripts:submit", "events:write"])
    a = upload(client, first, "def calc(rows):\n    return sum(rows)\n")
    b = upload(client, second, "def calc(rows):\n  return sum(rows)\n")
    foreign = upload(client, outsider, "def calc(rows):\n    return sum(rows)\n")
    task = uuid4()
    retried = observation(client, first, a, task)
    repeat = {**retried, "event_id": str(uuid4())}
    assert client.post("/api/v1/events", headers=first, json=repeat).status_code == 201
    observation(client, second, b, task)
    observation(client, first, a, uuid4(), run=False)

    assert (
        client.post(
            API + "/analyses", json={"project": PROJECT, "idempotency_key": str(uuid4())}
        ).status_code
        == 403
    )
    with ThreadPoolExecutor(2) as pool:
        futures = [pool.submit(request, client) for _ in range(2)]
        queued = [future.result() for future in futures]
    assert [reply.status_code for reply in queued] == [202, 202]
    assert queued[0].json()["id"] == queued[1].json()["id"]
    assert run_one(database)
    listing = client.get(
        API + "/groups",
        params={
            "min_tasks": 3,
            "sort": "similarity",
            "operation": "sum",
            "q": "сумм",
        },
    )
    assert listing.status_code == 200, listing.text
    [group] = listing.json()["items"]
    assert (group["task_count"], group["run_count"], group["agent_count"]) == (3, 3, 2)
    assert group["unique_sources"] == 2
    path = API + "/groups/" + group["id"]
    detail = client.get(path).json()
    assert {(item["id"]) for item in detail["scripts"]} == {a["id"], b["id"]}
    assert detail["pairs"][0]["match"] == "normalized"
    assert (
        client.post(
            path + "/decisions",
            headers=csrf(client),
            json={
                "action": "split",
                "reason": "reviewed_evidence",
                "script_ids": [b["id"]],
            },
        ).status_code
        == 200
    )
    analyze(client, database, refresh=True)
    records = client.get(API + "/groups").json()["items"]
    assert len(records) == 2 and all(record["status"] == "review" for record in records)
    other = next(record for record in records if record["id"] != group["id"])
    assert (
        client.post(
            path + "/decisions",
            headers=csrf(client),
            json={
                "action": "merge",
                "reason": "same_purpose",
                "other_group_id": other["id"],
            },
        ).status_code
        == 200
    )
    assert client.get(path).json()["script_count"] == 2
    assert (
        client.post(
            path + "/decisions",
            headers=csrf(client),
            json={
                "action": "exclude",
                "reason": "incorrect_member",
                "script_ids": [b["id"]],
            },
        ).status_code
        == 200
    )
    analyze(client, database, refresh=True)
    assert client.get(path).json()["script_count"] == 1
    analyze(client, database, project="synthetic-other")
    [outside] = client.get(API + "/groups?project=synthetic-other").json()["items"]
    assert (
        client.post(
            path + "/decisions",
            headers=csrf(client),
            json={
                "action": "merge",
                "reason": "same_purpose",
                "other_group_id": outside["id"],
            },
        ).status_code
        == 404
    )
    assert client.get(API + "/groups/" + outside["id"]).json()["scripts"][0]["id"] == foreign["id"]
    with database.session.begin() as db:
        source = db.get_one(Script, UUID(a["id"]))
        source.expires_at = datetime.now(UTC) - timedelta(seconds=1)
    assert client.get(path).status_code == 404
    assert client.get(API + "/overview?project=" + PROJECT).json()["eligible_scripts"] == 1


def test_same_observations_keep_group_id(catalog):
    client, database = catalog
    actor = enroll(client, PROJECT, ["scripts:submit"])
    upload(client, actor, "def calc(rows):\n    return sum(rows)\n")
    analyze(client, database)
    before = client.get(API + "/groups").json()["items"][0]["id"]
    analyze(client, database, refresh=True)
    [after] = client.get(API + "/groups").json()["items"]
    assert after["id"] == before
    with database.session() as db:
        assert len(db.scalars(select(ScriptGroup)).all()) == 1
