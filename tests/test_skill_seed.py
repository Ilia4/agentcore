from pathlib import Path
from shutil import copytree

import pytest
from test_scripts_api import enroll
from test_skill_routes import registry as registry

from agentcore.api.errors import ApiError
from agentcore.registry.seed import fixture_packages, seed_catalog

ROOT = Path(__file__).resolve().parents[1] / "tools" / "fixtures"


def test_seed_exact_reviewed_tools_and_does_not_restore_disabled_versions(registry):
    client, _, _, settings = registry
    packages = fixture_packages(ROOT)
    assert len(packages) == 3
    with pytest.raises(ApiError, match="fixture_scope_forbidden"):
        seed_catalog(settings, "synthetic-admin", "prod", packages)
    assert (
        len(seed_catalog(settings, "synthetic-admin", "synthetic-alpha", packages)["published"])
        == 3
    )
    agent = enroll(client, "synthetic-alpha", ["tools:search"])
    result = client.post("/api/v1/tools/search", json={"query": "сверка столбцов"}, headers=agent)
    assert result.status_code == 200 and result.json()["items"][0]["tool_id"] == "compare_columns"
    assert client.get("/api/v1/tools", headers=agent).json()["total"] == 3
    tool = client.get("/api/v1/tools/merge_tables", headers=agent).json()
    response = client.post(
        f"/api/v1/admin/tools/{tool['id']}/disable",
        headers={
            "X-CSRF-Token": client.cookies["agentcore_csrf"],
        },
    )
    assert response.status_code == 204
    assert (
        len(seed_catalog(settings, "synthetic-admin", "synthetic-alpha", packages)["existing"]) == 3
    )
    assert client.get("/api/v1/tools", headers=agent).json()["total"] == 2


def test_reject_modified_fixture_source(tmp_path):
    root = tmp_path / "fixtures"
    copytree(ROOT, root)
    readme = root / "aggregate_table" / "README.md"
    readme.write_text("Synthetic changed content", encoding="utf-8")
    with pytest.raises(ApiError, match="fixture_digest_mismatch"):
        fixture_packages(root)
