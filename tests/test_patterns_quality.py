import json
from hashlib import sha256
from pathlib import Path
from uuid import UUID, uuid4

from fastapi.testclient import TestClient
from scripts.evaluate_patterns import evaluate
from sqlalchemy import select
from test_compute_api import compute as compute
from test_patterns_groups import API, analyze, observation, request, upload
from test_scripts_api import PASSWORD, enroll
from test_scripts_api import catalog as catalog

from agentcore.config import Settings
from agentcore.db.models import Script, User
from agentcore.jobs.worker import run_one
from agentcore.main import create_app
from agentcore.patterns import grouping
from agentcore.patterns.exact import fingerprint
from agentcore.patterns.similarity import Similarity

CORPUS = Path(__file__).parent / "fixtures" / "patterns" / "corpus.json"


def import_corpus(client, project):
    fixture = json.loads(CORPUS.read_text(encoding="utf-8"))
    assert fixture["synthetic"]
    agents = [enroll(client, project, ["scripts:submit", "events:write"]) for _ in range(3)]
    result = {}
    for item in fixture["sources"]:
        agent = agents[item["agent"]]
        recorded = upload(client, agent, item["code"], item["name"], item["description"])
        observation(client, agent, recorded, uuid4())
        result[recorded["id"]] = item["family"]
    return result


def test_independent_calibration_and_holdout():
    calibration_pairs, holdout_pairs = (
        json.loads(CORPUS.with_name(name + ".json").read_text(encoding="utf-8"))["pairs"]
        for name in ("calibration", "holdout")
    )
    calibration_sources, holdout_sources = (
        {pair[side]["code"] for pair in pairs for side in ("left", "right")}
        for pairs in (calibration_pairs, holdout_pairs)
    )
    corpus_sources = {
        item["code"] for item in json.loads(CORPUS.read_text(encoding="utf-8"))["sources"]
    }
    assert calibration_sources.isdisjoint(holdout_sources | corpus_sources)
    assert holdout_sources.isdisjoint(corpus_sources)
    assert len(holdout_pairs) == 28
    assert sum(pair["compatible"] for pair in holdout_pairs) == 14
    calibration = evaluate("calibration")
    holdout = evaluate("holdout")
    assert calibration["thresholds"]["0.80"]["precision"] == 1
    assert calibration["thresholds"]["0.70"]["precision"] < 1
    result = holdout["thresholds"]["0.80"]
    assert (result["tp"], result["fp"], result["tn"], result["fn"]) == (12, 1, 13, 2)
    assert {error["id"] for error in result["errors"]} == {"F09", "F13", "F25"}


def test_grouping_corpus_through_real_collector_and_worker(compute):
    client, database, settings, _ = compute
    project = "synthetic-compute"
    originals = import_corpus(client, project)
    assert len(originals) == 30
    for refresh in (False, True):
        reply = request(client, project=project, refresh=refresh)
        assert reply.status_code == 202
        assert run_one(database, settings)
        result = client.get(API + "/analyses/" + reply.json()["id"]).json()
        assert result["status"] == "succeeded" and result["remaining"] == 0
        assert result["examined"] == 30 and result["failed"] == 0
        overview = client.get(API + "/overview").json()
        assert overview["analyzed_scripts"] == overview["eligible_scripts"] == 30
        listed = client.get(API + "/groups", params={"limit": 50, "sort": "tasks"}).json()
        views = [client.get(API + "/groups/" + item["id"]).json() for item in listed["items"]]
        assert sum(item["script_count"] for item in views) == 30
        families = {
            frozenset(originals[source["id"]] for source in item["scripts"]): item
            for item in views
            if item["script_count"] > 1
        }
        for family in ("group", "median", "left", "inner", "compare", "clean"):
            assert frozenset({family}) in families
        assert frozenset({"net-rule-1", "net-rule-2"}) in families
        assert families[frozenset({"group"})]["candidate"]["status"] == "existing_tool"
        assert families[frozenset({"median"})]["candidate"]["status"] == "ready"
        assert overview["existing_coverage"] >= 2 and overview["candidates"] >= 1
        if not refresh:
            prior = {item["id"] for item in views}
        else:
            assert {item["id"] for item in views} == prior


def test_complete_link_prevents_transitive_bridge_and_keeps_bad_inputs_local(catalog, monkeypatch):
    client, database = catalog
    project = "synthetic-bridge"
    identities = []
    sha_to_label = {}
    for index in range(3):
        agent = enroll(client, project, ["scripts:submit"])
        code = f"import math\ndef probe(rows):\n    return sum(rows) + {index}\n"
        info = upload(client, agent, code)
        identities.append(info["id"])
        sha_to_label[fingerprint(code, "python").original] = index

    def controlled_comparison(left, right):
        distance = abs(sha_to_label[left.sha256] - sha_to_label[right.sha256])
        return Similarity({"operations": 1.0}, 0.95 if distance < 2 else 0.65, (), "similarity")

    monkeypatch.setattr(grouping, "compare", controlled_comparison)
    with database.session.begin() as db:
        source = db.get_one(Script, UUID(identities[0]))
        for code in ("def broken(", "x=1\n" * 800):
            db.add(
                Script(
                    id=uuid4(),
                    name="Synthetic imported fixture",
                    description="Synthetic",
                    language="python",
                    code=code,
                    sha256=sha256(code.encode()).hexdigest(),
                    source=source.source,
                    permission=source.permission,
                    provenance_ref=uuid4(),
                    agent_id=source.agent_id,
                    owner_id=source.owner_id,
                    project_slug=project,
                    review_status="passed",
                    scanner_version=source.scanner_version,
                    expires_at=source.expires_at,
                )
            )
    result = analyze(client, database, project=project)
    assert result["failed"] == 2 and result["examined"] == 5
    response = client.get(API + "/groups", params={"project": project}).json()
    assert sorted(group["script_count"] for group in response["items"]) == [1, 2]


def test_owner_scope_cannot_read_or_reuse_another_owners_groups(catalog, migrated_db):
    requester, database = catalog
    project = "synthetic-shared-name"
    with database.session.begin() as db:
        first = db.scalar(select(User).where(User.username == "synthetic-admin"))
        assert first is not None
        db.add(
            User(
                username="synthetic-other-owner",
                role_name="admin",
                password_hash=first.password_hash,
            )
        )
    original_headers = enroll(requester, project, ["scripts:submit"])
    upload(requester, original_headers, "def inspect(rows):\n    return len(rows)\n")
    analyze(requester, database, project=project)
    [first] = requester.get(API + "/groups").json()["items"]

    with TestClient(create_app(Settings(database_url=migrated_db))) as peer:
        assert (
            peer.post(
                "/api/v1/auth/session",
                headers={"X-AgentCore-Request": "1"},
                json={
                    "username": "synthetic-other-owner",
                    "password": PASSWORD,
                },
            ).status_code
            == 200
        )
        assert peer.get(API + "/groups/" + first["id"]).status_code == 404
        assert peer.get(API + "/overview").json()["eligible_scripts"] == 0
        peer_headers = enroll(peer, project, ["scripts:submit"])
        upload(peer, peer_headers, "def inspect(rows):\n    return len(rows)\n")
        analyze(peer, database, project=project)
        [own] = peer.get(API + "/groups").json()["items"]
        assert own["id"] != first["id"] and own["script_count"] == 1
