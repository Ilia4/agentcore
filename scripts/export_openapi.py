"""Export the checked-in, secret-free API schema for Connector implementers."""

import json
from pathlib import Path

from agentcore.main import create_app

ROOT = Path(__file__).resolve().parents[1]
TARGET = ROOT / "docs" / "openapi-m09.json"
M09_PREFIXES = ("/api/v1/ai/", "/api/v1/admin/ai/", "/api/v1/pipelines")
M10_PREFIXES = ("/api/v1/testing/", "/api/v1/admin/sandbox/")
M11_PREFIXES = ("/api/v1/analytics/",)
M12_PREFIXES = ("/api/v1/evaluation/",)
M13_PREFIXES = ("/api/v1/jobs", "/api/v1/admin/settings")
D01_PREFIXES = (
    "/api/v1/admin/access/",
    "/api/v1/auth/registration",
    "/api/v1/auth/password/",
    "/api/v1/workspace/",
)
D02_PREFIXES = (
    "/api/v1/admin/connector-setups",
    "/api/v1/agents/diagnostics",
    "/api/v1/admin/connector-releases",
    "/api/v1/connector/releases",
)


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
    schema = create_app().openapi()
    for target, contract in (
        (
            ROOT / "docs" / "openapi-m15.json",
            select_contract(schema, ("/api/v1/exchange",), bearer=True),
        ),
        (TARGET, select_contract(schema, M09_PREFIXES, bearer=True)),
        (ROOT / "docs" / "openapi-m08.json", approvals_contract(schema)),
        (ROOT / "docs" / "openapi-m10.json", select_contract(schema, M10_PREFIXES)),
        (ROOT / "docs" / "openapi-m11.json", select_contract(schema, M11_PREFIXES)),
        (ROOT / "docs" / "openapi-m12.json", select_contract(schema, M12_PREFIXES)),
        (ROOT / "docs" / "openapi-m13.json", select_contract(schema, M13_PREFIXES)),
        (ROOT / "docs" / "openapi-d01.json", select_contract(schema, D01_PREFIXES)),
        (ROOT / "docs" / "openapi-d02.json", select_contract(schema, D02_PREFIXES, bearer=True)),
    ):
        target.write_text(
            json.dumps(contract, ensure_ascii=False, sort_keys=True, indent=2) + "\n",
            encoding="utf-8",
            newline="\n",
        )
        print(f"Exported {len(contract['paths'])} API paths to {target.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
