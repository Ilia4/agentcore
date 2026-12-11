from datetime import UTC, datetime, timedelta
from uuid import uuid4

from fastapi.testclient import TestClient
from sqlalchemy import select
from test_scripts_api import catalog as catalog
from test_scripts_api import enroll
from test_usage_analytics import send

from agentcore.config import Settings
from agentcore.db.connection import Database
from agentcore.identity.bootstrap import bootstrap_admin
from agentcore.identity.models import User
from agentcore.jobs.models import Job
from agentcore.main import create_app
from agentcore.patterns.models import AnalysisRun


def test_pagination_counters_and_jobs_match_synthetic_sources(migrated_db):
    database = Database(migrated_db)
    password = "synthetic-only pagination passphrase"
    bootstrap_admin(database, "synthetic-paging-operator", password)
    base = datetime.now(UTC) - timedelta(minutes=5)
    expected = []
    with database.session.begin() as db:
        owner = db.scalar(select(User.id))
        jobs = [
            Job(
                id=uuid4(),
                kind="patterns.analyze",
                status="queued" if index % 2 == 0 else "succeeded",
                created_at=base + timedelta(seconds=index),
                deadline_at=base + timedelta(hours=1),
                idempotency_key=f"synthetic-paging-{index}",
                payload={"fixture_marker": "synthetic private fixture marker"},
            )
            for index in range(125)
        ]
        db.add_all(jobs)
        db.flush()
        db.add_all(
            AnalysisRun(
                owner_id=owner,
                project_slug="synthetic-paging-other" if index >= 120 else "synthetic-paging",
                job_id=job.id,
                request_key=uuid4(),
                refresh=False,
                algorithm="synthetic-fixture",
                threshold=0.8,
                min_tasks=2,
            )
            for index, job in enumerate(jobs)
        )
        expected = [str(job.id) for job in reversed(jobs[:120])]
    with TestClient(create_app(Settings(database_url=migrated_db))) as client:
        assert client.get("/api/v1/jobs").status_code == 401
        assert (
            client.post(
                "/api/v1/auth/session",
                headers={"X-AgentCore-Request": "1"},
                json={"username": "synthetic-paging-operator", "password": password},
            ).status_code
            == 200
        )
        scope = {"project": "synthetic-paging"}
        observed = []
        for offset in range(0, 130, 25):
            page = client.get("/api/v1/jobs", params={**scope, "offset": offset})
            assert page.status_code == 200, page.text
            assert page.json()["total"] == 120
            assert "fixture_marker" not in page.text and "lease_token" not in page.text
            observed.extend(item["id"] for item in page.json()["items"])
        assert observed == expected
        assert (
            client.get("/api/v1/jobs", params={**scope, "status": "queued"}).json()["total"] == 60
        )
        assert (
            client.get("/api/v1/workspace/job-index", params={**scope, "limit": 0}).json()["active"]
            == 60
        )
        oldest = client.get("/api/v1/jobs", params={**scope, "sort": "oldest", "limit": 1})
        assert oldest.json()["items"][0]["id"] == expected[-1]
        assert client.get("/api/v1/jobs", params={**scope, "limit": 51}).status_code == 422
    database.engine.dispose()


def test_overview_timeline_matches_analytics_for_known_and_unknown_usage(catalog):
    client, _ = catalog
    project = "synthetic-dashboard-series"
    actor = enroll(client, project, ["events:write"])
    now = datetime.now(UTC)
    common = {"usage_source": "synthetic-fixture", "provider": "fixture", "model": "fixture"}
    send(
        client,
        actor,
        common
        | {
            "model_call_id": "synthetic-known",
            "usage_status": "actual",
            "input_tokens": 9,
            "output_tokens": 1,
            "total_tokens": 10,
        },
        when=(now - timedelta(days=2)).isoformat(),
    )
    send(
        client,
        actor,
        common | {"model_call_id": "synthetic-unknown", "usage_status": "unknown"},
        when=(now - timedelta(hours=1)).isoformat(),
    )
    params = {
        "project": project,
        "synthetic": True,
        "date_from": (now - timedelta(days=4)).isoformat(),
        "date_to": now.isoformat(),
    }
    overview = client.get("/api/v1/workspace/overview", params=params)
    assert overview.status_code == 200, overview.text
    dashboard = overview.json()
    assert dashboard["usage"]["observations"] == 2
    assert dashboard["usage"]["known_total_tokens"] == 1
    assert dashboard["usage"]["total_tokens"] == 10
    assert dashboard["series"] == dashboard["agent_series"]
    assert dashboard["job_series"] == []
    known, unknown = dashboard["series"]
    assert [known["total_tokens"], unknown["total_tokens"]] == [10, None]
    analytics = client.get(
        "/api/v1/analytics/tokens/timeseries", params=params | {"bucket": "day"}
    ).json()["data"]["items"]
    assert [(row["key"], row["total_tokens"], row["known_total_tokens"]) for row in analytics] == [
        (row["key"], row["total_tokens"], row["known_total_tokens"]) for row in dashboard["series"]
    ]
