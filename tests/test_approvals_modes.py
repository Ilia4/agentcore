from uuid import UUID, uuid4

import pytest
from sqlalchemy import select
from test_approvals_api import API, PROJECT, act, detail, observed_proposal, proposals
from test_patterns_groups import csrf
from test_scripts_api import catalog as catalog

from agentcore.api.errors import ApiError
from agentcore.approvals.handoff import approved_build_input
from agentcore.approvals.models import BuildRequest
from agentcore.config import Settings
from agentcore.db.models import AuditLog
from agentcore.jobs.models import Job


def test_modes_keep_observation_read_only_and_gate_builder_handoff(catalog):
    client, database = catalog
    source, _ = observed_proposal(client, database)
    [view] = proposals(client)["items"]
    path = f"{API}/modes/{PROJECT}"
    assert client.get(path).json()["mode"] == "manual"
    assert client.get(f"{API}/modes/synthetic-other").status_code == 404
    assert client.post(path, json={"mode": "observation"}).status_code == 403
    response = client.post(path, headers=csrf(client), json={"mode": "semi_auto"})
    assert response.status_code == 409 and response.json()["code"] == "semi_auto_unavailable"
    for _ in range(2):
        response = client.post(path, headers=csrf(client), json={"mode": "observation"})
        assert response.json()["mode"] == "observation"
    observed = detail(client, view)
    assert observed["approval_mode"] == "observation"
    result = act(client, observed, "approve", requirements={"rules_reviewed": True})
    assert result.status_code == 409 and result.json()["code"] == "approval_mode_blocks_build"
    with database.session() as db:
        assert db.scalars(select(BuildRequest)).first() is None

    assert (
        client.post(path, headers=csrf(client), json={"mode": "manual"}).json()["mode"] == "manual"
    )
    assert (
        act(
            client, detail(client, view), "approve", requirements={"rules_reviewed": True}
        ).status_code
        == 200
    )
    requested = detail(client, view)
    build_id = UUID(requested["build"]["id"])
    with database.session.begin() as db:
        owner = db.scalars(
            select(AuditLog.actor_id).where(AuditLog.action == "approval.approve")
        ).one()
        approved = approved_build_input(db, owner, build_id, Settings())
        assert approved.source_ids == [UUID(source["id"])]
        assert approved.evidence_digest == requested["evidence_digest"]
        assert approved.requirements.rules_reviewed
        assert set(db.scalars(select(Job.kind))) == {"pattern.analyze"}
    with pytest.raises(ApiError, match="approval_build_not_found"), database.session.begin() as db:
        approved_build_input(db, uuid4(), build_id, Settings())
    assert client.post(path, headers=csrf(client), json={"mode": "observation"}).status_code == 200
    with (
        pytest.raises(ApiError, match="approval_mode_blocks_build"),
        database.session.begin() as db,
    ):
        approved_build_input(db, owner, build_id, Settings())
    with database.session() as db:
        audits = db.scalars(
            select(AuditLog).where(AuditLog.action == "approval.mode_changed")
        ).all()
        assert len(audits) == 3
        assert {(item.details["previous_mode"], item.details["new_mode"]) for item in audits} == {
            ("manual", "observation"),
            ("observation", "manual"),
        }
