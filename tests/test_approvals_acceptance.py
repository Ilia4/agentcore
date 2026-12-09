from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from test_approvals_api import (
    API,
    MEDIAN,
    PROJECT,
    act,
    decision,
    detail,
    observed_proposal,
    proposals,
    stamp,
)
from test_approvals_publications import QUEUE, publication_payload, synthetic_draft
from test_compute_api import compute as compute
from test_patterns_groups import analyze, csrf, observation, request, upload
from test_scripts_api import catalog as catalog
from test_scripts_api import enroll
from test_skill_packages import sample_files

from agentcore.api.errors import ApiError
from agentcore.approvals.handoff import approved_build_input
from agentcore.approvals.models import (
    ApprovalDecision,
    ApprovalProposal,
    ApprovalRequirement,
    BuildRequest,
)
from agentcore.approvals.publications import register_publication
from agentcore.compute.models import ToolExecution
from agentcore.config import Settings
from agentcore.db.models import AuditLog, User
from agentcore.jobs.worker import run_one
from agentcore.main import create_app
from agentcore.registry.models import SkillVersion
from agentcore.registry.packages import check_package, create_version
from agentcore.registry.seed import fixture_packages, seed_catalog


def approve(client, view, **requirements):
    response = act(client, view, "approve", requirements={"rules_reviewed": True, **requirements})
    assert response.status_code == 200, response.text
    return detail(client, view)


def test_concurrent_approve_reject_and_audit(catalog):
    client, database = catalog
    observed_proposal(client, database)
    [view] = proposals(client)["items"]
    bodies = [
        decision(view, "approve", requirements={"rules_reviewed": True}),
        decision(view, "reject", reason="different_rules"),
    ]
    with ThreadPoolExecutor(2) as pool:
        futures = [pool.submit(act, client, view, payload) for payload in bodies]
        results = [future.result() for future in futures]
    assert sorted(result.status_code for result in results) == [200, 409]
    saved = next(result.json() for result in results if result.status_code == 200)
    with database.session() as db:
        [row] = db.scalars(select(ApprovalDecision)).all()
        assert str(row.id) == saved["id"]
        assert len(db.scalars(select(BuildRequest)).all()) == (1 if row.action == "approve" else 0)
        [audit] = db.scalars(
            select(AuditLog).where(AuditLog.action == f"approval.{row.action}")
        ).all()
        assert audit.details["decision_id"] == saved["id"]


def test_source_deletion_and_group_changes_invalidate_handoff_without_losing_approval(catalog):
    client, database = catalog
    left, _ = observed_proposal(client, database)
    peer = enroll(client, PROJECT, ["scripts:submit", "events:write"])
    right = upload(
        client, peer, MEDIAN.replace("    return", "  return"), "Synthetic median", "median values"
    )
    observation(client, peer, right, uuid4())
    analyze(client, database, project=PROJECT, refresh=True)
    [view] = proposals(client)["items"]
    approved = approve(client, view)
    build_id = UUID(approved["build"]["id"])
    group_path = f"/api/v1/patterns/groups/{view['group_id']}/decisions"
    split = client.post(
        group_path,
        headers=csrf(client),
        json={
            "action": "split",
            "reason": "reviewed_evidence",
            "script_ids": [right["id"]],
        },
    )
    assert split.status_code == 200, split.text
    assert detail(client, view)["build"]["requires_reconsideration"]
    delete = client.delete("/api/v1/scripts/" + left["id"], headers=csrf(client))
    assert delete.status_code == 204, delete.text
    stale = detail(client, view)
    assert stale["decision_status"] == "approved" and stale["evidence_status"] == "stale"
    assert not stale["candidate"]["source_ids"]
    assert stale["history"][0]["action"] == "approve"
    with database.session() as db:
        [record] = db.scalars(select(ApprovalProposal)).all()
        approval = db.scalars(select(ApprovalDecision)).one()
        assert approval.proposal_id == record.id
        assert approval.checks["source_count"] == 2
        assert db.get_one(ApprovalRequirement, (record.id, 1)).details == {"rules_reviewed": True}
        owner = record.owner_id
    with pytest.raises(ApiError, match="approval_build_blocked"), database.session.begin() as db:
        approved_build_input(db, owner, build_id, Settings())


def test_registry_coverage_appearing_after_approval_blocks_handoff(compute):
    client, db_factory, settings, _ = compute
    project = "synthetic-approval-late-registry"
    code = "import pandas\ndef total(data):\n    return data.groupby('sku').sum()\n"
    observed_proposal(client, db_factory, project, code, "Сумма количества по группам")
    [view] = proposals(client, project=project)["items"]
    approved = approve(client, view)
    packages = fixture_packages(Path("tools/fixtures"))
    seed_catalog(settings, "synthetic-admin", project, packages)
    refreshed = detail(client, view)
    assert refreshed["build"]["requires_reconsideration"]
    with db_factory.session.begin() as db:
        owner = db.get_one(ApprovalProposal, UUID(view["id"])).owner_id
        with pytest.raises(ApiError, match="approval_build_blocked"):
            approved_build_input(db, owner, UUID(approved["build"]["id"]), settings)
    queued = request(client, project=project, refresh=True)
    assert queued.status_code == 202
    assert run_one(db_factory, settings)
    covered = detail(client, view)
    assert covered["candidate"]["status"] == "existing_tool"
    assert covered["decision_status"] == "approved"
    assert proposals(client, status="pending", project=project)["total"] == 0


def test_known_currency_conflict_prevents_merge(catalog):
    client, database = catalog
    for currency in ("USD", "EUR"):
        code = (
            "import statistics\ndef center(rows):\n"
            f"    return ('{currency}', statistics.median(rows))\n"
        )
        observed_proposal(client, database, code=code)
    left, right = proposals(client)["items"]
    result = act(client, left, "merge", target={**stamp(right), "candidate_id": right["id"]})
    assert result.status_code == 409 and result.json()["code"] == "pattern_conflict"
    assert proposals(client, status="pending")["total"] == 2


def test_f25_requires_review_of_fixed_rules_even_when_ast_matches(catalog):
    client, database = catalog
    agent = enroll(client, PROJECT, ["scripts:submit", "events:write"])
    for excluded in ("returned", "draft"):
        code = (
            "import math\ndef net_sales(entries):\n"
            '    return sum(entry["units"] for entry in entries '
            f'if entry["state"] != "{excluded}")\n'
        )
        source = upload(client, agent, code, "Synthetic order filter", "sum quantity")
        for _ in range(2):
            observation(client, agent, source, uuid4())
    analyze(client, database, project=PROJECT)
    [view] = proposals(client, status="pending")["items"]
    group = client.get("/api/v1/patterns/groups/" + view["group_id"]).json()
    assert len(group["scripts"]) == 2 and group["pairs"][0]["score"] >= 0.8
    denied = act(client, view, "approve", requirements={"rules_reviewed": False})
    assert denied.status_code == 422 and denied.json()["code"] == "approval_rules_required"
    with database.session() as db:
        assert db.scalars(select(BuildRequest)).first() is None
    reviewed = approve(client, view, filtering="Exclude returned orders. Keep drafts.")
    assert reviewed["requirements"]["filtering"] == "Exclude returned orders. Keep drafts."


def test_foreign_owner_and_viewer_permissions(catalog, migrated_db):
    client, database = catalog
    observed_proposal(client, database)
    [view] = proposals(client)["items"]
    with database.session.begin() as db:
        owner = db.scalars(select(User)).one()
        db.add(
            User(
                username="synthetic-other-owner",
                password_hash=owner.password_hash,
                role_name="admin",
            )
        )
    with TestClient(create_app(Settings(database_url=migrated_db))) as peer:
        assert (
            peer.post(
                "/api/v1/auth/session",
                headers={"X-AgentCore-Request": "1"},
                json={
                    "username": "synthetic-other-owner",
                    "password": "synthetic-only fixture password",
                },
            ).status_code
            == 200
        )
        assert peer.get(API + "/" + view["id"]).status_code == 404
        assert proposals(peer, project=PROJECT)["total"] == 0
    with database.session.begin() as db:
        owner = db.scalars(select(User).where(User.username == "synthetic-admin")).one()
        owner.role_name = "viewer"
    assert client.get(API + "/" + view["id"]).status_code == 200
    assert act(client, view, "reject").status_code == 403
    response = client.post(
        f"{API}/modes/{PROJECT}", headers=csrf(client), json={"mode": "observation"}
    )
    assert response.status_code == 403


def test_new_permissions_require_new_version_and_playground_remains_closed(catalog, migrated_db):
    client, database = catalog
    observed_proposal(client, database)
    [view] = proposals(client)["items"]
    approved = approve(client, view)
    old_id, old_version, old_digest = synthetic_draft(database, approved)
    old_path = f"{QUEUE}/{old_id}/decisions"
    revised = client.post(
        old_path,
        headers=csrf(client),
        json=publication_payload(
            old_version, old_digest, "request_revision", comment="Document the new input."
        ),
    )
    assert revised.status_code == 200, revised.text
    assert act(client, detail(client, view), "restore").status_code == 200
    approved = approve(client, detail(client, view))
    package = check_package(
        sample_files(
            tool_id="synthetic_approval_draft",
            version="1.1.0",
            required_permissions=["artifacts:read"],
        )
    )
    with database.session.begin() as db:
        proposal = db.get_one(ApprovalProposal, UUID(view["id"]))
        build = db.get_one(BuildRequest, UUID(approved["build"]["id"]))
        build.status = "awaiting_publication"
        skill, version = create_version(db, proposal.owner_id, PROJECT, package)
        review = register_publication(db, proposal.owner_id, build.id, version.id)
        new_id, new_version = str(review.id), str(version.id)
    assert new_version != old_version and package.digest != old_digest
    draft_path = f"{QUEUE}/{new_id}"
    shown = client.get(draft_path + "/package").json()
    assert shown["manifest"]["required_permissions"] == ["artifacts:read"]
    assert shown["previous_version"] == "1.0.0"
    denied = client.post(
        draft_path + "/decisions",
        headers=csrf(client),
        json=publication_payload(old_version, old_digest),
    )
    assert denied.status_code == 409 and denied.json()["code"] == "approval_package_changed"
    denied = client.post(
        draft_path + "/decisions",
        headers=csrf(client),
        json=publication_payload(new_version, package.digest),
    )
    assert denied.status_code == 409 and denied.json()["code"] == "publication_blocked"
    with TestClient(
        create_app(
            Settings(
                database_url=migrated_db,
                environment="test",
                execution_mode="trusted_fixture",
                registry_fixture_mode=True,
            )
        )
    ) as playground:
        assert (
            playground.post(
                "/api/v1/auth/session",
                headers={"X-AgentCore-Request": "1"},
                json={"username": "synthetic-admin", "password": "synthetic-only fixture password"},
            ).status_code
            == 200
        )
        attempt = playground.post(
            "/api/v1/tools/synthetic_approval_draft/versions/1.1.0/execute",
            headers=csrf(playground),
            json={
                "task_id": str(uuid4()),
                "idempotency_key": str(uuid4()),
                "expected_digest": package.digest,
                "parameters": {"rows": [1, 2]},
            },
        )
        assert attempt.status_code == 404 and attempt.json()["code"] == "tool_unavailable"
    with database.session() as db:
        assert {item.status for item in db.scalars(select(SkillVersion)).all()} == {"draft"}
        assert db.scalars(select(ToolExecution)).first() is None
