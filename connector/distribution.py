"""Build the versioned Connector archive from a fixed allowlist of public files."""

import argparse
from hashlib import sha256
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from .common import VERSION

ROOT = Path(__file__).resolve().parents[1]
FILENAME = f"agentcore-connector-{VERSION}.zip"
BRIDGE_FILENAME = "agentcore-bridge-0.1.0.zip"
PACKAGE = (
    "connector/README.md",
    "connector/requirements.lock",
    "connector/__init__.py",
    "connector/common/__init__.py",
    "connector/common/api-contracts.json",
    "connector/common/api_client.py",
    "connector/common/contracts.py",
    "connector/common/event_buffer.py",
    "connector/common/http.py",
    "connector/common/helper.py",
    "connector/common/staging.py",
    "connector/common/sanitizer.py",
    "connector/hermes/__init__.py",
    "connector/hermes/observations.py",
    "connector/hermes/agentcore/SKILL.md",
    "connector/hermes/agentcore/client.py",
    "connector/hermes/agentcore/config.example.json",
    "connector/hermes/agentcore/README.md",
)


BRIDGE_FILES = (
    "connector/common/bridge_client.py",
    "connector/hermes/bridge/__init__.py",
    "connector/hermes/bridge/adapter.py",
    "connector/hermes/bridge/native_turn.py",
    "connector/hermes/bridge/worker.py",
    "connector/hermes/bridge/README.md",
    "connector/hermes/bridge/config.example.json",
)


def build(target: Path, *, bridge: bool = False) -> str:
    target.parent.mkdir(parents=True, exist_ok=True)
    with ZipFile(target, "w", compression=ZIP_DEFLATED) as archive:
        for name in sorted(PACKAGE + (BRIDGE_FILES if bridge else ())):
            info = ZipInfo(name)
            info.compress_type = ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            archive.writestr(info, (ROOT / name).read_bytes())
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
