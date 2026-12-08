"""Fixed stdlib-only runner entry point. Executed by the trusted fixture worker."""

import importlib.util
import json
import os
import sys
from contextlib import redirect_stdout
from pathlib import Path
from threading import Thread
from time import process_time_ns

MAX_REQUEST_BYTES = 256 * 1024


def watch_parent() -> None:
    # Parent leaves stdin open until the reply arrives. EOF also handles abrupt worker loss.
    if not os.read(0, 1):
        os._exit(70)


def main() -> None:
    request = sys.stdin.buffer.readline(MAX_REQUEST_BYTES + 1)
    if len(request) > MAX_REQUEST_BYTES or not request.endswith(b"\n"):
        return
    try:
        body = json.loads(request)
        if (
            not isinstance(body, dict)
            or set(body) != {"version", "parameters"}
            or body["version"] != 1
            or not isinstance(body["parameters"], dict)
        ):
            return
    except (ValueError, RecursionError):
        return
    Thread(target=watch_parent, daemon=True).start()
    try:
        start = process_time_ns()
        with redirect_stdout(sys.stderr):
            spec = importlib.util.spec_from_file_location("verified_tool", Path.cwd() / "main.py")
            if spec is None or spec.loader is None:
                return
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            result = module.run(body["parameters"])
        cpu_ms = (process_time_ns() - start) // 1_000_000
    except Exception:
        reply = {"version": 1, "error": "execution_failed"}
    else:
        reply = {"version": 1, "result": result, "cpu_ms": cpu_ms}
    try:
        response = json.dumps(reply, ensure_ascii=False, allow_nan=False).encode("utf-8")
    except (ValueError, TypeError, RecursionError):
        response = b'{"version":1,"error":"invalid_output"}'
    sys.stdout.buffer.write(response)
    sys.stdout.buffer.flush()


if __name__ == "__main__":
    main()
