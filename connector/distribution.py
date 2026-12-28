"""Build the versioned Connector archive from a fixed allowlist of public files."""

import argparse
import json
from hashlib import sha256
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from .common import VERSION

ROOT = Path(__file__).resolve().parents[1]
FILENAME = f"agentcore-connector-{VERSION}.zip"
BRIDGE_FILENAME = f"agentcore-bridge-{VERSION}.zip"
METADATA = ("manifest.json", "SHA256SUMS")
RELEASE_DATE = "2026-12-18"
HERMES_VERSIONS = ("0.21.5",)
PACKAGE = (
    "connector/CHANGELOG.md",
    "connector/README.md",
    "connector/requirements.lock",
    "connector/__init__.py",
    "connector/install.py",
    "connector/lifecycle.py",
    "connector/telemetry.py",
    "connector/installers/install.sh",
    "connector/installers/install.ps1",
    "connector/installers/update.sh",
    "connector/installers/uninstall.sh",
    "connector/installers/uninstall.ps1",
    "connector/common/__init__.py",
    "connector/common/api-contracts.json",
    "connector/common/api_client.py",
    "connector/common/contracts.py",
    "connector/common/event_buffer.py",
    "connector/common/http.py",
    "connector/common/package.py",
    "connector/common/native_package.py",
    "connector/common/skill_header.py",
    "connector/common/skill_tree.py",
    "connector/hermes/exchange.py",
    "connector/hermes/exchange_upload.py",
    "connector/hermes/native_install.py",
    "connector/hermes/reuse.py",
    "connector/common/helper.py",
    "connector/common/staging.py",
    "connector/common/sanitizer.py",
    "connector/hermes/__init__.py",
    "connector/hermes/observations.py",
    "connector/hermes/observer/__init__.py",
    "connector/hermes/observer/plugin.yaml",
    "connector/hermes/agentcore/SKILL.md",
    "connector/hermes/agentcore/client.py",
    "connector/hermes/agentcore/config.example.json",
    "connector/hermes/agentcore/README.md",
)


BRIDGE_FILES = (
    "connector/common/bridge_client.py",
    "connector/hermes/bridge/__init__.py",
    "connector/hermes/bridge/adapter.py",
    "connector/hermes/bridge/install.py",
    "connector/hermes/bridge/native_turn.py",
    "connector/hermes/bridge/exchange.py",
    "connector/hermes/bridge/worker.py",
    "connector/hermes/bridge/README.md",
    "connector/hermes/bridge/config.example.json",
)


def build(target: Path, *, bridge: bool = False) -> str:
    target.parent.mkdir(parents=True, exist_ok=True)
    paths = PACKAGE + (BRIDGE_FILES if bridge else ())
    files = {name: (ROOT / name).read_bytes() for name in paths}
    sizes = {name: len(data) for name, data in files.items()}
    manifest = {
        "format": 1,
        "version": VERSION,
        "released_on": RELEASE_DATE,
        "kind": "bridge" if bridge else "connector",
        "api_versions": ["v1"],
        "runtime": {"name": "hermes", "versions": list(HERMES_VERSIONS)},
        "platforms": ["linux", "windows-synthetic"],
        "files": sizes,
    }
    files["manifest.json"] = (json.dumps(manifest, indent=2, sort_keys=True) + "\n").encode()
    files["SHA256SUMS"] = "".join(
        f"{sha256(data).hexdigest()}  {name}\n" for name, data in sorted(files.items())
    ).encode()
    with ZipFile(target, "w", compression=ZIP_DEFLATED) as archive:
        for name, data in sorted(files.items()):
            info = ZipInfo(name)
            info.compress_type = ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            archive.writestr(info, data)
    return sha256(target.read_bytes()).hexdigest()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--with-bridge", action="store_true")
    args = parser.parse_args()
    output = args.output or Path("dist") / (BRIDGE_FILENAME if args.with_bridge else FILENAME)
    print(f"{build(output, bridge=args.with_bridge)}  {output.name}")


if __name__ == "__main__":
    main()
