"""Install AgentCore into one explicitly selected or unambiguous Hermes profile."""

import argparse
import json
import os
import re
import shutil
import stat
import subprocess
import sys
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

from .common.http import ConnectorError, Endpoint, exchange
from .common.package import DIGEST, verify_archive

SKILL = Path("connector/hermes/agentcore")
SKILL_FILES = ("SKILL.md", "client.py")
MARKER = "agentcore-installation.json"
HERMES_VERSION = re.compile(r"(?m)^Hermes Agent v?(\d+\.\d+\.\d+)(?:[+ .\r\n]|$)")


def _arguments() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "command",
        choices=["install", "enroll", "status", "diagnose", "start", "stop", "update", "uninstall"],
    )
    parser.add_argument("--archive", type=Path)
    parser.add_argument("--kind", choices=["connector", "bridge"], default="connector")
    parser.add_argument("--synthetic-provider")
    parser.add_argument("--role", action="append", choices=["builder", "reviewer", "tester"])
    parser.add_argument("--sha256")
    parser.add_argument("--origin")
    parser.add_argument("--profile-dir", type=Path)
    parser.add_argument("--hermes", type=Path, help="Trusted Hermes executable")
    parser.add_argument("--hermes-python", type=Path)
    parser.add_argument("--hermes-source", type=Path)
    parser.add_argument("--component", choices=["client", "helper", "both"])
    parser.add_argument("--state-dir", type=Path)
    parser.add_argument("--socket", type=Path)
    parser.add_argument("--synthetic-port", type=int)
    parser.add_argument("--ca-file", type=Path)
    parser.add_argument("--ca-sha256")
    parser.add_argument("--enroll", action="store_true")
    parser.add_argument("--start", dest="start_helper", action="store_true")
    parser.add_argument("--name", default="Hermes")
    parser.add_argument("--collection", choices=["disabled", "manual"], default="disabled")
    parser.add_argument("--telemetry", action="store_true")
    return parser


def _profile(explicit: Path | None) -> Path:
    current = os.environ.get("HERMES_HOME")
    if explicit is None and not current:
        default = Path.home() / ".hermes"
        profiles = default / "profiles"
        if profiles.is_dir() and any(item.is_dir() for item in profiles.iterdir()):
            raise ConnectorError("select_one_hermes_profile")
        explicit = default
    result = (explicit or Path(current or "")).expanduser().resolve()
    if not result.is_dir():
        raise ConnectorError("hermes_profile_missing")
    return result


def runtime_command(options: argparse.Namespace, *, version: bool = False) -> list[str]:
    if options.hermes and version:
        return [str(options.hermes.resolve())]
    if options.hermes_python or options.hermes_source:
        if not (options.hermes_python and options.hermes_source):
            raise ConnectorError("select_one_hermes_runtime")
        return [str(options.hermes_python.resolve()), "-m", "hermes_cli.main"]
    program = options.hermes or shutil.which("hermes")
    if program is None:
        raise ConnectorError("hermes_runtime_missing")
    return [str(Path(program).resolve())]


# Desktop builds launch an unstamped workspace. Only the installed release of
# this exact runtime can attest its identity. Never synthesize a CLI version.
RUNTIME_DIGEST = "2dda8e9bb530d8da54cfb1625f624a5b9533300f1be828b689cfd5e73bbae373"
RUNTIME_FILES = (
    "run_agent.py",
    "tools/skill_manager_tool.py",
    "tools/skills_tool.py",
    "hermes_cli/version_info.py",
    "hermes_cli/main.py",
    "pm/paths.py",
)


def installed_release(source: Path, python: Path, app_data: Path) -> Path | None:
    root = (app_data / "hermes").resolve()
    checkout = source.resolve()
    release = root / "hermes-agent"
    try:
        if (
            checkout.name != "workspace"
            or checkout.parent.parent.name != "environments"
            or checkout.parents[3] != root / "installs"
            or not python.resolve().is_relative_to(checkout.parent)
            or release.resolve() != release
            or not (release / "install-stamp.json").is_file()
            or (checkout / "install-stamp.json").exists()
        ):
            return None
        stamp = json.loads((release / "install-stamp.json").read_text(encoding="utf-8-sig"))
        if (
            not isinstance(stamp, dict)
            or stamp.get("dirty") is not False
            or not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", str(stamp.get("baseVersion", "")))
        ):
            return None
        if sha256((checkout / "run_agent.py").read_bytes()).hexdigest() != RUNTIME_DIGEST:
            return None
        for name in RUNTIME_FILES:
            if (checkout / name).read_bytes() != (release / name).read_bytes():
                return None
        return release
    except (OSError, ValueError, IndexError, RecursionError):
        return None


def runtime_version(options: argparse.Namespace, profile: Path) -> str:
    output = hermes(options, profile, "--version")
    found = HERMES_VERSION.search(output)
    if found:
        if options.hermes and options.hermes_source:
            selected = argparse.Namespace(**{**vars(options), "hermes": None})
            candidate = runtime_version(selected, profile)
            if candidate != found[1]:
                raise ConnectorError("hermes_runtime_conflict")
        return found[1]
    if (
        sys.platform == "win32"
        and options.hermes_source
        and options.hermes_python
        and not options.hermes
        and os.environ.get("LOCALAPPDATA")
        and re.search(r"(?m)^Hermes Agent v?unknown(?:[ \r\n]|$)", output)
    ):
        release = installed_release(
            options.hermes_source, options.hermes_python, Path(os.environ["LOCALAPPDATA"])
        )
        if release:
            probe = argparse.Namespace(**{**vars(options), "hermes_source": release})
            result = HERMES_VERSION.search(hermes(probe, profile, "--version"))
            stamp = json.loads((release / "install-stamp.json").read_text(encoding="utf-8-sig"))
            if result and result[1] == stamp["baseVersion"]:
                return result[1]
    raise ConnectorError("unsupported_hermes_version")


def hermes(options: argparse.Namespace, profile: Path, *args: str) -> str:
    version = args == ("--version",)
    command = runtime_command(options, version=version)
    env = {key: value for key, value in os.environ.items() if not key.startswith("PYTHON")}
    env["HERMES_HOME"] = str(profile)
    env.pop("HERMES_INSTALL_ROOT", None)
    env["HERMES_DISABLE_AUTO_UPDATE"] = "1"
    if options.hermes_source and (not options.hermes or not version):
        env["PYTHONPATH"] = str(options.hermes_source.resolve())
    with TemporaryDirectory() as work:
        if version:
            # Even --version can initialize caches. Keep both probes off the real profile.
            env.update(HERMES_HOME=work, HOME=work, USERPROFILE=work, APPDATA=work)
        cwd = (
            options.hermes_source.resolve()
            if options.hermes_source and version and not options.hermes
            else work
        )
        try:
            result = subprocess.run(
                [*command, *args],
                cwd=cwd,
                env=env,
                capture_output=True,
                timeout=25,
                check=True,
            )
        except (OSError, subprocess.SubprocessError) as error:
            raise ConnectorError("hermes_probe_failed") from error
    return result.stdout.decode("utf-8", errors="replace")


def _trusted_ca(path: Path | None, expected: str | None) -> str | None:
    if path is None and expected is None:
        return None
    if path is None or expected is None or not DIGEST.fullmatch(expected):
        raise ConnectorError("trusted_ca_digest_required")
    with path.open("rb") as stream:
        content = stream.read(65_537)
    if len(content) > 65_536 or sha256(content).hexdigest() != expected:
        raise ConnectorError("trusted_ca_integrity_failed")
    try:
        return content.decode("ascii")
    except UnicodeError as error:
        raise ConnectorError("invalid_trusted_ca") from error


def atomic_write(path: Path, content: bytes) -> None:
    with TemporaryDirectory(dir=path.parent) as temp:
        candidate = Path(temp) / "new"
        fd = os.open(candidate, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        with os.fdopen(fd, "wb") as stream:
            stream.write(content)
        os.replace(candidate, path)


def _document(path: Path, expected: dict) -> None:
    if path.exists() or path.is_symlink():
        if path.is_symlink() or json.loads(path.read_bytes()) != expected:
            raise ConnectorError("installation_configuration_conflict")
        return
    atomic_write(path, (json.dumps(expected, sort_keys=True, indent=2) + "\n").encode())


def private_state(path: Path) -> Path:
    state = path.expanduser().absolute()
    state.mkdir(parents=True, mode=0o700, exist_ok=True)
    info = state.lstat()
    if state.is_symlink() or not stat.S_ISDIR(info.st_mode):
        raise ConnectorError("installation_state_permissions")
    if sys.platform != "win32" and (info.st_uid != os.getuid() or info.st_mode & 0o077):
        raise ConnectorError("installation_state_permissions")
    return state


def _connection(options: argparse.Namespace) -> dict:
    if options.synthetic_port is not None:
        if options.socket or not 1024 <= options.synthetic_port <= 65535:
            raise ConnectorError("invalid_helper_config")
        return {"synthetic_loopback_port": options.synthetic_port}
    if os.name != "posix" or options.socket is None or not options.socket.is_absolute():
        raise ConnectorError("separate_linux_helper_socket_required")
    return {"socket_path": str(options.socket)}


def _read_managed_skill(target: Path) -> dict:
    if target.is_symlink() or not target.is_dir() or not (target / MARKER).is_file():
        raise ConnectorError("existing_unmanaged_skill")
    if any((target / name).is_symlink() for name in (MARKER, "connection.json", *SKILL_FILES)):
        raise ConnectorError("unsafe_skill_directory")
    receipt = json.loads((target / MARKER).read_bytes())
    if receipt.get("skill_sha256") != {
        name: sha256((target / name).read_bytes()).hexdigest() for name in SKILL_FILES
    }:
        raise ConnectorError("installed_skill_modified")
    return receipt


def _skill(profile: Path, files: dict[str, bytes], link: dict, receipt: dict, update: bool) -> None:
    skills = profile / "skills"
    if skills.is_symlink():
        raise ConnectorError("unsafe_skill_directory")
    skills.mkdir(exist_ok=True)
    target = skills / "agentcore"
    existing = target.exists() or target.is_symlink()
    if existing:
        previous = _read_managed_skill(target)
        _document(target / "connection.json", link)
        if previous == receipt:
            return
        if not update:
            raise ConnectorError("connector_update_required")

    with TemporaryDirectory(dir=skills) as temp:
        prepared = Path(temp) / "skill"
        prepared.mkdir()
        for name in SKILL_FILES:
            atomic_write(prepared / name, files[(SKILL / name).as_posix()])
        _document(prepared / "connection.json", link)
        _document(prepared / MARKER, receipt)
        if not existing:
            prepared.rename(target)
            return
        if set(item.name for item in target.iterdir()) != {MARKER, "connection.json", *SKILL_FILES}:
            raise ConnectorError("unexpected_skill_files")
        previous_path = Path(temp) / "previous"
        target.rename(previous_path)
        try:
            prepared.rename(target)
        except OSError:
            previous_path.rename(target)
            raise


def python_in(location: Path) -> Path:
    return location / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def _install_release(state: Path, receipt: dict, files: dict[str, bytes]) -> Path:
    releases = state / "releases"
    releases.mkdir(mode=0o700, exist_ok=True)
    if releases.is_symlink():
        raise ConnectorError("installation_state_permissions")
    release = releases / (receipt["version"] + "-" + receipt["package_sha256"])
    if release.exists():
        if release.is_symlink() or not python_in(release / "venv").is_file():
            raise ConnectorError("installed_release_incomplete")
        return release

    # Create the venv at its final path. Python venv entrypoints are not relocatable.
    release.mkdir(mode=0o700)
    try:
        for name, content in files.items():
            path = release / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content)
        subprocess.run(
            [sys.executable, "-m", "venv", str(release / "venv")],
            timeout=90,
            capture_output=True,
            check=True,
        )
        subprocess.run(
            [
                str(python_in(release / "venv")),
                "-m",
                "pip",
                "--isolated",
                "install",
                "--require-hashes",
                "--only-binary=:all:",
                "--no-deps",
                "--disable-pip-version-check",
                "--index-url",
                "https://pypi.org/simple",
                "-r",
                str(release / "connector" / "requirements.lock"),
            ],
            timeout=180,
            capture_output=True,
            check=True,
        )
    except (OSError, subprocess.SubprocessError) as error:
        if release.resolve().is_relative_to(state.resolve()):
            shutil.rmtree(release)
        raise ConnectorError("python_venv_or_dependencies_unavailable") from error
    return release


def enroll(state: Path, release: Path, runtime_version: str, name: str) -> str:
    from .lifecycle import locked

    with locked(state, "enrollment.lock"):
        return _enroll(state, release, runtime_version, name)


def _enroll(state: Path, release: Path, runtime_version: str, name: str) -> str:
    existing = (state / "agent.credential").exists()
    if not existing and not sys.stdin.isatty():
        raise ConnectorError("invitation_requires_private_terminal")
    process = subprocess.run(
        [
            str(python_in(release / "venv")),
            "-m",
            "connector.common.helper",
            "--config",
            str(state / "config.json"),
            "diagnose" if existing else "enroll",
            "--name",
            name,
            "--runtime-version",
            runtime_version,
        ],
        cwd=release,
        stdout=subprocess.PIPE,
        timeout=120,
    )
    try:
        result = json.loads(process.stdout)
        if process.returncode:
            raise ConnectorError(str(result["error"]))
        return str(result["id" if existing else "agent_id"])
    except (ValueError, KeyError, TypeError) as error:
        raise ConnectorError("enrollment_failed") from error


def install(options: argparse.Namespace) -> dict:
    from . import lifecycle

    if not (3, 12) <= sys.version_info[:2] < (3, 15) or sys.platform not in {"linux", "win32"}:
        raise ConnectorError("unsupported_python_or_os")
    if options.archive is None or options.sha256 is None or options.origin is None:
        raise ConnectorError("archive_digest_and_origin_required")
    files = verify_archive(options.archive, options.sha256)
    manifest = json.loads(files["manifest.json"])
    if manifest["kind"] != "connector":
        raise ConnectorError("wrong_package_kind")
    profile = _profile(options.profile_dir)
    detected = runtime_version(options, profile)
    if detected not in manifest["runtime"]["versions"]:
        raise ConnectorError("unsupported_hermes_version")
    component = options.component or ("both" if options.synthetic_port is not None else "client")
    if component == "both" and options.synthetic_port is None:
        raise ConnectorError("separate_helper_identity_required")
    if component == "client" and (options.enroll or options.start_helper):
        raise ConnectorError("enroll_from_trusted_helper")
    link = _connection(options)
    ca = _trusted_ca(options.ca_file, options.ca_sha256)
    synthetic = options.synthetic_port is not None
    if options.telemetry and not synthetic:
        raise ConnectorError("telemetry_requires_approved_runtime_policy")
    endpoint = Endpoint.parse(options.origin, allow_local_http=synthetic, ca_certificate=ca)
    if synthetic and endpoint.hostname not in {"127.0.0.1", "::1"}:
        raise ConnectorError("synthetic_loopback_required")
    code, service = exchange(endpoint, "GET", "/api/v1", None, None, 4)
    if code != 200 or service != {"service": "AgentCore", "api_version": "v1"}:
        raise ConnectorError("incompatible_api")

    receipt = {
        "version": manifest["version"],
        "package_sha256": options.sha256,
        "runtime_version": detected,
        "profile": str(profile),
        "skill_sha256": {
            name: sha256(files[(SKILL / name).as_posix()]).hexdigest() for name in SKILL_FILES
        },
    }
    response = {
        **receipt,
        "component": component,
        "api_version": "v1",
        "tls_verified": endpoint.tls,
        "agent_id": None,
        "skill_discovered": None,
    }
    if component in {"helper", "both"}:
        if options.state_dir is None:
            raise ConnectorError("helper_state_path_required")
        state = private_state(options.state_dir)
        if options.command == "update" and lifecycle.is_running(state):
            raise ConnectorError("stop_helper_before_update")
        config = {
            "origin": options.origin,
            **link,
            "collection_mode": options.collection,
            "telemetry_enabled": options.telemetry,
        }
        if ca:
            config["ca_sha256"] = options.ca_sha256
            existing_ca = state / "trusted-ca.pem"
            if existing_ca.exists() and existing_ca.read_bytes() != ca.encode():
                raise ConnectorError("installation_configuration_conflict")
            atomic_write(existing_ca, ca.encode())
        _document(state / "config.json", config)
        for name in ("staging", "approvals"):
            (state / name).mkdir(mode=0o700, exist_ok=True)
        release = _install_release(state, receipt, files)
        if options.command == "update" and (state / MARKER).is_file():
            lifecycle.installation(state)
            atomic_write(state / MARKER, (json.dumps(receipt) + "\n").encode())
        else:
            _document(state / MARKER, receipt)
        if options.enroll:
            response["agent_id"] = enroll(state, release, detected, options.name)
        if options.start_helper:
            response.update(lifecycle.start(state, release))

    if component in {"client", "both"}:
        _skill(profile, files, link, receipt, options.command == "update")
        if options.telemetry:
            from .telemetry import install_observer

            install_observer(profile, files, update=options.command == "update")
            response["observer_installed"] = True
            response["observer_activation"] = "requires_hermes_profile_approval"
        try:
            found = hermes(
                options, profile, "skills", "list", "--source", "local", "--enabled-only"
            )
        except ConnectorError as error:
            response["skill_probe_error"] = error.code
        else:
            response["skill_discovered"] = bool(
                re.search(r"(?im)^\s*[\u2502|]?\s*agentcore\s*(?:[\u2502|]|$)", found)
            )
    return response


def manage(options: argparse.Namespace) -> dict:
    from . import lifecycle

    state = private_state(options.state_dir) if options.state_dir else None
    if options.command == "uninstall":
        from .telemetry import remove_observer

        if state and (state / MARKER).is_file():
            lifecycle.stop(state)
            installed, _ = lifecycle.installation(state)
        else:
            installed = {}
        profile = _profile(
            options.profile_dir or (Path(installed["profile"]) if installed else None)
        )
        remove_observer(profile)
        target = profile / "skills" / "agentcore"
        if target.exists() or target.is_symlink():
            _read_managed_skill(target)
            expected = {MARKER, "connection.json", *SKILL_FILES}
            if {item.name for item in target.iterdir()} != expected:
                raise ConnectorError("unexpected_skill_files")
            for name in expected:
                (target / name).unlink()
            target.rmdir()
        if state and (state / MARKER).is_file():
            (state / MARKER).unlink()
        return {"removed": True, "operator_state_retained": state is not None}
    if state is None:
        raise ConnectorError("helper_state_path_required")
    record, release = lifecycle.installation(state)
    if options.command == "enroll":
        return {"agent_id": enroll(state, release, record["runtime_version"], options.name)}
    if options.command == "diagnose":
        result = lifecycle.diagnose(state, release)
        return {**result, "version": record["version"], "profile": record["profile"]}
    if options.command == "start":
        return lifecycle.start(state, release)
    if options.command == "stop":
        return lifecycle.stop(state)
    return {
        **record,
        "running": lifecycle.is_running(state),
        "credential_present": (state / "agent.credential").is_file(),
    }


def main() -> None:
    options = _arguments().parse_args()
    try:
        if options.kind == "bridge":
            try:
                from .hermes.bridge.install import run as bridge_install
            except ModuleNotFoundError as error:
                if error.name not in {"connector.hermes.bridge", "connector.hermes.bridge.install"}:
                    raise
                raise ConnectorError("wrong_package_kind") from error

            result = bridge_install(options)
        else:
            result = (
                install(options) if options.command in {"install", "update"} else manage(options)
            )
        print(json.dumps(result))
    except (
        ConnectorError,
        OSError,
        ValueError,
        RecursionError,
        EOFError,
        subprocess.SubprocessError,
    ) as error:
        code = error.code if isinstance(error, ConnectorError) else "installation_io_error"
        print(json.dumps({"error": code}))
        raise SystemExit(1) from None


if __name__ == "__main__":
    main()
