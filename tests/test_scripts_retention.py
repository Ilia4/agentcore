from datetime import UTC, datetime, timedelta

from sqlalchemy import select, update
from test_scripts_api import catalog as catalog
from test_scripts_api import enroll, event, submission

from agentcore.db.models import AuditLog, Event, Script, ScriptRun
from agentcore.gateway.limits import GatewayRate
from agentcore.scripts.models import ScriptSubmission
from agentcore.scripts.retention import purge_old_counters, purge_old_receipts, purge_scripts


def test_retention_revokes_visibility_and_does_not_restore_erased_submission(catalog):
    client, database = catalog
    bearer = enroll(client, "synthetic-project", ["scripts:submit", "events:write"])
    path = "/api/v1/scripts"
    data = submission()
    script = client.post(path, headers=bearer, json=data).json()
    payload = {
        "status": "succeeded",
        "source": "wrapper",
        "language": "python",
        "script_ref": script["id"],
        "sha256": data["sha256"],
    }
    completion = event("script.completed", payload)
    assert client.post("/api/v1/events", headers=bearer, json=completion).status_code == 201
    url = f"{path}/{script['id']}"
    assert client.delete(url, headers=bearer).status_code == 403
    assert (
        client.delete(url, headers={"X-CSRF-Token": client.cookies["agentcore_csrf"]}).status_code
        == 204
    )
    assert client.get(url, headers=bearer).status_code == 404
    assert client.post(path, headers=bearer, json=data).status_code == 410
    assert client.post("/api/v1/events", headers=bearer, json=completion).status_code == 404
    expiring = client.post(path, headers=bearer, json=submission("print(2)")).json()
    now = datetime.now(UTC)
    with database.session.begin() as db:
        assert db.scalar(select(ScriptRun.id)) is None
        assert db.scalar(select(Event.id).where(Event.event_type == "script.completed")) is None
        assert (
            db.scalar(select(AuditLog.action).where(AuditLog.action == "script.deleted"))
            is not None
        )
        db.execute(
            update(Script)
            .where(Script.id == expiring["id"])
            .values(expires_at=now - timedelta(seconds=1))
        )
        db.add(
            GatewayRate(subject="old", action="scripts", minute=now - timedelta(days=2), count=1)
        )
        db.add(GatewayRate(subject="current", action="scripts", minute=now, count=1))
        assert purge_scripts(db, limit=4) == 1
        assert purge_old_counters(db, limit=4) == 1
        assert purge_old_receipts(db, limit=4) == 0
    assert client.get(path, headers=bearer).json()["items"] == []
    with database.session.begin() as db:
        db.execute(update(ScriptSubmission).values(erased_at=now - timedelta(days=31)))
        assert purge_old_receipts(db, limit=4) == 2
        assert (
            db.scalar(select(GatewayRate.subject).where(GatewayRate.subject == "current"))
            == "current"
        )
        assert (
            db.scalar(select(AuditLog.action).where(AuditLog.action == "script.expired"))
            is not None
        )
