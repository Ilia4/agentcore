"""Synthetic transfer and retry through the real gateway and PostgreSQL."""

from concurrent.futures import ThreadPoolExecutor

from connector.common.skill_tree import checksums, content_id
from test_scripts_api import catalog as catalog
from test_scripts_api import enroll

URL = "/api/v1/exchange/submissions"


def upload():
    files = {"SKILL.md": "# Synthetic summary", "templates/output.j2": "Synthetic template"}
    raw = {name: value.encode() for name, value in files.items()}
    return {
        "format": 1,
        "slug": "summary",
        "category": "synthetic",
        "files": files,
        "checksums": checksums(raw),
        "digest": content_id(raw),
    }


def test_native_gateway_retry_scope_and_isolation(catalog):
    client, _ = catalog
    a = enroll(client, "synthetic-a", ["skills:submit"])
    b = enroll(client, "synthetic-b", ["skills:submit"])
    denied = enroll(client, "synthetic-a", ["tools:search"])
    body = upload()
    assert client.post(URL, headers=denied, json=body).status_code == 403
    with ThreadPoolExecutor(2) as pool:
        replies = list(pool.map(lambda _: client.post(URL, headers=a, json=body), range(2)))
    assert sorted(reply.status_code for reply in replies) == [200, 201]
    assert replies[0].json() == replies[1].json()
    first = replies[0].json()
    assert first["status"] == "quarantined" and first["revision"] == 1
    other = client.post(URL, headers=b, json=body)
    assert other.status_code == 201 and other.json()["id"] != first["id"]
    assert client.post(URL, headers=b, json={**body, "agent_id": first["id"]}).status_code == 422
    assert client.post(URL, headers=a, json={**body, "digest": "0" * 64}).status_code == 422
    body["files"]["SKILL.md"] = "password=" + "synthetic-example"
    response = client.post(URL, headers=a, json=body)
    assert response.status_code == 422 and "synthetic-example" not in response.text


def test_quarantine_is_private_and_searchable_by_owner(catalog):
    client, _ = catalog
    a = enroll(client, "synthetic-a", ["skills:submit"])
    b = enroll(client, "synthetic-b", ["tools:search"])
    body = upload()
    body["files"]["SKILL.md"] = "# Synthetic summary Проверка таблиц"
    raw = {k: v.encode() for k, v in body["files"].items()}
    body.update(digest=content_id(raw), checksums=checksums(raw))
    result = client.post(URL, headers=a, json=body).json()
    path = "/api/v1/exchange/library"
    for q in ["summary", "таблицы"]:
        rows = client.get(path, params={"q": q}).json()
        assert len(rows) == 1 and rows[0]["audience"] == "private" and not rows[0]["installable"]
    target = URL + "/" + result["id"] + "/audience?audience=project"
    assert client.post(target).status_code == 403
    assert (
        client.post(target, headers={"X-CSRF-Token": client.cookies["agentcore_csrf"]}).status_code
        == 200
    )
    assert client.post("/api/v1/exchange/search", headers=b).json() == {"items": []}
    client.cookies.clear()
    assert client.get(path).status_code == 401


def test_no_quarantine_download(catalog):
    client, _ = catalog
    headers = enroll(client, "synthetic-a", ["skills:submit", "tools:search"])
    item = client.post(URL, headers=headers, json=upload()).json()
    path = "/api/v1/exchange/download"
    assert (
        client.post(
            path, headers=headers, json={"id": item["id"], "digest": item["digest"]}
        ).status_code
        == 404
    )


def test_unpinned_or_executable_skills_are_never_installed(tmp_path):
    from uuid import uuid4

    import pytest
    from connector.common.http import ConnectorError
    from connector.hermes.native_install import install

    with pytest.raises(ConnectorError, match="unsupported_native_install"):
        install(tmp_path, uuid4(), "0" * 64, upload()["files"], {}, None)
    assert list(tmp_path.iterdir()) == []


def test_linux_install_no_overwrite_and_rollback(tmp_path):
    import os
    from uuid import uuid4

    import pytest
    from connector.common.http import ConnectorError
    from connector.hermes.native_install import install

    if os.name != "posix":
        pytest.skip("Linux atomic rename")
    (tmp_path / "skills").mkdir()
    identity = uuid4()

    def deploy(content, old=None):
        raw = {"SKILL.md": content.encode()}
        digest = content_id(raw)
        path = install(tmp_path, identity, digest, {"SKILL.md": content}, checksums(raw), old)
        return path, digest

    target, first = deploy("# Synthetic A")
    with pytest.raises(ConnectorError, match="skill_directory_conflict"):
        deploy("# Synthetic B")
    _, second = deploy("# Synthetic B", first)
    deploy("# Synthetic A", second)
    assert (target / "SKILL.md").read_text() == "# Synthetic A"
    (target / "SKILL.md").write_text("Local edit")
    with pytest.raises(ConnectorError, match="local_skill_changed"):
        deploy("# Synthetic B", first)


def test_revision_history_revocation_and_feedback(catalog):
    from uuid import uuid4

    client, _ = catalog
    headers = enroll(client, "synthetic-a", ["skills:submit", "events:write"])
    other = enroll(client, "synthetic-b", ["events:write"])
    body = upload()
    first = client.post(URL, headers=headers, json=body).json()
    path = URL + "/" + first["id"]
    body["files"].pop("templates/output.j2")
    raw = {"SKILL.md": body["files"]["SKILL.md"].encode()}
    body.update(digest=content_id(raw), checksums=checksums(raw))
    second = client.post(URL, headers=headers, json=body).json()
    assert second["revision"] == 2
    assert client.get(path + "/history").json()[1]["removed"] == ["templates/output.j2"]
    data = dict(id=first["id"], digest=first["digest"], event_id=str(uuid4()), outcome="created")
    route = "/api/v1/exchange/feedback"
    assert client.post(route, headers=other, json=data).status_code == 404
    for _ in range(2):
        assert client.post(route, headers=headers, json=data).status_code == 200
    assert client.post(route, headers=headers, json={**data, "duration_ms": 42}).status_code == 409
    assert (
        client.post(route, headers=headers, json={**data, "outcome": "success"}).status_code == 404
    )
    csrf = {"X-CSRF-Token": client.cookies["agentcore_csrf"]}
    assert client.post(path + "/revoke", headers=csrf).json()["status"] == "revoked"
    assert client.get(path + "/history").json()[1]["status"] == "quarantined"


def test_unknown_costs_are_not_zero(catalog):
    client, _ = catalog
    headers = enroll(client, "synthetic-costs", ["skills:submit"])
    version = client.post(URL, headers=headers, json=upload()).json()
    path = "/api/v1/exchange/analytics"
    assert client.get(path).json() == []
    (row,) = client.get(path + "?synthetic=true").json()
    assert row["id"] == version["id"] and row["uses"] == 0 and row["submitted_revisions"] == 1
    assert all(
        row[field] is None
        for field in (
            "creation_tokens",
            "use_tokens",
            "mean_ms",
            "forecast",
            "measured_savings",
            "roi",
            "prevented_builds",
        )
    )
    client.cookies.clear()
    assert client.get(path).status_code == 401
