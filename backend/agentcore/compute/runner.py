import json
import os
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from subprocess import PIPE, Popen
from tempfile import TemporaryDirectory
from threading import Event, Thread
from time import monotonic
from typing import BinaryIO

from pydantic import JsonValue

from agentcore.compute.policy import TrustedInvocation
from agentcore.compute.process_group import ProcessGroup
from agentcore.gateway.events import KNOWN_SECRET
from agentcore.registry.manifest import validate_payload
from agentcore.registry.packages import unique_object

MAX_RESULT = 128 * 1024
MAX_DIAGNOSTICS = 16 * 1024
CHILD = Path(__file__).with_name("child.py").resolve()


@dataclass(frozen=True)
class RunnerResult:
    result: dict[str, JsonValue] | None = None
    error: str | None = None
    cpu_ms: int | None = None
    output_validated: bool | None = None


def decode_reply(raw: bytes, schema: dict) -> RunnerResult:
    try:
        body = json.loads(raw, object_pairs_hook=unique_object)
        if (
            not isinstance(body, dict)
            or type(body.get("version")) is not int
            or body["version"] != 1
        ):
            raise ValueError
        if set(body) == {"version", "error"}:
            code = body["error"]
            if code == "execution_failed":
                return RunnerResult(error=code)
            if code == "invalid_output":
                return RunnerResult(error=code, output_validated=False)
            raise ValueError
        if set(body) != {"version", "result", "cpu_ms"}:
            raise ValueError
        result, cpu = body["result"], body["cpu_ms"]
        if not isinstance(result, dict) or type(cpu) is not int or not 0 <= cpu <= 300_000:
            raise ValueError
        if KNOWN_SECRET.search(raw.decode("utf-8")):
            raise ValueError
        validate_payload(schema, result)
    except (ValueError, UnicodeError, RecursionError):
        return RunnerResult(error="invalid_output", output_validated=False)
    return RunnerResult(result=result, cpu_ms=cpu, output_validated=True)


def _environment(workdir: Path) -> dict[str, str]:
    env = {"TMP": str(workdir), "TEMP": str(workdir), "TMPDIR": str(workdir)}
    if os.name == "nt" and (root := os.environ.get("SYSTEMROOT")):
        env["SYSTEMROOT"] = root
    return env


def _capture(stream: BinaryIO, limit: int, exceeded: Event, output: bytearray | None) -> None:
    remaining = limit
    try:
        while chunk := os.read(stream.fileno(), min(8192, remaining + 1)):
            remaining -= len(chunk)
            if remaining < 0:
                exceeded.set()
                return
            if output is not None:
                output.extend(chunk)
    except OSError:
        return


def _send(stream: BinaryIO, payload: bytes) -> None:
    try:
        stream.write(payload)
        stream.flush()
    except OSError:
        pass


def run_fixture(
    invocation: TrustedInvocation,
    *,
    seconds: float,
    stop: Callable[[], str | None] = lambda: None,
    work_root: Path | None = None,
) -> RunnerResult:
    if os.name not in {"nt", "posix"} or not sys.executable:
        return RunnerResult(error="sandbox_unavailable")
    expires = monotonic() + min(seconds, invocation.timeout_ms / 1000)
    try:
        with TemporaryDirectory(prefix="agentcore-tool-", dir=work_root) as directory:
            cwd = Path(directory)
            (cwd / "main.py").write_bytes(invocation.source.encode("utf-8"))
            return _run(cwd, invocation, expires, stop)
    except OSError:
        return RunnerResult(error="sandbox_unavailable")


def _run(cwd: Path, invocation: TrustedInvocation, expires: float, stop) -> RunnerResult:
    wire = (
        json.dumps(
            {"version": 1, "parameters": invocation.parameters},
            ensure_ascii=False,
            allow_nan=False,
            separators=(",", ":"),
        ).encode()
        + b"\n"
    )
    if len(wire) > 256 * 1024:
        return RunnerResult(error="invalid_parameters")
    proc = Popen(
        [sys.executable, "-I", "-S", "-B", str(CHILD)],
        cwd=cwd,
        env=_environment(cwd),
        stdin=PIPE,
        stdout=PIPE,
        stderr=PIPE,
        shell=False,
        start_new_session=os.name == "posix",
    )
    assert proc.stdin is not None and proc.stdout is not None and proc.stderr is not None
    streams = (proc.stdin, proc.stdout, proc.stderr)
    group = None
    threads: list[Thread] = []
    output = bytearray()
    exceeded = Event()
    try:
        # Child waits for stdin. Windows association is completed before it receives anything.
        group = ProcessGroup(proc)
        if reason := stop():
            return RunnerResult(error=reason)
        threads = [
            Thread(target=_capture, args=(proc.stdout, MAX_RESULT, exceeded, output), daemon=True),
            Thread(
                target=_capture, args=(proc.stderr, MAX_DIAGNOSTICS, exceeded, None), daemon=True
            ),
            Thread(target=_send, args=(proc.stdin, wire), daemon=True),
        ]
        for thread in threads:
            thread.start()
        while True:
            if exceeded.is_set():
                return RunnerResult(error="resource_limit")
            if reason := stop():
                return RunnerResult(error=reason)
            remaining = expires - monotonic()
            if remaining <= 0:
                return RunnerResult(error="execution_timeout")
            if proc.poll() is not None and not any(thread.is_alive() for thread in threads):
                if proc.returncode != 0:
                    return RunnerResult(error="execution_failed")
                return decode_reply(bytes(output), invocation.output_schema)
            exceeded.wait(min(remaining, 0.05))
    finally:
        if group is not None:
            group.kill()
        if proc.poll() is None:
            proc.kill()
        proc.wait(timeout=3)
        for thread in threads:
            if thread.ident is not None:
                thread.join(1)
        for stream in streams:
            stream.close()
