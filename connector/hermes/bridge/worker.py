import argparse
import getpass
import json
import os
import shutil
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from time import monotonic, sleep

from connector.common import VERSION
from connector.common.api_client import AgentCoreClient
from connector.common.bridge_client import BridgeClient
from connector.common.contracts import JsonObject
from connector.common.helper import read_credential, save_credential
from connector.common.http import ConnectorError

from .adapter import HermesAdapter
from .exchange import poll_native

FILES = {"config.json", "agentcore.key", "stop.request", "worker.lock"}


def configuration(root: Path) -> JsonObject:
    data = json.loads((root / "config.json").read_text(encoding="utf-8"))
    roles = data.get("roles")
    if (
        not isinstance(roles, list)
        or not roles
        or not set(roles) <= {"builder", "reviewer", "tester"}
    ):
        raise ValueError("Invalid Bridge roles")
    return data


def declaration(data: JsonObject) -> JsonObject:
    return {
        "runtime": "hermes",
        "version": "0.21.5",
        "bridge_version": VERSION,
        "model": "synthetic-bridge",
        "provider": "custom",
        "roles": data["roles"],
        "independent_sessions": True,
        "structured_output": True,
        "restricted_profile": True,
        "usage": True,
        "controlled_calls": False,
        "cancellation": True,
        "synthetic": True,
    }


def deliver(client: BridgeClient, runtime: HermesAdapter, job: JsonObject, stop: Path) -> None:
    until = datetime.fromisoformat(job["deadline"]).astimezone(UTC)
    remaining = (until - datetime.now(UTC)).total_seconds()
    if remaining <= 0:
        return
    deadline = monotonic() + remaining
    next_pulse = 0.0
    stopped = False
    connection_lost = False

    def cancelled() -> bool:
        nonlocal next_pulse, stopped, connection_lost
        if stopped or stop.exists():
            return True
        if monotonic() >= next_pulse:
            next_pulse = monotonic() + 8
            try:
                status = client.job_action("heartbeat", job)
                stopped = (
                    status.get("status") != "running" or status.get("cancel_requested") is True
                )
            except ConnectorError:
                stopped = True
                connection_lost = True
        return stopped

    if cancelled():
        return
    result = runtime.execute(job["payload"], remaining, cancelled)
    if connection_lost:
        result = {"status": "unknown", "error": "usage_unknown"}
    for _ in range(3):
        try:
            client.job_action("complete", job, result)
            return
        except ConnectorError as exc:
            if not exc.retryable or monotonic() + 1 >= deadline:
                return
            sleep(1)


def worker(
    root: Path, data: JsonObject, client: BridgeClient, runtime: HermesAdapter, *, once: bool
) -> None:
    lock, stop = root / "worker.lock", root / "stop.request"
    fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    try:
        with os.fdopen(fd, "w") as status:
            status.write(str(os.getpid()))
        stop.unlink(missing_ok=True)
        run_loop(data, client, runtime, stop, once=once)
    finally:
        lock.unlink(missing_ok=True)
        stop.unlink(missing_ok=True)


def run_loop(
    data: JsonObject,
    client: BridgeClient,
    runtime: HermesAdapter,
    stop: Path,
    *,
    once: bool = False,
    ready: Callable[[], None] | None = None,
) -> None:
    bridge_id = None
    next_heartbeat = 0.0
    while not stop.exists():
        try:
            if bridge_id is None:
                bridge_id = client.register(declaration(data))
            if monotonic() >= next_heartbeat:
                client.heartbeat(bridge_id)
                next_heartbeat = monotonic() + 20
                if ready is not None:
                    ready()
                    ready = None
            job = client.claim(bridge_id)
            if job:
                deliver(client, runtime, job, stop)
            elif data.get("exchange_enabled") is True:
                for role in data["roles"]:
                    if poll_native(client, runtime, bridge_id, role, stop):
                        break
        except ConnectorError as exc:
            if not exc.retryable or once:
                raise
        if once:
            return
        sleep(2)


def main() -> None:
    parser = argparse.ArgumentParser(
        description="AgentCore Bridge for the isolated synthetic Hermes profile."
    )
    parser.add_argument("--root", required=True, type=Path)
    parser.add_argument("--once", action="store_true")
    parser.add_argument(
        "command", choices=["install", "enroll", "diagnose", "start", "stop", "status", "uninstall"]
    )
    args = parser.parse_args()
    root = args.root
    try:
        if root.is_symlink():
            raise ValueError("Bridge data directory cannot be a symbolic link")
        if args.command == "install":
            root.mkdir(mode=0o700, parents=True, exist_ok=True)
            with (root / "config.json").open("xb") as output:
                with Path(__file__).with_name("config.example.json").open("rb") as source:
                    shutil.copyfileobj(source, output)
            print("Created Bridge configuration.")
            return
        if args.command == "status":
            print("worker lock present" if (root / "worker.lock").exists() else "stopped")
            return
        if args.command == "stop":
            if (root / "worker.lock").is_file():
                (root / "stop.request").touch()
            return
        if args.command == "uninstall":
            if (root / "worker.lock").exists():
                raise ValueError("Stop the Bridge before removing its configuration")
            for item in FILES:
                (root / item).unlink(missing_ok=True)
            return

        data = configuration(root)
        local = data.get("synthetic_loopback") is True
        sdk = AgentCoreClient(data["agentcore_origin"], allow_local_http=local)
        runtime = HermesAdapter(
            Path(data["hermes_python"]),
            Path(data["hermes_checkout"]),
            data["synthetic_provider_origin"],
        )
        if args.command == "enroll":
            if read_credential(root / "agentcore.key") is not None:
                raise ValueError("Bridge already has a credential")
            sdk.enroll(
                getpass.getpass("AgentCore one-time invitation: "),
                name="Synthetic Hermes Bridge",
                runtime="hermes",
                runtime_version="0.21.5",
                save_key=lambda value: save_credential(root / "agentcore.key", value),
            )
        elif args.command == "diagnose":
            sdk.check_compatibility()
            print("AgentCore API and pinned Hermes source verified. No model call was made.")
        else:
            key = read_credential(root / "agentcore.key")
            if key is None:
                raise ValueError("Bridge enrollment required")
            worker(
                root,
                data,
                BridgeClient(data["agentcore_origin"], key, local=local),
                runtime,
                once=args.once,
            )
    except (OSError, ValueError, ConnectorError, KeyError) as exc:
        code = exc.code if isinstance(exc, ConnectorError) else "bridge_configuration_or_local_io"
        parser.exit(1, f"Agent Bridge: {code}\n")


if __name__ == "__main__":
    main()
