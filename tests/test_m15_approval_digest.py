"""Exercise the actual M15 approval digest with a recording Telegram boundary."""

from datetime import UTC, datetime, timedelta

from test_ai_bridge import PROJECT, connect_bridge, csrf
from test_d01_telegram import OPERATOR, FixtureBot
from test_exchange_workflow import REVIEW, upload_doc
from test_scripts_api import catalog as catalog
from test_scripts_api import enroll

from agentcore.identity.telegram_worker import deliver_workspace_digest
from agentcore.workspace.notifications import WorkspaceNotice


def test_pending_synthetic_skill_visible_only_in_synthetic_scope(catalog):
    client, database = catalog
    settings = client.app.state.settings
    settings.ai_synthetic_mode = True
    author = enroll(client, PROJECT, ["skills:submit"])
    reviewer, token = connect_bridge(client, roles=["reviewer"])
    item = upload_doc(client, author)
    base = "/api/v1/exchange/review/"
    assert client.post(base + item["id"] + "/request", headers=csrf(client)).status_code == 200
    path = base + reviewer["id"]
    job = client.post(path + "/next", headers=token).json()["job"]
    result = client.post(
        path + "/" + job["id"] + "/complete",
        headers=token,
        json={"digest": job["digest"], "claim": job["claim"], **REVIEW},
    )
    assert result.json()["status"] == "awaiting_approval"
    assert (
        client.put(
            "/api/v1/workspace/notifications/preferences",
            headers=csrf(client),
            json={"telegram": True},
        ).status_code
        == 200
    )
    url = "/api/v1/workspace/notifications"
    rows = client.get(url, params={"synthetic": True}).json()["items"]
    assert [(row["kind"], row["count"]) for row in rows] == [("native_approval", 1)]
    assert not client.get(url).json()["items"]
    bot = FixtureBot()
    now = datetime.now(UTC)
    with database.engine.connect() as connection:
        for delta in (0, 10, 660):
            deliver_workspace_digest(
                connection, bot, OPERATOR, settings, now + timedelta(seconds=delta)
            )
    assert not bot.calls


def test_native_approval_rendering_with_recording_transport(catalog, monkeypatch):
    client, database = catalog
    now = datetime.now(UTC)
    bot = FixtureBot()
    notice = WorkspaceNotice(kind="native_approval", count=1, last_observed_at=now)
    monkeypatch.setattr("agentcore.identity.telegram_worker.claim_digest", lambda *_: [notice])
    with database.engine.connect() as connection:
        deliver_workspace_digest(connection, bot, OPERATOR, client.app.state.settings, now)
    assert len(bot.calls) == 1
    method, payload = bot.calls[0]
    assert method == "sendMessage" and payload["chat_id"] == OPERATOR.chat_id
    assert "Навыки ожидают одобрения · 1" in payload["text"]
    assert (
        payload["text"] == f"AgentCore\nНавыки ожидают одобрения · 1\n{OPERATOR.validated_site()}"
    )
