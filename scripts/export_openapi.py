"""Export the checked-in, secret-free API schema for Connector implementers."""

import json
from pathlib import Path

from agentcore.main import create_app

ROOT = Path(__file__).resolve().parents[1]
TARGET = ROOT / "docs" / "openapi-m09.json"
M09_PREFIXES = ("/api/v1/ai/", "/api/v1/admin/ai/", "/api/v1/pipelines")


def approvals_contract(schema: dict) -> dict:
    return select_contract(schema, ("/api/v1/approvals",))


def select_contract(schema: dict, prefixes: tuple[str, ...], *, bearer: bool = False) -> dict:
    paths = {key: value for key, value in schema["paths"].items() if key.startswith(prefixes)}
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
    components = {"schemas": definitions}
    if bearer:
        components["securitySchemes"] = schema["components"]["securitySchemes"]
    return {
        "openapi": schema["openapi"],
        "info": schema["info"],
        "paths": paths,
        "components": components,
    }


def main() -> None:
    schema = select_contract(create_app().openapi(), M09_PREFIXES, bearer=True)
    TARGET.write_text(
        json.dumps(schema, ensure_ascii=False, sort_keys=True, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    print(f"Exported {len(schema['paths'])} API paths to {TARGET.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
