from datetime import UTC, datetime, timedelta

import pytest
from connector.common.event_buffer import EventBuffer
from connector.common.helper import Configuration, Helper
from connector.common.http import ConnectorError
from test_scripts_api import event


@pytest.fixture
def journal(tmp_path):
    time = [datetime.now(UTC).timestamp()]
    return EventBuffer(
        tmp_path / "events.sqlite", "synthetic-agent", now=lambda: time[0], max_events=2
    ), time


def notice():
    return event("connector.error", {"code": "telemetry_unavailable"})


def fail(status, *, retryable=False):
    def send(*_, **__):
        raise ConnectorError("synthetic_error", status=status, retryable=retryable)

    return send


def test_buffer_has_ttl_and_limits_and_refuses_code(journal):
    buffer, time = journal
    first = notice()
    assert buffer.enqueue(first) == "queued"
    assert buffer.enqueue(first) == "duplicate"
    assert buffer.enqueue({**first, "payload": {"code": "other"}}) == "conflict"
    assert buffer.enqueue({**notice(), "raw_code": "print(1)"}) == "rejected"
    assert (
        buffer.enqueue(
            event(
                "script.completed",
                {
                    "status": "generated",
                    "language": "python",
                    "source": "manual",
                },
            )
        )
        == "rejected"
    )
    assert buffer.enqueue(notice()) == "queued"
    assert buffer.enqueue(notice()) == "overflow"
    size = EventBuffer(buffer.path.with_name("small.sqlite"), "synthetic-agent", max_bytes=8)
    assert size.enqueue(notice()) == "overflow"
    time[0] += timedelta(days=1, seconds=1).total_seconds()
    stats = buffer.stats()
    assert stats["queued"] == 0 and stats["expired"] == 2 and stats["overflow"] == 1


@pytest.mark.parametrize("status", [403, 409])
def test_permanent_rejections_are_never_retried(journal, status):
    buffer, _ = journal
    buffer.enqueue(notice())
    assert buffer.drain_one(fail(status)) == "rejected"
    assert buffer.drain_one(fail(status)) == "empty"
    assert buffer.stats()["rejected"] == 1


def test_retries_preserve_bytes_and_event_id_across_restart(journal):
    buffer, time = journal
    value = notice()
    buffer.enqueue(value)
    sent = []

    def interrupted(data):
        sent.append(data)
        raise ConnectorError("api_unavailable", status=503, retryable=True)

    assert buffer.drain_one(interrupted) == "retry"
    assert buffer.drain_one(interrupted) == "empty"
    again = EventBuffer(buffer.path, "synthetic-agent", now=lambda: time[0])
    time[0] += 5
    assert again.drain_one(sent.append) == "delivered"
    assert sent == [value, value]
    assert again.stats()["delivered"] == 1


def test_rate_limit_has_bounded_attempts_and_auth_pause_survives_restart(journal):
    buffer, time = journal
    buffer.enqueue(notice())
    assert buffer.drain_one(fail(429, retryable=True)) == "retry"
    time[0] += 5
    assert buffer.drain_one(fail(429, retryable=True)) == "retry"
    time[0] += 10
    assert buffer.drain_one(fail(503, retryable=True)) == "exhausted"
    buffer.enqueue(notice())
    assert buffer.drain_one(fail(401)) == "paused"
    again = EventBuffer(buffer.path, "synthetic-agent", now=lambda: time[0])
    assert again.enqueue(notice()) == "paused"
    assert again.drain_one(pytest.fail) == "paused"
    with pytest.raises(ConnectorError, match="buffer_identity_mismatch"):
        EventBuffer(buffer.path, "another-synthetic-agent")
    again.resume_auth()
    again.discard()
    assert again.stats()["policy_discarded"] == 1


def test_helper_reports_transient_failure_and_freezes_after_401(tmp_path, monkeypatch):
    cfg = tmp_path / "config.json"
    cfg.write_text(
        '{"origin":"http://127.0.0.1:8000","synthetic_loopback_port":17984}', encoding="utf-8"
    )
    helper = Helper(Configuration.load(cfg))
    monkeypatch.setattr(helper.client, "search_tools", fail(503, retryable=True))
    with pytest.raises(ConnectorError) as temporary:
        helper.dispatch("search_tools", {"query": "synthetic"})
    assert temporary.value.status == 503
    monkeypatch.setattr(helper.client, "search_tools", fail(401))
    with pytest.raises(ConnectorError) as revoked:
        helper.dispatch("search_tools", {"query": "synthetic"})
    assert revoked.value.status == 401
    with pytest.raises(ConnectorError, match="invalid_agent_key"):
        helper.dispatch("search_tools", {"query": "synthetic"})
