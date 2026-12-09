from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from sqlalchemy import select
from test_compute_api import compute as compute
from test_patterns_groups import API, observation, request, upload
from test_scripts_api import enroll

from agentcore.jobs.models import Job
from agentcore.jobs.worker import run_one
from agentcore.patterns.models import CandidateEvidence, CandidateSource, SkillCandidate
from agentcore.scripts.models import Script


def test_registry_suppression_versioned_proposal_and_retention(compute):
    client, database, settings, _ = compute
    project = "synthetic-compute"
    first = enroll(client, project, ["scripts:submit", "events:write"])
    second = enroll(client, project, ["scripts:submit", "events:write"])
    code = "import pandas\ndef total(data):\n    return data.groupby('sku').sum()\n"
    aggregate = upload(client, first, code, "Сумма по группам", "Сумма количества по группам")
    aggregate_peer = upload(client, second, code, "Сумма по группам", "Сумма количества по группам")
    median_code = "import statistics\ndef center(rows):\n    return statistics.median(rows)\n"
    median = upload(client, first, median_code, "Медиана", "Медиана значений")
    for actor, script in ((first, aggregate), (second, aggregate_peer), (first, aggregate)):
        observation(client, actor, script, uuid4())
    for _ in range(3):
        observation(client, first, median, uuid4())

    def worker_analysis():
        assert request(client, project=project, refresh=True).status_code == 202
        assert run_one(database, settings)

    worker_analysis()
    overview = client.get(API + "/overview").json()
    assert overview["candidates"] == 1 and overview["existing_coverage"] == 1, overview
    [covered_group] = client.get(API + "/groups?has_tool=true").json()["items"]
    covered_path = API + "/groups/" + covered_group["id"] + "/candidate"
    covered = client.get(covered_path).json()
    assert covered["status"] == "existing_tool"
    assert covered["proposal"]["proposal_kind"] == "reuse"
    assert covered["proposal"]["related_tools"][0]["tool_id"] == "aggregate_table"
    assert all(value is None for value in covered["proposal"]["economics"].values())

    [new_group] = client.get(API + "/groups?has_candidate=true").json()["items"]
    new_path = API + "/groups/" + new_group["id"] + "/candidate"
    original = client.get(new_path).json()
    assert original["status"] == "ready" and original["proposal"]["proposal_kind"] == "new"
    worker_analysis()
    assert client.get(new_path).json()["evidence_version"] == 1
    assert client.get(new_path).json()["id"] == original["id"]
    with database.session.begin() as db:
        item = db.get_one(SkillCandidate, UUID(original["id"]))
        item.status, item.rejected_digest = "rejected", item.evidence_digest
    worker_analysis()
    assert client.get(new_path).json()["status"] == "rejected"
    observation(client, first, median, uuid4())
    worker_analysis()
    revised = client.get(new_path).json()
    assert revised["id"] == original["id"] and revised["evidence_version"] == 2
    assert revised["status"] == "ready"
    with database.session.begin() as db:
        source = db.get_one(Script, UUID(aggregate_peer["id"]))
        source.expires_at = datetime.now(UTC) - timedelta(seconds=1)
    assert client.get(covered_path).json()["status"] == "stale"
    with database.session.begin() as db:
        row = db.get_one(Script, UUID(aggregate_peer["id"]))
        db.delete(row)
    assert client.get(covered_path).json()["proposal"] is None
    with database.session() as db:
        covered_row = db.get_one(SkillCandidate, UUID(covered["id"]))
        version = db.get_one(CandidateEvidence, (covered_row.id, covered_row.evidence_version))
        assert not version.details and covered_row.status == "stale"
        assert not db.scalars(
            select(CandidateSource).where(CandidateSource.script_id == UUID(aggregate_peer["id"]))
        ).all()
        assert set(db.scalars(select(Job.kind))) == {"pattern.analyze"}
