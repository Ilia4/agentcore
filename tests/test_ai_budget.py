from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest
from sqlalchemy import select
from test_ai_bridge import ADMIN, AI, PROJECT, connect_bridge
from test_approvals_acceptance import approve
from test_approvals_api import observed_proposal, proposals
from test_patterns_groups import csrf
from test_scripts_api import catalog as catalog

from agentcore.ai.bridge_provider import AgentBridgeProvider
from agentcore.ai.budget import BudgetLimits, reserve
from agentcore.ai.models import BudgetReservation
from agentcore.ai.provider import JobSpec
from agentcore.api.errors import ApiError
from agentcore.db.models import User
from agentcore.pipeline.models import PipelineRun
from agentcore.pipeline.service import start


def setup(client, db_factory):
    client.app.state.settings.ai_synthetic_mode = True
    bridge, bearer = connect_bridge(client, roles=["builder"])
    observed_proposal(client, db_factory, PROJECT)
    approved = approve(client, proposals(client, project=PROJECT)["items"][0])
    with db_factory.session.begin() as db:
        owner = db.scalars(select(User.id)).one()
        build = UUID(approved["build"]["id"])
        run = start(db, owner, build, client.app.state.settings, allow_synthetic_transfer=True)
        return bridge, bearer, owner, build, run.id


def policy(client, **limits):
    response = client.post(
        ADMIN + "/budgets",
        headers=csrf(client),
        json={
            "project": PROJECT,
            "limits": BudgetLimits(**limits).model_dump(mode="json"),
        },
    )
    assert response.status_code == 200, response.text


def reserve_job(database, owner, build, bridge, pipeline, *, tokens=75):
    with database.session.begin() as db:
        job = AgentBridgeProvider().create_job(
            db,
            JobSpec(
                owner,
                PROJECT,
                pipeline,
                build,
                UUID(bridge["id"]),
                "builder",
                datetime.now(UTC) + timedelta(seconds=90),
                {"purpose": "Synthetic bounded computation"},
            ),
        )
        reserve(db, job, tokens=tokens, calls=1)
        db.get_one(PipelineRun, pipeline).active_job_id = job.id
        return job.id


def test_concurrent_budget_reservation_and_unknown_result_hold(catalog):
    client, database = catalog
    bridge, bearer, owner, build, pipeline = setup(client, database)
    policy(client, max_tokens=100)

    def schedule(_):
        try:
            return reserve_job(database, owner, build, bridge, pipeline)
        except ApiError as exc:
            return exc.code

    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(schedule, range(2)))
    assert results.count("token_budget_exceeded") == 1
    [identity] = [value for value in results if isinstance(value, UUID)]
    claim = client.post(
        AI + "/jobs/claim", headers=bearer, json={"bridge_id": bridge["id"]}
    ).json()["job"]
    assert claim["job_id"] == str(identity)
    fence = {key: claim[key] for key in ("bridge_id", "attempt_id", "lease")}
    receipt = client.post(
        f"{AI}/jobs/{identity}/complete",
        headers=bearer,
        json={
            **fence,
            "status": "completed",
            "result": {"proposed": "Synthetic draft"},
        },
    )
    assert receipt.json()["status"] == "unknown"
    with database.session() as db:
        row = db.get_one(BudgetReservation, identity)
        assert row.status == "held" and row.observed_tokens is None and row.tokens == 75
    settings_view = client.get("/api/v1/admin/settings", params={"project": PROJECT})
    assert settings_view.status_code == 200, settings_view.text
    settings_data = settings_view.json()
    assert settings_data["budget_editable"] is True
    assert settings_data["budgets"]["max_tokens"] == 100
    totals = settings_data["budget_status"]
    assert totals["tokens_held"] == 75
    assert totals["tokens_observed"] is None and totals["unknown_jobs"] == 1
    assert totals["available_daily_tokens"] is None
    with pytest.raises(ApiError, match="token_budget_exceeded"):
        reserve_job(database, owner, build, bridge, pipeline)


def test_decimal_cost_gate_and_synthetic_usage_bound(catalog):
    client, database = catalog
    bridge, bearer, owner, build, pipeline = setup(client, database)
    policy(client, max_money="0.0001", currency="USD")
    with pytest.raises(ApiError, match="unknown_price"):
        reserve_job(database, owner, build, bridge, pipeline)
    response = client.post(
        ADMIN + "/prices",
        headers=csrf(client),
        json={
            "provider": "custom",
            "model": "synthetic-bridge",
            "version": "synthetic-v1",
            "currency": "USD",
            "input_rate": "2.00",
            "output_rate": "8.00",
            "cached_rate": "0.50",
            "effective_at": datetime.now(UTC).isoformat(),
        },
    )
    assert response.status_code == 201, response.text
    with pytest.raises(ApiError, match="monetary_budget_exceeded"):
        reserve_job(database, owner, build, bridge, pipeline)
    policy(client, max_money="0.01", currency="USD")
    identity = reserve_job(database, owner, build, bridge, pipeline)
    attempt = client.post(
        AI + "/jobs/claim", headers=bearer, json={"bridge_id": bridge["id"]}
    ).json()["job"]
    fence = {key: attempt[key] for key in ("bridge_id", "attempt_id", "lease")}
    reply = client.post(
        f"{AI}/jobs/{identity}/complete",
        headers=bearer,
        json={
            **fence,
            "status": "completed",
            "result": {"ok": True},
            "usage": {"source": "synthetic", "total_tokens": 76, "observed_calls": 1},
        },
    )
    assert reply.json()["error"] == "token_budget_exceeded"
    with database.session() as db:
        row = db.get_one(BudgetReservation, identity)
        assert row.status == "settled" and row.observed_tokens == 76
        assert row.estimated_ceiling is not None and float(row.estimated_ceiling) == 0.0006
