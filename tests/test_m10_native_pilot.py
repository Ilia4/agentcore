"""Opt-in M10 proof on a pinned Hermes profile and prewritten loopback replies."""

import json
import os
from pathlib import Path

import pytest
from test_ai_native_pilot import pipeline_pilot
from test_ai_pipeline import tick
from test_scripts_api import catalog as catalog
from test_testing_storage import TESTING, confirm_suite, queue


@pytest.mark.parametrize("text_cleanup", [False, True])
def test_native_tester_proposes_synthetic_cases(catalog, tmp_path, text_cleanup):
    python = os.environ.get("AGENTCORE_NATIVE_HERMES_PYTHON")
    checkout = os.environ.get("AGENTCORE_NATIVE_HERMES_SOURCE")
    if not python or not checkout:
        pytest.skip("Point the opt-in pilot to a verified local Hermes 0.21.5 installation")
    client, database = catalog
    outcome = pipeline_pilot(
        client,
        database,
        Path(python),
        Path(checkout),
        tmp_path / "stop.request",
        text_cleanup=text_cleanup,
        separate_agents=not text_cleanup,
        with_tester=True,
    )
    assert outcome["tester_tokens"] == 15
    rows = client.get(TESTING + "/suites", params={"pipeline_id": outcome["pipeline_id"]}).json()
    [original] = rows["items"]
    assert original["unverified_count"] == 2
    revision = confirm_suite(client, client.get(TESTING + "/suites/" + original["id"]).json())
    assert revision["unverified_count"] == 0
    queued = queue(client, revision).json()
    tick(client, database)
    report = client.get(TESTING + "/runs/" + queued["id"]).json()
    assert report["status"] == "sandbox_unavailable" and report["started_at"] is None
    assert report["passed"] == 0 and report["line_coverage"] is None
    print(
        json.dumps(
            {
                "synthetic": True,
                "tool": "text_cleanup" if text_cleanup else "median",
                **outcome,
                "suite_id": revision["id"],
                "suite_digest": revision["digest"],
                "package_digest": revision["package_digest"],
                "test_run_id": report["id"],
                "run_status": report["status"],
                "run_started_at": report["started_at"],
            }
        )
    )
