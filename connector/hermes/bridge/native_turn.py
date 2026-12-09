"""Trusted child process for the pinned synthetic Hermes programmatic interface."""

import json
import os
import re
import sys
from contextlib import redirect_stdout
from pathlib import Path
from time import monotonic
from uuid import uuid4


def run() -> dict:
    wire = json.loads(sys.stdin.buffer.read(200 * 1024))
    origin = wire["provider"]
    if re.fullmatch(r"http://127\.0\.0\.1:[0-9]{1,5}", origin) is None:
        raise ValueError("Synthetic provider must be loopback.")
    checkout = Path(sys.argv[1]).resolve(strict=True)
    profile = Path(os.environ["HERMES_HOME"]).resolve(strict=True)
    if not profile.name.startswith("agentcore-bridge-profile-"):
        raise ValueError("Expected disposable synthetic profile")
    sys.path.insert(0, str(checkout))
    from run_agent import AIAgent  # type: ignore[import-not-found]

    payload = wire["payload"]
    bound = min(8192, int(payload.get("max_output_tokens", 4096)))
    identity = "synthetic-bridge-" + uuid4().hex
    start = monotonic()
    agent = AIAgent(
        model="synthetic-bridge",
        provider="custom",
        api_mode="chat_completions",
        base_url=origin + "/v1",
        api_key="synthetic-local-only",
        enabled_toolsets=[],
        max_iterations=1,
        max_tokens=bound,
        quiet_mode=True,
        skip_memory=True,
        skip_context_files=True,
        skip_background_review=True,
        session_id=identity,
        cwd=str(profile),
    )
    try:
        if agent.tools:
            raise ValueError("Runtime exposed tools in the restricted profile")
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
        output = result.get("final_response")
        if not isinstance(output, str) or len(output.encode("utf-8")) > 192 * 1024:
            return {"status": "failed", "error": "invalid_result"}

        def unique(pairs):
            obj = dict(pairs)
            if len(obj) != len(pairs):
                raise ValueError("Duplicate JSON member")
            return obj

        try:
            structured = json.loads(output, object_pairs_hook=unique)
        except (ValueError, RecursionError):
            return {"status": "failed", "error": "invalid_result"}
        if not isinstance(structured, dict):
            return {"status": "failed", "error": "invalid_result"}
        total = agent.session_total_tokens or None
        return {
            "status": "completed",
            "result": structured,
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
    finally:
        agent.close()


if __name__ == "__main__":
    with redirect_stdout(sys.stderr):
        result = run()
    print(json.dumps(result, allow_nan=False, ensure_ascii=True), flush=True)
