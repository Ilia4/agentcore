"""Export just the versioned AgentCore contracts used by the standalone SDK."""

import json
from pathlib import Path

from connector.common.contracts import extract_contracts

ROOT = Path(__file__).resolve().parents[1]


def main() -> None:
    snapshot = json.loads((ROOT / "docs" / "openapi-m06.json").read_text(encoding="utf-8"))
    target = ROOT / "connector" / "common" / "api-contracts.json"
    target.write_text(
        json.dumps(extract_contracts(snapshot), ensure_ascii=False, sort_keys=True, indent=2)
        + "\n",
        encoding="utf-8",
        newline="\n",
    )


if __name__ == "__main__":
    main()
