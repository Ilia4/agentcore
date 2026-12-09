from datetime import UTC, datetime, timedelta
from uuid import uuid4

from test_patterns_groups import csrf
from test_scripts_api import catalog as catalog
from test_scripts_api import enroll
from test_testing_storage import create_suite
from test_usage_analytics import send

from agentcore.analytics.routes import csv_value

ROOT = "/api/v1/analytics"


def test_scoped_reports_exports_and_pagination(catalog):
    client, database = catalog
    suite = create_suite(client, database)
    params = {"synthetic": "true", "project": suite["project"]}
    request = client.get(ROOT + "/overview", params=params)
    assert request.status_code == 200, request.text
    value = request.json()
    assert value["data"]["total_tokens"] == 45 and value["global_coverage"] is None
    assert value["data"]["observed_model_calls"] == 3 and value["data"]["money"]["known"] == 0
    assert client.get(ROOT + "/overview").json()["data"]["total_tokens"] is None
    groups = client.get(ROOT + "/tokens/by-role", params=params).json()["data"]["items"]
    assert len(groups) == 3 and {item["total_tokens"] for item in groups} == {15}
    page = client.get(ROOT + "/usage", params={**params, "limit": 1})
    assert page.status_code == 200, page.text
    assert page.json()["data"]["total"] == 3 and len(page.json()["data"]["items"]) == 1
    identity = page.json()["data"]["items"][0]["agent_id"]
    assert (
        client.get(
            ROOT + f"/agents/{identity}", params={**params, "project": "synthetic-other"}
        ).status_code
        == 404
    )
    assert client.get(ROOT + f"/agents/{identity}", params=params).status_code == 200
    assert client.get(ROOT + f"/pipelines/{suite['pipeline_id']}", params=params).status_code == 200
    exported = client.get(ROOT + "/export/json", params=params).json()
    assert exported["filters"]["project"] is None
    assert exported["data"]["items"][0]["total_tokens"] == 45
    assert identity not in str(exported)
    assert "total_tokens" in client.get(ROOT + "/export/csv", params=params).text
    assert csv_value("\t=2+2").startswith("'")
    assert (
        client.get(
            ROOT + "/overview",
            params={"date_from": (datetime.now(UTC) - timedelta(days=95)).isoformat()},
        ).status_code
        == 422
    )


def test_tariff_estimate_keeps_decimal_and_currency_filter(catalog):
    client, _ = catalog
    agent = enroll(client, "report-fixture", ["events:write"])
    base = {
        "model": "synthetic-model",
        "provider": "fixture",
        "currency": "USD",
        "version": "synthetic-v1",
        "input_rate": "2",
        "cached_rate": "0.5",
        "output_rate": "8",
        "effective_at": (datetime.now(UTC) - timedelta(days=1)).isoformat(),
    }
    assert (
        client.post("/api/v1/admin/ai/prices", json=base, headers=csrf(client)).status_code == 201
    )
    send(
        client,
        agent,
        {
            "model_call_id": str(uuid4()),
            "model": "synthetic-model",
            "provider": "fixture",
            "usage_source": "synthetic-test",
            "usage_status": "actual",
            "total_tokens": 1500,
            "input_tokens": 1000,
            "output_tokens": 500,
            "cached_input_tokens": 400,
            "reasoning_tokens": 200,
            "cached_input_semantics": "included_in_input",
            "reasoning_semantics": "included_in_output",
        },
    )
    response = client.get(ROOT + "/overview", params={"currency": "USD"})
    assert response.status_code == 200, response.text
    assert response.json()["data"]["money"]["by_currency"] == {"USD": {"estimated": "0.00540000"}}
    for dimension in ("agent", "model"):
        response = client.get(ROOT + f"/tokens/by-{dimension}", params={"currency": "USD"})
        assert response.status_code == 200, response.text
        [group] = response.json()["data"]["items"]
        assert group["money"]["by_currency"] == {"USD": {"estimated": "0.00540000"}}
        assert group["money_truncated"] is False
    assert (
        client.get(ROOT + "/overview", params={"currency": "EUR"}).json()["data"]["total_tokens"]
        is None
    )
    second = enroll(client, "other-report-fixture", ["events:write"])
    euro = {
        **base,
        "model": "synthetic-other-model",
        "currency": "EUR",
        "version": "synthetic-euro-v1",
    }
    assert (
        client.post("/api/v1/admin/ai/prices", json=euro, headers=csrf(client)).status_code == 201
    )
    send(
        client,
        second,
        {
            "model_call_id": str(uuid4()),
            "model": euro["model"],
            "provider": "fixture",
            "usage_source": "synthetic-test",
            "usage_status": "actual",
            "total_tokens": 500,
            "input_tokens": 500,
            "output_tokens": 0,
            "cached_input_tokens": 0,
            "cached_input_semantics": "included_in_input",
        },
    )
    data = client.get(ROOT + "/overview").json()["data"]
    assert data["total_tokens"] == 2000
    assert data["money"]["by_currency"] == {
        "EUR": {"estimated": "0.00100000"},
        "USD": {"estimated": "0.00540000"},
    }
    first_project = client.get(ROOT + "/overview", params={"project": "report-fixture"})
    assert first_project.json()["data"]["total_tokens"] == 1500
    body = {"build": 45000, "baseline_per_use": 8000, "agentcore_per_use": 2000, "uses": 30}
    assert client.post(ROOT + "/economics/simulation", json=body).status_code == 403
    assert (
        client.post(ROOT + "/economics/simulation", headers=csrf(client), json=body).json()[
            "break_even"
        ]
        == 8
    )
