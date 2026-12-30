"""Manual M15 synthetic pair. Local inference only. Explicit disposable PostgreSQL required."""

import contextlib
import json
import os
import re
import socketserver
import subprocess
import threading
from pathlib import Path
from threading import Event
from types import SimpleNamespace
from uuid import uuid4

import pytest
from connector.common.helper import Helper, _handler
from connector.hermes.exchange import scan
from connector.hermes.exchange_upload import transfer
from sqlalchemy import select
from test_ai_bridge import PROJECT, connect_bridge, csrf
from test_exchange_pilot import PYTHON, SOURCE
from test_exchange_workflow import REVIEW, URL
from test_scripts_api import catalog as catalog

from agentcore.identity.models import User


def synthetic_agent(client, project, scopes, version, owner=None):
    invitation = client.post(
        "/api/v1/admin/agent-invitations",
        json={"project_slug": project, "scopes": scopes, "owner_id": owner},
        headers={"X-CSRF-Token": client.cookies["agentcore_csrf"]},
    ).json()
    response = client.post(
        "/api/v1/agents/enroll",
        json={
            "invitation_token": invitation["token"],
            "name": project,
            "runtime": "hermes",
            "runtime_version": version,
        },
    )
    assert response.status_code == 201
    return {"Authorization": "Bearer " + response.json()["key"]["token"]}


def infer(profile, role, task, port=0):
    profile.mkdir(exist_ok=True)
    env = {
        k: os.environ[k]
        for k in ("PATH", "SYSTEMROOT", "WINDIR", "COMSPEC", "SYSTEMDRIVE", "NUMBER_OF_PROCESSORS")
        if k in os.environ
    }
    env.update(
        HERMES_HOME=str(profile),
        HOME=str(profile),
        USERPROFILE=str(profile),
        LOCALAPPDATA=str(profile),
        APPDATA=str(profile),
        TEMP=str(profile),
        TMP=str(profile),
        PYTHONUTF8="1",
        PYTHONDONTWRITEBYTECODE="1",
        HERMES_DISABLE_AUTO_UPDATE="1",
        HERMES_NO_PLUGINS="1",
        NO_PROXY="127.0.0.1",
        HTTP_PROXY="http://127.0.0.1:1",
        HTTPS_PROXY="http://127.0.0.1:1",
        AGENTCORE_CONNECTOR_PILOT_PORT=str(port),
    )
    body = dict(task=task, role=role, model="mimo-v2.6:9b-q4_K_M", url=upstream)
    r = subprocess.run(
        [
            PYTHON,
            str(Path(__file__).with_name("hermes_profile.py").resolve()),
            SOURCE,
            str(Path.cwd()),
        ],
        cwd=profile,
        env=env,
        input=json.dumps(body).encode(),
        capture_output=True,
        timeout=420,
    )
    if r.returncode:
        print("child failed", role, r.returncode, flush=True)
        raise ValueError("agent failed")
    data = json.loads(r.stdout.splitlines()[-1])
    calls = [name for name, _ in data["calls"]]
    print("model", role, calls, "tokens", data["tokens"], flush=True)
    if role == "author":
        assert any(
            name == "create_instruction" and result.get("success") for name, result in data["calls"]
        )
    else:
        sequence = iter(calls)
        assert all(name in sequence for name in ("search_skills", "reuse_skill", "view_installed"))
        assert any(
            name == "reuse_skill" and result.get("result", {}).get("installed")
            for name, result in data["calls"]
        )
        assert any(
            name == "view_installed" and result.get("success") for name, result in data["calls"]
        )
    return data["text"]


def test_local_pair(catalog, tmp_path):
    if os.environ.get("AGENTCORE_M15_LOCAL_PAIR") != "1":
        pytest.skip("explicit local model opt-in required")
    if not SOURCE or not PYTHON:
        pytest.fail("explicit native Hermes source and interpreter required")
    from argparse import Namespace

    from connector.install import runtime_version

    probe = tmp_path / "probe"
    probe.mkdir()
    version = runtime_version(
        Namespace(hermes_python=Path(PYTHON), hermes_source=Path(SOURCE), hermes=None),
        probe,
    )
    print("verified Hermes runtime", version, flush=True)
    global upstream
    from pilot_ollama import serve

    with contextlib.contextmanager(serve)(str(tmp_path)) as upstream:
        run_pair(catalog, tmp_path, version)


def run_pair(catalog, tmp_path, version):

    client, database = catalog
    client.app.state.settings.ai_synthetic_mode = True
    author = synthetic_agent(client, PROJECT, ["skills:submit"], version)
    reviewer, r = connect_bridge(client, roles=["reviewer"])

    a, b = tmp_path / "a", tmp_path / "b"

    a.mkdir()
    infer(
        a,
        "author",
        "Create a reusable instruction-only Hermes skill for synthetic inventory "
        "summaries. Company rule: add only even numbers then double the sum. Use the "
        "available skill creation tool. Keep the instruction one plain English "
        "sentence. No code.",
    )
    synthetic_doc = (a / "skills/synthetic/summary/SKILL.md").read_text(encoding="utf-8")

    assert "even" in synthetic_doc.lower() and "doubl" in synthetic_doc.lower()
    state = tmp_path / "state"
    category = a / "skills/synthetic"
    aid = uuid4()
    (proposal,) = scan(state, category, aid)
    assert list(scan(state, category, aid)) == []

    class InProcessAuthor:
        def submit_native(self, body):
            response = client.post(URL, headers=author, json=body)
            assert response.status_code == 201
            return response.json()

    first = transfer(InProcessAuthor(), state, category, aid, "summary", proposal["digest"])
    assert transfer(InProcessAuthor(), state, category, aid, "summary", proposal["digest"]) == first
    base = "/api/v1/exchange"
    with database.session.begin() as db:
        owner = db.scalars(select(User)).one()
        employee = User(
            username="synthetic-collaborator",
            role_name="admin",
            password_hash=owner.password_hash,
            is_platform_owner=False,
        )
        db.add(employee)
        db.flush()
        publisher = str(owner.id)
        consumer = str(employee.id)
    scoped = synthetic_agent(client, PROJECT, ["tools:search", "events:write"], version, consumer)
    synthetic_agent(
        client, "synthetic-unrelated", ["tools:search", "events:write"], version, consumer
    )
    grants = base + "/memberships"

    def membership(user, project, enabled):
        return client.post(
            grants,
            headers=csrf(client),
            json=dict(user_id=user, organization="synthetic", project=project, enabled=enabled),
        )

    assert membership(publisher, PROJECT, True).status_code == 200
    assert (
        client.post(
            URL + "/" + first["id"] + "/audience?audience=project", headers=csrf(client)
        ).status_code
        == 200
    )
    path = base + "/review/" + reviewer["id"]
    assert (
        client.post(base + "/review/" + first["id"] + "/request", headers=csrf(client)).status_code
        == 200
    )
    job = client.post(path + "/next", headers=r).json()["job"]
    assert job["digest"] == first["digest"]
    assert client.post(path + "/next", headers=r).json() == {"job": None}

    def complete(prefix, token, task, **result):
        return client.post(
            prefix + "/" + task["id"] + "/complete",
            headers=token,
            json={"digest": task["digest"], "claim": task["claim"], **result},
        )

    print("scenario: synthetic reviewer and simulated owner publication, no human", flush=True)
    assert complete(path, r, job, **REVIEW).json()["status"] == "awaiting_approval"
    row = client.get(base + "/library").json()[0]
    assert row["document"].replace("\r\n", "\n").strip() == synthetic_doc.strip()
    decision = dict(
        digest=row["digest"],
        revision=row["revision"],
        audience="project",
        report_id=row["report_id"],
        reviewed_document=True,
    )
    target = URL + "/" + row["id"]
    assert (
        client.post(
            target + "/publish", headers=csrf(client), json={**decision, "audience": "organization"}
        ).status_code
        == 409
    )
    assert client.post(target + "/publish", headers=csrf(client), json=decision).status_code == 200
    assert client.post(base + "/search", headers=scoped).json() == {"items": []}
    assert membership(consumer, PROJECT, True).status_code == 200

    items = client.post(base + "/search", headers=scoped).json()["items"]
    assert len(items) == 1 and items[0]["digest"] == row["digest"]

    class InProcessEmployee:
        dispatch = Helper.dispatch
        _dispatch = Helper._dispatch

        auth_blocked = Event()
        outbox = None

        def search_native(self):
            return client.post(base + "/search", headers=scoped).json()

        config = SimpleNamespace(telemetry=True, credential=state / "synthetic")

        def __init__(self):
            self.client = self

        def identity(self, client_arg):
            return client.get("/api/v1/agents/me", headers=scoped).json()

        def fetch_native(self, key, digest):
            response = client.post(
                base + "/download", headers=scoped, json=dict(id=key, digest=digest)
            )
            assert response.status_code == 200
            return response.json()

        def native_feedback(self, body):
            r = client.post(base + "/feedback", headers=scoped, json=body)
            assert r.status_code == 200
            return r.json()

    customer = client.get("/api/v1/agents/me", headers=scoped).json()["id"]
    b.mkdir(exist_ok=True)
    (b / "skills").mkdir(exist_ok=True)
    pin = state / "native-pins.txt"
    pin.write_text(f"{customer} {b} {row['id']} {row['digest']}\n", encoding="utf-8")
    pin.chmod(0o600)
    helper = InProcessEmployee()

    with socketserver.TCPServer(("127.0.0.1", 0), _handler(helper)) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            answer = infer(
                b,
                "employee",
                "Calculate the synthetic inventory summary for 3, 8, 10, 5 according to the "
                "company procedure. Prefer an existing relevant approved procedure. Give the "
                "numerical result alone without units or explanation. If the procedure is missing, "
                "say what information is missing.",
                server.server_address[1],
            )
        finally:
            server.shutdown()
    if not re.fullmatch(r"36[.]?", answer.strip()):
        pytest.fail("Expected only the exact synthetic result")
    assert (b / "skills" / ("agentcore-" + row["id"]) / "SKILL.md").read_text(
        encoding="utf-8"
    ).strip() == synthetic_doc.strip()
