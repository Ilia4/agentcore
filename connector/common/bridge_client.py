"""Version 1 Bridge methods. The ordinary Connector credential is not accepted by the gateway."""

import json
from uuid import UUID

from .contracts import JsonObject
from .http import ConnectorError, Endpoint, exchange


class BridgeClient:
    def __init__(
        self, origin: str, key: str, *, local: bool = False, ca_certificate: str | None = None
    ):
        self.endpoint = Endpoint.parse(
            origin, allow_local_http=local, ca_certificate=ca_certificate
        )
        self.key = key

    def send(self, path: str, data: JsonObject) -> JsonObject:
        return self._post("/api/v1/ai/" + path, data)

    def native(self, path: str, data: JsonObject) -> JsonObject:
        return self._post("/api/v1/exchange/" + path, data)

    def _post(self, path: str, data: JsonObject) -> JsonObject:
        encoded = json.dumps(data, ensure_ascii=False, allow_nan=False).encode("utf-8")
        if len(encoded) > 256 * 1024:
            raise ConnectorError("request_too_large")
        status, response = exchange(self.endpoint, "POST", path, encoded, self.key, 8)
        if status != 200:
            raise ConnectorError("invalid_response", status=status)
        return response

    def register(self, declaration: JsonObject) -> str:
        response = self.send("bridges/register", declaration)
        return str(UUID(str(response["id"])))

    def heartbeat(self, bridge_id: str) -> JsonObject:
        return self.send("bridges/heartbeat", {"bridge_id": bridge_id})

    def claim(self, bridge_id: str) -> JsonObject | None:
        value = self.send("jobs/claim", {"bridge_id": bridge_id}).get("job")
        if value is None:
            return None
        if (
            not isinstance(value, dict)
            or value.get("protocol") != 1
            or value.get("synthetic") is not True
        ):
            raise ConnectorError("incompatible_api")
        if str(value.get("bridge_id")) != bridge_id:
            raise ConnectorError("invalid_response")
        return value

    def job_action(self, name: str, job: JsonObject, extra: JsonObject | None = None) -> JsonObject:
        if name not in {"heartbeat", "complete", "usage"}:
            raise ConnectorError("invalid_request")
        identity = str(UUID(str(job["job_id"])))
        fence = {key: job[key] for key in ("bridge_id", "attempt_id", "lease")}
        return self.send(f"jobs/{identity}/{name}", {**fence, **(extra or {})})
