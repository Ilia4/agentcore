"""Export the checked-in, secret-free API schema for Connector implementers."""

import json
from pathlib import Path

from agentcore.main import create_app

ROOT = Path(__file__).resolve().parents[1]
TARGET = ROOT / "docs" / "openapi-m04.json"


def main() -> None:
    schema = create_app().openapi()
    TARGET.write_text(
        json.dumps(schema, ensure_ascii=False, sort_keys=True, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    print(f"Exported {len(schema['paths'])} API paths to {TARGET.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
