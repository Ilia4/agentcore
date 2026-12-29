"""Operator-owned helper. The local agent protocol has no credential operations."""

import argparse
import getpass
import json
import os
import socketserver
import stat
import sys
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path
from threading import Event, Thread
from time import monotonic
from typing import cast
from uuid import NAMESPACE_URL, uuid4, uuid5

from . import VERSION
from .api_client import KEY, AgentCoreClient
from .contracts import JsonObject
from .event_buffer import EventBuffer
from .http import ConnectorError, Endpoint
from .sanitizer import BLOCKED
from .staging import Mode, submit_approved

MAX_MESSAGE = 224 * 1024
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
SEARCH_FIELDS = (
    "id",
    "tool_id",
    "name",
    "version",
    "description",
    "package_digest",
    "limitations",
    "contraindications",
    "null_policy",
    "required_permissions",
    "score",
)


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
    ca_certificate: str | None = None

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
            ca_certificate = None
            if ca_digest := doc.get("ca_sha256"):
                with (base / "trusted-ca.pem").open("rb") as stream:
                    ca_bytes = stream.read(65_537)
                if len(ca_bytes) > 65_536 or sha256(ca_bytes).hexdigest() != ca_digest:
                    raise ValueError
                ca_certificate = ca_bytes.decode("ascii")
            return cls(
                origin=doc["origin"],
                credential=base / doc.get("credential_file", "agent.credential"),
                socket_path=base / doc["socket_path"] if pilot is None else None,
                pilot_port=pilot,
                staging=base / doc.get("staging", "staging"),
                approvals=base / doc.get("approvals", "approvals"),
                mode=mode,
                telemetry=telemetry,
                ca_certificate=ca_certificate,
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
        self.auth_blocked = Event()
        self.outbox: EventBuffer | None = None
        self._next_connection_report = 0.0

    def make_client(self, key: str | None = None, *, attempts: int = 2) -> AgentCoreClient:
        return AgentCoreClient(
            self.config.origin,
            key=lambda: key if key is not None else read_credential(self.config.credential),
            allow_local_http=self.config.pilot_port is not None,
            attempts=attempts,
            ca_certificate=self.config.ca_certificate,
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
        if self.auth_blocked.is_set():
            raise ConnectorError("invalid_agent_key", status=401)
        try:
            return self._dispatch(operation, data)
        except ConnectorError as error:
            if error.status == 401:
                self._pause_auth()
            elif error.code in {"api_unavailable", "invalid_response", "tls_error"}:
                self._note_connection_error(error.code)
            raise

    def _note_connection_error(self, code: str) -> None:
        now = monotonic()
        if self.outbox is None or now < self._next_connection_report:
            return
        self._next_connection_report = now + 60
        label = "schema_rejected" if code == "invalid_response" else "api_unavailable"
        try:
            self.outbox.enqueue(
                {
                    "schema_version": 1,
                    "type": "connector.error",
                    "event_id": str(uuid4()),
                    "occurred_at": datetime.now(UTC).isoformat(),
                    "payload": {"code": label},
                }
            )
        except ConnectorError:
            return

    def _pause_auth(self) -> None:
        self.auth_blocked.set()
        if self.outbox is not None:
            self.outbox.pause_auth()

    def _record_telemetry(self, kind: str, payload: JsonObject, **metadata: str) -> None:
        if self.outbox is None:
            return
        try:
            self.outbox.enqueue(
                {
                    "schema_version": 1,
                    "type": kind,
                    "event_id": str(uuid4()),
                    "occurred_at": datetime.now(UTC).isoformat(),
                    "payload": payload,
                    **metadata,
                }
            )
        except ConnectorError:
            return

    def _dispatch(self, operation: str, data: JsonObject) -> JsonObject:
        if operation == "report_observation" and self.config.telemetry and self.outbox is not None:
            return {"delivery": self.outbox.enqueue(data)}
        if operation in {"reuse_skill", "skill_result"}:
            from connector.hermes.reuse import authorized_action

            try:
                return authorized_action(self, operation, data)
            except (OSError, ValueError, TypeError, KeyError, AttributeError, RecursionError):
                raise ConnectorError("invalid_skill_operation") from None
        if operation == "search_skills":
            if (
                set(data) != {"query"}
                or not isinstance(data["query"], str)
                or not 1 <= len(data["query"]) <= 120
                or BLOCKED.search(data["query"])
            ):
                raise ConnectorError("invalid_skill_query")
            hits = self.client.search_native()["items"]
            terms = data["query"].casefold().split()
            from connector.hermes.reuse import discovery_card

            matches = [
                row
                for row in hits
                if row.get("installable") is True
                and all(
                    term in f"{row['slug']} {row['category']} {row['description']}".casefold()
                    for term in terms
                )
            ][:5]
            if not matches:
                return {"items": []}
            actor = self.identity(self.client)
            return {"items": [discovery_card(self, actor, row) for row in matches]}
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
            if operation == "search_tools":
                result = self.client.search_tools(**{"top_k": 3, **data})
                self._record_telemetry("tool.searched", {"result_count": len(result["items"])})
                return {
                    **result,
                    "items": [
                        {name: hit[name] for name in SEARCH_FIELDS} for hit in result["items"]
                    ],
                }
            result = cast(JsonObject, getattr(self.client, operation)(**data))
            if (
                operation in {"execute_tool", "get_execution", "cancel_execution"}
                and result.get("status") in {"succeeded", "failed", "timed_out", "cancelled"}
                and result.get("finished_at")
            ):
                finished_at = datetime.fromisoformat(result["finished_at"])
                event_id = uuid5(NAMESPACE_URL, f"agentcore:execution:{result['execution_id']}")
                if finished_at.utcoffset() is not None:
                    self._record_telemetry(
                        "tool.executed",
                        {
                            key: result[key]
                            for key in ("tool_id", "version", "status", "duration_ms")
                        },
                        event_id=str(event_id),
                        occurred_at=finished_at.astimezone(UTC).isoformat(),
                    )
            return result
        except (TypeError, ValueError, AttributeError):
            raise ConnectorError("invalid_request") from None

    def start_buffer(self, identity: str) -> None:
        location = self.config.credential.parent / "events.sqlite"
        if self.config.telemetry:
            self.outbox = EventBuffer(location, identity)
            if self.outbox.stats().get("auth_paused"):
                self.auth_blocked.set()
        elif location.exists():
            EventBuffer(location, identity).discard()

    def background(self, done: Event) -> None:
        outgoing = self.make_client(attempts=1)
        heartbeat_due = 0.0
        while not done.is_set() and not self.auth_blocked.is_set():
            try:
                if monotonic() >= heartbeat_due:
                    heartbeat_due = monotonic() + 60
                    outgoing.heartbeat(
                        {
                            "connector_version": VERSION,
                            "collection_mode": self.config.mode,
                            "telemetry_enabled": self.config.telemetry,
                        }
                    )
                if (
                    self.outbox is not None
                    and self.outbox.drain_one(outgoing.report_event) == "paused"
                ):
                    self.auth_blocked.set()
            except ConnectorError as error:
                if error.status == 401:
                    self._pause_auth()
                elif error.code in {"api_unavailable", "invalid_response", "tls_error"}:
                    self._note_connection_error(error.code)
            done.wait(0.7)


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


def serve(
    helper: Helper,
    stop: Callable[[], bool] | None = None,
    ready: Callable[[], None] = lambda: None,
) -> None:
    identity = helper.identity(helper.client)
    helper.start_buffer(identity["id"])
    done = Event()
    monitor = Thread(target=helper.background, args=(done,), daemon=True)
    monitor.start()
    try:
        _serve(helper, stop, ready)
    finally:
        done.set()
        monitor.join(5)


def _serve(helper: Helper, stop: Callable[[], bool] | None, ready: Callable[[], None]) -> None:
    config = helper.config
    handler = _handler(helper)

    def run(server: socketserver.BaseServer) -> None:
        ready()
        if stop is None:
            server.serve_forever()
        else:
            server.timeout = 0.25
            while not stop():
                server.handle_request()

    if config.pilot_port is not None:
        with socketserver.TCPServer(("127.0.0.1", config.pilot_port), handler) as server:
            run(server)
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
            run(server)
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
                capabilities=[
                    "agentcore-protocol:1",
                    "agentcore-kind:connector",
                    f"connector:{VERSION}",
                    f"collection:{config.mode}",
                ],
                save_key=register_key,
            )
            print(json.dumps({"agent_id": result["agent"]["id"], "key_id": result["key"]["id"]}))
        elif options.command == "replace-key":
            key = getpass.getpass("Replacement agent key: ")
            result = helper.identity(helper.make_client(key))
            location = config.credential.parent / "events.sqlite"
            outbox = EventBuffer(location, result["id"]) if location.exists() else None
            save_credential(config.credential, key)
            if outbox is not None:
                outbox.resume_auth()
            print(json.dumps(result))
        elif options.command == "diagnose":
            result = helper.identity(helper.client)
            helper.start_buffer(result["id"])
            if helper.outbox is not None:
                result["delivery"] = helper.outbox.stats()
            print(json.dumps(result))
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
