from datetime import UTC, datetime
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import select
from test_scripts_api import catalog as catalog
from test_testing_storage import create_suite

from agentcore.analytics.aggregation import UsageFilter
from agentcore.analytics.economics import (
    EvaluationExpenses,
    EvaluationObservation,
    EvaluationPair,
    SimulationInput,
    comparable,
    economics,
    measured_economy,
    register_evaluation_pair,
    simulate,
)
from agentcore.api.errors import ApiError
from agentcore.db.models import Agent, User
from agentcore.registry.lifecycle import checked_package
from agentcore.registry.models import SkillVersion


def test_independent_simulation_examples():
    data = SimulationInput(build=45_000, baseline_per_use=8000, agentcore_per_use=2000, uses=30)
    result = simulate(data)
    assert (result.baseline_total, result.runtime_total, result.full_total) == (
        240_000,
        60_000,
        105_000,
    )
    assert (result.gross, result.net, result.break_even) == (180_000, 135_000, 8)
    assert result.percent_reduction == Decimal("56.25") and result.mode == "simulation"
    assert (
        simulate(data.model_copy(update={"baseline_per_use": Decimal(0)})).percent_reduction is None
    )
    assert simulate(data.model_copy(update={"baseline_per_use": None})).net is None
    negative = simulate(data.model_copy(update={"agentcore_per_use": Decimal(9000)}))
    assert negative.net == -75_000 and negative.break_even is None
    equal = simulate(
        data.model_copy(update={"agentcore_per_use": Decimal(8000), "build": Decimal(0)})
    )
    assert equal.net == 0 and equal.state == "not_profitable"
    assert measured_economy(180_000, 30, None)["net_tokens"] is None
    observed = measured_economy(
        180_000,
        30,
        EvaluationExpenses(
            build_tokens=45000,
            maintenance_tokens=0,
            fixed_maintenance_tokens=0,
            variable_maintenance_per_use=0,
            evidence_digest="f" * 64,
        ),
    )
    assert observed["net_tokens"] == 135_000 and observed["break_even"] == 8


def test_pair_ingestion_is_exact_scoped_and_idempotent(catalog):
    client, database = catalog
    suite = create_suite(client, database)
    with database.session.begin() as db:
        owner = db.scalars(select(User.id)).one()
        agent = db.scalar(select(Agent.id).where(Agent.project_slug == suite["project"]).limit(1))
        version = db.scalars(select(SkillVersion)).one()
        base = EvaluationObservation(
            run_id=uuid4(),
            agent_id=agent,
            provider="fixture",
            model="fixture",
            model_version="fixture-v1",
            configuration_digest="c" * 64,
            input_digest="d" * 64,
            expected_revision="synthetic-v1",
            cache="cold",
            correctness="correct",
            coverage="complete",
            total_tokens=8000,
        )
        pair = EvaluationPair(
            experiment_id=uuid4(),
            benchmark_task_id=uuid4(),
            pair_id=uuid4(),
            occurred_at=datetime.now(UTC),
            source="synthetic_fixture",
            connector_version="0.1.0",
            repetition=1,
            skill_version_id=version.id,
            package_digest=checked_package(db, version).digest,
            baseline=base,
            agentcore=base.model_copy(update={"run_id": uuid4(), "total_tokens": 2000}),
        )
        assert comparable(pair)
        for field in ("configuration_digest", "correctness", "cache", "model_version"):
            assert not comparable(
                pair.model_copy(
                    update={"agentcore": pair.agentcore.model_copy(update={field: None})}
                )
            )
        first = register_evaluation_pair(db, owner, suite["project"], pair)
        assert register_evaluation_pair(db, owner, suite["project"], pair).id == first.id
        with pytest.raises(ApiError, match="evaluation_run_reused"):
            register_evaluation_pair(
                db, owner, suite["project"], pair.model_copy(update={"pair_id": uuid4()})
            )
        with pytest.raises(ApiError, match="evaluation_scope_mismatch"):
            register_evaluation_pair(db, uuid4(), suite["project"], pair)
        scope = UsageFilter(project=suite["project"], synthetic=True)
        result = economics(db, owner, scope, version.skill_id)
        assert result["comparable_pairs"] == 1 and result["gross_tokens"] == 6000
        assert result["net_tokens"] is None and result["gross_money_by_currency"] == {}
        filtered = economics(db, owner, scope.model_copy(update={"currency": "USD"}))
        assert filtered["comparable_pairs"] == 0 and filtered["gross_tokens"] is None
        missing = economics(
            db, owner, scope.model_copy(update={"synthetic": False}), version.skill_id
        )
        assert missing["gross_tokens"] is None and missing["state"] == "not_evaluated"
