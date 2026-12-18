import json
from pathlib import Path

from scripts.export_openapi import (
    D01_PREFIXES,
    D02_PREFIXES,
    M09_PREFIXES,
    M10_PREFIXES,
    M11_PREFIXES,
    M12_PREFIXES,
    M13_PREFIXES,
    approvals_contract,
    select_contract,
)

from agentcore.main import create_app


def test_checked_in_openapi_matches_gateway_contract() -> None:
    root = Path(__file__).resolve().parents[1]
    exported = json.loads((root / "docs" / "openapi-m02.json").read_text(encoding="utf-8"))
    generated = create_app().openapi()
    compute = json.loads((root / "docs" / "openapi-m05.json").read_text(encoding="utf-8"))
    assert compute["paths"].keys() <= generated["paths"].keys()
    connector = json.loads((root / "docs" / "openapi-m06.json").read_text(encoding="utf-8"))
    assert connector["paths"].keys() <= generated["paths"].keys()
    patterns = json.loads((root / "docs" / "openapi-m07.json").read_text(encoding="utf-8"))
    assert patterns["paths"] == {
        path: methods
        for path, methods in generated["paths"].items()
        if not path.startswith(
            (
                "/api/v1/approvals",
                *M09_PREFIXES,
                *M10_PREFIXES,
                *M11_PREFIXES,
                *M12_PREFIXES,
                *M13_PREFIXES,
                *D01_PREFIXES,
                *D02_PREFIXES,
                "/api/v1/exchange/",
            )
        )
    }
    for name, definition in patterns["components"]["schemas"].items():
        assert definition == generated["components"]["schemas"][name]
    approvals = json.loads((root / "docs" / "openapi-m08.json").read_text(encoding="utf-8"))
    assert approvals == approvals_contract(generated)
    bridge = json.loads((root / "docs" / "openapi-m09.json").read_text(encoding="utf-8"))
    assert bridge == select_contract(generated, M09_PREFIXES, bearer=True)
    testing = json.loads((root / "docs" / "openapi-m10.json").read_text(encoding="utf-8"))
    assert testing == select_contract(generated, M10_PREFIXES)
    analytics = json.loads((root / "docs" / "openapi-m11.json").read_text(encoding="utf-8"))
    assert analytics == select_contract(generated, M11_PREFIXES)
    evaluation = json.loads((root / "docs" / "openapi-m12.json").read_text(encoding="utf-8"))
    assert evaluation == select_contract(generated, M12_PREFIXES)
    dashboard = json.loads((root / "docs" / "openapi-m13.json").read_text(encoding="utf-8"))
    assert dashboard == select_contract(generated, M13_PREFIXES)
    access = json.loads((root / "docs" / "openapi-d01.json").read_text(encoding="utf-8"))
    assert access == select_contract(generated, D01_PREFIXES)
    native = json.loads((root / "docs" / "openapi-m15.json").read_text(encoding="utf-8"))
    assert native == select_contract(generated, ("/api/v1/exchange/",), bearer=True)
    setup = json.loads((root / "docs" / "openapi-d02.json").read_text(encoding="utf-8"))
    assert setup == select_contract(generated, D02_PREFIXES, bearer=True)
    registry = json.loads((root / "docs" / "openapi-m04.json").read_text(encoding="utf-8"))
    assert registry["paths"].keys() <= generated["paths"].keys()
    current = json.loads((root / "docs" / "openapi-m03.json").read_text(encoding="utf-8"))
    for path in current["paths"]:
        assert path in generated["paths"]
    assert "/api/v1/tools" in generated["paths"]
    assert "post" in generated["paths"]["/api/v1/tools/search"]
    for path in exported["paths"]:
        assert path in generated["paths"]
    assert generated["paths"]["/api/v1/scripts"]["post"]["responses"]["201"]
    assert "delete" in current["paths"]["/api/v1/scripts/{script_id}"]
    operations = exported["paths"]
    assert "/api/v1/agents/enroll" in operations
    assert "/api/v1/agents/heartbeat" in operations
    assert "/api/v1/agents/me" in operations
    assert "/api/v1/events" in operations
    assert "201" in operations["/api/v1/events"]["post"]["responses"]
    assert "200" in operations["/api/v1/events"]["post"]["responses"]
    assert operations["/api/v1/events"]["post"]["security"] == [{"HTTPBearer": []}]
    contract = exported["components"]["schemas"]["ModelUsageEvent"]
    assert contract["properties"]["type"]["const"] == "model.usage"
