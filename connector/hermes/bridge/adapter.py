import json
import os
import subprocess
from collections.abc import Callable
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic

from connector.common.contracts import JsonObject
from connector.common.http import Endpoint

NATIVE_SOURCE = "2dda8e9bb530d8da54cfb1625f624a5b9533300f1be828b689cfd5e73bbae373"


class HermesAdapter:
    """One bounded programmatic Hermes turn in a fresh synthetic profile."""

    def __init__(
        self, python: Path, checkout: Path, provider_origin: str, profile_root: Path | None = None
    ):
        self.python = python.resolve(strict=True)
        self.checkout = checkout.resolve(strict=True)
        endpoint = Endpoint.parse(provider_origin, allow_local_http=True)
        if endpoint.tls or endpoint.hostname != "127.0.0.1":
            raise ValueError("The synthetic Hermes provider must use IPv4 loopback.")
        self.provider_origin = f"http://127.0.0.1:{endpoint.port}"
        self.profile_root = profile_root
        self.verify()

    def verify(self) -> None:
        actual = sha256((self.checkout / "run_agent.py").read_bytes()).hexdigest()
        if actual != NATIVE_SOURCE or not self.python.is_file():
            raise ValueError("Unsupported Hermes source or interpreter.")

    def execute(
        self,
        payload: JsonObject,
        seconds: float,
        cancelled: Callable[[], bool],
    ) -> JsonObject:
        return self._execute({"payload": payload}, seconds, cancelled)

    def execute_evaluation(
        self,
        payload: JsonObject,
        seconds: float,
        cancelled: Callable[[], bool],
        connector: JsonObject,
    ) -> JsonObject:
        return self._execute(
            {"payload": payload, "evaluation_connector": connector}, seconds, cancelled
        )

    def _execute(
        self, request: JsonObject, seconds: float, cancelled: Callable[[], bool]
    ) -> JsonObject:
        self.verify()
        message = json.dumps(
            {**request, "provider": self.provider_origin}, allow_nan=False
        ).encode()
        with TemporaryDirectory(prefix="agentcore-bridge-profile-", dir=self.profile_root) as root:
            env = {
                name: value
                for name, value in os.environ.items()
                if name in {"PATH", "Path", "SystemRoot", "SYSTEMROOT", "WINDIR", "LANG", "LC_ALL"}
            }
            env.update(
                {"HOME": root, "HERMES_HOME": root, "TEMP": root, "TMP": root, "TMPDIR": root}
            )
            if os.name == "nt":
                env["USERPROFILE"] = root
            process = subprocess.Popen(
                [
                    str(self.python),
                    "-I",
                    "-B",
                    str(Path(__file__).with_name("native_turn.py")),
                    str(self.checkout),
                ],
                cwd=root,
                env=env,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
            )
            remaining = monotonic() + min(seconds, 120)
            try:
                first = True
                while monotonic() < remaining and not cancelled():
                    try:
                        output, _ = process.communicate(
                            input=message if first else None,
                            timeout=min(0.5, max(0.05, remaining - monotonic())),
                        )
                    except subprocess.TimeoutExpired:
                        first = False
                        continue
                    if process.returncode != 0:
                        return {"status": "unknown", "error": "provider_unavailable"}
                    if len(output) > 230 * 1024:
                        return {"status": "failed", "error": "invalid_result"}
                    value = json.loads(output)
                    return (
                        value
                        if isinstance(value, dict)
                        else {"status": "failed", "error": "invalid_result"}
                    )
                if cancelled():
                    return {"status": "cancelled", "error": "cancelled"}
                return {"status": "unknown", "error": "deadline_exceeded"}
            except (ValueError, OSError, RecursionError):
                return {"status": "unknown", "error": "provider_unavailable"}
            finally:
                if process.poll() is None:
                    process.kill()
                    process.communicate(timeout=5)
