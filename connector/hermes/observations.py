"""Allowlist-based observations for verified Hermes lifecycle hook payloads."""

from __future__ import annotations

import json
import re
from collections import OrderedDict
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from math import isfinite
from threading import RLock
from typing import TYPE_CHECKING, Literal, Protocol, cast
from uuid import NAMESPACE_URL, UUID, uuid5

from ..common.http import ConnectorError
from ..common.sanitizer import BLOCKED

if TYPE_CHECKING:
    from ..common.contracts import JsonObject

Phase = Literal[
    "search", "selection", "parameters", "script_generation", "result_processing", "service"
]
HOOKS = ("post_api_request", "api_request_error", "post_auxiliary_call")
USAGE_FIELDS = {
    "input_tokens": "prompt_tokens",
    "output_tokens": "output_tokens",
    "total_tokens": "total_tokens",
    "cached_input_tokens": "cache_read_tokens",
    "reasoning_tokens": "reasoning_tokens",
}
LABEL = re.compile(r"[A-Za-z0-9._:-]+")


@dataclass(frozen=True)
class Binding:
    task_id: UUID
    phase: Phase | None = None


class HookRegistry(Protocol):
    def register_hook(self, name: str, callback: Callable[..., None]) -> object: ...


def _opaque(*parts: str) -> str:
    return str(uuid5(NAMESPACE_URL, "agentcore:hermes:" + json.dumps(parts)))


def _token(value: object, *, normalized: bool = False) -> int | None:
    if type(value) is int and (1 if normalized else 0) <= value <= 1_000_000_000_000:
        return value
    return None


def _label(value: object, max_length: int) -> str | None:
    if (
        isinstance(value, str)
        and 1 <= len(value) <= max_length
        and LABEL.fullmatch(value)
        and not BLOCKED.search(value)
    ):
        return value
    return None


def _duration(value: object) -> int | None:
    if (
        isinstance(value, int | float)
        and not isinstance(value, bool)
        and (0 <= value <= 86_400 and isfinite(value))
    ):
        return round(value * 1000)
    return None


def _timestamp(value: object) -> str | None:
    if (
        not isinstance(value, int | float)
        or isinstance(value, bool)
        or (not 1 <= value <= 4_102_444_800)
    ):
        return None
    return datetime.fromtimestamp(value, tz=UTC).isoformat()


def _counts(usage: object) -> JsonObject:
    native = usage if isinstance(usage, dict) else {}
    result = {
        label: _token(native.get(original), normalized=True)
        for label, original in USAGE_FIELDS.items()
    }
    # Hermes derives total from normalized buckets, where a missing bucket is zero.
    if result["input_tokens"] is None or result["output_tokens"] is None:
        result["total_tokens"] = None
    return result


def _identity(data: Mapping) -> tuple[str, str, str] | None:
    keys = [data.get(name) for name in ("session_id", "turn_id", "api_request_id")]
    if all(isinstance(item, str) and 1 <= len(item) <= 256 for item in keys):
        return cast(tuple[str, str, str], tuple(keys))
    return None


class HermesObserver:
    def __init__(
        self,
        emit: Callable[[JsonObject], object],
        binding: Callable[[str, str], Binding | None] = lambda _session, _turn: None,
    ):
        self.emit = emit
        self.binding = binding
        self._lock = RLock()
        self._retries: OrderedDict[tuple[str, str, str], int] = OrderedDict()
        self.unusable = 0

    def install(self, registry: HookRegistry, *, enabled: bool = False) -> None:
        if enabled:
            registry.register_hook("post_api_request", self.post)
            registry.register_hook("api_request_error", self.failure)
            registry.register_hook("post_auxiliary_call", self.auxiliary)

    def failure(self, **payload: object) -> None:
        key = _identity(payload)
        count = payload.get("retry_count")
        if key is None or type(count) is not int or not 0 <= count <= 100:
            return
        with self._lock:
            self._retries[key] = max(count, self._retries.get(key, 0))
            self._retries.move_to_end(key)
            if len(self._retries) > 128:
                self._retries.popitem(last=False)

    def post(self, **payload: object) -> None:
        self._post(payload, auxiliary=False)

    def auxiliary(self, **payload: object) -> None:
        self._post(payload, auxiliary=True)

    def _post(self, data: Mapping, *, auxiliary: bool) -> None:
        native = _identity(data)
        provider = _label(data.get("provider"), 64)
        model = _label(data.get("response_model"), 128) or _label(data.get("model"), 128)
        occurred = _timestamp(data.get("ended_at"))
        if native is None or not provider or not model or occurred is None:
            self.unusable += 1
            return
        session, turn, request = native
        bound = self.binding(session, turn)
        confirmed_phase = bound.phase if bound else None
        with self._lock:
            observed_retry = self._retries.get(native)
        counts = _counts(data.get("usage"))
        status = "succeeded"
        origin = "hermes.post_api_request"
        if auxiliary:
            origin = "hermes.post_auxiliary_call"
            status = "failed" if data.get("error_type") else "succeeded"
            confirmed_phase = "service"
            observed_retry = data.get("retry_count")
            if type(observed_retry) is not int or not 0 <= observed_retry <= 100:
                observed_retry = None
        call = _opaque(session, turn, request, origin, str(observed_retry) if auxiliary else "")
        result = {
            "schema_version": 1,
            "type": "model.usage",
            "event_id": _opaque(call, "event"),
            "occurred_at": occurred,
            "task_id": str(bound.task_id) if bound else None,
            "run_id": _opaque(session, turn),
            "payload": {
                **counts,
                "model_call_id": call,
                "provider": provider,
                "model": model,
                "duration_ms": _duration(data.get("api_duration")),
                "usage_source": origin,
                "usage_status": "actual"
                if any(v is not None for v in counts.values())
                else "unknown",
                "cached_input_semantics": (
                    "included_in_input"
                    if counts["input_tokens"] is not None
                    and counts["cached_input_tokens"] is not None
                    else "unknown"
                ),
                "cost_status": "unknown",
                "cost_amount": None,
                "currency": None,
                "call_status": status,
                "phase": confirmed_phase,
                "retry_count": observed_retry,
            },
        }
        try:
            self.emit(result)
        except ConnectorError:
            self.unusable += 1


def session_snapshot(
    *,
    session_id: str,
    generation: int,
    sequence: int,
    captured_at: datetime,
    counts: Mapping[str, object],
    counter_presence_confirmed: bool = False,
) -> JsonObject:
    if not session_id or len(session_id) > 256 or captured_at.utcoffset() is None:
        raise ConnectorError("invalid_session_snapshot")
    session = _opaque(session_id, "session")
    observed = {
        key: _token(counts.get(key), normalized=not counter_presence_confirmed)
        for key in USAGE_FIELDS
    }
    return {
        "schema_version": 1,
        "type": "model.session_usage",
        "event_id": _opaque(session, str(generation), str(sequence), "snapshot"),
        "occurred_at": captured_at.astimezone(UTC).isoformat(),
        "payload": {
            **observed,
            "session_id": session,
            "generation": generation,
            "snapshot_sequence": sequence,
            "usage_source": "hermes.session_counters",
            "usage_status": "actual"
            if any(v is not None for v in observed.values())
            else "unknown",
            "cost_status": "unknown",
            "cost_amount": None,
            "currency": None,
        },
    }
