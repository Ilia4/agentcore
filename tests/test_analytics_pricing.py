from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import uuid4

from sqlalchemy import select
from test_patterns_groups import csrf
from test_scripts_api import catalog as catalog

from agentcore.ai.models import ModelPrice
from agentcore.analytics.pricing import applicable_prices, calculate_cost
from agentcore.analytics.usage import UsageRecord
from agentcore.db.models import User


def fixture_usage(**override):
    return UsageRecord.model_validate(
        {
            "record_id": uuid4(),
            "owner_id": uuid4(),
            "agent_id": uuid4(),
            "occurred_at": datetime.now(UTC),
            "grain": "model_call",
            "usage_source": "synthetic-test",
            "purpose": "unknown",
            "synthetic": False,
            "cost_status": "unknown",
            "provenance": "observed",
            "input_tokens": 1000,
            "output_tokens": 500,
            "cached_input_tokens": 400,
            "reasoning_tokens": 200,
            "cached_input_semantics": "included_in_input",
            "reasoning_semantics": "included_in_output",
            **override,
        }
    )


def fixture_tariff(**override):
    return ModelPrice(
        **{
            "id": uuid4(),
            "version": "synthetic-v1",
            "unit_tokens": 1000000,
            "billing_mode": "metered",
            "input_rate": Decimal("2"),
            "cached_rate": Decimal("0.5"),
            "output_rate": Decimal("8"),
            "currency": "USD",
            **override,
        }
    )


def test_decimal_price_keeps_subcategories_and_provenance_distinct():
    tariff = fixture_tariff()
    calculated = calculate_cost(fixture_usage(), [tariff])
    assert calculated.amount == Decimal("0.0054")
    assert calculated.tariff_id == tariff.id and calculated.status == "estimated"
    assert calculate_cost(fixture_usage(), []).amount is None
    assert calculate_cost(fixture_usage(cached_input_tokens=None), [tariff]).amount is None
    assert calculate_cost(fixture_usage(synthetic=True), [tariff]).amount is None
    assert calculate_cost(fixture_usage(), [tariff, fixture_tariff(currency="EUR")]).amount is None
    billed = calculate_cost(
        fixture_usage(cost_status="billed", cost_amount="0.0000", currency="RUB"), [tariff]
    )
    assert billed.amount == 0 and billed.currency == "RUB" and billed.status == "billed"
    for mode in ("local", "subscription"):
        unmetered = fixture_tariff(
            billing_mode=mode, source="synthetic-method", verified_at=datetime.now(UTC)
        )
        cost = calculate_cost(fixture_usage(), [unmetered])
        assert cost.status == "not_applicable" and cost.amount is None
    extra = fixture_tariff(
        cache_write_rate=Decimal("4"), reasoning_rate=Decimal("3"), reasoning_semantics="additional"
    )
    result = calculate_cost(
        fixture_usage(reasoning_semantics="additional", cache_write_tokens=10), [extra]
    )
    assert result.amount == Decimal("0.00604")


def test_tariff_timeline_uses_historical_rate_and_rejects_overlap(catalog):
    client, database = catalog
    now = datetime.now(UTC)
    route = "/api/v1/admin/ai/prices"
    common = {
        "model": "synthetic-model",
        "provider": "fixture",
        "currency": "USD",
        "input_rate": "2",
        "output_rate": "8",
        "version": "v1",
        "effective_at": (now - timedelta(days=2)).isoformat(),
        "valid_to": now.isoformat(),
    }
    assert client.post(route, json=common).status_code == 403
    assert client.post(route, headers=csrf(client), json=common).status_code == 201
    assert (
        client.post(
            route,
            headers=csrf(client),
            json={
                **common,
                "version": "overlap",
                "effective_at": (now - timedelta(days=1)).isoformat(),
            },
        ).status_code
        == 409
    )
    assert (
        client.post(
            route,
            headers=csrf(client),
            json={
                **common,
                "version": "v2",
                "effective_at": now.isoformat(),
                "valid_to": None,
                "currency": "USD",
            },
        ).status_code
        == 201
    )
    with database.session() as db:
        owner = db.scalars(select(User.id)).one()
        historic = applicable_prices(
            db, owner, "fixture", "synthetic-model", None, now - timedelta(seconds=1)
        )
        current = applicable_prices(db, owner, "fixture", "synthetic-model", None, now)
        assert [row.version for row in historic] == ["v1"]
        assert [row.version for row in current] == ["v2"]
        assert applicable_prices(db, uuid4(), "fixture", "synthetic-model", None, now) == []
