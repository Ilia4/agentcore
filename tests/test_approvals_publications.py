from uuid import UUID, uuid4

import pytest
from sqlalchemy import select
from test_approvals_api import API, PROJECT, act, detail, observed_proposal, proposals
from test_patterns_groups import csrf
from test_scripts_api import catalog as catalog
from test_skill_packages import sample_files

from agentcore.api.errors import ApiError
from agentcore.approvals.models import ApprovalProposal, BuildRequest
from agentcore.approvals.publications import register_publication
from agentcore.compute.models import ToolExecution
from agentcore.registry.models import SkillActive, SkillVersion
from agentcore.registry.packages import check_package, create_version

QUEUE = API + "/publications"


def synthetic_draft(database, proposal, project=PROJECT, tool_id="synthetic_approval_draft"):
    """Register a synthetic draft without a Builder, review, test or execution."""
    with database.session.begin() as db:
        row = db.get_one(ApprovalProposal, UUID(proposal["id"]))
        build = db.get_one(BuildRequest, UUID(proposal["build"]["id"]))
        build.status = "awaiting_publication"
        package = check_package(sample_files(tool_id=tool_id))
        skill, version = create_version(db, row.owner_id, project, package)
        skill.candidate_ref = row.id
        db.flush()
        review = register_publication(db, row.owner_id, build.id, version.id)
        assert register_publication(db, row.owner_id, build.id, version.id).id == review.id
        return str(review.id), str(version.id), package.digest


def ready_draft(client, database, project=PROJECT):
    observed_proposal(client, database, project)
    [view] = proposals(client, project=project)["items"]
    response = act(client, view, "approve", requirements={"rules_reviewed": True})
    assert response.status_code == 200, response.text
    return synthetic_draft(database, detail(client, view), project)


def publication_payload(version, digest, action="publish", **kw):
    return {
        "action": action,
        "request_key": str(uuid4()),
        "expected_decision_id": None,
        "version_id": version,
        "package_digest": digest,
        "reason": "reviewed",
        **kw,
    }


def test_publication_gate_and_independent_checks_remain_closed(catalog):
    client, database = catalog
    assert client.get(QUEUE).json() == {"items": [], "total": 0}
    identity, version, digest = ready_draft(client, database)
    path = f"{QUEUE}/{identity}"
    pending = client.get(path).json()
    assert pending["status"] == "pending" and pending["checks"]["package_integrity"]
    assert pending["checks"]["permissions_match"] and pending["checks"]["current_evidence"]
    assert pending["checks"]["independent_review"] is None
    assert pending["checks"]["mandatory_tests"] is None
    assert not pending["checks"]["safe_runtime"]
    package = client.get(path + "/package").json()
    assert package["digest"] == digest and package["version_id"] == version
    assert "def run(parameters)" in package["source"]
    assert package["test_files"] == ["tests/test_main.py"] and package["previous_version"] is None
    assert client.get(QUEUE, params={"project": "synthetic-other"}).json()["total"] == 0
    assert client.get(QUEUE, params={"project": PROJECT, "status": "pending"}).json()["total"] == 1
    data = publication_payload(version, digest)
    assert client.post(path + "/decisions", json=data).status_code == 403
    for extra, code in (
        ({"package_digest": "0" * 64}, "approval_package_changed"),
        ({"version_id": str(uuid4())}, "approval_package_changed"),
        ({}, "publication_blocked"),
        ({"action": "rerun_review"}, "approval_checks_unavailable"),
        ({"action": "rerun_tests"}, "approval_checks_unavailable"),
    ):
        result = client.post(path + "/decisions", headers=csrf(client), json={**data, **extra})
        assert result.status_code == 409 and result.json()["code"] == code
    with database.session() as db:
        assert db.get_one(SkillVersion, UUID(version)).status == "draft"
        assert db.scalars(select(SkillActive)).first() is None
        assert db.scalars(select(ToolExecution)).first() is None
    response = client.post(
        path + "/decisions",
        headers=csrf(client),
        json=publication_payload(version, digest, "reject"),
    )
    assert response.status_code == 200 and response.json()["new_status"] == "rejected"
    assert client.get(path).json()["development_status"] == "cancelled"
    assert client.get(path).json()["history"][0]["package_digest"] == digest


def test_foreign_draft_cannot_enter_approved_project(catalog):
    client, database = catalog
    observed_proposal(client, database)
    [view] = proposals(client)["items"]
    assert act(client, view, "approve", requirements={"rules_reviewed": True}).status_code == 200
    with pytest.raises(ApiError, match="publication_not_found"):
        synthetic_draft(database, detail(client, view), "synthetic-other")
    assert client.get(QUEUE).json()["total"] == 0


def test_revision_versions_requirements_without_replacing_draft(catalog):
    client, database = catalog
    identity, version, digest = ready_draft(client, database)
    path = f"{QUEUE}/{identity}"
    data = publication_payload(version, digest, "request_revision")
    reply = client.post(path + "/decisions", headers=csrf(client), json=data)
    assert reply.status_code == 422 and reply.json()["code"] == "approval_revision_required"
    data.update(
        comment="Keep synthetic order",
        reason="requirements_change",
        requirements={"nulls": "Skip empty cells", "constraints": "Keep row order"},
    )
    saved = client.post(path + "/decisions", headers=csrf(client), json=data)
    assert saved.status_code == 200 and saved.json()["new_status"] == "revision_requested"
    repeat = client.post(path + "/decisions", headers=csrf(client), json=data)
    assert repeat.json()["id"] == saved.json()["id"]
    reviewed = client.get(path).json()
    assert reviewed["revision"]["status"] == "awaiting_builder"
    assert reviewed["revision"]["requirements_revision"] == 2
    assert reviewed["approved_requirements"]["nulls"] is None
    assert client.get(path + "/package").json()["digest"] == digest
    proposal = client.get(API + "/" + reviewed["proposal_id"]).json()
    assert proposal["requirements"]["operator_comment"] == "Keep synthetic order"
    assert proposal["requirements"]["nulls"] == "Skip empty cells"
    assert proposal["requirements"]["rules_reviewed"] is False
    assert proposal["build"]["requires_reconsideration"]
    with database.session() as db:
        assert len(db.scalars(select(SkillVersion)).all()) == 1
