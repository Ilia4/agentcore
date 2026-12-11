from __future__ import annotations

import http.client
import json
import math
import re
import ssl
from dataclasses import dataclass
from time import monotonic
from typing import TYPE_CHECKING
from urllib.parse import urlsplit

from . import VERSION

if TYPE_CHECKING:
    from .contracts import JsonObject

MAX_RESPONSE = 384 * 1024
RETRY_STATUSES = frozenset({429, 500, 502, 503, 504})
ERROR_CODES = frozenset(
    {
        "agent_inactive",
        "invalid_agent_key",
        "forbidden",
        "missing_scope",
        "invalid_invitation",
        "invitation_unavailable",
        "invalid_parameters",
        "tool_unavailable",
        "integrity_failed",
        "execution_not_found",
        "execution_finished",
        "idempotency_conflict",
        "queue_full",
        "rate_limited",
        "sandbox_unavailable",
        "script_rejected",
        "validation_error",
        "permission_denied",
    }
)


class ConnectorError(Exception):
    """Error with a fixed message. Request bodies, URLs and raw responses stay private."""

    def __init__(self, code: str, *, status: int | None = None, retryable: bool = False):
        self.code = code
        self.status = status
        self.retryable = retryable
        super().__init__(f"AgentCore request failed ({code}).")


@dataclass(frozen=True)
class Endpoint:
    hostname: str
    port: int
    tls: bool
    ca_certificate: str | None = None

    @classmethod
    def parse(
        cls, origin: str, *, allow_local_http: bool = False, ca_certificate: str | None = None
    ) -> Endpoint:
        try:
            url = urlsplit(origin)
            host, port = url.hostname, url.port
        except ValueError:
            raise ConnectorError("invalid_endpoint") from None
        if (
            url.scheme not in {"https", "http"}
            or not host
            or not re.fullmatch(r"[a-z0-9.:-]+", host)
            or url.username is not None
            or url.password is not None
            or url.path not in {"", "/"}
            or url.query
            or url.fragment
            or any(c.isspace() or ord(c) < 32 for c in origin)
            or "?" in origin
            or "#" in origin
            or port == 0
        ):
            raise ConnectorError("invalid_endpoint")
        tls = url.scheme == "https"
        if not tls and not (allow_local_http and host in {"127.0.0.1", "::1"}):
            raise ConnectorError("https_required")
        if ca_certificate and not tls:
            raise ConnectorError("https_required")
        return cls(host, port or (443 if tls else 80), tls, ca_certificate)


def _unique_pairs(pairs: list[tuple[str, object]]) -> JsonObject:
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Duplicate JSON member.")
    return result


def _invalid_constant(_: str) -> None:
    raise ValueError("Invalid JSON number.")


def _finite_float(value: str) -> float:
    number = float(value)
    if not math.isfinite(number):
        raise ValueError("Invalid JSON number.")
    return number


def exchange(
    endpoint: Endpoint,
    method: str,
    path: str,
    body: bytes | None,
    key: str | None,
    timeout: float,
) -> tuple[int, JsonObject]:
    # Direct connection. No redirects, cookies, proxies, or URL taken from input/results.
    headers = {"Accept": "application/json", "User-Agent": f"AgentCore-Connector/{VERSION}"}
    if body is not None:
        headers["Content-Type"] = "application/json"
    if key is not None:
        headers["Authorization"] = f"Bearer {key}"
    conn: http.client.HTTPConnection
    if endpoint.tls:
        try:
            context = ssl.create_default_context(cadata=endpoint.ca_certificate)
        except ssl.SSLError:
            raise ConnectorError("tls_error") from None
        conn = http.client.HTTPSConnection(
            endpoint.hostname, endpoint.port, timeout=timeout, context=context
        )
    else:
        conn = http.client.HTTPConnection(endpoint.hostname, endpoint.port, timeout=timeout)
    until = monotonic() + timeout
    try:
        conn.request(method, path, body=body, headers=headers)
        with conn.getresponse() as response:
            status = response.status
            if 300 <= status < 400:
                raise ConnectorError("redirect_blocked", status=status)
            if status in RETRY_STATUSES:
                raise ConnectorError("http_error", status=status, retryable=True)
            content_type = response.headers.get_content_type()
            if content_type != "application/json":
                raise ConnectorError("invalid_response", status=status)
            if response.length is not None and response.length > MAX_RESPONSE:
                raise ConnectorError("response_too_large", status=status)
            output = bytearray()
            while chunk := response.read1(min(8192, MAX_RESPONSE + 1 - len(output))):
                output.extend(chunk)
                if len(output) > MAX_RESPONSE:
                    raise ConnectorError("response_too_large", status=status)
                if monotonic() >= until:
                    raise ConnectorError("api_unavailable", retryable=True)
            if response.length not in {0, None}:
                raise ConnectorError("api_unavailable", retryable=True)
            value = json.loads(
                output.decode("utf-8"),
                object_pairs_hook=_unique_pairs,
                parse_constant=_invalid_constant,
                parse_float=_finite_float,
            )
    except ssl.SSLError:
        raise ConnectorError("tls_error") from None
    except (OSError, http.client.HTTPException):
        raise ConnectorError("api_unavailable", retryable=True) from None
    except (ValueError, RecursionError):
        raise ConnectorError("invalid_response") from None
    finally:
        conn.close()
    if not isinstance(value, dict):
        raise ConnectorError("invalid_response", status=status)
    if status >= 400:
        code = value.get("code")
        raise ConnectorError(
            code if isinstance(code, str) and code in ERROR_CODES else "http_error", status=status
        )
    return status, value
