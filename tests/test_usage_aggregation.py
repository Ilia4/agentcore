from datetime import UTC, datetime, timedelta

import pytest
from pydantic import ValidationError
from sqlalchemy import select
from test_scripts_api import catalog as catalog
from test_scripts_api import enroll
from test_usage_analytics import send

from agentcore.analytics.aggregation import UsageFilter, period_rows, summary_for, time_series
from agentcore.api.errors import ApiError
from agentcore.db.models import User


def overview(db, **kwargs):
    owner = db.scalars(select(User.id)).one()
    scope = UsageFilter(project="synthetic-report", synthetic=True, **kwargs)
    rows = period_rows(owner, scope)
    return summary_for(db, rows), rows, scope


def test_snapshot_deltas_ignore_unknown_start_reset_and_late_order(catalog):
    client, database = catalog
    agent = enroll(client, "synthetic-report", ["events:write"])
    start = datetime.now(UTC) - timedelta(hours=5)
    payload = {
        "usage_source": "synthetic-session",
        "usage_status": "actual",
        "session_id": "fixture",
        "generation": 0,
    }
    values = [(3, 1900), (1, 1000), (2, 1500), (4, 25), (5, 40)]
    for sequence, total in values:
        send(
            client,
            agent,
            {**payload, "snapshot_sequence": sequence, "total_tokens": total},
            event_type="model.session_usage",
            when=(start + timedelta(minutes=sequence)).isoformat(),
        )
    with database.session() as db:
        overall, rows, scope = overview(db, date_from=start)
        assert overall["total_tokens"] == 915 and overall["known_total_tokens"] == 3
        assert overall["observations"] == 5 and overall["observed_model_calls"] is None
        assert time_series(db, rows, scope, "day")[0]["total_tokens"] == 915
        subperiod, *_ = overview(db, date_from=start + timedelta(minutes=2, seconds=30))
        assert subperiod["total_tokens"] == 15


def test_totals_do_not_repeat_cached_reasoning_and_report_partial_values(catalog):
    client, database = catalog
    agent = enroll(client, "synthetic-report", ["events:write"])
    common = {
        "usage_source": "synthetic-hook",
        "usage_status": "actual",
        "provider": "fixture",
        "model": "fixture",
        "input_tokens": 1000,
        "output_tokens": 500,
        "cached_input_tokens": 400,
        "reasoning_tokens": 200,
        "cached_input_semantics": "included_in_input",
        "reasoning_semantics": "included_in_output",
    }
    send(client, agent, {**common, "model_call_id": "known"})
    send(client, agent, {**common, "model_call_id": "contradictory", "total_tokens": 2100})
    send(
        client,
        agent,
        {
            "usage_source": "synthetic-hook",
            "usage_status": "unknown",
            "provider": "fixture",
            "model": "fixture",
            "model_call_id": "unknown",
        },
    )
    send(
        client,
        agent,
        {
            "usage_source": "synthetic-counter",
            "usage_status": "actual",
            "session_id": "fixture",
            "generation": 0,
            "snapshot_sequence": 0,
            "total_tokens": 1500,
        },
        event_type="model.session_usage",
    )
    with database.session() as db:
        data, rows, scope = overview(db, timezone="Europe/Moscow")
        assert data["total_tokens"] == 1500 and data["input_tokens"] == 2000
        assert data["ambiguous"] == 1 and data["known_total_tokens"] == 1
        assert data["observed_model_calls"] == 3 and data["model_calls_with_tokens"] == 1
        assert time_series(db, rows, scope, "day")[0]["key"].astimezone(UTC).hour == 21
        with pytest.raises(ApiError, match="hourly_period_limit"):
            time_series(db, rows, scope, "hour")
    with pytest.raises(ValidationError, match="93 days"):
        UsageFilter(date_from=datetime.now(UTC) - timedelta(days=95))
