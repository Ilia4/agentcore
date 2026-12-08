import json
from datetime import UTC, datetime
from uuid import uuid4

from connector.common.contracts import valid
from connector.hermes.observations import Binding, HermesObserver, session_snapshot
from sqlalchemy import select
from test_compute_api import compute as compute
from test_scripts_api import enroll

from agentcore.db.models import Event, ModelCall


def hook_payload(**fields):
    # Synthetic fixture shaped like installed Hermes 0.21.5 post_api_request.
    return {
        "task_id": "unverified-native-task",
        "session_id": "synthetic-session",
        "turn_id": "synthetic-turn",
        "api_request_id": "synthetic-api-request",
        "provider": "synthetic",
        "response_model": "synthetic-reply",
        "api_duration": 0.321,
        "ended_at": datetime.now(UTC).timestamp(),
        "assistant_message": {"content": "synthetic-private-marker"},
        "request": {"body": {"messages": ["synthetic-private-marker"]}},
        "usage": {
            "input_tokens": 9,
            "prompt_tokens": 10,
            "output_tokens": 4,
            "total_tokens": 14,
            "cache_read_tokens": 1,
            "reasoning_tokens": 0,
        },
        **fields,
    }


def test_hook_allowlist_stable_id_and_bound_phase():
    observed = []
    task = uuid4()

    def lookup(session, turn):
        assert (session, turn) == ("synthetic-session", "synthetic-turn")
        return Binding(task, "result_processing")

    observer = HermesObserver(observed.append, lookup)
    source = hook_payload()
    observer.failure(**{**source, "retry_count": 1})
    observer.post(**source)
    observer.post(**source)
    assert observed[0] == observed[1]
    result = observed[0]
    assert valid("event", None, result)
    assert result["task_id"] == str(task) and result["run_id"] != source["turn_id"]
    payload = result["payload"]
    assert payload["usage_status"] == "actual" and payload["call_status"] == "succeeded"
    assert payload["phase"] == "result_processing" and payload["retry_count"] == 1
    assert payload["input_tokens"] == 10 and payload["output_tokens"] == 4
    assert payload["total_tokens"] == 14 and payload["cached_input_tokens"] == 1
    assert payload["reasoning_tokens"] is None and payload["cost_amount"] is None
    assert payload["duration_ms"] == 321
    packed = json.dumps(result)
    assert "private-marker" not in packed and "unverified-native-task" not in packed


def test_unknown_normalized_zero_unknown_binding_and_auxiliary_retry_identity():
    observed = []
    observer = HermesObserver(observed.append)
    observer.post(**hook_payload(usage={"prompt_tokens": 0, "output_tokens": 0, "total_tokens": 0}))
    observer.post(**hook_payload(api_request_id="", usage={}))
    observer.auxiliary(**hook_payload(usage=None, retry_count=0, error_type="SyntheticError"))
    observer.auxiliary(**hook_payload(retry_count=1))
    main, failure, success = observed
    assert main["task_id"] is None
    assert main["payload"]["usage_status"] == "unknown"
    assert main["payload"]["input_tokens"] is None and main["payload"]["total_tokens"] is None
    assert failure["payload"]["call_status"] == "failed"
    assert success["payload"]["phase"] == "service"
    assert success["payload"]["model_call_id"] != failure["payload"]["model_call_id"]
    assert observer.unusable == 1


def test_registry_opt_in_and_session_snapshots_with_real_zero_evidence():
    registered = {}

    class Plugin:
        def register_hook(self, name, callback):
            registered[name] = callback

    observer = HermesObserver(lambda _: None)
    observer.install(Plugin())
    assert registered == {}
    observer.install(Plugin(), enabled=True)
    assert set(registered) == {"post_api_request", "post_auxiliary_call", "api_request_error"}
    args = {
        "session_id": "synthetic-session",
        "generation": 2,
        "sequence": 4,
        "captured_at": datetime.now(UTC),
        "counts": {"input_tokens": 10, "output_tokens": 0},
    }
    raw = session_snapshot(**args, counter_presence_confirmed=True)
    default = session_snapshot(**args)
    assert valid("event", None, raw) and valid("event", None, default)
    assert raw["event_id"] == default["event_id"]
    assert raw["payload"]["output_tokens"] == 0
    assert default["payload"]["output_tokens"] is None
    assert "task_id" not in raw and raw["payload"]["session_id"] != "synthetic-session"


def test_gateway_keeps_observation_fields_and_deduplicates_model_record(compute):
    client, database, _, _ = compute
    agent = enroll(client, "synthetic-compute", ["events:write"])
    sent = []
    observer = HermesObserver(sent.append)
    observer.auxiliary(**hook_payload(retry_count=0))
    [event] = sent
    response = client.post("/api/v1/events", headers=agent, json=event)
    assert response.status_code == 201, response.text
    duplicate = client.post("/api/v1/events", headers=agent, json=event)
    assert duplicate.status_code == 200 and duplicate.json()["usage_duplicate"] is True
    with database.session() as db:
        [row] = db.scalars(select(Event)).all()
        [usage] = db.scalars(select(ModelCall)).all()
        assert row.payload["phase"] == "service"
        assert row.payload["retry_count"] == 0
        assert usage.total_tokens == 14 and usage.reasoning_tokens is None
