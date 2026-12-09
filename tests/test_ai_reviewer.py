from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select
from test_ai_bridge import PROJECT, connect_bridge
from test_ai_packages import synthetic_package
from test_approvals_acceptance import approve
from test_approvals_api import observed_proposal, proposals
from test_scripts_api import catalog as catalog

from agentcore.ai.bridge_provider import AgentBridgeProvider
from agentcore.ai.provider import JobSpec
from agentcore.api.errors import ApiError
from agentcore.builder.context import prepare_builder
from agentcore.builder.contracts import BuildPackage, parse_builder
from agentcore.builder.packages import store_draft, validate_package
from agentcore.db.models import User
from agentcore.reviewer.service import (
    independent_session,
    parse_review,
    reviewer_payload,
    store_review,
)


def synthetic_review(digest, verdict="passed"):
    return {
        "package_digest": digest,
        "verdict": verdict,
        "summary": "Synthetic review",
        "findings": []
        if verdict != "changes_required"
        else [
            {
                "category": "business_rules",
                "severity": "high",
                "blocker": False,
                "file": "main.py",
                "line": 1,
                "end_line": 2,
                "description": "Clarify synthetic count behavior",
                "rationale": "An empty list is in scope",
                "correction": "Document the boundary result",
            }
        ],
        "limitations": ["Synthetic review without execution"],
    }


def test_invalid_or_contradictory_review_cannot_pass():
    digest = "a" * 64
    files = {"main.py": "def run(rows):\n    return len(rows)\n"}
    assert parse_review(synthetic_review(digest), digest, files).verdict == "passed"
    bad = synthetic_review(digest, "changes_required")
    assert parse_review(bad, digest, files).findings[0].blocker
    cases = (
        ({**bad, "verdict": "passed"}, "review_verdict_conflict"),
        ({**bad, "verdict": "surprising"}, "review_result_invalid"),
        ({**bad, "package_digest": "b" * 64}, "review_digest_changed"),
    )
    for value, error in cases:
        with pytest.raises(ApiError, match=error):
            parse_review(value, digest, files)
    with pytest.raises(ApiError, match="review_session_not_independent"):
        independent_session("synthetic-session", "synthetic-session")


def test_review_records_exact_digest_with_independent_same_agent_session(catalog):
    client, database = catalog
    settings = client.app.state.settings
    settings.ai_synthetic_mode = True
    bridge, _ = connect_bridge(client)
    observed_proposal(client, database, PROJECT)
    approved = approve(client, proposals(client, project=PROJECT)["items"][0])
    pipeline, request = uuid4(), UUID(approved["build"]["id"])
    provider = AgentBridgeProvider()
    with database.session.begin() as db:
        owner = db.scalars(select(User.id)).one()
        accepted, context = prepare_builder(
            db, owner, request, settings, allow_synthetic_transfer=True
        )
        result = parse_builder(
            synthetic_package(context["target_tool_id"], context["target_version"], {})
        )
        assert isinstance(result, BuildPackage)
        package = validate_package(result, accepted, attempt=1, max_bytes=65536)
        deadline = datetime.now(UTC) + timedelta(seconds=90)
        builder = provider.create_job(
            db,
            JobSpec(
                owner, PROJECT, pipeline, request, UUID(bridge["id"]), "builder", deadline, context
            ),
        )
        builder.status = "completed"
        builder.usage = {"source": "synthetic", "session_id": "synthetic-builder-turn"}
        artifact, _ = store_draft(db, builder, accepted, package)
        payload = reviewer_payload(
            db, accepted, artifact, {"status": "synthetic_fixture"}, settings
        )
        assert payload["package_digest"] == package.digest and "review_findings" not in payload
        job = provider.create_job(
            db,
            JobSpec(
                owner, PROJECT, pipeline, request, UUID(bridge["id"]), "reviewer", deadline, payload
            ),
        )
        job.status = "completed"
        job.usage = {"source": "synthetic", "session_id": "synthetic-reviewer-turn"}
        job.result = synthetic_review(package.digest, "changes_required")
        report = store_review(db, artifact, job)
        assert report.digest == package.digest and report.verdict == "changes_required"
        assert report.session_id == "synthetic-reviewer-turn"
        assert store_review(db, artifact, job).id == report.id
