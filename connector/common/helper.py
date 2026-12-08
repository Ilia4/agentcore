"""Operator-owned helper. The local agent protocol has no credential operations."""

import argparse
import getpass
import json
import os
import socketserver
import stat
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import cast
from uuid import uuid4

from . import VERSION
from .api_client import KEY, AgentCoreClient
from .contracts import JsonObject
from .http import ConnectorError, Endpoint
from .sanitizer import BLOCKED
from .staging import Mode, submit_approved

MAX_MESSAGE = 224 * 1024
OPERATIONS = {
    "search_tools",
    "get_tool_version",
    "execute_tool",
    "get_execution",
    "cancel_execution",
    "get_agent_info",
    "submit_script",
}


@dataclass(frozen=True)
class Configuration:
    origin: str
    credential: Path
    socket_path: Path | None
    pilot_port: int | None
    staging: Path
    approvals: Path
    mode: Mode
    telemetry: bool

    @classmethod
    def load(cls, path: Path) -> "Configuration":
        try:
            if path.stat().st_size > 8192:
                raise ValueError
            doc = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(doc, dict):
                raise ValueError
            pilot = doc.get("synthetic_loopback_port")
            endpoint = Endpoint.parse(doc["origin"], allow_local_http=pilot is not None)
            mode = doc.get("collection_mode", "disabled")
            telemetry = doc.get("telemetry_enabled", False)
            if mode not in {"manual", "disabled"} or type(telemetry) is not bool:
                raise ValueError
            if pilot is not None and (
                type(pilot) is not int
                or not 1024 <= pilot <= 65535
                or endpoint.hostname not in {"127.0.0.1", "::1"}
            ):
                raise ValueError
            if telemetry and pilot is None:
                # The agent and its native plugin share a principal in today's runtime.
                raise ValueError
            base = path.absolute().parent
            return cls(
                origin=doc["origin"],
                credential=base / doc.get("credential_file", "agent.credential"),
                socket_path=base / doc["socket_path"] if pilot is None else None,
                pilot_port=pilot,
                staging=base / doc.get("staging", "staging"),
                approvals=base / doc.get("approvals", "approvals"),
                mode=mode,
                telemetry=telemetry,
            )
        except (OSError, ValueError, TypeError, KeyError, RecursionError):
            raise ConnectorError("invalid_helper_config") from None


def _wrong_owner(info: os.stat_result) -> bool:
    if sys.platform == "win32":
        return False
    return info.st_uid != os.getuid()


def read_credential(path: Path) -> str | None:
    try:
        info = path.lstat()
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_nlink != 1
            or info.st_size > 48
            or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
            or (os.name == "posix" and (_wrong_owner(info) or info.st_mode & 0o077))
        ):
            raise ConnectorError("credential_store_failed")
        with path.open("rb") as stream:
            if not os.path.samestat(info, os.fstat(stream.fileno())):
                raise ConnectorError("credential_store_failed")
            value = stream.read(49).decode("ascii").strip()
        if not KEY.fullmatch(value):
            raise ConnectorError("credential_store_failed")
        return value
    except FileNotFoundError:
        return None
    except (OSError, UnicodeError):
        raise ConnectorError("credential_store_failed") from None


def save_credential(path: Path, key: str) -> None:
    if not KEY.fullmatch(key):
        raise ConnectorError("credential_store_failed")
    temp = path.with_name(f".credential-{uuid4().hex}")
    try:
        fd = os.open(temp, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        with os.fdopen(fd, "w", encoding="ascii") as stream:
            stream.write(key)
        os.replace(temp, path)
    except OSError:
        raise ConnectorError("credential_store_failed") from None
    finally:
        temp.unlink(missing_ok=True)


class Helper:
    def __init__(self, config: Configuration):
        self.config = config
        self.client = self.make_client()

    def make_client(self, key: str | None = None) -> AgentCoreClient:
        return AgentCoreClient(
            self.config.origin,
            key=lambda: key if key is not None else read_credential(self.config.credential),
            allow_local_http=self.config.pilot_port is not None,
        )

    def identity(self, client: AgentCoreClient) -> JsonObject:
        agent = client.get_agent_info()
        if self.config.pilot_port is not None and (
            not isinstance(agent["project_slug"], str)
            or not agent["project_slug"].startswith("synthetic-")
        ):
            raise ConnectorError("synthetic_project_required")
        return {
            "id": agent["id"],
            "name": agent["name"],
            "project_slug": agent["project_slug"],
            "status": agent["status"],
            "runtime": agent["runtime"],
            "runtime_version": agent["runtime_version"],
            "connector_version": VERSION,
            "collection_mode": self.config.mode,
        }

    def dispatch(self, operation: str, data: JsonObject) -> JsonObject:
        if operation == "submit_script":
            if set(data) != {"approval_ref"}:
                raise ConnectorError("invalid_request")
            return submit_approved(
                self.client,
                data["approval_ref"],
                mode=self.config.mode,
                staging=self.config.staging,
                approvals=self.config.approvals,
            )
        if operation == "get_agent_info" and not data:
            return self.identity(self.client)
        if operation not in OPERATIONS or operation == "get_agent_info":
            raise ConnectorError("operation_forbidden")
        if operation in {"search_tools", "execute_tool"} and BLOCKED.search(json.dumps(data)):
            raise ConnectorError("sensitive_input")
        try:
            return cast(JsonObject, getattr(self.client, operation)(**data))
        except (TypeError, ValueError, AttributeError):
            raise ConnectorError("invalid_request") from None


def _handler(helper: Helper) -> type[socketserver.StreamRequestHandler]:
    class Handler(socketserver.StreamRequestHandler):
        timeout = 9

        def handle(self) -> None:
            try:
                wire = self.rfile.readline(MAX_MESSAGE + 1)
                if len(wire) > MAX_MESSAGE or not wire.endswith(b"\n"):
                    raise ConnectorError("invalid_request")
                message = json.loads(wire)
                if not isinstance(message, dict) or set(message) != {"operation", "data"}:
                    raise ConnectorError("invalid_request")
                operation, data = message["operation"], message["data"]
                if not isinstance(operation, str) or not isinstance(data, dict):
                    raise ConnectorError("invalid_request")
                response = {"result": helper.dispatch(operation, data)}
            except ConnectorError as error:
                response = {"error": {"code": error.code, "status": error.status}}
            except (OSError, ValueError, RecursionError):
                response = {"error": {"code": "invalid_request", "status": None}}
            try:
                self.wfile.write(json.dumps(response, allow_nan=False).encode("utf-8") + b"\n")
            except OSError:
                pass

    return Handler


def serve(helper: Helper) -> None:
    config = helper.config
    helper.identity(helper.client)
    handler = _handler(helper)
    if config.pilot_port is not None:
        with socketserver.TCPServer(("127.0.0.1", config.pilot_port), handler) as server:
            server.serve_forever()
        return
    path = config.socket_path
    unix_server = getattr(socketserver, "UnixStreamServer", None)
    if path is None or unix_server is None or os.name != "posix":
        raise ConnectorError("unix_socket_required")
    parent = path.parent.lstat()
    if _wrong_owner(parent) or parent.st_mode & 0o022 or not stat.S_ISDIR(parent.st_mode):
        raise ConnectorError("helper_directory_permissions")
    with unix_server(str(path), handler) as server:
        try:
            path.chmod(0o660)
            server.serve_forever()
        finally:
            path.unlink(missing_ok=True)


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the operator-owned AgentCore Connector.")
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("command", choices=["enroll", "serve", "diagnose", "replace-key"])
    parser.add_argument("--name", default="Synthetic Hermes")
    parser.add_argument("--runtime-version")
    options = parser.parse_args()
    try:
        helper = Helper(Configuration.load(options.config))
        config = helper.config
        if options.command == "enroll":
            if read_credential(config.credential) is not None:
                raise ConnectorError("already_enrolled")
            invite = getpass.getpass("One-time invitation: ")

            def register_key(token: str) -> None:
                helper.identity(helper.make_client(token))
                save_credential(config.credential, token)

            result = helper.client.enroll(
                invite,
                name=options.name,
                runtime="hermes",
                runtime_version=options.runtime_version,
                capabilities=[f"connector:{VERSION}", f"collection:{config.mode}"],
                save_key=register_key,
            )
            print(json.dumps({"agent_id": result["agent"]["id"], "key_id": result["key"]["id"]}))
        elif options.command == "replace-key":
            key = getpass.getpass("Replacement agent key: ")
            result = helper.identity(helper.make_client(key))
            save_credential(config.credential, key)
            print(json.dumps(result))
        elif options.command == "diagnose":
            print(json.dumps(helper.identity(helper.client)))
        else:
            serve(helper)
    except (ConnectorError, OSError, EOFError) as error:
        print(
            json.dumps(
                {"error": error.code if isinstance(error, ConnectorError) else "helper_io_error"}
            )
        )
        raise SystemExit(1) from None
    except KeyboardInterrupt:
        return


if __name__ == "__main__":
    main()
