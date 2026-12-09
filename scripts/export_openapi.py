"""Export the checked-in, secret-free API schema for Connector implementers."""

import json
from pathlib import Path

from agentcore.main import create_app

ROOT = Path(__file__).resolve().parents[1]
TARGET = ROOT / "docs" / "openapi-m08.json"


def approvals_contract(schema: dict) -> dict:
    paths = {
        key: value for key, value in schema["paths"].items() if key.startswith("/api/v1/approvals")
    }
    definitions = {}
    source = schema["components"]["schemas"]
    prefix = "#/components/schemas/"
    pending = [paths]
    while pending:
        value = pending.pop()
        if isinstance(value, dict):
            reference = value.get("$ref")
            if isinstance(reference, str) and reference.startswith(prefix):
                name = reference.removeprefix(prefix)
                if name not in definitions:
                    definitions[name] = source[name]
                    pending.append(source[name])
            pending.extend(value.values())
        elif isinstance(value, list):
            pending.extend(value)
    return {
        "openapi": schema["openapi"],
        "info": schema["info"],
        "paths": paths,
        "components": {"schemas": definitions},
    }


def main() -> None:
    schema = approvals_contract(create_app().openapi())
    TARGET.write_text(
        json.dumps(schema, ensure_ascii=False, sort_keys=True, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    print(f"Exported {len(schema['paths'])} API paths to {TARGET.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
