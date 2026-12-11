"""Local operator controls with an owned lock and a credential-free stop signal."""

import argparse
import json
import os
import re
import stat
import subprocess
import sys
from contextlib import contextmanager
from functools import partial
from pathlib import Path
from time import monotonic, sleep

from .common.http import ConnectorError
from .install import MARKER, atomic_write, private_state, python_in

RUN = "service.lock"
STOP = "service.stop"
READY = "service.ready"
OPERATION = "operation.lock"


@contextmanager
def locked(state: Path, name: str):
    path = state / name
    with path.open("a+b") as lock:
        if sys.platform == "win32":
            import msvcrt

            lock.seek(0)
            acquire = partial(msvcrt.locking, lock.fileno(), msvcrt.LK_NBLCK, 1)
            release = partial(msvcrt.locking, lock.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl

            acquire = partial(fcntl.flock, lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            release = partial(fcntl.flock, lock.fileno(), fcntl.LOCK_UN)
        try:
            acquire()
        except OSError as error:
            raise ConnectorError("operation_in_progress") from error
        try:
            yield
        finally:
            release()


def is_running(state: Path) -> bool:
    try:
        with locked(state, RUN):
            return False
    except ConnectorError:
        return True


def installation(state: Path) -> tuple[dict, Path]:
    path = state / MARKER
    if path.is_symlink() or not path.is_file():
        raise ConnectorError("connector_not_installed")
    receipt = json.loads(path.read_bytes())
    selector = f"{receipt['version']}-{receipt['package_sha256']}"
    if not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+-[a-f0-9]{64}", selector):
        raise ConnectorError("invalid_installation_receipt")
    release = state / "releases" / selector
    if (
        not release.resolve().is_relative_to(state.resolve())
        or not python_in(release / "venv").is_file()
    ):
        raise ConnectorError("installed_release_incomplete")
    return receipt, release


def _command(release: Path, state: Path, operation: str) -> list[str]:
    return [str(python_in(release / "venv")), "-m", "connector.lifecycle", operation, str(state)]


def _environment() -> dict[str, str]:
    return {name: value for name, value in os.environ.items() if not name.startswith("PYTHON")}


def start(state: Path, release: Path) -> dict:
    with locked(state, OPERATION):
        if is_running(state):
            if (state / READY).is_file():
                return {"running": True}
            raise ConnectorError("operation_in_progress")
        if not (state / "agent.credential").is_file():
            raise ConnectorError("missing_credential")
        (state / STOP).unlink(missing_ok=True)
        (state / READY).unlink(missing_ok=True)
        process = subprocess.Popen(
            _command(release, state, "serve"),
            cwd=release,
            env=_environment(),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            start_new_session=os.name == "posix",
        )
        deadline = monotonic() + 14
        while monotonic() < deadline and process.poll() is None:
            if (state / READY).is_file() and is_running(state):
                return {"running": True}
            sleep(0.1)
        atomic_write(state / STOP, b"stop\n")
        raise ConnectorError("helper_start_failed")


def stop(state: Path) -> dict:
    with locked(state, OPERATION):
        atomic_write(state / STOP, b"stop\n")
        deadline = monotonic() + 13
        while is_running(state):
            if monotonic() >= deadline:
                raise ConnectorError("helper_did_not_stop")
            sleep(0.1)
        return {"running": False}


def _diagnose(state: Path) -> dict:
    from .common.event_buffer import EventBuffer
    from .common.helper import Configuration, Helper
    from .common.http import Endpoint

    config = Configuration.load(state / "config.json")
    helper = Helper(config)
    endpoint = Endpoint.parse(config.origin, allow_local_http=config.pilot_port is not None)
    helper.client.check_compatibility()
    agent = helper.identity(helper.client)
    heartbeat = helper.client.heartbeat(
        {
            "connector_version": agent["connector_version"],
            "collection_mode": config.mode,
            "telemetry_enabled": config.telemetry,
        }
    )
    try:
        helper.client.search_tools("synthetic connectivity probe", top_k=1)
    except ConnectorError as error:
        search = error.code
    else:
        search = "available"
    location = config.credential.parent / "events.sqlite"
    buffer = (
        EventBuffer(location, str(agent["id"])).stats()
        if config.telemetry and location.is_file()
        else None
    )
    recorded = helper.client.report_diagnostics()
    return {
        "agent_id": agent["id"],
        "origin": config.origin,
        "api_version": "v1",
        "runtime": agent["runtime"],
        "runtime_version": agent["runtime_version"],
        "tls_verified": endpoint.tls,
        "key_valid": True,
        "heartbeat": heartbeat,
        "search": search,
        "helper_running": is_running(state),
        "telemetry_enabled": config.telemetry,
        "buffer": buffer,
        "scopes": recorded["scopes"] if recorded else None,
        "execution": recorded["execution"] if recorded else None,
        "diagnostics_recorded_at": recorded["recorded_at"] if recorded else None,
    }


def _serve(state: Path) -> None:
    from .common.helper import Configuration, Helper, serve

    with locked(state, RUN):
        if (state / "bridge.json").is_file():
            from .hermes.bridge.install import serve as serve_bridge

            receipt, _ = installation(state)
            if receipt.get("kind") != "bridge":
                raise ConnectorError("wrong_package_kind")
            try:
                serve_bridge(state)
            finally:
                (state / READY).unlink(missing_ok=True)
            return
        config = Configuration.load(state / "config.json")
        if sys.platform != "win32" and config.socket_path is not None:
            path = config.socket_path
            if path.parent.stat().st_mode & 0o007:
                raise ConnectorError("helper_directory_permissions")
            if path.exists() or path.is_symlink():
                info = path.lstat()
                if not stat.S_ISSOCK(info.st_mode) or info.st_uid != os.getuid():
                    raise ConnectorError("unsafe_helper_socket")
                # Only this managed process can hold RUN for this private installation.
                # A socket left by a crash is removed only if it cannot be connected.
                import socket

                with socket.socket(socket.AF_UNIX) as connection:
                    connection.settimeout(0.25)
                    try:
                        connection.connect(str(path))
                    except ConnectionRefusedError:
                        path.unlink()
                    else:
                        raise ConnectorError("helper_socket_in_use")
        try:
            if not (state / STOP).exists():
                serve(
                    Helper(config),
                    stop=lambda: (state / STOP).exists(),
                    ready=lambda: atomic_write(state / READY, b"ready\n"),
                )
        finally:
            (state / READY).unlink(missing_ok=True)


def diagnose(state: Path, release: Path) -> dict:
    result = subprocess.run(
        _command(release, state, "diagnose"),
        cwd=release,
        env=_environment(),
        capture_output=True,
        timeout=30,
    )
    body = json.loads(result.stdout)
    if result.returncode:
        raise ConnectorError(body.get("error", "diagnostics_failed"))
    return body


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["serve", "diagnose"])
    parser.add_argument("state", type=Path)
    opts = parser.parse_args()
    try:
        state = private_state(opts.state)
        if opts.command == "serve":
            _serve(state)
        else:
            print(json.dumps(_diagnose(state)))
    except (ConnectorError, OSError, ValueError, KeyError) as error:
        code = error.code if isinstance(error, ConnectorError) else "helper_io_error"
        print(json.dumps({"error": code}))
        raise SystemExit(1) from None


if __name__ == "__main__":
    main()
