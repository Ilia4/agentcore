"""Fixed AgentCore /api/v1 methods for a trusted credential-owning process."""

import json
import re
from collections.abc import Callable
from time import sleep
from urllib.parse import quote
from uuid import UUID

from .contracts import OPERATIONS, JsonObject, valid
from .http import ConnectorError, Endpoint, exchange

KEY = re.compile(r"[A-Za-z0-9_-]{43}")
DIGEST = re.compile(r"[0-9a-f]{64}")
TOOL = re.compile(r"[a-z][a-z0-9_]{1,63}")
VERSION = re.compile(r"[0-9][A-Za-z0-9.+-]{0,63}")
STATUSES = ("queued", "running", "succeeded", "failed", "timed_out", "cancelled")


def uuid_text(value: str) -> str:
    try:
        return str(UUID(value))
    except (ValueError, AttributeError, TypeError):
        raise ConnectorError("invalid_identifier") from None


def _tool_pair(tool_id: str, version: str) -> tuple[str, str]:
    identity = tool_id if TOOL.fullmatch(tool_id) else uuid_text(tool_id)
    if not VERSION.fullmatch(version):
        raise ConnectorError("invalid_version")
    return identity, quote(version, safe="")


class AgentCoreClient:
    def __init__(
        self,
        origin: str,
        *,
        key: Callable[[], str | None] = lambda: None,
        allow_local_http: bool = False,
        timeout: float = 4,
        attempts: int = 2,
        ca_certificate: str | None = None,
    ):
        self._endpoint = Endpoint.parse(
            origin, allow_local_http=allow_local_http, ca_certificate=ca_certificate
        )
        if not 0.1 <= timeout <= 10 or type(attempts) is not int or not 1 <= attempts <= 3:
            raise ConnectorError("invalid_transport_settings")
        self._key = key
        self._timeout = timeout
        self._attempts = attempts
        self._compatible = False

    def _send(
        self,
        operation: str,
        body: JsonObject | None = None,
        *,
        public: bool = False,
        retry: bool = True,
        **path_values: str,
    ) -> JsonObject:
        method, template, statuses = OPERATIONS[operation]
        if body is not None and not valid(operation, None, body):
            raise ConnectorError("invalid_request")
        try:
            wire = (
                json.dumps(body, allow_nan=False, ensure_ascii=False).encode("utf-8")
                if (body is not None)
                else None
            )
        except (ValueError, TypeError, RecursionError, UnicodeError):
            raise ConnectorError("invalid_request") from None
        limit = (
            640 * 1024
            if operation == "native_upload"
            else 192 * 1024
            if operation == "execute"
            else 96 * 1024
            if operation == "script"
            else 16 * 1024
        )
        if wire is not None and len(wire) > limit:
            raise ConnectorError("request_too_large")
        if operation != "service" and not self._compatible:
            self.check_compatibility()
        try:
            key = None if public else self._key()
        except Exception:
            raise ConnectorError("credential_store_failed") from None
        if not public and (not isinstance(key, str) or not KEY.fullmatch(key)):
            raise ConnectorError("missing_credential")
        for attempt in range(self._attempts if retry else 1):
            try:
                status, result = exchange(
                    self._endpoint, method, template.format(**path_values), wire, key, self._timeout
                )
            except ConnectorError as error:
                if not retry or not error.retryable or attempt + 1 == self._attempts:
                    raise
                sleep(0.15 * (attempt + 1))
            else:
                if operation == "service" and result.get("api_version") != "v1":
                    raise ConnectorError("incompatible_api")
                if status not in statuses or not valid(operation, status, result):
                    raise ConnectorError("invalid_response", status=status)
                return result
        raise AssertionError("Unreachable retry state")

    def search_native(self) -> JsonObject:
        return self._send("native_search")

    def native_feedback(self, body: JsonObject) -> JsonObject:
        return self._send("native_feedback", body)

    def fetch_native(self, identity: str, digest: str) -> JsonObject:
        return self._send("native_download", {"id": identity, "digest": digest})

    def submit_native(self, body: JsonObject) -> JsonObject:
        return self._send("native_upload", body)

    def check_compatibility(self) -> JsonObject:
        self._compatible = False
        service = self._send("service", public=True)
        if service.get("api_version") != "v1" or service.get("service") != "AgentCore":
            raise ConnectorError("incompatible_api")
        self._compatible = True
        return service

    def enroll(
        self,
        invitation_token: str,
        *,
        name: str,
        runtime: str,
        save_key: Callable[[str], None],
        runtime_version: str | None = None,
        capabilities: list[str] | None = None,
    ) -> JsonObject:
        if not KEY.fullmatch(invitation_token):
            raise ConnectorError("invalid_invitation")
        result = self._send(
            "enroll",
            {
                "invitation_token": invitation_token,
                "name": name,
                "runtime": runtime,
                "runtime_version": runtime_version,
                "capabilities": capabilities or [],
            },
            public=True,
            retry=False,
        )
        key = result["key"]
        if not KEY.fullmatch(key["token"]):
            raise ConnectorError("invalid_response")
        try:
            save_key(key["token"])
        except Exception:
            raise ConnectorError("credential_store_failed") from None
        return {
            "agent": result["agent"],
            "key": {name: key[name] for name in ("id", "scopes", "expires_at")},
        }

    def heartbeat(self, metadata: JsonObject | None = None) -> JsonObject:
        return self._send("heartbeat", metadata, retry=False)

    def report_diagnostics(self) -> JsonObject | None:
        key = self._key()
        if not isinstance(key, str) or not KEY.fullmatch(key):
            raise ConnectorError("missing_credential")
        try:
            status, value = exchange(
                self._endpoint, "POST", "/api/v1/agents/diagnostics", None, key, self._timeout
            )
        except ConnectorError as error:
            if error.status == 404:
                return None
            raise
        if (
            status != 200
            or not isinstance(value.get("recorded_at"), str)
            or not isinstance(value.get("scopes"), list)
            or not all(isinstance(scope, str) for scope in value["scopes"])
            or value.get("execution") not in {"disabled", "unknown"}
        ):
            raise ConnectorError("invalid_response")
        return value

    def get_agent_info(self) -> JsonObject:
        return self._send("agent_info")

    def search_tools(
        self,
        query: str,
        *,
        top_k: int = 5,
        categories: list[str] | None = None,
    ) -> JsonObject:
        return self._send(
            "search", {"query": query, "top_k": top_k, "categories": categories or []}
        )

    def get_tool_version(self, tool_id: str, version: str) -> JsonObject:
        identity, path_version = _tool_pair(tool_id, version)
        result = self._send("version", tool_id=identity, version=path_version)
        if (
            result["version"] != version
            or identity not in {result["id"], result["tool_id"]}
            or not DIGEST.fullmatch(result["digest"])
        ):
            raise ConnectorError("tool_identity_mismatch")
        return result

    def execute_tool(
        self,
        tool_id: str,
        version: str,
        *,
        task_id: str,
        idempotency_key: str,
        parameters: JsonObject,
        expected_digest: str,
    ) -> JsonObject:
        identity, path_version = _tool_pair(tool_id, version)
        task = uuid_text(task_id)
        result = self._send(
            "execute",
            {
                "task_id": task,
                "idempotency_key": idempotency_key,
                "parameters": parameters,
                "expected_digest": expected_digest,
            },
            tool_id=identity,
            version=path_version,
        )
        if (
            result["task_id"] != task
            or result["version"] != version
            or result["package_digest"] != expected_digest
            or (TOOL.fullmatch(identity) and result["tool_id"] != identity)
        ):
            raise ConnectorError("execution_identity_mismatch")
        return self._execution(result)

    def get_execution(self, execution_id: str) -> JsonObject:
        identity = uuid_text(execution_id)
        return self._execution(self._send("execution", execution_id=identity), identity)

    def cancel_execution(self, execution_id: str) -> JsonObject:
        identity = uuid_text(execution_id)
        return self._execution(self._send("cancel", execution_id=identity), identity)

    @staticmethod
    def _execution(result: JsonObject, identity: str | None = None) -> JsonObject:
        if (identity is not None and result["execution_id"] != identity) or (
            result["status"] not in STATUSES or not DIGEST.fullmatch(result["package_digest"])
        ):
            raise ConnectorError("execution_identity_mismatch")
        return result

    def submit_script(self, submission: JsonObject) -> JsonObject:
        result = self._send("script", submission)
        if result["sha256"] != submission["sha256"]:
            raise ConnectorError("script_digest_mismatch")
        return result

    def report_event(self, event: JsonObject) -> JsonObject:
        result = self._send("event", event)
        if result["event_id"] != uuid_text(event["event_id"]):
            raise ConnectorError("event_identity_mismatch")
        return result

    def report_usage(self, event: JsonObject) -> JsonObject:
        if event.get("type") != "model.usage":
            raise ConnectorError("invalid_request")
        return self.report_event(event)

    def report_session_usage(self, event: JsonObject) -> JsonObject:
        if event.get("type") != "model.session_usage" or event.get("task_id") is not None:
            raise ConnectorError("invalid_request")
        return self.report_event(event)
