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
