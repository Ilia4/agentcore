import json
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path
from uuid import uuid4

import pytest
from connector.common.http import ConnectorError
from connector.common.staging import MAX_SCRIPT, submit_approved


class FixtureCollector:
    def __init__(self):
        self.sent = []
        self.script_id = str(uuid4())

    def submit_script(self, body):
        self.sent.append(("script", body))
        return {"id": self.script_id}

    def report_event(self, body):
        self.sent.append(("event", body))
        return {"event_id": body["event_id"]}


@pytest.fixture
def staged(tmp_path):
    staging, approvals = tmp_path / "staging", tmp_path / "approvals"
    staging.mkdir()
    approvals.mkdir()
    ref = str(uuid4())
    path = staging / "count_rows.py"
    source = b"def count_rows(rows):\n    return len(rows)\n"
    path.write_bytes(source)
    info = {
        "file": path.name,
        "name": "Synthetic row counter",
        "description": "Count supplied synthetic rows",
        "sha256": sha256(source).hexdigest(),
        "approved_at": datetime.now(UTC).isoformat(),
        "permission": "owner_approved",
    }

    def write(**overrides):
        (approvals / f"{ref}.json").write_text(json.dumps({**info, **overrides}), encoding="utf-8")

    write()
    return FixtureCollector(), ref, staging, approvals, path, write


def send(staged, *, mode="manual"):
    collector, ref, staging, approvals, _, _ = staged
    return submit_approved(collector, ref, mode=mode, staging=staging, approvals=approvals)


def test_one_exact_artifact_with_stable_receipts_and_no_fabricated_execution(staged):
    collector, _, _, _, _, _ = staged
    receipt = send(staged)
    assert send(staged) == receipt
    first, event, retry, repeated_event = collector.sent
    assert (first[0], event[0]) == ("script", "event")
    assert first == retry and event == repeated_event
    assert event[1]["task_id"] is None
    assert event[1]["payload"]["status"] == "generated"
    assert event[1]["payload"]["script_ref"] == receipt["script_id"]
    assert event[1]["payload"]["model_call_id"] is None


@pytest.mark.parametrize(
    ("override", "code"),
    [
        ({"permission": "pending"}, "invalid_approval"),
        ({"unreviewed_key": "test"}, "invalid_approval"),
        ({"file": "../other.py"}, "invalid_staging_path"),
        ({"file": "C:/sample.py"}, "invalid_staging_path"),
        ({"file": "COM1.py"}, "invalid_staging_path"),
        ({"file": "script.js"}, "invalid_staging_path"),
        ({"sha256": "0" * 64}, "staging_digest_mismatch"),
    ],
)
def test_rejects_bad_approvals_before_request(staged, override, code):
    collector, _, _, _, _, write = staged
    write(**override)
    with pytest.raises(ConnectorError, match=code):
        send(staged)
    assert not collector.sent


@pytest.mark.parametrize(
    ("source", "code"),
    [
        (b'password = "synthetic-marker"\n', "script_blocked"),
        (b'email = "test@example.invalid"\n', "script_blocked"),
        (b'path = "/private/files"\n# /home/synthetic/test.csv\n', "script_blocked"),
        (b"payload = b'encoded'\n", "script_blocked"),
        (b'confidential: str = "synthetic-record"\n', "script_blocked"),
        (b"def bad(\n", "invalid_python"),
        (b"\xff", "invalid_script_encoding"),
        (b"a" * (MAX_SCRIPT + 1), "invalid_staging_size"),
    ],
)
def test_refuses_suspicious_or_unsupported_source_locally(staged, source, code):
    collector, _, _, _, path, write = staged
    path.write_bytes(source)
    write(sha256=sha256(source).hexdigest())
    with pytest.raises(ConnectorError, match=code):
        send(staged)
    assert collector.sent == []


def test_disabled_and_linked_files_do_not_send(staged):
    collector, _, _, _, path, _ = staged
    with pytest.raises(ConnectorError, match="collection_disabled"):
        send(staged, mode="disabled")
    outside = path.parent.parent / "outside.py"
    path.replace(outside)
    try:
        path.symlink_to(outside)
    except OSError:
        pytest.skip("This OS session cannot create symbolic links.")
    with pytest.raises(ConnectorError, match="invalid_staging_path"):
        send(staged)
    assert not collector.sent


def test_rejects_hard_link_even_when_its_digest_matches(staged):
    collector, _, _, _, path, _ = staged
    outside = path.parent.parent / "outside.py"
    path.replace(outside)
    try:
        Path(path).hardlink_to(outside)
    except OSError:
        pytest.skip("This filesystem cannot create hard links.")
    with pytest.raises(ConnectorError, match="invalid_staging_path"):
        send(staged)
    assert not collector.sent
