"""Trusted child process for the pinned synthetic Hermes programmatic interface."""

import json
import os
import re
import sys
from contextlib import redirect_stdout
from pathlib import Path
from time import monotonic
from uuid import UUID, uuid4

REGISTRY_TOOLS = {"aggregate_table", "compare_columns", "merge_tables"}
TOOLSET = "agentcore_evaluation"


def evaluation_tools(configuration: dict, trace: list[str]) -> int:
    from tools.registry import registry  # type: ignore[import-not-found]

    # This path is part of the installed Connector package, outside the disposable profile.
    sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
    from connector.hermes.agentcore.client import ask

    port = configuration["port"]
    if type(port) is not int or not 1 <= port <= 65535:
        raise ValueError("Evaluation Connector must use loopback.")
    task = str(UUID(configuration["run_id"]))
    pins = configuration["tools"]
    if not isinstance(pins, dict) or set(pins) - REGISTRY_TOOLS:
        raise ValueError("Unexpected evaluation tool pin.")
    for pin in pins.values():
        if (
            not isinstance(pin, list)
            or len(pin) != 2
            or re.fullmatch(r"[0-9a-f]{64}", pin[1]) is None
        ):
            raise ValueError("Invalid evaluation tool pin.")
    calls = configuration["max_model_calls"]
    if type(calls) is not int or not 1 <= calls <= 20:
        raise ValueError("Invalid synthetic iteration bound.")
    if configuration["mode"] == "A":
        if pins:
            raise ValueError("Baseline cannot receive Connector tools.")
        return calls
    if configuration["mode"] != "B":
        raise ValueError("Invalid evaluation mode.")
    os.environ["AGENTCORE_CONNECTOR_PILOT_PORT"] = str(port)
    owned_executions: set[str] = set()
    completed_executions: set[str] = set()

    def use_connector(arguments, **_):
        if not isinstance(arguments, dict):
            return '{"error":{"code":"invalid_request"}}'
        operation = arguments.get("operation")
        data = arguments.get("data")
        if not isinstance(data, dict) or not isinstance(operation, str):
            return '{"error":{"code":"invalid_request"}}'
        if operation == "search_tools" and isinstance(data.get("query"), str):
            reply = ask(operation, {"query": data["query"], "top_k": 10})
            found = reply.get("result")
            if isinstance(found, dict) and isinstance(found.get("items"), list):
                found["items"] = [
                    item
                    for item in found["items"]
                    if isinstance(item, dict)
                    and [item.get("version"), item.get("package_digest")]
                    == pins.get(item.get("tool_id"))
                ]
                trace.append("tool_hit" if found["items"] else "tool_miss")
        elif (
            operation in {"get_tool_version", "execute_tool"}
            and isinstance(data.get("tool_id"), str)
            and data["tool_id"] in pins
        ):
            tool = data["tool_id"]
            version, digest = pins[tool]
            exact = {"tool_id": tool, "version": version}
            if operation == "execute_tool":
                if not isinstance(data.get("parameters"), dict):
                    return '{"error":{"code":"invalid_parameters"}}'
                trace.append("tool_selected")
                reply = ask(
                    operation,
                    {
                        **exact,
                        "parameters": data["parameters"],
                        "task_id": task,
                        "idempotency_key": f"{task}-{tool}",
                        "expected_digest": digest,
                    },
                )
                result = reply.get("result")
                if isinstance(result, dict) and isinstance(result.get("execution_id"), str):
                    owned_executions.add(result["execution_id"])
            else:
                reply = ask(operation, exact)
        elif (
            operation == "get_execution"
            and isinstance(data.get("execution_id"), str)
            and data["execution_id"] in owned_executions
        ):
            reply = ask(operation, {"execution_id": data["execution_id"]})
            result = reply.get("result")
            identity = data["execution_id"]
            if isinstance(result, dict) and identity not in completed_executions:
                if result.get("status") == "succeeded" and result.get("output_validated") is True:
                    completed_executions.add(identity)
                    trace.append("tool_executed")
                elif result.get("status") in {"failed", "timed_out", "cancelled"}:
                    completed_executions.add(identity)
                    trace.append("tool_failed")
        else:
            return '{"error":{"code":"operation_forbidden"}}'
        if "error" in reply:
            trace.append("tool_failed")
        return json.dumps(reply, ensure_ascii=False, allow_nan=False)

    registry.register(
        TOOLSET,
        TOOLSET,
        {
            "name": TOOLSET,
            "description": "Search and use pinned table tools in the synthetic AgentCore project.",
            "parameters": {
                "type": "object",
                "properties": {
                    "operation": {
                        "type": "string",
                        "enum": [
                            "search_tools",
                            "get_tool_version",
                            "execute_tool",
                            "get_execution",
                        ],
                    },
                    "data": {"type": "object"},
                },
                "required": ["operation", "data"],
            },
        },
        use_connector,
    )
    return calls


def run() -> dict:
    wire = json.loads(sys.stdin.buffer.read(200 * 1024))
    origin = wire["provider"]
    if re.fullmatch(r"http://127\.0\.0\.1:[0-9]{1,5}", origin) is None:
        raise ValueError("Synthetic provider must be loopback.")
    checkout = Path(sys.argv[1]).resolve(strict=True)
    profile = Path(os.environ["HERMES_HOME"]).resolve(strict=True)
    if not profile.name.startswith("agentcore-bridge-profile-"):
        raise ValueError("Expected disposable synthetic profile")
    connector = wire.get("evaluation_connector")
    if connector is not None:
        (profile / "config.yaml").write_text(
            'tools:\n  tool_search:\n    enabled: "off"\n', encoding="utf-8"
        )
    sys.path.insert(0, str(checkout))
    from run_agent import AIAgent  # type: ignore[import-not-found]

    payload = wire["payload"]
    enabled = [TOOLSET] if connector is not None and connector.get("mode") == "B" else []
    tool_trace: list[str] = []
    iterations = evaluation_tools(connector, tool_trace) if connector is not None else 1
    bound = min(8192, int(payload.get("max_output_tokens", 4096)))
    identity = "synthetic-bridge-" + uuid4().hex
    start = monotonic()
    agent = AIAgent(
        model="synthetic-bridge",
        provider="custom",
        api_mode="chat_completions",
        base_url=origin + "/v1",
        api_key="synthetic-local-only",
        enabled_toolsets=enabled,
        max_iterations=iterations,
        max_tokens=bound,
        quiet_mode=True,
        skip_memory=True,
        skip_context_files=True,
        skip_background_review=True,
        session_id=identity,
        cwd=str(profile),
    )
    try:
        exposed = [item["function"]["name"] for item in agent.tools]
        if exposed != enabled:
            raise ValueError(
                f"Runtime exposed unexpected tools in its disposable profile: {exposed!r}"
            )
        system_prompt = payload.pop("system_prompt", None)
        if system_prompt is not None and (
            not isinstance(system_prompt, str) or len(system_prompt) > 16_000
        ):
            raise ValueError("Invalid system prompt contract")
        result = agent.run_conversation(
            json.dumps(payload, ensure_ascii=False),
            system_message=system_prompt,
            conversation_history=[],
        )
        total = agent.session_total_tokens or None
        if connector is not None and not tool_trace:
            tool_trace.append("no_tool_used")
        receipt = {
            **({"tool_trace": tool_trace[:128]} if connector is not None else {}),
            "usage": {
                "source": "synthetic",
                "provider": "custom",
                "model": "synthetic-bridge",
                "session_id": identity,
                "observed_calls": agent.session_api_calls or None,
                "total_tokens": total,
                "input_tokens": agent.session_prompt_tokens if total is not None else None,
                "output_tokens": agent.session_completion_tokens if total is not None else None,
                "duration_ms": round((monotonic() - start) * 1000),
            },
        }
        output = result.get("final_response")
        if not isinstance(output, str) or len(output.encode("utf-8")) > 192 * 1024:
            return {**receipt, "status": "failed", "error": "invalid_result"}

        def unique(pairs):
            obj = dict(pairs)
            if len(obj) != len(pairs):
                raise ValueError("Duplicate JSON member")
            return obj

        try:
            structured = json.loads(output, object_pairs_hook=unique)
        except (ValueError, RecursionError):
            return {**receipt, "status": "failed", "error": "invalid_result"}
        if not isinstance(structured, dict):
            return {**receipt, "status": "failed", "error": "invalid_result"}
        if (
            connector is not None
            and "tool_executed" not in tool_trace
            and ("tool_miss" in tool_trace or "tool_failed" in tool_trace)
        ):
            receipt["tool_trace"] = [*tool_trace[:127], "fallback_used"]
        return {**receipt, "status": "completed", "result": structured}
    finally:
        agent.close()


if __name__ == "__main__":
    with redirect_stdout(sys.stderr):
        result = run()
    print(json.dumps(result, allow_nan=False, ensure_ascii=True), flush=True)
