from uuid import UUID

import pytest
from test_compute_api import compute as compute
from test_compute_api import path_for, request_for

from agentcore.api.errors import ApiError
from agentcore.compute.models import ToolExecution
from agentcore.compute.policy import prepare
from agentcore.registry import lifecycle


def test_preflight_refuses_unapproved_digest_and_production(compute, monkeypatch):
    client, database, settings, packages = compute
    csrf = {"X-CSRF-Token": client.cookies["agentcore_csrf"]}
    response = client.post(path_for(packages[0]), headers=csrf, json=request_for(packages[0]))
    assert response.status_code == 202
    with database.session() as db:
        execution = db.get_one(ToolExecution, UUID(response.json()["execution_id"]))
        invocation = prepare(db, settings, execution)
        assert invocation.parameters == packages[0].manifest.examples[0].input
        with pytest.raises(ApiError, match="sandbox_unavailable"):
            prepare(db, settings.model_copy(update={"environment": "production"}), execution)
        monkeypatch.setattr(lifecycle, "TRUSTED_PACKAGES", frozenset())
        with pytest.raises(ApiError, match="integrity_failed"):
            prepare(db, settings, execution)
