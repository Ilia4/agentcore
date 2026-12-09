from concurrent.futures import ThreadPoolExecutor
from uuid import UUID, uuid4

from sqlalchemy import select
from test_approvals_publications import publication_payload
from test_patterns_groups import csrf
from test_scripts_api import catalog as catalog
from test_scripts_api import enroll
from test_testing_storage import TESTING, confirm_suite, create_suite, queue

from agentcore.approvals.publications import register_publication
from agentcore.builder.models import BuildArtifact
from agentcore.pipeline.models import PipelineRun
from agentcore.pipeline.service import transition
from agentcore.registry.models import Skill, SkillActive, SkillVersion
from agentcore.testing.models import RunRecord


def test_generated_package_cannot_publish_or_execute_from_blocked_run(catalog):
    client, database = catalog
    suite = confirm_suite(client, create_suite(client, database))
    queued = queue(client, suite).json()
    from test_ai_pipeline import tick

    tick(client, database)
    run = client.get(TESTING + "/runs/" + queued["id"]).json()
    assert run["status"] == "sandbox_unavailable"
    with database.session.begin() as db:
        candidate = db.get_one(PipelineRun, UUID(suite["pipeline_id"]))
        artifact = db.get_one(BuildArtifact, candidate.artifact_id)
        version = db.get_one(SkillVersion, artifact.version_id)
        skill = db.get_one(Skill, version.skill_id)
        # A pending decision is an integration fixture. No pass or admission is inserted.
        transition(db, candidate, "awaiting_publication")
        review = register_publication(
            db,
            candidate.owner_id,
            candidate.build_request_id,
            version.id,
            test_run_id=UUID(run["id"]),
        )
        version_id, code, version_name = str(version.id), skill.tool_id, version.version
        endpoint = f"/api/v1/approvals/publications/{review.id}"
    view = client.get(endpoint).json()
    assert view["checks"]["verified_oracles"] is True
    assert view["checks"]["mandatory_tests"] is False and view["checks"]["safe_runtime"] is False
    assert view["checks"]["security_review"] is True
    assert (
        client.post(
            endpoint + "/decisions", json=publication_payload(version_id, suite["package_digest"])
        ).status_code
        == 403
    )
    with ThreadPoolExecutor(2) as pool:
        replies = list(
            pool.map(
                lambda _: client.post(
                    endpoint + "/decisions",
                    headers=csrf(client),
                    json=publication_payload(version_id, suite["package_digest"]),
                ),
                range(2),
            )
        )
    assert all(
        reply.status_code == 409 and reply.json()["code"] == "publication_blocked"
        for reply in replies
    )
    client.app.state.settings.registry_fixture_mode = True
    client.app.state.settings.execution_mode = "trusted_fixture"
    agent = enroll(client, suite["project"], ["tools:search", "tools:execute"])
    assert (
        client.post("/api/v1/tools/search", headers=agent, json={"query": "median"}).json()["items"]
        == []
    )
    assert (
        client.get(f"/api/v1/tools/{code}/versions/{version_name}", headers=agent).status_code
        == 404
    )
    execution = client.post(
        f"/api/v1/tools/{code}/versions/{version_name}/execute",
        headers=agent,
        json={
            "task_id": str(uuid4()),
            "idempotency_key": "synthetic-test",
            "parameters": {"rows": [1]},
            "expected_digest": suite["package_digest"],
        },
    )
    assert execution.status_code == 404
    with database.session() as db:
        assert db.get_one(SkillVersion, UUID(version_id)).status == "draft"
        assert db.scalars(select(SkillActive)).first() is None
        assert db.get_one(RunRecord, UUID(run["id"])).verification_id is None
