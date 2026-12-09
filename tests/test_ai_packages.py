import json
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select
from test_ai_bridge import PROJECT, connect_bridge
from test_approvals_acceptance import approve
from test_approvals_api import observed_proposal, proposals
from test_scripts_api import catalog as catalog
from test_skill_packages import sample_files

from agentcore.ai.bridge_provider import AgentBridgeProvider
from agentcore.ai.provider import JobSpec
from agentcore.api.errors import ApiError
from agentcore.builder.context import prepare_builder
from agentcore.builder.contracts import BuildPackage, parse_builder
from agentcore.builder.generalization import EDGE_CASES
from agentcore.builder.packages import bounded_diff, store_draft, validate_package
from agentcore.db.models import User
from agentcore.registry.models import SkillActive, SkillVersion


def synthetic_package(tool_id, revision, rules, *, changed=False):
    files = sample_files(tool_id=tool_id, version=revision)
    if changed:
        files["README.md"] += "\nSynthetic correction documented."
    return {
        "kind": "package",
        "name": "Synthetic count",
        "purpose": "Synthetic row count",
        "algorithm": "Count rows",
        "parameterization": "Accept rows as a parameter.",
        "preserved_rules": list(rules.values()),
        "assumptions": ["Synthetic rows"],
        "limitations": ["One list"],
        "dependency_justification": [],
        "required_permissions": [],
        "test_scenarios": ["Empty input"],
        "plan": {
            "parameters": [{"name": "rows", "description": "Synthetic rows"}],
            "rules": rules,
            "edge_cases": dict.fromkeys(EDGE_CASES, "documented"),
        },
        "files": files,
    }


def test_packages_use_exact_identity_and_reuse_unchanged_content(catalog):
    client, database = catalog
    settings = client.app.state.settings
    settings.ai_synthetic_mode = True
    bridge, _ = connect_bridge(client, roles=["builder"])
    observed_proposal(client, database, PROJECT)
    approved = approve(client, proposals(client, project=PROJECT)["items"][0])
    pipeline = uuid4()
    with database.session.begin() as db:
        owner = db.scalars(select(User.id)).one()
        accepted, context = prepare_builder(
            db, owner, UUID(approved["build"]["id"]), settings, allow_synthetic_transfer=True
        )
        kind = context["target_tool_id"]
        [first, duplicate, changed] = [
            parse_builder(synthetic_package(kind, f"1.0.{index}", {}, changed=index == 2))
            for index in range(3)
        ]
        assert isinstance(first, BuildPackage)
        for label, extra in (
            ("invalid_package_paths", {"../outside.py": "temporary synthetic text"}),
            (
                "builder_permissions_denied",
                {
                    "manifest.json": json.dumps(
                        {
                            **json.loads(first.files["manifest.json"]),
                            "required_permissions": ["artifacts:read"],
                        }
                    )
                },
            ),
            (
                "builder_dependencies_denied",
                {
                    "manifest.json": json.dumps(
                        {
                            **json.loads(first.files["manifest.json"]),
                            "dependencies": [{"name": "synthetic-extra", "version": "1.0.0"}],
                        }
                    ),
                    "requirements.lock": "synthetic-extra==1.0.0",
                },
            ),
        ):
            with pytest.raises(ApiError, match=label):
                validate_package(
                    first.model_copy(update={"files": {**first.files, **extra}}),
                    accepted,
                    attempt=1,
                    max_bytes=65536,
                )
        pieces = []
        for attempt, parsed in enumerate((first, duplicate, changed), 1):
            assert isinstance(parsed, BuildPackage)
            job = AgentBridgeProvider().create_job(
                db,
                JobSpec(
                    owner,
                    PROJECT,
                    pipeline,
                    accepted.request_id,
                    UUID(bridge["id"]),
                    "builder",
                    datetime.now(UTC) + timedelta(seconds=90),
                    {},
                ),
            )
            job.status = "completed"
            checked = validate_package(parsed, accepted, attempt=attempt, max_bytes=65536)
            pieces.append(store_draft(db, job, accepted, checked))
        assert [new for _, new in pieces] == [True, False, True]
        assert pieces[0][0].id == pieces[1][0].id
        assert pieces[2][0].digest != pieces[0][0].digest
        versions = db.scalars(select(SkillVersion)).all()
        assert {item.version for item in versions} == {"1.0.0", "1.0.2"}
        assert {item.status for item in versions} == {"draft"}
        assert {item.origin for item in versions} == {"draft_upload"}
        assert db.scalars(select(SkillActive)).first() is None


def test_diff_is_bounded_by_bytes_and_lines():
    ordinary, truncated = bounded_diff("one", "two", "source", "draft")
    assert "-one" in ordinary and "+two" in ordinary and not truncated
    compact, truncated = bounded_diff("a", "я" * 50_000, "source", "draft")
    assert truncated and all(len(line.encode()) < 32 * 1024 for line in compact)
