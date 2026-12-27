"""Load the SDK's closed request and response schemas from the versioned API snapshot."""

import json
from functools import lru_cache
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator

JsonObject = dict[str, Any]
OPERATIONS = {
    "service": ("GET", "/api/v1", (200,)),
    "enroll": ("POST", "/api/v1/agents/enroll", (201,)),
    "heartbeat": ("POST", "/api/v1/agents/heartbeat", (200,)),
    "agent_info": ("GET", "/api/v1/agents/me", (200,)),
    "search": ("POST", "/api/v1/tools/search", (200,)),
    "version": ("GET", "/api/v1/tools/{tool_id}/versions/{version}", (200,)),
    "execute": ("POST", "/api/v1/tools/{tool_id}/versions/{version}/execute", (200, 202)),
    "execution": ("GET", "/api/v1/executions/{execution_id}", (200,)),
    "cancel": ("POST", "/api/v1/executions/{execution_id}/cancel", (200,)),
    "native_download": ("POST", "/api/v1/exchange/download", (200,)),
    "native_search": ("POST", "/api/v1/exchange/search", (200,)),
    "native_feedback": ("POST", "/api/v1/exchange/feedback", (200,)),
    "native_upload": ("POST", "/api/v1/exchange/submissions", (200, 201)),
    "script": ("POST", "/api/v1/scripts", (200, 201)),
    "event": ("POST", "/api/v1/events", (200, 201)),
}


def extract_contracts(snapshot: JsonObject) -> JsonObject:
    result: JsonObject = {"operations": {}, "components": {"schemas": {}}}
    components = result["components"]["schemas"]

    def references(value: Any) -> None:
        if isinstance(value, dict):
            if "$ref" in value:
                reference = value["$ref"]
                prefix = "#/components/schemas/"
                if not reference.startswith(prefix) or "/" in reference[len(prefix) :]:
                    raise ValueError("SDK contract contains an unsupported reference.")
                name = reference[len(prefix) :]
                if name not in components:
                    components[name] = snapshot["components"]["schemas"][name]
                    references(components[name])
            for child in value.values():
                references(child)
        elif isinstance(value, list):
            for item in value:
                references(item)

    for name, (method, path, statuses) in OPERATIONS.items():
        doc = snapshot["paths"][path][method.lower()]
        response = {
            str(status): doc["responses"][str(status)]["content"]["application/json"]["schema"]
            for status in statuses
        }
        request = doc.get("requestBody", {}).get("content", {}).get("application/json", {})
        result["operations"][name] = {"request": request.get("schema"), "responses": response}
        references(result["operations"][name])
    return result


@lru_cache(maxsize=1)
def _load() -> JsonObject:
    return json.loads(Path(__file__).with_name("api-contracts.json").read_text(encoding="utf-8"))


@lru_cache
def _validator(operation: str, status: int | None) -> Draft202012Validator:
    spec = _load()
    contract = spec["operations"][operation]
    schema = contract["request"] if status is None else contract["responses"][str(status)]
    return Draft202012Validator(
        {**schema, "components": spec["components"]},
        format_checker=Draft202012Validator.FORMAT_CHECKER,
    )


def valid(operation: str, status: int | None, body: object) -> bool:
    try:
        return isinstance(body, dict) and _validator(operation, status).is_valid(body)
    except RecursionError:
        return False
