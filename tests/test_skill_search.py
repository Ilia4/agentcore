from test_scripts_api import enroll
from test_skill_packages import sample_files
from test_skill_routes import registry as registry
from test_skill_routes import seed

from agentcore.registry.packages import package_digest

SEARCH = "/api/v1/tools/search"


def test_search_bilingual_acl_and_no_cross_project_rank_effect(registry, monkeypatch):
    client, _, _, _ = registry
    visible = seed(registry, monkeypatch)
    permit = enroll(client, "synthetic-alpha", ["tools:search"])
    other = enroll(client, "synthetic-beta", ["tools:search"])
    no_scope = enroll(client, "synthetic-alpha", ["events:write"])
    assert client.post(SEARCH, json={"query": "rows"}).status_code == 401
    assert client.post(SEARCH, json={"query": "rows"}, headers=no_scope).status_code == 403
    baseline = client.post(SEARCH, json={"query": "synthetic_count"}, headers=permit)
    assert baseline.status_code == 200, baseline.text
    hits = baseline.json()["items"]
    assert len(hits) == 1
    assert hits[0]["id"] == str(visible) and hits[0]["version"] == "1.0.0"
    assert hits[0]["score"] > 0 and hits[0]["input_schema"]["type"] == "object"
    seed(registry, monkeypatch, project="synthetic-beta", name="Synthetic count count count")
    assert (
        client.post(SEARCH, json={"query": "synthetic_count"}, headers=permit).json()["items"]
        == hits
    )
    hidden = client.post(SEARCH, json={"query": "сингулярность"}, headers=permit).json()
    assert hidden["items"] == [] and hidden["result_count"] == 0
    assert hidden["duration_ms"] >= 0
    for query in ("подсчет строк", "строки", "count rows"):
        result = client.post(
            SEARCH, json={"query": query, "categories": ["tables"]}, headers=permit
        )
        assert result.status_code == 200, result.text
        assert result.json()["items"][0]["id"] == str(visible)
    result = client.post(SEARCH, json={"query": "rows", "categories": ["finance"]}, headers=permit)
    assert result.json()["items"] == []
    result = client.post(SEARCH, json={"query": "rows"}, headers=other)
    assert result.json()["items"][0]["id"] != str(visible)


def test_search_filters_before_top_k(registry, monkeypatch):
    client, _, _, _ = registry
    permit = enroll(client, "synthetic-alpha", ["tools:search"])
    csrf = {"X-CSRF-Token": client.cookies["agentcore_csrf"]}
    for index in range(11):
        seed(registry, monkeypatch, tool_id=f"synthetic_rows_{index:02}")
    disabled = seed(registry, monkeypatch, tool_id="synthetic_disabled")
    revoked = seed(registry, monkeypatch, tool_id="synthetic_revoked")
    client.post(f"/api/v1/admin/tools/{disabled}/disable", headers=csrf).raise_for_status()
    client.post(
        f"/api/v1/admin/tools/{revoked}/versions/1.0.0/revoke", headers=csrf
    ).raise_for_status()
    files = sample_files(tool_id="synthetic_draft")
    client.post(
        "/api/v1/admin/tools/drafts",
        headers=csrf,
        json={
            "project": "synthetic-alpha",
            "files": files,
            "digest": package_digest(files),
        },
    ).raise_for_status()
    response = client.post(SEARCH, json={"query": "rows", "top_k": 10}, headers=permit)
    assert response.status_code == 200, response.text
    hits = response.json()
    assert len(hits["items"]) == hits["result_count"] == 10
    assert all(item["tool_id"].startswith("synthetic_rows_") for item in hits["items"])
    for query in ("synthetic_disabled", "synthetic_revoked", "synthetic_draft", "the and"):
        assert client.post(SEARCH, json={"query": query}, headers=permit).json()["items"] == []
    assert (
        client.post(SEARCH, json={"query": "rows", "top_k": 11}, headers=permit).status_code == 422
    )
