from uuid import uuid4

import pytest
from sqlalchemy import select
from test_ai_pipeline import claim, complete, tick
from test_independent_tester import reviewed_draft
from test_scripts_api import catalog as catalog
from test_testing_storage import create_suite

from agentcore.analytics.aggregation import UsageFilter
from agentcore.analytics.build_costs import pipeline_cost, pipeline_page, skill_cost
from agentcore.api.errors import ApiError
from agentcore.db.models import User
from agentcore.registry.models import Skill


def test_pipeline_reservations_and_exact_tool_cost_are_independent(catalog):
    client, database = catalog
    create_suite(client, database)
    scope = UsageFilter(project="synthetic-bridge", synthetic=True)
    with database.session() as db:
        owner = db.scalars(select(User.id)).one()
        skill = db.scalars(select(Skill)).one()
        page = pipeline_page(db, owner, scope, 10, 0)
        assert page["total"] == 1
        [build] = page["items"]
        assert build["usage"]["total_tokens"] == 45 and build["usage"]["ai_jobs"] == 3
        assert build["usage"]["observed_model_calls"] == 3
        assert dict((row["key"], row["total_tokens"]) for row in build["by_role"]) == dict.fromkeys(
            ("builder", "reviewer", "tester"), 15
        )
        assert build["reservations"][0]["reserved_tokens"] == 20_000
        assert build["money"] is None and build["testing"]["observed_cpu_ms"] is None
        exact = skill_cost(db, owner, skill.id, scope)
        assert exact["family_usage"]["total_tokens"] == exact["exact_usage"]["total_tokens"] == 45
        assert exact["verified_executions"] == 0
        with pytest.raises(ApiError, match="analytics_pipeline_not_found"):
            pipeline_cost(db, uuid4(), build["pipeline_id"], scope)
        assert (
            pipeline_page(db, owner, scope.model_copy(update={"synthetic": False}), 10, 0)["total"]
            == 0
        )


def test_failed_job_spend_remains_visible(catalog):
    client, database = catalog
    bridge, _, _ = reviewed_draft(client, database)
    job = claim(client, bridge)
    complete(client, bridge, job, {"unexpected": True})
    tick(client, database)
    with database.session() as db:
        owner = db.scalars(select(User.id)).one()
        [row] = pipeline_page(db, owner, UsageFilter(synthetic=True), 10, 0)["items"]
        assert row["status"] == "failed" and row["publication"] is None
        assert row["usage"]["total_tokens"] == 45
