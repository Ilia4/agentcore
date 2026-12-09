"""Run the fixed AST parser outside the worker; never execute the source under analysis."""

import json
import os
import subprocess
import sys
from pathlib import Path

from agentcore.patterns.exact import MAX_BYTES

PARSER = Path(__file__).with_name("ast_features.py").resolve()


def inspect_source(code: str, *, timeout: float = 2.0) -> dict:
    raw = code.encode("utf-8")
    if len(raw) > MAX_BYTES:
        return {"status": "too_complex"}
    environment = {"SYSTEMROOT": os.environ["SYSTEMROOT"]} if "SYSTEMROOT" in os.environ else {}
    try:
        result = subprocess.run(
            [sys.executable, "-I", "-S", "-B", str(PARSER)],
            input=raw,
            env=environment,
            timeout=timeout,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            check=True,
        )
        return json.loads(result.stdout)
    except subprocess.TimeoutExpired:
        return {"status": "timed_out"}
    except (OSError, ValueError, subprocess.SubprocessError):
        return {"status": "failed"}
