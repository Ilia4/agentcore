"""Hermes-facing client. Sends one JSON message to an operator-owned local helper."""

import json
import os
import socket
import sys
from pathlib import Path
from typing import Any

MAX_MESSAGE = 224 * 1024
MAX_REPLY = 512 * 1024
OPERATIONS = {
    "search_tools",
    "search_skills",
    "reuse_skill",
    "skill_result",
    "get_tool_version",
    "execute_tool",
    "get_execution",
    "cancel_execution",
    "get_agent_info",
    "submit_script",
}


def ask(
    operation: str,
    data: dict[str, Any],
    *,
    settings: Path | None = None,
    timeout: float = 12,
) -> dict[str, Any]:
    port = None if settings else os.environ.get("AGENTCORE_CONNECTOR_PILOT_PORT")
    control_socket = None if settings else os.environ.get("AGENTCORE_CONNECTOR_SOCKET")
    request = (
        json.dumps(
            {"operation": operation, "data": data}, ensure_ascii=False, allow_nan=False
        ).encode("utf-8")
        + b"\n"
    )
    if len(request) > MAX_MESSAGE:
        return {"error": {"code": "request_too_large"}}
    try:
        if port is None and control_socket is None:
            settings = settings or Path(__file__).with_name("connection.json")
            if settings.is_file():
                with settings.open("rb") as stream:
                    raw = stream.read(4097)
                if len(raw) > 4096:
                    return {"error": {"code": "invalid_helper_config"}}
                installed = json.loads(raw)
                port = installed.get("synthetic_loopback_port")
                control_socket = installed.get("socket_path")
        if control_socket is None:
            control_socket = "/run/agentcore-connector/socket"
        if port is not None:
            connection = socket.create_connection(("127.0.0.1", int(port)), timeout=timeout)
        else:
            if sys.platform == "win32" or not Path(control_socket).is_absolute():
                return {"error": {"code": "helper_unavailable"}}
            connection = socket.socket(socket.AF_UNIX)
        with connection:
            connection.settimeout(timeout)
            if port is None:
                connection.connect(control_socket)
            connection.sendall(request)
            with connection.makefile("rb") as stream:
                reply = stream.readline(MAX_REPLY + 1)
        if len(reply) > MAX_REPLY or not reply.endswith(b"\n"):
            return {"error": {"code": "invalid_reply"}}
        result = json.loads(reply)
        return result if isinstance(result, dict) else {"error": {"code": "invalid_reply"}}
    except (OSError, ValueError, RecursionError, AttributeError, TypeError):
        return {"error": {"code": "helper_unavailable"}}


def main() -> int:
    if len(sys.argv) != 2 or sys.argv[1] not in OPERATIONS:
        response: dict[str, Any] = {"error": {"code": "operation_forbidden"}}
    else:
        raw = sys.stdin.buffer.read(MAX_MESSAGE + 1)
        try:
            payload = json.loads(raw or b"{}") if len(raw) <= MAX_MESSAGE else None
            if not isinstance(payload, dict):
                raise ValueError
            response = ask(sys.argv[1], payload)
        except (ValueError, RecursionError):
            response = {"error": {"code": "invalid_request"}}
    print(json.dumps(response))
    return int("error" in response)


if __name__ == "__main__":
    raise SystemExit(main())
