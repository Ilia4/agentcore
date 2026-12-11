"""Install and control a separate synthetic Bridge profile."""

import argparse
import getpass
import json
import sys
from pathlib import Path

from connector import lifecycle
from connector.common.api_client import AgentCoreClient
from connector.common.bridge_client import BridgeClient
from connector.common.helper import read_credential, save_credential
from connector.common.http import ConnectorError, Endpoint
from connector.common.package import verify_archive
from connector.install import (
    HERMES_VERSION,
    MARKER,
    _document,
    _install_release,
    _trusted_ca,
    atomic_write,
    hermes,
    private_state,
)

from .adapter import HermesAdapter
from .worker import declaration, run_loop

PROFILE_MARKER = ".agentcore-synthetic-bridge"
CONFIG = "bridge.json"
CREDENTIAL = "agent.credential"


def _configured(state: Path) -> tuple[dict, AgentCoreClient, HermesAdapter]:
    config = json.loads((state / CONFIG).read_bytes())
    prefix = config["origin"]
    ca_file = state / "trusted-ca.pem" if config["ca_sha256"] else None
    ca = _trusted_ca(ca_file, config["ca_sha256"])
    endpoint = Endpoint.parse(prefix, allow_local_http=True, ca_certificate=ca)
    if endpoint.hostname not in {"127.0.0.1", "::1"}:
        raise ConnectorError("bridge_requires_isolated_loopback")
    runtime = HermesAdapter(
        Path(config["hermes_python"]),
        Path(config["hermes_checkout"]),
        config["provider"],
        Path(config["profile"]),
    )
    api = AgentCoreClient(
        prefix,
        key=lambda: read_credential(state / CREDENTIAL),
        allow_local_http=True,
        ca_certificate=ca,
    )
    return config, api, runtime


def _connected(state: Path) -> tuple[dict, BridgeClient, HermesAdapter]:
    config, api, runtime = _configured(state)
    api.check_compatibility()
    key = read_credential(state / CREDENTIAL)
    if key is None:
        raise ConnectorError("missing_credential")
    ca_file = state / "trusted-ca.pem" if config["ca_sha256"] else None
    ca = _trusted_ca(ca_file, config["ca_sha256"])
    return config, BridgeClient(config["origin"], key, local=True, ca_certificate=ca), runtime


def _enroll(state: Path) -> dict:
    config, api, _ = _configured(state)
    api.check_compatibility()
    if (state / CREDENTIAL).is_file():
        return {"agent_id": api.get_agent_info()["id"]}
    if not sys.stdin.isatty():
        raise ConnectorError("invitation_requires_private_terminal")
    invite = getpass.getpass("AgentCore one-time invitation: ")
    result = api.enroll(
        invite,
        name=config["name"],
        runtime="hermes",
        runtime_version=config["runtime_version"],
        capabilities=["agentcore-protocol:1", "agentcore-kind:bridge"],
        save_key=lambda value: save_credential(state / CREDENTIAL, value),
    )
    return {"agent_id": result["agent"]["id"]}


def _install(opts: argparse.Namespace, state: Path) -> tuple[dict, Path]:
    if not (3, 12) <= sys.version_info[:2] < (3, 15) or sys.platform not in {"linux", "win32"}:
        raise ConnectorError("unsupported_python_or_os")
    if not all(
        (
            opts.archive,
            opts.sha256,
            opts.origin,
            opts.profile_dir,
            opts.hermes_python,
            opts.hermes_source,
            opts.synthetic_provider,
            opts.role,
        )
    ):
        raise ConnectorError("bridge_installation_parameters_required")
    files = verify_archive(opts.archive, opts.sha256)
    manifest = json.loads(files["manifest.json"])
    if manifest["kind"] != "bridge":
        raise ConnectorError("wrong_package_kind")
    if len(set(opts.role)) != len(opts.role):
        raise ConnectorError("invalid_bridge_roles")
    if lifecycle.is_running(state):
        raise ConnectorError("stop_helper_before_update")
    profile = private_state(opts.profile_dir)
    if profile.resolve().is_relative_to(state.resolve()) or state.resolve().is_relative_to(
        profile.resolve()
    ):
        raise ConnectorError("separate_bridge_profile_required")
    marker = profile / PROFILE_MARKER
    if marker.is_symlink() or any(item != marker for item in profile.iterdir()):
        raise ConnectorError("separate_empty_bridge_profile_required")
    ca = _trusted_ca(opts.ca_file, opts.ca_sha256)
    endpoint = Endpoint.parse(opts.origin, allow_local_http=True, ca_certificate=ca)
    if endpoint.hostname not in {"127.0.0.1", "::1"}:
        raise ConnectorError("bridge_requires_isolated_loopback")
    runtime = HermesAdapter(
        opts.hermes_python, opts.hermes_source, opts.synthetic_provider, profile
    )
    match = HERMES_VERSION.search(hermes(opts, profile, "--version"))
    if not match or match[1] not in manifest["runtime"]["versions"]:
        raise ConnectorError("unsupported_hermes_version")
    AgentCoreClient(opts.origin, allow_local_http=True, ca_certificate=ca).check_compatibility()
    previous = state / MARKER
    receipt = {
        "kind": "bridge",
        "profile": str(profile),
        "version": manifest["version"],
        "package_sha256": opts.sha256,
        "runtime_version": match[1],
    }
    if previous.exists():
        installed, _ = lifecycle.installation(state)
        if installed != receipt and (installed.get("kind") != "bridge" or opts.command != "update"):
            raise ConnectorError("installation_configuration_conflict")
    _document(marker, {"state": str(state)})
    if ca:
        _document(state / "bridge-ca.json", {"sha256": opts.ca_sha256})
        atomic_write(state / "trusted-ca.pem", ca.encode())
    _document(
        state / CONFIG,
        {
            "origin": opts.origin,
            "profile": str(profile),
            "name": opts.name,
            "hermes_python": str(runtime.python),
            "hermes_checkout": str(runtime.checkout),
            "provider": runtime.provider_origin,
            "roles": sorted(opts.role),
            "ca_sha256": opts.ca_sha256,
            "runtime_version": match[1],
        },
    )
    release = _install_release(state, receipt, files)
    atomic_write(previous, (json.dumps(receipt) + "\n").encode())
    return receipt, release


def serve(state: Path) -> None:
    data, client, runtime = _connected(state)
    run_loop(
        data,
        client,
        runtime,
        state / lifecycle.STOP,
        ready=lambda: atomic_write(state / lifecycle.READY, b"ready\n"),
    )


def run(opts: argparse.Namespace) -> dict:
    if opts.state_dir is None:
        raise ConnectorError("helper_state_path_required")
    state = private_state(opts.state_dir)
    if opts.command in {"install", "update"}:
        with lifecycle.locked(state, lifecycle.OPERATION):
            receipt, release = _install(opts, state)
        enrolled = run_enrollment(state) if opts.enroll else {}
        started = lifecycle.start(state, release) if opts.start_helper else {}
        return {**receipt, **enrolled, **started, "synthetic": True}
    receipt, release = lifecycle.installation(state)
    if receipt.get("kind") != "bridge":
        raise ConnectorError("wrong_package_kind")
    if opts.command == "enroll":
        return run_enrollment(state)
    if opts.command == "start":
        return lifecycle.start(state, release)
    if opts.command == "stop":
        return lifecycle.stop(state)
    if opts.command == "diagnose":
        data, client, _ = _connected(state)
        bridge_id = client.register(declaration(data))
        client.heartbeat(bridge_id)
        return {"bridge_id": bridge_id, "roles": data["roles"], "usage": None, "synthetic": True}
    if opts.command == "uninstall":
        lifecycle.stop(state)
        with lifecycle.locked(state, lifecycle.OPERATION):
            if lifecycle.is_running(state):
                raise ConnectorError("operation_in_progress")
            profile = Path(receipt["profile"])
            marker = profile / PROFILE_MARKER
            if marker.is_file() and not marker.is_symlink():
                _document(marker, {"state": str(state)})
                marker.unlink()
            for name in (CONFIG, MARKER, CREDENTIAL, "trusted-ca.pem", "bridge-ca.json"):
                (state / name).unlink(missing_ok=True)
        return {"removed": True, "operator_state_retained": True}
    return {**receipt, "running": lifecycle.is_running(state), "synthetic": True}


def run_enrollment(state: Path) -> dict:
    with lifecycle.locked(state, "enrollment.lock"):
        return _enroll(state)
