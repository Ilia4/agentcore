from uuid import uuid4

import pytest
from sqlalchemy import delete, select, update
from sqlalchemy.exc import DBAPIError, IntegrityError

from agentcore.api.errors import ApiError
from agentcore.approvals.models import (
    ApprovalDecision,
    ApprovalProposal,
    ApprovalRequirement,
    BuildRequest,
)
from agentcore.approvals.workflow import proposal_transition
from agentcore.db.connection import Database
from agentcore.identity.models import User
from agentcore.jobs.models import Job


@pytest.mark.parametrize(
    ("status", "action", "expected"),
    [
        ("pending", "approve", "approved"),
        ("approved", "request_changes", "changes_requested"),
        ("deferred", "restore", "pending"),
        ("rejected", "restore", "pending"),
        ("pending", "merge", "merged"),
    ],
)
def test_supported_proposal_transitions(status, action, expected):
    assert proposal_transition(status, action) == expected


def test_invalid_transitions_leave_decision_untouched():
    for status, action in [("merged", "restore"), ("approved", "reject"), ("stale", "approve")]:
        with pytest.raises(ApiError) as error:
            proposal_transition(status, action)
        assert error.value.status == 409


def test_workflow_persists_requirements_separately_and_protects_history(migrated_db):
    database = Database(migrated_db)
    owner, identity, record = uuid4(), uuid4(), uuid4()
    digest = "f" * 64
    with database.session.begin() as db:
        db.add(
            User(id=owner, username="synthetic-owner", password_hash="synthetic", role_name="admin")
        )
        db.flush()
        db.add(
            ApprovalProposal(
                id=identity,
                owner_id=owner,
                project_slug="synthetic-approvals",
                status="approved",
                evidence_version=1,
                evidence_digest=digest,
                last_decision_id=record,
            )
        )
        db.flush()
        db.add(
            ApprovalRequirement(
                proposal_id=identity,
                revision=1,
                evidence_version=1,
                evidence_digest=digest,
                details={"synthetic": True},
            )
        )
        db.flush()
        db.add_all(
            [
                BuildRequest(proposal_id=identity, requirements_revision=1),
                ApprovalDecision(
                    id=record,
                    proposal_id=identity,
                    request_key=uuid4(),
                    request_digest=digest,
                    actor_id=owner,
                    actor_role="admin",
                    owner_id=owner,
                    project_slug="synthetic-approvals",
                    evidence_version=1,
                    evidence_digest=digest,
                    stage="proposal",
                    action="approve",
                    reason="reviewed",
                    previous_status="pending",
                    new_status="approved",
                    checks={"sources": True},
                ),
            ]
        )
    with database.session() as db:
        build = db.scalars(select(BuildRequest)).one()
        assert build.status == "awaiting_builder" and build.job_id is None
        assert db.scalars(select(Job)).first() is None

    with pytest.raises(IntegrityError), database.session.begin() as db:
        db.add(BuildRequest(proposal_id=identity, requirements_revision=1))
    with pytest.raises(IntegrityError), database.session.begin() as db:
        db.execute(update(BuildRequest).values(status="synthetic-unknown"))
    for statement in (
        update(ApprovalDecision).values(reason="overwritten"),
        delete(ApprovalDecision),
        update(ApprovalRequirement).values(details={}),
        delete(ApprovalRequirement),
    ):
        with pytest.raises(DBAPIError, match="append-only"), database.session.begin() as db:
            db.execute(statement)
    with database.session() as db:
        assert db.get_one(ApprovalDecision, record).new_status == "approved"
    database.engine.dispose()
