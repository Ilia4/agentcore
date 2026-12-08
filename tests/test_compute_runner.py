from time import sleep
from typing import Any

import pytest

from agentcore.compute.policy import TrustedInvocation
from agentcore.compute.runner import decode_reply, run_fixture
from agentcore.registry.manifest import DIALECT

SCHEMA: dict[str, Any] = {
    "$schema": DIALECT,
    "type": "object",
    "additionalProperties": False,
    "properties": {"value": {"type": "integer"}},
    "required": ["value"],
}


def diagnostic(source, **parameters):
    return TrustedInvocation(
        source=source,
        parameters=parameters,
        output_schema=SCHEMA,
        timeout_ms=3000,
    )


def test_trusted_runner_separates_streams_environment_and_removes_files(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENTCORE_DATABASE_URL", "synthetic-only-environment-marker")
    monkeypatch.setenv("SYNTHETIC_PROVIDER_KEY", "synthetic-only-environment-marker")
    trusted = diagnostic(
        "import os\n"
        "def run(parameters):\n"
        "    print('synthetic diagnostic')\n"
        "    assert 'AGENTCORE_DATABASE_URL' not in os.environ\n"
        "    assert 'SYNTHETIC_PROVIDER_KEY' not in os.environ\n"
        "    return {'value': parameters['test']}\n",
        test=7,
    )
    reply = run_fixture(trusted, seconds=3, work_root=tmp_path)
    assert reply.result == {"value": 7}
    assert reply.cpu_ms is not None and reply.output_validated is True
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize(
    ("program", "expected"),
    [
        ("def run(parameters):\n    return {'value':'bad'}\n", "invalid_output"),
        ("def run(parameters):\n    raise RuntimeError('synthetic')\n", "execution_failed"),
        (
            "def run(parameters):\n    print('X' * 17000)\n    return {'value':1}\n",
            "resource_limit",
        ),
        ("def run(parameters):\n    return {'value':'X' * 140000}\n", "resource_limit"),
    ],
)
def test_trusted_diagnostics_error_categories(tmp_path, program, expected):
    reply = run_fixture(diagnostic(program), seconds=3, work_root=tmp_path)
    assert reply.error == expected and reply.result is None
    assert list(tmp_path.iterdir()) == []


def test_trusted_sleep_times_out_and_is_cancelled(tmp_path):
    trusted = diagnostic("import time\ndef run(parameters):\n    time.sleep(6)\n")
    assert run_fixture(trusted, seconds=0.25, work_root=tmp_path).error == "execution_timeout"
    assert (
        run_fixture(trusted, seconds=3, stop=lambda: "cancelled", work_root=tmp_path).error
        == "cancelled"
    )
    assert list(tmp_path.iterdir()) == []


def test_group_cancellation_stops_a_trusted_descendant(tmp_path):
    ready = tmp_path / "synthetic-ready"
    done = tmp_path / "synthetic-done"
    working = tmp_path / "working"
    working.mkdir()
    trusted = diagnostic(
        "import subprocess\nimport sys\nimport time\n"
        "def run(parameters):\n"
        "    program = ('from pathlib import Path; import sys, time; '\n"
        "               'Path(sys.argv[1]).touch(); time.sleep(1.5); Path(sys.argv[2]).touch()')\n"
        "    subprocess.Popen([sys.executable, '-I', '-S', '-c', program, "
        "parameters['ready'], parameters['done']], stdin=subprocess.DEVNULL, "
        "stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)\n"
        "    time.sleep(8)\n",
        ready=str(ready),
        done=str(done),
    )
    reply = run_fixture(
        trusted, seconds=3, work_root=working, stop=lambda: "cancelled" if ready.exists() else None
    )
    assert ready.is_file() and reply.error == "cancelled"
    sleep(1.55)
    assert not done.exists()
    assert list(working.iterdir()) == []


@pytest.mark.parametrize(
    "reply",
    [
        b"not-json",
        b'{"version":1,"version":1,"result":{"value":3},"cpu_ms":1}',
        b'{"version":1,"result":{"value":true},"cpu_ms":1}',
    ],
)
def test_runner_rejects_malformed_or_invalid_results(reply):
    result = decode_reply(reply, SCHEMA)
    assert result.error == "invalid_output" and result.output_validated is False
