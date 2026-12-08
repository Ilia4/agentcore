"""Build the versioned Connector archive from a fixed allowlist of public files."""

import argparse
from hashlib import sha256
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from .common import VERSION

ROOT = Path(__file__).resolve().parents[1]
FILENAME = f"agentcore-connector-{VERSION}.zip"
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


def build(target: Path) -> str:
    target.parent.mkdir(parents=True, exist_ok=True)
    with ZipFile(target, "w", compression=ZIP_DEFLATED) as archive:
        for name in sorted(PACKAGE):
            info = ZipInfo(name)
            info.compress_type = ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            archive.writestr(info, (ROOT / name).read_bytes())
    return sha256(target.read_bytes()).hexdigest()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path("dist") / FILENAME)
    args = parser.parse_args()
    print(f"{build(args.output)}  {args.output.name}")


if __name__ == "__main__":
    main()
