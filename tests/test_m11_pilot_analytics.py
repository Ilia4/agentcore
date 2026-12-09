"""Opt-in comparison of real AgentCore rows from the pinned synthetic Hermes pilot."""

import json
import os
from pathlib import Path

import pytest
from test_ai_native_pilot import pipeline_pilot
from test_scripts_api import catalog as catalog


@pytest.mark.parametrize(
    ("cleanup", "tokens", "turns", "builder", "reviewer"),
    [
        (False, 75, 5, 30, 30),
        (True, 45, 3, 15, 15),
    ],
)
def test_native_m10_observations_reconcile_in_analytics(
    catalog, tmp_path, cleanup, tokens, turns, builder, reviewer
):
    python = os.environ.get("AGENTCORE_NATIVE_HERMES_PYTHON")
    checkout = os.environ.get("AGENTCORE_NATIVE_HERMES_SOURCE")
    if not python or not checkout:
        pytest.skip("Requires the pinned local synthetic Hermes 0.21.5 profile")
    client, database = catalog
    native = pipeline_pilot(
        client,
        database,
        Path(python),
        Path(checkout),
        tmp_path / "stop.request",
        text_cleanup=cleanup,
        separate_agents=not cleanup,
        with_tester=True,
    )
    response = client.get(
        f"/api/v1/analytics/pipelines/{native['pipeline_id']}", params={"synthetic": "true"}
    )
    assert response.status_code == 200, response.text
    report = response.json()["data"]
    roles = {line["key"]: line["total_tokens"] for line in report["by_role"]}
    assert roles == {"builder": builder, "reviewer": reviewer, "tester": 15}
    assert report["usage"]["total_tokens"] == native["tokens"] == tokens
    assert report["usage"]["ai_jobs"] == report["usage"]["observed_model_calls"] == turns
    assert report["money"] is None
    assert client.get(f"/api/v1/analytics/pipelines/{native['pipeline_id']}").status_code == 404
    print(
        json.dumps(
            {
                "synthetic": True,
                "tool": "text_cleanup" if cleanup else "median",
                "jobs": turns,
                "tokens": tokens,
                "roles": roles,
                "money": None,
            }
        )
    )
