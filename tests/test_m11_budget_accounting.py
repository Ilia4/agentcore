from test_ai_bridge import AI, connect_bridge
from test_ai_pipeline import claim, launch, prepare, tick
from test_patterns_groups import csrf
from test_scripts_api import catalog as catalog


def test_held_and_released_reservations_cannot_become_usage(catalog):
    client, db = catalog
    cases = [("synthetic-meter-held", True), ("synthetic-meter-released", False)]
    for project, delivered in cases:
        _, approval = prepare(client, db, project=project)
        bridge = connect_bridge(client, project, ["builder"])
        launched = launch(client, approval).json()["id"]
        tick(client, db)
        if delivered:
            lease = claim(client, bridge)
            reply = client.post(
                f"{AI}/jobs/{lease['job_id']}/complete",
                headers=bridge[1],
                json={
                    **{field: lease[field] for field in ("bridge_id", "attempt_id", "lease")},
                    "status": "unknown",
                    "error": "usage_unknown",
                },
            )
            assert reply.status_code == 200 and reply.json()["status"] == "unknown"
            tick(client, db)
        else:
            cancelled = client.post(f"/api/v1/pipelines/{launched}/cancel", headers=csrf(client))
            assert cancelled.status_code == 200
        data = client.get(
            f"/api/v1/analytics/pipelines/{launched}",
            params={"project": project, "synthetic": "true"},
        ).json()["data"]
        [reservation] = data["reservations"]
        assert reservation["status"] == ("held" if delivered else "released")
        assert reservation["reserved_tokens"] == 8000
        assert (
            data["usage"]["total_tokens"] is None and data["usage"]["observed_model_calls"] is None
        )
        assert data["money"] is None
