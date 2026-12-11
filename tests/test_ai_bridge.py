from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from uuid import UUID
from zipfile import ZipFile

from connector.distribution import BRIDGE_FILES, METADATA, PACKAGE, build
from connector.hermes.bridge.worker import declaration
from sqlalchemy import select
from test_approvals_acceptance import approve
from test_approvals_api import observed_proposal, proposals
from test_patterns_groups import csrf
from test_scripts_api import catalog as catalog
from test_scripts_api import enroll

from agentcore.ai.bridge_provider import AgentBridgeProvider
from agentcore.ai.budget import reserve
from agentcore.ai.models import AIJob
from agentcore.ai.provider import JobSpec
from agentcore.db.models import User
from agentcore.gateway.models import AgentKey
from agentcore.pipeline.service import start

AI = "/api/v1/ai"
ADMIN = "/api/v1/admin/ai"
PROJECT = "synthetic-bridge"


def connect_bridge(client, project=PROJECT, roles=None):
    if roles is None:
        roles = ["builder", "reviewer"]
    reply = client.post(
        ADMIN + "/invitations",
        headers=csrf(client),
        json={"project": project, "roles": roles},
    )
    assert reply.status_code == 201, reply.text
    enrollment = client.post(
        "/api/v1/agents/enroll",
        json={
            "invitation_token": reply.json()["token"],
            "name": "Synthetic Bridge",
            "runtime": "hermes",
            "runtime_version": "0.21.5",
        },
    )
    assert enrollment.status_code == 201
    token = {"Authorization": "Bearer " + enrollment.json()["key"]["token"]}
    response = client.post(
        AI + "/bridges/register", json=declaration({"roles": roles}), headers=token
    )
    assert response.status_code == 200, response.text
    item = response.json()
    for role in roles:
        assigned = client.post(
            ADMIN + "/assignments",
            headers=csrf(client),
            json={"bridge_id": item["id"], "role": role},
        )
        assert assigned.status_code == 200, assigned.text
    return item, token


def test_separated_bridge_scopes_and_fenced_concurrent_job(catalog):
    client, database = catalog
    assert (
        client.post(
            ADMIN + "/invitations",
            headers=csrf(client),
            json={
                "project": PROJECT,
                "roles": ["builder"],
            },
        ).status_code
        == 403
    )
    client.app.state.settings.ai_synthetic_mode = True
    worker, headers = connect_bridge(client, roles=["builder"])
    stranger, peer = connect_bridge(client, "synthetic-other", ["reviewer"])
    simple = enroll(client, PROJECT, ["scripts:submit"])
    assert (
        client.post(
            AI + "/bridges/register",
            headers=simple,
            json=declaration({"roles": ["builder"]}),
        ).status_code
        == 403
    )
    assert (
        client.post(AI + "/jobs/claim", headers=peer, json={"bridge_id": worker["id"]}).status_code
        == 404
    )

    observed_proposal(client, database, PROJECT)
    approved = approve(client, proposals(client, project=PROJECT)["items"][0])
    with database.session.begin() as db:
        owner = db.scalars(select(User.id)).one()
        build = UUID(approved["build"]["id"])
        pipeline = start(
            db,
            owner,
            build,
            client.app.state.settings,
            allow_synthetic_transfer=True,
        )
        job = AgentBridgeProvider().create_job(
            db,
            JobSpec(
                owner,
                PROJECT,
                pipeline.id,
                build,
                UUID(worker["id"]),
                "builder",
                datetime.now(UTC) + timedelta(minutes=2),
                {"purpose": "Synthetic median"},
            ),
        )
        reserve(db, job, tokens=50, calls=1)
        pipeline.active_job_id = job.id
        identity = job.id
    assert (
        client.post(AI + "/jobs/claim", headers=peer, json={"bridge_id": stranger["id"]}).json()[
            "job"
        ]
        is None
    )
    with ThreadPoolExecutor(2) as pool:
        results = list(
            pool.map(
                lambda _: client.post(
                    AI + "/jobs/claim",
                    headers=headers,
                    json={"bridge_id": worker["id"]},
                ).json()["job"],
                range(2),
            )
        )
    [leased] = [result for result in results if result]
    assert leased["job_id"] == str(identity)
    fence = {key: leased[key] for key in ("bridge_id", "attempt_id", "lease")}
    path = f"{AI}/jobs/{identity}"
    assert (
        client.post(
            path + "/heartbeat", headers=headers, json={**fence, "lease": "q" * 43}
        ).status_code
        == 409
    )
    assert client.get(path, headers=peer).status_code == 404
    usage = {"source": "synthetic", "total_tokens": 15, "observed_calls": 1}
    for _ in range(2):
        assert (
            client.post(
                path + "/usage", headers=headers, json={**fence, "usage": usage}
            ).status_code
            == 200
        )
    finished = {**fence, "status": "completed", "result": {"answer": "Synthetic"}, "usage": usage}
    for _ in range(2):
        response = client.post(path + "/complete", headers=headers, json=finished)
        assert response.json()["status"] == "completed", response.text
    assert (
        client.post(
            path + "/complete",
            headers=headers,
            json={**finished, "result": {"answer": "Different"}},
        ).status_code
        == 409
    )
    with database.session() as db:
        saved = db.get_one(AIJob, identity)
        assert saved.payload == {} and saved.usage["total_tokens"] == 15
    assert (
        client.post(AI + "/jobs/claim", headers=headers, json={"bridge_id": worker["id"]}).json()[
            "job"
        ]
        is None
    )


def test_revoking_the_bridge_key_prevents_new_claims(catalog):
    client, database = catalog
    client.app.state.settings.ai_synthetic_mode = True
    bridge, headers = connect_bridge(client, roles=["builder"])
    agent_id = UUID(bridge["agent_id"])
    with database.session() as db:
        key_id = db.scalars(select(AgentKey.id).where(AgentKey.agent_id == agent_id)).one()
    request = {"bridge_id": bridge["id"]}
    assert client.post(AI + "/jobs/claim", headers=headers, json=request).status_code == 200
    revoked = client.delete(f"/api/v1/admin/agents/{agent_id}/keys/{key_id}", headers=csrf(client))
    assert revoked.status_code == 204
    assert client.post(AI + "/jobs/claim", headers=headers, json=request).status_code == 401


def test_bridge_package_contains_only_the_two_explicit_allowlists(tmp_path):
    target = tmp_path / "synthetic-bridge.zip"
    build(target, bridge=True)
    with ZipFile(target) as archive:
        assert set(archive.namelist()) == set(PACKAGE + BRIDGE_FILES + METADATA)
        assert archive.testzip() is None
